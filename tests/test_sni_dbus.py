"""D-Bus behaviour of the StatusNotifierItem and the dbusmenu, on a private bus.

A fake StatusNotifierWatcher stands in for the AppIndicator extension.
"""

import os
import unittest

from gi.repository import Gio, GLib

from tests.dbus_helper import PrivateBus, call_async, spin_until

WATCHER_XML = """<node><interface name="org.kde.StatusNotifierWatcher">
  <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
</interface></node>"""

_bus = None
_saved_env = None


def setUpModule():
    global _bus, _saved_env
    _bus = PrivateBus()
    # Dbusmenu.Server always uses the shared session bus, so point it here
    # before anything in this process asks for the session bus.
    _saved_env = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = _bus.address


def tearDownModule():
    if _saved_env is None:
        os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
    else:
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = _saved_env
    _bus.stop()


class FakeWatcher:
    def __init__(self, conn):
        self.conn = conn
        self.registered = []
        info = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML).interfaces[0]
        self._reg = conn.register_object("/StatusNotifierWatcher", info, self._call, None, None)
        self.owned = False
        self._own = Gio.bus_own_name_on_connection(
            conn, "org.kde.StatusNotifierWatcher", Gio.BusNameOwnerFlags.NONE,
            lambda *_: setattr(self, "owned", True), None)

    def _call(self, _c, sender, _path, _iface, _method, params, invocation):
        self.registered.append((sender, params.unpack()[0]))
        invocation.return_value(None)

    def vanish(self):
        Gio.bus_unown_name(self._own)
        self.conn.unregister_object(self._reg)


class SniDbusTest(unittest.TestCase):
    def setUp(self):
        from ssd_monitor.sni import SniItem
        self.watcher_conn = _bus.connect()
        self.client = _bus.connect()
        self.item_conn = _bus.connect()
        self.watcher = FakeWatcher(self.watcher_conn)
        spin_until(lambda: self.watcher.owned)
        self.secondary = []
        self.watcher_events = []
        self.item = SniItem(self.item_conn, {
            "Id": "ssd-monitor", "Category": "Hardware", "Menu": "/MenuBar",
            "IconName": "drive-harddisk-solidstate-symbolic", "XAyatanaLabel": "605 GB",
            "XAyatanaLabelGuide": "999.9 GB", "ToolTip": ("", [], "SSD Monitor", "/ : x"),
        }, on_secondary_activate=lambda: self.secondary.append(1),
            on_watcher_changed=self.watcher_events.append)
        self.item.start()
        self.assertTrue(spin_until(lambda: self.watcher.registered))

    def tearDown(self):
        self.item.stop()
        for conn in (self.watcher_conn, self.client, self.item_conn):
            conn.close_sync(None)

    def props(self):
        return call_async(self.client, self.item.bus_name, "/StatusNotifierItem",
                          "org.freedesktop.DBus.Properties", "GetAll",
                          GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)), None)[0]

    def test_registers_by_bus_name(self):
        sender, service = self.watcher.registered[0]
        self.assertEqual(service, f"org.kde.StatusNotifierItem-{os.getpid()}-1")
        self.assertEqual(sender, self.item_conn.get_unique_name())

    def test_properties(self):
        props = self.props()
        self.assertEqual(props["XAyatanaLabel"], "605 GB")
        self.assertEqual(props["XAyatanaLabelGuide"], "999.9 GB")
        self.assertEqual(props["Menu"], "/MenuBar")
        self.assertIs(props["ItemIsMenu"], True)
        self.assertEqual(props["Status"], "Active")
        self.assertEqual(props["ToolTip"], ("", [], "SSD Monitor", "/ : x"))

    def test_no_activate_method(self):
        xml = call_async(self.client, self.item.bus_name, "/StatusNotifierItem",
                         "org.freedesktop.DBus.Introspectable", "Introspect", None, None)[0]
        iface = Gio.DBusNodeInfo.new_for_xml(xml).lookup_interface("org.kde.StatusNotifierItem")
        self.assertIsNone(iface.lookup_method("Activate"))
        self.assertIsNotNone(iface.lookup_method("XAyatanaSecondaryActivate"))
        self.assertIsNotNone(iface.lookup_method("ContextMenu"))

    def test_label_signal_only_on_change(self):
        seen = []
        sub = self.client.signal_subscribe(
            self.item.bus_name, "org.kde.StatusNotifierItem", None, "/StatusNotifierItem",
            None, Gio.DBusSignalFlags.NONE, lambda *a: seen.append((a[4], a[5].unpack())))
        try:
            self.assertFalse(self.item.update(XAyatanaLabel="605 GB"))
            self.assertTrue(self.item.update(XAyatanaLabel="603 GB", Status="NeedsAttention"))
            spin_until(lambda: len(seen) >= 2)
            self.assertIn(("XAyatanaNewLabel", ("603 GB", "999.9 GB")), seen)
            self.assertIn(("NewStatus", ("NeedsAttention",)), seen)
            spin_until(lambda: False, timeout=0.2)
            self.assertEqual(len(seen), 2)
            self.assertEqual(self.props()["XAyatanaLabel"], "603 GB")
        finally:
            self.client.signal_unsubscribe(sub)

    def test_secondary_activate(self):
        call_async(self.client, self.item.bus_name, "/StatusNotifierItem",
                   "org.kde.StatusNotifierItem", "XAyatanaSecondaryActivate",
                   GLib.Variant("(u)", (0,)), None)
        self.assertTrue(spin_until(lambda: self.secondary))

    def test_reregisters_when_watcher_returns(self):
        self.watcher.vanish()
        self.assertTrue(spin_until(lambda: False in self.watcher_events))
        self.watcher = FakeWatcher(self.watcher_conn)
        self.assertTrue(spin_until(lambda: self.watcher.registered))
        self.assertEqual(self.watcher_events[-1], True)


