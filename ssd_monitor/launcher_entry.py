"""Unity LauncherEntry: usage progress bar on the Ubuntu Dock icon.

The Dock only listens for Update signals and never queries, so the state is
re-sent on every poll; that also restores it after a GNOME Shell restart.
When our bus connection goes away the Dock drops the bar by itself.
"""

import logging

from gi.repository import GLib

from . import DESKTOP_FILE, OBJECT_PATH

log = logging.getLogger(__name__)

INTERFACE = "com.canonical.Unity.LauncherEntry"
PATH = OBJECT_PATH + "/LauncherEntry"
APP_URI = "application://" + DESKTOP_FILE


class LauncherEntry:
    def __init__(self, connection):
        self._conn = connection

    def update(self, progress, visible=True, urgent=False):
        props = {
            "progress": GLib.Variant("d", min(1.0, max(0.0, float(progress)))),
            "progress-visible": GLib.Variant("b", bool(visible)),
            "urgent": GLib.Variant("b", bool(urgent)),
        }
        self._send(props)

    def hide(self):
        self._send({"progress-visible": GLib.Variant("b", False),
                    "urgent": GLib.Variant("b", False)})

    def _send(self, props):
        try:
            self._conn.emit_signal(None, PATH, INTERFACE, "Update",
                                   GLib.Variant("(sa{sv})", (APP_URI, props)))
        except GLib.Error as exc:
            log.debug("LauncherEntry Update failed: %s", exc.message)
