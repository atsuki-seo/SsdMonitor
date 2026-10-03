"""JSON settings: defaults, validation, corruption recovery and atomic writes.

config.json is the single place where every user setting is kept, including
"start at login". The autostart .desktop file is derived from the
"autostart" value (see autostart.reconcile), so the choice survives an
uninstall/reinstall and a stale launcher path is repaired automatically.
"""

import copy
import json
import logging
import os
import tempfile

from .model import LABEL_FORMATS, UNITS

log = logging.getLogger(__name__)

CONFIG_VERSION = 1
INTERVAL_MIN, INTERVAL_MAX = 5, 600

DEFAULTS = {
    "version": CONFIG_VERSION,
    "targets": ["/"],
    "label_target": "/",
    "label_format": "free",
    "units": "si",
    "interval_sec": 30,
    "warn_free_percent": 15,
    "crit_free_percent": 5,
    "notify": True,
    # None = not decided yet: taken over from an existing autostart file once.
    "autostart": None,
    "welcome_shown": False,
}


def default_path():
    from gi.repository import GLib
    return os.path.join(GLib.get_user_config_dir(), "ssd-monitor", "config.json")


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_percent(value):
    return _is_number(value) and 0 <= value < 100


def validate(raw):
    """Return a clean config dict; invalid items fall back to their defaults."""
    cfg = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        log.warning("config is not a JSON object; using defaults")
        return cfg

    def reject(key):
        log.warning("invalid config value for %r: %r; using default %r",
                    key, raw.get(key), DEFAULTS[key])

    for key in raw:
        if key not in DEFAULTS:
            log.warning("ignoring unknown config key %r", key)

    if "version" in raw and raw["version"] != CONFIG_VERSION:
        reject("version")

    targets = raw.get("targets", DEFAULTS["targets"])
    if (isinstance(targets, list) and targets
            and all(isinstance(t, str) and t.startswith("/") for t in targets)):
        cfg["targets"] = list(dict.fromkeys(targets))
    elif "targets" in raw:
        reject("targets")

    label_target = raw.get("label_target", cfg["targets"][0])
    if isinstance(label_target, str) and label_target in cfg["targets"]:
        cfg["label_target"] = label_target
    else:
        if "label_target" in raw:
            reject("label_target")
        cfg["label_target"] = cfg["targets"][0]

    for key, allowed in (("label_format", LABEL_FORMATS), ("units", UNITS)):
        if key in raw:
            if raw[key] in allowed:
                cfg[key] = raw[key]
            else:
                reject(key)

    if "interval_sec" in raw:
        value = raw["interval_sec"]
        if (isinstance(value, int) and not isinstance(value, bool)
                and INTERVAL_MIN <= value <= INTERVAL_MAX):
            cfg["interval_sec"] = value
        else:
            reject("interval_sec")

    for key in ("warn_free_percent", "crit_free_percent"):
        if key in raw:
            if _is_percent(raw[key]):
                cfg[key] = raw[key]
            else:
                reject(key)
    if cfg["crit_free_percent"] >= cfg["warn_free_percent"]:
        log.warning("crit_free_percent (%r) must be below warn_free_percent (%r); "
                    "using defaults", cfg["crit_free_percent"], cfg["warn_free_percent"])
        cfg["warn_free_percent"] = DEFAULTS["warn_free_percent"]
        cfg["crit_free_percent"] = DEFAULTS["crit_free_percent"]

    for key in ("notify", "welcome_shown"):
        if key in raw:
            if isinstance(raw[key], bool):
                cfg[key] = raw[key]
            else:
                reject(key)
    if "autostart" in raw:
        if raw["autostart"] is None or isinstance(raw["autostart"], bool):
            cfg["autostart"] = raw["autostart"]
        else:
            reject("autostart")
    return cfg


def load(path=None):
    """Load settings. A corrupt file is moved to <name>.bak and defaults are used."""
    path = path or default_path()
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(DEFAULTS)
    except (OSError, ValueError) as exc:
        backup = path + ".bak"
        log.warning("config %s is unreadable (%s); moved to %s", path, exc, backup)
        try:
            os.replace(path, backup)
        except OSError as move_exc:
            log.warning("could not back up broken config: %s", move_exc)
        return copy.deepcopy(DEFAULTS)
    return validate(raw)


def update(changes, path=None):
    """Read-modify-write: apply `changes` to what is on disk now and save.

    Both the resident process (top-bar menu) and the window process write
    settings; re-reading first keeps one from undoing the other's change.
    Returns the validated settings that were written.
    """
    path = path or default_path()
    cfg = validate(dict(load(path), **changes))
    save(cfg, path)
    return cfg


def save(cfg, path=None):
    """Write atomically: temp file in the same directory, fsync, then rename."""
    path = path or default_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
