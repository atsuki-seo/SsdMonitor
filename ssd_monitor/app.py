"""Resident application: lifecycle, actions, polling and fan-out to the UIs.

The resident process deliberately does not load GTK. The details window runs
in a child process (`ssd-monitor --window`, see window.py) that exits when it
is closed, so showing it never grows the memory of the long-lived process
(design 11, K1).
"""

import logging
import signal
import sys

from gi.repository import Gio, GLib

from . import APP_ID, autostart, config, model, probe
from .launcher_entry import LauncherEntry
from .menu import MENU_PATH, Menu
from .model import Severity
from .sni import SniItem
from .strings import T

log = logging.getLogger(__name__)

ICON_NORMAL = "drive-harddisk-solidstate-symbolic"
ICON_WARNING = "dialog-warning-symbolic"
LABEL_GUIDE = "999.9 GB"


class SsdMonitorApp(Gio.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.cfg = dict(config.DEFAULTS)
        self.statuses = []
        self.window_proc = None
        self.sni = None
        self.menu = None
        self.launcher = None
        self._timer = 0
        self._severity = model.SeverityTracker()
        self._unavailable = set()
        self._mount_monitor = None
        self._quitting = False

    # -- lifecycle ---------------------------------------------------------

    def do_startup(self):
        Gio.Application.do_startup(self)
        self.hold()
        self.cfg = config.load()
        if self.cfg["autostart"] is None:
            # First start with this setting: keep whatever the file says today.
            self._save({"autostart": autostart.is_enabled()})
        self._apply_autostart()

        # Exported on org.gtk.Actions: used by --quit, by notifications and
        # by the window process.
        for name, callback in (("quit", self.quit_app), ("refresh", self.refresh),
                               ("open", self.open_window),
                               ("reload-config", self.reload_config)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)

        conn = self.get_dbus_connection()
        conn.set_exit_on_close(False)
        conn.connect("closed", self._on_bus_closed)

        self.launcher = LauncherEntry(conn)
        self.menu = Menu(on_about_to_show=self.refresh, on_refresh=self.refresh,
                         on_open=self.open_window, on_autostart=self.set_autostart,
                         on_quit=self.quit_app)
        self.sni = SniItem(conn, {
            "Category": "Hardware", "Id": "ssd-monitor", "Title": T("app_name"),
            "Status": "Active", "IconName": ICON_NORMAL, "AttentionIconName": ICON_WARNING,
            "IconThemePath": "", "ItemIsMenu": True, "Menu": MENU_PATH,
            "XAyatanaLabel": "", "XAyatanaLabelGuide": LABEL_GUIDE,
            "XAyatanaOrderingIndex": 0,
        }, on_secondary_activate=self.refresh, on_watcher_changed=self._on_watcher_changed)
        self.refresh()
        self.sni.start()

        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, signum, self._on_unix_signal, signum)
        self._mount_monitor = Gio.UnixMountMonitor.get()
        self._mount_monitor.connect("mounts-changed", lambda *_: self.refresh())
        self._schedule()
        log.info("started (pid bus name %s)", self.sni.bus_name)

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        if "--background" not in args:
            self.open_window()
        return 0

    def do_activate(self):
        self.open_window()

    def quit_app(self):
        """Orderly shutdown (design 6.5): timer, Dock bar, windows, release."""
        if self._quitting:
            return
        self._quitting = True
        log.info("quitting")
        for step in (self._stop_timer, self._hide_launcher, self._close_window,
                     self._stop_sni, self._destroy_menu, self._flush_bus):
            try:
                step()
            except Exception:  # noqa: BLE001 - always reach release()/quit()
                log.exception("shutdown step %s failed", step.__name__)
        self.release()
        self.quit()

    def _stop_timer(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _hide_launcher(self):
        if self.launcher:
            self.launcher.hide()

    def _close_window(self):
        if self.window_proc is not None:
            # The window process also exits on its own once our bus name goes.
            self.window_proc.send_signal(signal.SIGTERM)
            self.window_proc = None

    def _stop_sni(self):
        if self.sni:
            self.sni.stop()

    def _destroy_menu(self):
        if self.menu:
            self.menu.destroy()

    def _flush_bus(self):
        conn = self.get_dbus_connection()
        if conn is not None and not conn.is_closed():
            conn.flush_sync(None)

    def _on_unix_signal(self, signum):
        log.info("received signal %d", signum)
        self.quit_app()
        return GLib.SOURCE_REMOVE

    def _on_bus_closed(self, _conn, _remote_vanished, _error):
        log.info("session bus closed")
        self.quit_app()

    # -- polling -----------------------------------------------------------

    def _schedule(self):
        self._stop_timer()
        self._timer = GLib.timeout_add_seconds(self.cfg["interval_sec"], self._on_tick)

    def _on_tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self):
        if self._quitting:
            return
        try:
            self._refresh()
        except Exception:  # noqa: BLE001 - one bad cycle must not stop the resident app
            log.exception("refresh failed")

    def _refresh(self):
        cfg = self.cfg
        statuses = probe.measure(cfg["targets"])
        self._log_availability(statuses)
        self.statuses = statuses
        worst = self._update_severity(statuses)

        label_status = next((s for s in statuses if s.mount == cfg["label_target"]), None)
        label = model.format_label(label_status, cfg["label_format"], cfg["units"])
        tooltip = "\n".join(model.tooltip_line(s, cfg["units"]) for s in statuses)
        self.sni.update(
            XAyatanaLabel=label,
            IconName=ICON_WARNING if worst >= Severity.WARNING else ICON_NORMAL,
            Status="NeedsAttention" if worst >= Severity.CRITICAL else "Active",
            ToolTip=("", [], T("app_name"), tooltip))
        self.menu.set_lines([(s.mount, model.menu_line(s, cfg["units"])) for s in statuses])
        self.menu.set_autostart(bool(cfg["autostart"]))
        self._send_launcher(label_status, worst)

    def _send_launcher(self, label_status=None, worst=None):
        if label_status is None:
            label_status = next(
                (s for s in self.statuses if s.mount == self.cfg["label_target"]), None)
        if worst is None:
            worst = self._severity.worst(self.statuses)
        if label_status is not None and label_status.available:
            self.launcher.update(label_status.used_fraction, True,
                                 worst >= Severity.CRITICAL)
        else:
            self.launcher.hide()

    def _log_availability(self, statuses):
        for status in statuses:
            if not status.available and status.mount not in self._unavailable:
                self._unavailable.add(status.mount)
                log.warning("%s is not available", status.mount)
            elif status.available and status.mount in self._unavailable:
                self._unavailable.discard(status.mount)
                log.info("%s is available again", status.mount)

    def _update_severity(self, statuses):
        by_mount = {s.mount: s for s in statuses}
        for event, mount, severity in self._severity.update(
                statuses, self.cfg["warn_free_percent"], self.cfg["crit_free_percent"]):
            if event == "notify":
                self._notify(by_mount[mount], severity)
            else:
                self.withdraw_notification(f"severity-{mount}")
        return self._severity.worst(statuses)

    def _notify(self, status, severity):
        if not self.cfg["notify"]:
            return
        key = "notify_critical_title" if severity >= Severity.CRITICAL else "notify_warning_title"
        notification = Gio.Notification.new(T(key))
        notification.set_body(T("notify_body", mount=status.mount,
                                free=model.format_bytes(status.free_bytes, self.cfg["units"]),
                                pct=status.free_percent_int))
        notification.set_icon(Gio.ThemedIcon.new(ICON_WARNING))
        notification.set_default_action("app.open")
        if severity >= Severity.CRITICAL:
            notification.set_priority(Gio.NotificationPriority.URGENT)
        self.send_notification(f"severity-{status.mount}", notification)
        log.info("notified %s for %s", severity.name, status.mount)

    def _on_watcher_changed(self, present):
        if present:
            # A new watcher usually means GNOME Shell restarted: the Dock lost
            # our progress bar too, so send it again right away.
            self._send_launcher()

    # -- settings ----------------------------------------------------------

    def reload_config(self):
        """Re-read the settings after the window process saved them."""
        old = self.cfg
        self.cfg = config.load()
        if self.cfg["autostart"] != old["autostart"]:
            self._apply_autostart()
        if self.cfg["interval_sec"] != old["interval_sec"]:
            self._schedule()
        if (self.cfg["warn_free_percent"], self.cfg["crit_free_percent"]) != (
                old["warn_free_percent"], old["crit_free_percent"]):
            # Re-evaluate from scratch so a raised threshold notifies at once.
            for mount in self._severity.levels:
                self.withdraw_notification(f"severity-{mount}")
            self._severity.reset()
        self.refresh()

    def set_autostart(self, enabled):
        """Top-bar menu toggle: store the choice, then follow it with the file."""
        self._save({"autostart": bool(enabled)})
        self._apply_autostart()
        self.menu.set_autostart(bool(self.cfg["autostart"]))

    def _save(self, changes):
        try:
            self.cfg = config.update(changes)
        except OSError as exc:
            log.warning("could not save config: %s", exc)
            self.cfg = config.validate(dict(self.cfg, **changes))

    def _apply_autostart(self):
        try:
            autostart.reconcile(self.cfg["autostart"])
        except OSError as exc:
            log.warning("could not update the autostart entry: %s", exc)

    # -- window process ----------------------------------------------------

    def open_window(self):
        if self._quitting:
            return
        self.refresh()
        if self.window_proc is not None:
            # Already open: ask it to come to the front.
            self.window_proc.send_signal(signal.SIGUSR1)
            return
        try:
            proc = Gio.Subprocess.new([sys.executable, "-P", "-m", "ssd_monitor", "--window"],
                                      Gio.SubprocessFlags.NONE)
        except GLib.Error as exc:
            log.error("could not start the window: %s", exc.message)
            return
        self.window_proc = proc
        proc.wait_async(None, self._on_window_exit)

    def _on_window_exit(self, proc, result):
        try:
            proc.wait_finish(result)
        except GLib.Error:
            pass
        if proc is self.window_proc:
            self.window_proc = None
        if not proc.get_successful() and not self._quitting:
            log.warning("window process ended with status %d", proc.get_status())


def run(background=False):
    GLib.set_application_name(T("app_name"))
    app = SsdMonitorApp()
    argv = ["ssd-monitor"] + (["--background"] if background else [])
    return app.run(argv)
