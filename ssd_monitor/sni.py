"""StatusNotifierItem published directly with Gio (no libappindicator).

The item owns org.kde.StatusNotifierItem-<pid>-1, exports
/StatusNotifierItem and (re-)registers with the StatusNotifierWatcher every
time the watcher appears: at start-up, when the AppIndicator extension is
re-enabled and after a GNOME Shell restart.
"""

import logging
import os

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

SNI_INTERFACE = "org.kde.StatusNotifierItem"
SNI_PATH = "/StatusNotifierItem"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_INTERFACE = "org.kde.StatusNotifierWatcher"

_XML_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "data", "sni-introspection.xml")

_PROPERTY_TYPES = {
    "Category": "s", "Id": "s", "Title": "s", "Status": "s", "WindowId": "i",
    "IconName": "s", "AttentionIconName": "s", "IconThemePath": "s",
    "ToolTip": "(sa(iiay)ss)", "ItemIsMenu": "b", "Menu": "o",
    "XAyatanaLabel": "s", "XAyatanaLabelGuide": "s", "XAyatanaOrderingIndex": "u",
}

# Property -> signal emitted when it changes.
_CHANGE_SIGNALS = {
    "Title": "NewTitle",
    "IconName": "NewIcon",
    "AttentionIconName": "NewAttentionIcon",
    "ToolTip": "NewToolTip",
    "Status": "NewStatus",
    "XAyatanaLabel": "XAyatanaNewLabel",
    "XAyatanaLabelGuide": "XAyatanaNewLabel",
}


def bus_name_for_pid(pid=None):
    return f"org.kde.StatusNotifierItem-{pid or os.getpid()}-1"


def load_interface_info(path=_XML_PATH):
    with open(path, encoding="utf-8") as f:
        node = Gio.DBusNodeInfo.new_for_xml(f.read())
    return node.lookup_interface(SNI_INTERFACE)


class SniItem:
    def __init__(self, connection, properties, on_secondary_activate=None,
                 on_watcher_changed=None, on_registered=None):
        self._conn = connection
        self._props = {
            "Category": "ApplicationStatus", "Id": "", "Title": "", "Status": "Active",
            "WindowId": 0, "IconName": "", "AttentionIconName": "", "IconThemePath": "",
            "ToolTip": ("", [], "", ""), "ItemIsMenu": True, "Menu": "/",
            "XAyatanaLabel": "", "XAyatanaLabelGuide": "", "XAyatanaOrderingIndex": 0,
        }
        self._props.update(properties)
        self._on_secondary_activate = on_secondary_activate
        self._on_watcher_changed = on_watcher_changed
        self._on_registered = on_registered
        self.bus_name = bus_name_for_pid()
        self._reg_id = 0
        self._own_id = 0
        self._watch_id = 0
        self._name_acquired = False
        self.watcher_present = False

    # -- lifecycle ---------------------------------------------------------

    def start(self):
        info = load_interface_info()
        self._reg_id = self._conn.register_object(
            SNI_PATH, info, self._on_method_call, self._on_get_property, None)
        self._own_id = Gio.bus_own_name_on_connection(
            self._conn, self.bus_name, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
            self._on_name_acquired, self._on_name_lost)
        self._watch_id = Gio.bus_watch_name_on_connection(
            self._conn, WATCHER_NAME, Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared, self._on_watcher_vanished)

    def stop(self):
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
            self._watch_id = 0
        if self._own_id:
            Gio.bus_unown_name(self._own_id)
            self._own_id = 0
        if self._reg_id:
            self._conn.unregister_object(self._reg_id)
            self._reg_id = 0

    # -- properties --------------------------------------------------------

    def get(self, name):
        return self._props[name]

    def update(self, **changes):
        """Set properties; emit the matching SNI signal only for real changes."""
        signals = []
        for name, value in changes.items():
            if name not in _PROPERTY_TYPES:
                raise KeyError(name)
            if self._props.get(name) == value:
                continue
            self._props[name] = value
            signal = _CHANGE_SIGNALS.get(name)
            if signal and signal not in signals:
                signals.append(signal)
        for signal in signals:
            self._emit(signal)
        return bool(signals)

    def _emit(self, signal):
        if signal == "NewStatus":
            params = GLib.Variant("(s)", (self._props["Status"],))
        elif signal == "XAyatanaNewLabel":
            params = GLib.Variant("(ss)", (self._props["XAyatanaLabel"],
                                           self._props["XAyatanaLabelGuide"]))
        else:
            params = None
        try:
            self._conn.emit_signal(None, SNI_PATH, SNI_INTERFACE, signal, params)
        except GLib.Error as exc:
            log.debug("emit %s failed: %s", signal, exc.message)

    def _on_get_property(self, _conn, _sender, _path, _iface, name):
        signature = _PROPERTY_TYPES.get(name)
        if signature is None:
            return None
        return GLib.Variant(signature, self._props[name])

    def _on_method_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method in ("SecondaryActivate", "XAyatanaSecondaryActivate"):
            if self._on_secondary_activate:
                GLib.idle_add(self._call_once, self._on_secondary_activate)
        # ContextMenu and Scroll are accepted and ignored: ItemIsMenu is true,
        # so the host shows our dbusmenu itself.
        invocation.return_value(None)

    @staticmethod
    def _call_once(callback):
        callback()
        return GLib.SOURCE_REMOVE

    # -- watcher registration ---------------------------------------------

    def _on_name_acquired(self, _conn, name):
        log.debug("acquired %s", name)
        self._name_acquired = True
        self._register()

    def _on_name_lost(self, _conn, name):
        log.warning("lost bus name %s", name)
        self._name_acquired = False

    def _on_watcher_appeared(self, _conn, _name, owner):
        log.info("StatusNotifierWatcher appeared (%s)", owner)
        self.watcher_present = True
        self._register()
        if self._on_watcher_changed:
            self._on_watcher_changed(True)

    def _on_watcher_vanished(self, _conn, _name):
        if self.watcher_present:
            log.info("StatusNotifierWatcher vanished; waiting for it to return")
        self.watcher_present = False
        if self._on_watcher_changed:
            self._on_watcher_changed(False)

    def _register(self):
        if not (self._name_acquired and self.watcher_present):
            return
        self._conn.call(
            WATCHER_NAME, WATCHER_PATH, WATCHER_INTERFACE, "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self.bus_name,)), None, Gio.DBusCallFlags.NONE,
            5000, None, self._on_register_done)

    def _on_register_done(self, conn, result):
        try:
            conn.call_finish(result)
            log.debug("registered %s with the watcher", self.bus_name)
            if self._on_registered:
                self._on_registered()
        except GLib.Error as exc:
            log.warning("RegisterStatusNotifierItem failed: %s", exc.message)
