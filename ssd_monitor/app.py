"""Resident application: lifecycle, actions, polling and fan-out to the UIs."""

import logging
import signal

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, autostart, config, model, probe  # noqa: E402
from .launcher_entry import LauncherEntry  # noqa: E402
from .menu import MENU_PATH, Menu  # noqa: E402
from .model import Severity  # noqa: E402
from .sni import SniItem  # noqa: E402
from .strings import T  # noqa: E402

log = logging.getLogger(__name__)

ICON_NORMAL = "drive-harddisk-solidstate-symbolic"
ICON_WARNING = "dialog-warning-symbolic"
LABEL_GUIDE = "999.9 GB"


class SsdMonitorApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.cfg = dict(config.DEFAULTS)
        self.statuses = []
        self.window = None
        self.sni = None
        self.menu = None
        self.launcher = None
        self._timer = 0
        self._severity = {}
        self._unavailable = set()
        self._mount_monitor = None
        self._quitting = False

    # -- lifecycle ---------------------------------------------------------

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.hold()
        self.cfg = config.load()

        for name, callback in (("quit", self.quit_app), ("refresh", self.refresh),
                               ("open", self.open_window), ("about", self._show_about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("app.refresh", ["F5", "<Control>r"])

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
        if self.window is not None:
            window, self.window = self.window, None
            window.destroy()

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
        self.menu.set_autostart(autostart.is_enabled())
        self._send_launcher(label_status, worst)
        if self.window is not None:
            self.window.update(statuses)

    def _send_launcher(self, label_status=None, worst=None):
        if label_status is None:
            label_status = next(
                (s for s in self.statuses if s.mount == self.cfg["label_target"]), None)
        if worst is None:
            worst = max(self._severity.values(), default=Severity.OK)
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
        cfg = self.cfg
        mounts = {s.mount for s in statuses}
        for mount in [m for m in self._severity if m not in mounts]:
            self._severity.pop(mount)
            self.withdraw_notification(f"severity-{mount}")
        for status in statuses:
            if not status.available:
                continue
            previous = self._severity.get(status.mount, Severity.OK)
            current = model.evaluate_severity(status.free_percent, previous,
                                              cfg["warn_free_percent"],
                                              cfg["crit_free_percent"])
            self._severity[status.mount] = current
            if current > previous:
                self._notify(status, current)
            elif current < previous:
                self.withdraw_notification(f"severity-{status.mount}")
        return max((self._severity.get(s.mount, Severity.OK)
                    for s in statuses if s.available), default=Severity.OK)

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
        if self.window is not None:
            self.window.set_watcher_present(present)

    # -- settings ----------------------------------------------------------

    def update_config(self, **changes):
        merged = dict(self.cfg, **changes)
        cleaned = config.validate(merged)
        interval_changed = cleaned["interval_sec"] != self.cfg["interval_sec"]
        threshold_changed = (cleaned["warn_free_percent"], cleaned["crit_free_percent"]) != (
            self.cfg["warn_free_percent"], self.cfg["crit_free_percent"])
        self.cfg = cleaned
        try:
            config.save(self.cfg)
        except OSError as exc:
            log.warning("could not save config: %s", exc)
        if interval_changed:
            self._schedule()
        if threshold_changed:
            # Re-evaluate from scratch so a raised threshold notifies at once.
            self._severity = {m: Severity.OK for m in self._severity}
        self.refresh()
        return self.cfg

    def set_autostart(self, enabled):
        try:
            autostart.set_enabled(enabled)
        except OSError as exc:
            log.warning("could not change autostart: %s", exc)
        self.menu.set_autostart(autostart.is_enabled())
        if self.window is not None:
            self.window.sync_autostart()

    # -- window ------------------------------------------------------------

    def open_window(self):
        if self._quitting:
            return
        if self.window is None:
            from .window import MainWindow
            self.window = MainWindow(self)
            self.window.connect("close-request", self._on_window_close)
        self.refresh()
        self.window.present()

    def _on_window_close(self, window):
        if window is self.window:
            self.window = None
        return False  # let GTK destroy it; the app stays resident via hold()

    def _show_about(self):
        if self.window is None:
            self.open_window()
        from . import VERSION
        about = Adw.AboutDialog(application_name=T("app_name"), version=VERSION,
                                application_icon="drive-harddisk-solidstate",
                                comments=T("about_comments"), developer_name="Atsuki Seo",
                                license_type=Gtk.License.MIT_X11)
        about.present(self.window)


def run(background=False):
    # WM_CLASS (X11) comes from the prgname; it must equal StartupWMClass so the
    # Shell ties the window to our .desktop file and Dock icon.
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(T("app_name"))
    app = SsdMonitorApp()
    argv = ["ssd-monitor"] + (["--background"] if background else [])
    return app.run(argv)
