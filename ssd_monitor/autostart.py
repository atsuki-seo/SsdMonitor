"""Login autostart entry, derived from the "autostart" setting in config.json.

The session only looks at the file, so the file must follow the setting:
reconcile() creates, refreshes or removes it accordingly.
"""

import logging
import os
import shutil
import sys

from gi.repository import GLib

from . import DESKTOP_FILE

log = logging.getLogger(__name__)

_PKG_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(_PKG_PARENT, "data", DESKTOP_FILE + ".in")
ENTRY = "Desktop Entry"


def autostart_path():
    return os.path.join(GLib.get_user_config_dir(), "autostart", DESKTOP_FILE)


def launcher_path():
    return os.path.join(GLib.get_home_dir(), ".local", "bin", "ssd-monitor")


def _quote(arg):
    """Quote an Exec argument per the Desktop Entry specification."""
    if arg and not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    escaped = "".join("\\" + c if c in '"`$\\' else c for c in arg)
    return f'"{escaped}"'


def default_exec():
    launcher = launcher_path()
    if os.access(launcher, os.X_OK):
        return _quote(launcher)
    # Running from a source checkout: start the module directly.
    env = shutil.which("env") or "/usr/bin/env"
    return " ".join(_quote(a) for a in (env, "PYTHONPATH=" + _PKG_PARENT,
                                        sys.executable, "-P", "-m", "ssd_monitor"))


def render(bin_exec=None, template=TEMPLATE):
    """Autostart entry: the app entry with --background and without Actions."""
    with open(template, encoding="utf-8") as f:
        text = f.read().replace("@BIN@", bin_exec or default_exec())
    keyfile = GLib.KeyFile()
    keyfile.load_from_data(text, len(text.encode("utf-8")),
                           GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    for group in keyfile.get_groups()[0]:
        if group.startswith("Desktop Action "):
            keyfile.remove_group(group)
    try:
        keyfile.remove_key(ENTRY, "Actions")
    except GLib.Error:
        pass
    keyfile.set_string(ENTRY, "Exec", keyfile.get_string(ENTRY, "Exec") + " --background")
    keyfile.set_boolean(ENTRY, "X-GNOME-Autostart-enabled", True)
    return keyfile.to_data()[0]


def reconcile(enabled, path=None, bin_exec=None):
    """Make the autostart file match the setting.

    An enabled entry is always rewritten so that it points at the current
    launcher (for example after a reinstall to another location).
    """
    set_enabled(bool(enabled), path, bin_exec)


def is_enabled(path=None):
    return os.path.exists(path or autostart_path())


def set_enabled(enabled, path=None, bin_exec=None):
    path = path or autostart_path()
    if enabled:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(render(bin_exec))
        os.replace(tmp, path)
        log.info("autostart enabled (%s)", path)
    else:
        try:
            os.unlink(path)
            log.info("autostart disabled")
        except FileNotFoundError:
            pass
