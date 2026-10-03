"""Details window with per-volume usage and settings.

Runs as its own short-lived process (`ssd-monitor --window`), started by the
resident app. Closing the window ends the process, so GTK's memory goes with
it and the resident process stays small. Settings are written to the JSON
file and the resident app is told to reload them over D-Bus.
"""

import logging
import signal

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, OBJECT_PATH, VERSION, autostart, config, model, probe  # noqa: E402
from .strings import T  # noqa: E402

log = logging.getLogger(__name__)
WATCHER_NAME = "org.kde.StatusNotifierWatcher"

_CSS = b"""
levelbar.ssd-usage block.filled.ssd-ok { background-color: @accent_bg_color; }
levelbar.ssd-usage block.filled.ssd-warn { background-color: @warning_bg_color; }
levelbar.ssd-usage block.filled.ssd-crit { background-color: @error_bg_color; }
"""
_css_installed = False

_FORMAT_KEYS = [(f, "fmt_" + f) for f in model.LABEL_FORMATS]
_UNIT_KEYS = [(u, "units_" + u) for u in model.UNITS]


def _install_css():
    global _css_installed
    if _css_installed:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS, len(_CSS))
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_installed = True


class VolumeCard(Adw.PreferencesGroup):
    """One monitored mount point: device line, usage bar and numbers."""

    def __init__(self, window, mount):
        super().__init__(title=GLib.markup_escape_text(mount))
        self.mount = mount
        self._window = window
        self.remove_button = Gtk.Button(icon_name="user-trash-symbolic",
                                        tooltip_text=T("set_remove_target"),
                                        valign=Gtk.Align.CENTER)
        self.remove_button.add_css_class("flat")
        self.remove_button.connect("clicked", lambda _b: window.remove_target(mount))
        self.set_header_suffix(self.remove_button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.device_label = Gtk.Label(xalign=0, css_classes=["dim-label", "caption"])
        bar_row = Gtk.Box(spacing=12)
        self.bar = Gtk.LevelBar(min_value=0, max_value=1, hexpand=True,
                                valign=Gtk.Align.CENTER)
        # add_css_class, not css_classes=: the latter drops GTK's own
        # orientation classes and the blocks collapse to zero height.
        self.bar.add_css_class("ssd-usage")
        for name in (Gtk.LEVEL_BAR_OFFSET_LOW, Gtk.LEVEL_BAR_OFFSET_HIGH,
                     Gtk.LEVEL_BAR_OFFSET_FULL):
            self.bar.remove_offset_value(name)
        self.usage_label = Gtk.Label(xalign=1, width_chars=9, css_classes=["numeric"])
        bar_row.append(self.bar)
        bar_row.append(self.usage_label)
        self.detail_label = Gtk.Label(xalign=0, wrap=True, css_classes=["numeric"])
        for widget in (self.device_label, bar_row, self.detail_label):
            box.append(widget)
        frame = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        row = Gtk.ListBoxRow(activatable=False, child=box)
        frame.append(row)
        self.add(frame)

    def set_thresholds(self, warn, crit):
        self.bar.add_offset_value("ssd-ok", 1 - warn / 100)
        self.bar.add_offset_value("ssd-warn", 1 - crit / 100)
        self.bar.add_offset_value("ssd-crit", 1.0)

    def update(self, status, units):
        parts = [p for p in (status.model, status.device, status.fstype) if p]
        self.device_label.set_label(" · ".join(parts))
        if not status.available:
            self.bar.set_value(0)
            self.bar.set_sensitive(False)
            self.usage_label.set_label("")
            self.detail_label.set_label(T("win_unavailable"))
            return
        self.bar.set_sensitive(True)
        self.bar.set_value(status.used_fraction)
        self.usage_label.set_label(T("win_usage", pct=status.used_percent_int))
        self.detail_label.set_label(T(
            "win_detail", free=model.format_bytes(status.free_bytes, units),
            used=model.format_bytes(status.used_bytes, units),
            total=model.format_bytes(status.total_bytes, units)))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=T("win_title"),
                         default_width=520, default_height=720)
        _install_css()
        self.app = app
        self._syncing = False
        self._cards = {}

        header = Adw.HeaderBar()
        menu = Gio.Menu()
        menu.append(T("action_refresh"), "app.refresh")
        menu.append(T("action_about"), "app.about")
        menu.append(T("action_quit"), "app.quit")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text=T("app_name")))

        self.watcher_banner = Adw.Banner(title=T("banner_no_watcher"))
        self.welcome_banner = Adw.Banner(title=T("banner_welcome"),
                                         button_label=T("banner_dismiss"))
        self.welcome_banner.connect("button-clicked",
                                    lambda b: b.set_revealed(False))

        self.volumes_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_top=18, margin_bottom=18, margin_start=12, margin_end=12)
        page.append(self.volumes_box)
        page.append(self._build_settings())
        clamp = Adw.Clamp(maximum_size=640, child=page)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      vexpand=True, child=clamp)

        view = Adw.ToolbarView(content=scroller)
        view.add_top_bar(header)
        view.add_top_bar(self.watcher_banner)
        view.add_top_bar(self.welcome_banner)
        self.set_content(view)

        self.set_watcher_present(app.watcher_present)
        if not app.cfg.get("welcome_shown"):
            self.welcome_banner.set_revealed(True)
            app.update_config(welcome_shown=True)
        self.sync_settings()
        self.update(app.statuses)

    # -- settings widgets --------------------------------------------------

    def _build_settings(self):
        group = Adw.PreferencesGroup(title=T("win_settings"))

        self.target_row = Adw.ComboRow(title=T("set_label_target"))
        self.target_row.connect("notify::selected", self._on_target_selected)

        self.format_row = Adw.ComboRow(
            title=T("set_label_format"),
            model=Gtk.StringList.new([T(k) for _, k in _FORMAT_KEYS]))
        self.format_row.connect("notify::selected", self._on_choice,
                                "label_format", _FORMAT_KEYS)
        self.units_row = Adw.ComboRow(
            title=T("set_units"), model=Gtk.StringList.new([T(k) for _, k in _UNIT_KEYS]))
        self.units_row.connect("notify::selected", self._on_choice, "units", _UNIT_KEYS)

        self.interval_row = Adw.SpinRow.new_with_range(
            config.INTERVAL_MIN, config.INTERVAL_MAX, 5)
        self.interval_row.set_title(T("set_interval"))
        self.interval_row.connect("notify::value", self._on_number, "interval_sec")
        self.warn_row = Adw.SpinRow.new_with_range(1, 99, 1)
        self.warn_row.set_title(T("set_warn"))
        self.warn_row.connect("notify::value", self._on_number, "warn_free_percent")
        self.crit_row = Adw.SpinRow.new_with_range(0, 98, 1)
        self.crit_row.set_title(T("set_crit"))
        self.crit_row.connect("notify::value", self._on_number, "crit_free_percent")

        self.notify_row = Adw.SwitchRow(title=T("set_notify"))
        self.notify_row.connect("notify::active", self._on_notify_switch)
        self.autostart_row = Adw.SwitchRow(title=T("set_autostart"))
        self.autostart_row.connect("notify::active", self._on_autostart_switch)

        self.add_button = Gtk.MenuButton(icon_name="list-add-symbolic",
                                         valign=Gtk.Align.CENTER, css_classes=["flat"])
        self.add_button.set_create_popup_func(self._populate_add_menu)
        add_row = Adw.ActionRow(title=T("set_add_target"), activatable_widget=self.add_button)
        add_row.add_suffix(self.add_button)
        # The window is itself the "win." action map.
        add_action = Gio.SimpleAction.new("add-target", GLib.VariantType.new("s"))
        add_action.connect("activate", lambda _a, param: self.add_target(param.unpack()))
        self.add_action(add_action)

        for row in (self.target_row, self.format_row, self.units_row, self.interval_row,
                    self.warn_row, self.crit_row, self.notify_row, self.autostart_row,
                    add_row):
            group.add(row)
        return group

    def sync_settings(self):
        """Push the current config into the widgets without feedback loops."""
        cfg = self.app.cfg
        self._syncing = True
        try:
            # A fresh model each time: splicing into the bound model leaves
            # Adw.ComboRow showing an empty value. Labels carry the device too,
            # which also avoids Adw.ComboRow rendering a bare "/" as blank.
            self.target_row.set_model(Gtk.StringList.new(
                [self._target_label(t) for t in cfg["targets"]]))
            self.target_row.set_selected(cfg["targets"].index(cfg["label_target"]))
            self.format_row.set_selected([f for f, _ in _FORMAT_KEYS].index(cfg["label_format"]))
            self.units_row.set_selected([u for u, _ in _UNIT_KEYS].index(cfg["units"]))
            self.interval_row.set_value(cfg["interval_sec"])
            # Keep crit < warn so validation never has to reset both.
            self.warn_row.get_adjustment().set_lower(cfg["crit_free_percent"] + 1)
            self.crit_row.get_adjustment().set_upper(cfg["warn_free_percent"] - 1)
            self.warn_row.set_value(cfg["warn_free_percent"])
            self.crit_row.set_value(cfg["crit_free_percent"])
            self.notify_row.set_active(cfg["notify"])
            self.autostart_row.set_active(autostart.is_enabled())
        finally:
            self._syncing = False

    def sync_autostart(self):
        self._syncing = True
        try:
            self.autostart_row.set_active(autostart.is_enabled())
        finally:
            self._syncing = False

    def _apply(self, **changes):
        if self._syncing:
            return
        self.app.update_config(**changes)
        self.sync_settings()

    def _target_label(self, mount):
        status = next((s for s in self.app.statuses if s.mount == mount), None)
        device = status.device if status is not None else ""
        return f"{mount}  ({device})" if device else f"{mount}  ({T('win_unavailable')})"

    def _on_target_selected(self, row, _pspec):
        index = row.get_selected()
        targets = self.app.cfg["targets"]
        if 0 <= index < len(targets):
            self._apply(label_target=targets[index])

    def _on_choice(self, row, _pspec, key, choices):
        index = row.get_selected()
        if 0 <= index < len(choices):
            self._apply(**{key: choices[index][0]})

    def _on_number(self, row, _pspec, key):
        self._apply(**{key: int(row.get_value())})

    def _on_notify_switch(self, row, _pspec):
        self._apply(notify=row.get_active())

    def _on_autostart_switch(self, row, _pspec):
        if not self._syncing:
            self.app.set_autostart(row.get_active())

    # -- targets -----------------------------------------------------------

    def _populate_add_menu(self, button):
        menu = Gio.Menu()
        current = set(self.app.cfg["targets"])
        candidates = [v for v in probe.discover() if v.mount_point not in current]
        for volume in candidates:
            label = f"{volume.mount_point}  ({volume.device or volume.source}, {volume.fstype})"
            menu.append(label.replace("_", "__"),
                        Gio.Action.print_detailed_name(
                            "win.add-target", GLib.Variant("s", volume.mount_point)))
        if not candidates:
            menu.append(T("set_no_candidates"), "win.none")
        button.set_menu_model(menu)

    def add_target(self, mount):
        targets = self.app.cfg["targets"]
        if mount not in targets:
            self._apply(targets=targets + [mount])

    def remove_target(self, mount):
        targets = [t for t in self.app.cfg["targets"] if t != mount]
        if targets:
            self._apply(targets=targets)

    # -- status ------------------------------------------------------------

    def set_watcher_present(self, present):
        self.watcher_banner.set_revealed(not present)

    def update(self, statuses):
        mounts = [s.mount for s in statuses]
        if mounts != list(self._cards):
            for card in self._cards.values():
                self.volumes_box.remove(card)
            self._cards = {}
            for mount in mounts:
                card = VolumeCard(self, mount)
                self._cards[mount] = card
                self.volumes_box.append(card)
        cfg = self.app.cfg
        for status in statuses:
            card = self._cards[status.mount]
            card.set_thresholds(cfg["warn_free_percent"], cfg["crit_free_percent"])
            card.remove_button.set_sensitive(len(statuses) > 1)
            card.update(status, cfg["units"])


