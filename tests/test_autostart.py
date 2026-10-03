import os
import tempfile
import unittest

from gi.repository import GLib

from ssd_monitor import autostart


class AutostartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "autostart", "app.desktop")

    def tearDown(self):
        self.tmp.cleanup()

    def keyfile(self, text):
        kf = GLib.KeyFile()
        kf.load_from_data(text, len(text.encode()), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
        return kf

    def test_render(self):
        kf = self.keyfile(autostart.render("/home/u/.local/bin/ssd-monitor"))
        entry = autostart.ENTRY
        self.assertEqual(kf.get_string(entry, "Exec"), "/home/u/.local/bin/ssd-monitor --background")
        self.assertTrue(kf.get_boolean(entry, "X-GNOME-Autostart-enabled"))
        self.assertEqual(kf.get_groups()[0], [entry])
        with self.assertRaises(GLib.Error):
            kf.get_string(entry, "Actions")
        self.assertEqual(kf.get_locale_string(entry, "Name", "ja"), "SSD モニター")

    def test_quote(self):
        self.assertEqual(autostart._quote("/usr/bin/x"), "/usr/bin/x")
        self.assertEqual(autostart._quote("/a b/$x"), '"/a b/\\$x"')

    def test_enable_disable_is_file_presence(self):
        self.assertFalse(autostart.is_enabled(self.path))
        autostart.set_enabled(True, self.path, bin_exec="/bin/true")
        self.assertTrue(autostart.is_enabled(self.path))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["app.desktop"])
        autostart.set_enabled(False, self.path)
        self.assertFalse(autostart.is_enabled(self.path))
        autostart.set_enabled(False, self.path)  # idempotent

    def test_reconcile_follows_the_setting(self):
        autostart.reconcile(True, self.path, bin_exec="/old/bin/ssd-monitor")
        autostart.reconcile(True, self.path, bin_exec="/new/bin/ssd-monitor")
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("Exec=/new/bin/ssd-monitor --background", f.read())
        autostart.reconcile(False, self.path)
        self.assertFalse(autostart.is_enabled(self.path))
        autostart.reconcile(None, self.path)
        self.assertFalse(autostart.is_enabled(self.path))


if __name__ == "__main__":
    unittest.main()
