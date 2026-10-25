import unittest

from ssd_monitor import strings
from ssd_monitor.model import (DiskStatus, Severity, SeverityTracker, evaluate_severity,
                               format_bytes, format_label, menu_line)

GB = 10 ** 9
GIB = 1 << 30


class FormatBytesTest(unittest.TestCase):
    def test_si_rounding_rules(self):
        cases = [
            (0, "0 B"), (999, "999 B"), (1000, "1.0 kB"),
            (int(9.84 * GB), "9.8 GB"),
            (int(9.96 * GB), "10 GB"),     # rounds to 10.0 -> integer form
            (10 * GB, "10 GB"),
            (int(605.4 * GB), "605 GB"),
            (int(999.4 * GB), "999 GB"),
            (int(999.6 * GB), "1.00 TB"),  # would print 1000 GB -> promote
            (int(1.234 * 10 ** 12), "1.23 TB"),
            (int(12.345 * 10 ** 12), "12.35 TB"),
        ]
        for n, expected in cases:
            with self.subTest(n=n):
                self.assertEqual(format_bytes(n, "si"), expected)

    def test_iec(self):
        self.assertEqual(format_bytes(605 * GIB, "iec"), "605 GiB")
        self.assertEqual(format_bytes(int(9.5 * GIB), "iec"), "9.5 GiB")
        self.assertEqual(format_bytes(1023 * GIB, "iec"), "1.00 TiB")
        self.assertEqual(format_bytes(2048, "iec"), "2.0 KiB")

    def test_negative_is_clamped(self):
        self.assertEqual(format_bytes(-5), "0 B")


class LabelTest(unittest.TestCase):
    def setUp(self):
        strings.set_language("ja")
        self.status = DiskStatus(mount="/", available=True, free_bytes=605 * GB,
                                 used_bytes=310 * GB, total_bytes=960 * GB)

    def tearDown(self):
        strings.set_language("en")

    def test_formats(self):
        self.assertEqual(format_label(self.status, "free"), "605 GB")
        self.assertEqual(format_label(self.status, "free_percent"), "66%")
        self.assertEqual(format_label(self.status, "free_and_percent"), "605 GB (66%)")
        self.assertEqual(format_label(self.status, "used_percent"), "34% 使用")
        self.assertEqual(format_label(self.status, "free", "iec"), "563 GiB")

    def test_caption(self):
        self.assertEqual(format_label(self.status, "free", caption=True), "SSD Free 605 GB")
        self.assertEqual(format_label(self.status, "free_percent", caption=True), "SSD Free 66%")
        self.assertEqual(format_label(self.status, "free_and_percent", caption=True),
                         "SSD Free 605 GB (66%)")
        self.assertEqual(format_label(self.status, "used_percent", caption=True), "SSD Used 34%")
        self.assertEqual(format_label(DiskStatus(mount="/x"), caption=True), "--")

    def test_unavailable(self):
        self.assertEqual(format_label(DiskStatus(mount="/x"), "free"), "--")
        self.assertEqual(format_label(None), "--")
        self.assertEqual(menu_line(DiskStatus(mount="/mnt/data")), "/mnt/data    未接続")

    def test_percentages_sum_to_100(self):
        self.assertEqual(self.status.free_percent_int + self.status.used_percent_int, 100)

    def test_empty_filesystem(self):
        self.assertEqual(DiskStatus(mount="/", available=True).used_fraction, 0.0)

    def test_english(self):
        strings.set_language("en")
        self.assertEqual(format_label(self.status, "used_percent"), "34% used")


class SeverityTest(unittest.TestCase):
    W, C = 15, 5

    def ev(self, free, prev=Severity.OK):
        return evaluate_severity(free, prev, self.W, self.C)

    def test_thresholds_exact(self):
        self.assertEqual(self.ev(15.0), Severity.OK)          # "below" is strict
        self.assertEqual(self.ev(14.99), Severity.WARNING)
        self.assertEqual(self.ev(5.0), Severity.WARNING)
        self.assertEqual(self.ev(4.99), Severity.CRITICAL)

    def test_hysteresis_on_recovery(self):
        self.assertEqual(self.ev(15.5, Severity.WARNING), Severity.WARNING)
        self.assertEqual(self.ev(16.0, Severity.WARNING), Severity.OK)
        self.assertEqual(self.ev(5.5, Severity.CRITICAL), Severity.CRITICAL)
        self.assertEqual(self.ev(6.0, Severity.CRITICAL), Severity.WARNING)
        self.assertEqual(self.ev(15.5, Severity.CRITICAL), Severity.WARNING)
        self.assertEqual(self.ev(16.0, Severity.CRITICAL), Severity.OK)

    def test_escalation_is_immediate(self):
        self.assertEqual(self.ev(4.0, Severity.WARNING), Severity.CRITICAL)
        self.assertEqual(self.ev(4.0, Severity.OK), Severity.CRITICAL)


def disk(mount, free_pct, available=True):
    return DiskStatus(mount=mount, available=available, free_bytes=int(free_pct * 10),
                      used_bytes=int((100 - free_pct) * 10), total_bytes=1000)


class SeverityTrackerTest(unittest.TestCase):
    def setUp(self):
        self.tracker = SeverityTracker()

    def step(self, *statuses):
        return self.tracker.update(list(statuses), 15, 5)

    def test_notifies_once_while_below(self):
        self.assertEqual(self.step(disk("/", 50)), [])
        self.assertEqual(self.step(disk("/", 10)), [("notify", "/", Severity.WARNING)])
        self.assertEqual(self.step(disk("/", 10)), [])
        self.assertEqual(self.step(disk("/", 14.5)), [])

    def test_renotifies_after_recovery(self):
        self.step(disk("/", 10))
        self.assertEqual(self.step(disk("/", 15.5)), [])        # inside hysteresis band
        self.assertEqual(self.step(disk("/", 16)), [("withdraw", "/", Severity.OK)])
        self.assertEqual(self.step(disk("/", 10)), [("notify", "/", Severity.WARNING)])

    def test_escalation_and_partial_recovery(self):
        self.step(disk("/", 10))
        self.assertEqual(self.step(disk("/", 3)), [("notify", "/", Severity.CRITICAL)])
        self.assertEqual(self.step(disk("/", 7)), [("withdraw", "/", Severity.WARNING)])
        self.assertEqual(self.tracker.worst([disk("/", 7)]), Severity.WARNING)

    def test_unavailable_keeps_level_and_removed_mount_withdraws(self):
        self.step(disk("/data", 3))
        self.assertEqual(self.step(disk("/data", 0, available=False)), [])
        self.assertEqual(self.tracker.levels["/data"], Severity.CRITICAL)
        self.assertEqual(self.tracker.worst([disk("/data", 0, available=False)]), Severity.OK)
        self.assertEqual(self.step(disk("/", 50)), [("withdraw", "/data", Severity.OK)])

    def test_reset_renotifies(self):
        self.step(disk("/", 10))
        self.tracker.reset()
        self.assertEqual(self.step(disk("/", 10)), [("notify", "/", Severity.WARNING)])


if __name__ == "__main__":
    unittest.main()