class WindowApp(Adw.Application):
    """Owns the window, the local measurements and the link to the resident app."""

    def __init__(self):
        # NON_UNIQUE: the resident process owns APP_ID on the bus. Using the
        # same application id keeps the window tied to our desktop entry.
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.cfg = dict(config.DEFAULTS)
        self.statuses = []
        self.watcher_present = False
        self.window = None
        self._timer = 0

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.cfg = config.load()
        for name, callback in (("quit", self.quit_all), ("refresh", self.refresh_all),
                               ("about", self.show_about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("app.refresh", ["F5", "<Control>r"])
        conn = self.get_dbus_connection()
        self.watcher_present = bool(conn and _name_has_owner(conn, WATCHER_NAME))
        if conn is not None:
            Gio.bus_watch_name_on_connection(conn, WATCHER_NAME, Gio.BusNameWatcherFlags.NONE,
                                             lambda *_: self._set_watcher(True),
                                             lambda *_: self._set_watcher(False))
            # Leave together with the resident app (quit, crash or logout).
            Gio.bus_watch_name_on_connection(conn, APP_ID, Gio.BusNameWatcherFlags.NONE,
                                             None, lambda *_: self.quit())
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_present)
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, self._on_term)

    def do_activate(self):
        if self.window is None:
            self.refresh()
            self.window = MainWindow(self)
            self.window.connect("close-request", self._on_close)
            self._timer = GLib.timeout_add_seconds(self.cfg["interval_sec"], self._on_tick)
        self.window.present()

    def _on_close(self, _window):
        self.window = None
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        return False  # GTK destroys it; with no window left the process exits

    def _on_present(self):
        if self.window is not None:
            self.window.present()
        return GLib.SOURCE_CONTINUE

    def _on_term(self):
        self.quit()
        return GLib.SOURCE_REMOVE

    def _on_tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def _set_watcher(self, present):
        self.watcher_present = present
        if self.window is not None:
            self.window.set_watcher_present(present)

    # -- talking to the resident app ---------------------------------------

    def request(self, action):
        conn = self.get_dbus_connection()
        if conn is None:
            return
        conn.call(APP_ID, OBJECT_PATH, "org.gtk.Actions", "Activate",
                  GLib.Variant("(sava{sv})", (action, [], {})), None,
                  Gio.DBusCallFlags.NO_AUTO_START, 3000, None, self._on_request_done, action)

    @staticmethod
    def _on_request_done(conn, result, action):
        try:
            conn.call_finish(result)
        except GLib.Error as exc:
            log.debug("resident action %s: %s", action, exc.message)

    # -- used by MainWindow ------------------------------------------------

    def refresh(self):
        try:
            self.statuses = probe.measure(self.cfg["targets"])
        except Exception:  # noqa: BLE001 - keep the window alive
            log.exception("measure failed")
        if self.window is not None:
            self.window.update(self.statuses)
            self.window.sync_autostart()

    def refresh_all(self):
        self.request("refresh")
        self.refresh()

    def update_config(self, **changes):
        cleaned = config.validate(dict(self.cfg, **changes))
        interval_changed = cleaned["interval_sec"] != self.cfg["interval_sec"]
        self.cfg = cleaned
        try:
            config.save(self.cfg)
        except OSError as exc:
            log.warning("could not save config: %s", exc)
        self.request("reload-config")
        if interval_changed and self._timer:
            GLib.source_remove(self._timer)
            self._timer = GLib.timeout_add_seconds(self.cfg["interval_sec"], self._on_tick)
        self.refresh()
        return self.cfg

    def set_autostart(self, enabled):
        try:
            autostart.set_enabled(enabled)
        except OSError as exc:
            log.warning("could not change autostart: %s", exc)
        self.request("refresh")  # updates the checkmark in the top-bar menu
        if self.window is not None:
            self.window.sync_autostart()

    def quit_all(self):
        self.request("quit")
        # The resident app ends this process too; quit anyway in case it hangs.
        GLib.timeout_add(500, lambda: self.quit() or GLib.SOURCE_REMOVE)

    def show_about(self):
        if self.window is None:
            return
        about = Adw.AboutDialog(application_name=T("app_name"), version=VERSION,
                                application_icon="drive-harddisk-solidstate",
                                comments=T("about_comments"), developer_name="Atsuki Seo",
                                license_type=Gtk.License.MIT_X11)
        about.present(self.window)


def _name_has_owner(conn, name):
    try:
        return conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                              "org.freedesktop.DBus", "NameHasOwner",
                              GLib.Variant("(s)", (name,)), None, Gio.DBusCallFlags.NONE,
                              2000, None).unpack()[0]
    except GLib.Error:
        return False


def run():
    # WM_CLASS (X11) comes from the prgname; it must equal StartupWMClass so the
    # Shell ties the window to our .desktop file and Dock icon.
    GLib.set_prgname(APP_ID)
    GLib.set_application_name(T("app_name"))
    return WindowApp().run([])
