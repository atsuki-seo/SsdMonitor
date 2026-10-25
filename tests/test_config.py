import json
import os
import tempfile
import unittest
from unittest import mock

from ssd_monitor import config


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "ssd-monitor", "config.json")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_missing_file_gives_defaults(self):
        self.assertEqual(config.load(self.path), config.DEFAULTS)

    def test_roundtrip(self):
        cfg = dict(config.DEFAULTS, targets=["/", "/data"], label_target="/data",
                   units="iec", interval_sec=60, label_caption=True)
        config.save(cfg, self.path)
        self.assertEqual(config.load(self.path), cfg)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["config.json"])

    def test_invalid_items_fall_back_individually(self):
        self.write(json.dumps({
            "targets": ["/", "relative"], "label_format": "nope", "units": "si",
            "interval_sec": 3, "warn_free_percent": "15", "crit_free_percent": 2,
            "notify": "yes", "label_caption": 1, "extra": 1, "version": 99,
        }))
        with self.assertLogs("ssd_monitor.config", "WARNING") as logs:
            cfg = config.load(self.path)
        self.assertEqual(cfg["targets"], ["/"])
        self.assertEqual(cfg["label_format"], "free")
        self.assertEqual(cfg["interval_sec"], 30)
        self.assertEqual(cfg["warn_free_percent"], 15)
        self.assertEqual(cfg["crit_free_percent"], 2)
        self.assertIs(cfg["notify"], True)
        self.assertIs(cfg["label_caption"], False)
        self.assertGreaterEqual(len(logs.output), 7)

    def test_interval_bounds_and_bool(self):
        for value, expected in ((5, 5), (600, 600), (601, 30), (True, 30), (10.5, 30)):
            with self.subTest(value=value), self.assertNoLogsOr(value == expected):
                self.assertEqual(config.validate({"interval_sec": value})["interval_sec"],
                                 expected)

    def assertNoLogsOr(self, valid):
        if valid:
            return self.assertNoLogs("ssd_monitor.config", "WARNING")
        return self.assertLogs("ssd_monitor.config", "WARNING")

    def test_crit_must_be_below_warn(self):
        with self.assertLogs("ssd_monitor.config", "WARNING"):
            cfg = config.validate({"warn_free_percent": 10, "crit_free_percent": 10})
        self.assertEqual((cfg["warn_free_percent"], cfg["crit_free_percent"]), (15, 5))

    def test_label_target_must_be_a_target(self):
        with self.assertLogs("ssd_monitor.config", "WARNING"):
            cfg = config.validate({"targets": ["/data", "/"], "label_target": "/x"})
        self.assertEqual(cfg["label_target"], "/data")

    def test_duplicate_targets_removed(self):
        self.assertEqual(config.validate({"targets": ["/", "/a", "/"]})["targets"], ["/", "/a"])

    def test_corrupt_file_is_backed_up(self):
        self.write("{not json")
        with self.assertLogs("ssd_monitor.config", "WARNING"):
            cfg = config.load(self.path)
        self.assertEqual(cfg, config.DEFAULTS)
        self.assertFalse(os.path.exists(self.path))
        with open(self.path + ".bak", encoding="utf-8") as f:
            self.assertEqual(f.read(), "{not json")

    def test_non_object_json(self):
        self.write("[1, 2]")
        with self.assertLogs("ssd_monitor.config", "WARNING"):
            self.assertEqual(config.load(self.path), config.DEFAULTS)

    def test_atomic_write_keeps_old_file_on_failure(self):
        config.save(config.DEFAULTS, self.path)
        broken = dict(config.DEFAULTS, interval_sec=object())  # not JSON serialisable
        with self.assertRaises(TypeError):
            config.save(broken, self.path)
        self.assertEqual(config.load(self.path), config.DEFAULTS)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["config.json"])

    def test_atomic_write_uses_rename(self):
        with mock.patch("os.replace", wraps=os.replace) as replace:
            config.save(config.DEFAULTS, self.path)
        replace.assert_called_once()
        self.assertEqual(replace.call_args.args[1], self.path)

    def test_autostart_values(self):
        self.assertIsNone(config.validate({})["autostart"])
        self.assertIs(config.validate({"autostart": True})["autostart"], True)
        self.assertIs(config.validate({"autostart": False})["autostart"], False)
        with self.assertLogs("ssd_monitor.config", "WARNING"):
            self.assertIsNone(config.validate({"autostart": "yes"})["autostart"])

    def test_update_rereads_the_file(self):
        # Two processes each holding an old copy must not undo each other.
        config.save(dict(config.DEFAULTS, label_format="free_percent"), self.path)
        cfg = config.update({"autostart": True}, self.path)
        self.assertEqual(cfg["label_format"], "free_percent")
        self.assertIs(config.load(self.path)["autostart"], True)
        cfg = config.update({"units": "iec"}, self.path)
        self.assertIs(cfg["autostart"], True)
        self.assertEqual(config.load(self.path)["units"], "iec")

    def test_update_creates_missing_file(self):
        cfg = config.update({"interval_sec": 60}, self.path)
        self.assertEqual(cfg["interval_sec"], 60)
        self.assertEqual(config.load(self.path)["interval_sec"], 60)

    def test_defaults_are_not_shared(self):
        cfg = config.load(self.path)
        cfg["targets"].append("/x")
        self.assertEqual(config.DEFAULTS["targets"], ["/"])


if __name__ == "__main__":
    unittest.main()