class MenuDbusTest(unittest.TestCase):
    def setUp(self):
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.client = _bus.connect()
        owner_known = call_async(self.client, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                                 "org.freedesktop.DBus", "NameHasOwner",
                                 GLib.Variant("(s)", (session.get_unique_name(),)), None)[0]
        if not owner_known:
            self.skipTest("the shared session bus was opened before the private bus was set")
        from ssd_monitor.menu import Menu
        self.calls = []
        self.menu = Menu(on_about_to_show=lambda: self.calls.append("about"),
                         on_refresh=lambda: self.calls.append("refresh"),
                         on_open=lambda: self.calls.append("open"),
                         on_autostart=lambda on: self.calls.append(("autostart", on)),
                         on_quit=lambda: self.calls.append("quit"))
        self.dest = session.get_unique_name()

    def tearDown(self):
        self.menu.destroy()
        self.client.close_sync(None)

    def layout(self):
        return call_async(self.client, self.dest, "/MenuBar", "com.canonical.dbusmenu",
                          "GetLayout", GLib.Variant("(iias)", (0, -1, [])), None)[1]

    def labels(self):
        return [c[1].get("label") for c in self.layout()[2]]

    def item_id(self, label):
        return next(c[0] for c in self.layout()[2] if c[1].get("label") == label)

    def event(self, item_id):
        call_async(self.client, self.dest, "/MenuBar", "com.canonical.dbusmenu", "Event",
                   GLib.Variant("(isvu)", (item_id, "clicked", GLib.Variant("i", 0), 0)), None)

    def test_structure_and_info_rows(self):
        self.menu.set_lines([("/", "/ info"), ("/mnt/my_disk", "/mnt/my_disk info")])
        spin_until(lambda: len(self.layout()[2]) == 8)
        children = self.layout()[2]
        self.assertEqual(children[0][1]["label"], "/ info")
        self.assertIs(children[0][1]["enabled"], False)
        self.assertEqual(children[1][1]["label"], "/mnt/my__disk info")  # mnemonic escaped
        self.assertEqual(children[2][1]["type"], "separator")
        self.assertEqual(children[5][1]["toggle-type"], "checkmark")

    def test_incremental_update_keeps_ids(self):
        self.menu.set_lines([("/", "a"), ("/x", "b")])
        spin_until(lambda: "b" in self.labels())
        ids = {c[1].get("label"): c[0] for c in self.layout()[2]}
        self.menu.set_lines([("/", "a2"), ("/x", "b")])
        spin_until(lambda: "a2" in self.labels())
        ids_after = {c[1].get("label"): c[0] for c in self.layout()[2]}
        self.assertEqual(ids_after["a2"], ids["a"])
        self.assertEqual(ids_after["b"], ids["b"])
        self.menu.set_lines([("/x", "b")])
        spin_until(lambda: "a2" not in self.labels())
        self.assertEqual(self.labels()[0], "b")

    def test_events_and_about_to_show(self):
        self.menu.set_lines([("/", "a")])
        spin_until(lambda: "a" in self.labels())
        call_async(self.client, self.dest, "/MenuBar", "com.canonical.dbusmenu",
                   "AboutToShow", GLib.Variant("(i)", (0,)), None)
        self.assertTrue(spin_until(lambda: "about" in self.calls))
        from ssd_monitor.strings import T
        for label, expected in ((T("menu_quit"), "quit"), (T("menu_refresh"), "refresh"),
                                (T("menu_autostart"), ("autostart", True))):
            self.event(self.item_id(label))
            self.assertTrue(spin_until(lambda: expected in self.calls), label)
        self.menu.set_autostart(True)
        spin_until(lambda: any(c[1].get("toggle-state") == 1 for c in self.layout()[2]))
        self.event(self.item_id(T("menu_autostart")))
        self.assertTrue(spin_until(lambda: ("autostart", False) in self.calls))


if __name__ == "__main__":
    unittest.main()
