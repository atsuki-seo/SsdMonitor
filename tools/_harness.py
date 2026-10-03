"""Shared helpers for the acceptance scripts in tools/.

The scripts talk to a real GNOME session over the session bus. They start
their own instance with an isolated XDG_CONFIG_HOME so the user's settings
and autostart entry are never touched.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import gi  # noqa: E402

from gi.repository import Gio, GLib  # noqa: E402

from ssd_monitor import APP_ID, DESKTOP_FILE  # noqa: E402

WATCHER = ("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
           "org.kde.StatusNotifierWatcher")
INSTALLED_LAUNCHER = os.path.expanduser("~/.local/bin/ssd-monitor")

_bus = None


def bus():
    global _bus
    if _bus is None:
        _bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    return _bus


def call(dest, path, iface, method, args=None, signature=None, timeout_ms=3000):
    params = GLib.Variant(signature, args) if signature else None
    return bus().call_sync(dest, path, iface, method, params, None,
                           Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None).unpack()


def dbus(method, *args):
    sig = "(" + "s" * len(args) + ")" if args else None
    return call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                method, args if args else None, sig)[0]


def app_pid():
    if not dbus("NameHasOwner", APP_ID):
        return None
    return dbus("GetConnectionUnixProcessID", APP_ID)


def sni_name(pid):
    return f"org.kde.StatusNotifierItem-{pid}-1"


def sni_prop(pid, name):
    return call(sni_name(pid), "/StatusNotifierItem", "org.freedesktop.DBus.Properties",
                "Get", ("org.kde.StatusNotifierItem", name), "(ss)")[0]


def watcher_items():
    return call(WATCHER[0], WATCHER[1], "org.freedesktop.DBus.Properties", "Get",
                (WATCHER[2], "RegisteredStatusNotifierItems"), "(ss)")[0]


def bus_names():
    return dbus("ListNames")


def pgrep_count():
    """Resident instances. The details window is a separate, transient child
    process (`--window`) and is counted by window_process_count()."""
    out = subprocess.run(["pgrep", "-fc", "python3 -P -m ssd_monitor( --background)?$"],
                         capture_output=True, text=True)
    return int(out.stdout.strip() or 0)


def window_process_count():
    out = subprocess.run(["pgrep", "-fc", "python3 -P -m ssd_monitor --window$"],
                         capture_output=True, text=True)
    return int(out.stdout.strip() or 0)


def menu_layout(pid):
    return call(sni_name(pid), "/MenuBar", "com.canonical.dbusmenu", "GetLayout",
                (0, -1, ["label", "enabled", "type"]), "(iias)")[1]


def menu_item_id(pid, label):
    _root_id, _props, children = menu_layout(pid)
    for child in children:
        item_id, props, _sub = child
        if props.get("label") == label:
            return item_id
    raise LookupError(f"menu item {label!r} not found")


def menu_event(pid, item_id, event="clicked"):
    call(sni_name(pid), "/MenuBar", "com.canonical.dbusmenu", "Event",
         (item_id, event, GLib.Variant("i", 0), int(time.time())), "(isvu)")


def launcher_command():
    """Run the code in this checkout (PYTHONPATH=REPO is set by Instance)."""
    return ["/usr/bin/python3", "-P", "-m", "ssd_monitor"]


def stale_installed_files():
    """Files whose installed copy differs from the checkout (empty = up to date)."""
    import filecmp
    dest = os.path.join(os.environ.get("XDG_DATA_HOME") or
                        os.path.expanduser("~/.local/share"), "ssd-monitor")
    stale = []
    for sub in ("ssd_monitor", "data"):
        src_dir = os.path.join(REPO, sub)
        for name in sorted(os.listdir(src_dir)):
            src = os.path.join(src_dir, name)
            if os.path.isfile(src):
                dst = os.path.join(dest, sub, name)
                if not os.path.exists(dst) or not filecmp.cmp(src, dst, shallow=False):
                    stale.append(f"{sub}/{name}")
    return stale


def require_current_install():
    if not os.access(INSTALLED_LAUNCHER, os.X_OK):
        raise SystemExit("not installed; run scripts/install.sh first")
    stale = stale_installed_files()
    if stale:
        raise SystemExit("installed copy is out of date (" + ", ".join(stale)
                         + "); run scripts/install.sh first")


def wait_until(predicate, timeout, interval=0.05):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            return value
        time.sleep(interval)


class Instance:
    """An ssd-monitor process with an isolated config directory."""

    def __init__(self, cfg=None, background=True, lang=None, config_home=None):
        # config_home: reuse a directory (to test what survives a restart);
        # the caller then owns it and it is not deleted by stop().
        self.owns_tmp = config_home is None
        self.tmp = config_home or tempfile.mkdtemp(prefix="ssdm-verify-")
        os.makedirs(os.path.join(self.tmp, "ssd-monitor"), exist_ok=True)
        if cfg:
            with open(os.path.join(self.tmp, "ssd-monitor", "config.json"), "w") as f:
                json.dump(cfg, f)
        self.env = dict(os.environ, XDG_CONFIG_HOME=self.tmp, PYTHONPATH=REPO)
        if lang:
            self.env["LANGUAGE"] = lang
        self.log_path = os.path.join(self.tmp, "stderr.log")
        self.background = background
        self.proc = None
        self.pid = None

    def start(self, timeout=5.0):
        if app_pid() is not None:
            raise SystemExit("ssd-monitor is already running; quit it first "
                             "(ssd-monitor --quit)")
        args = launcher_command() + (["--background"] if self.background else [])
        self.log = open(self.log_path, "w")
        self.started_at = time.monotonic()
        self.proc = subprocess.Popen(args, env=self.env, stdout=self.log, stderr=self.log,
                                     cwd=REPO, start_new_session=True)
        self.pid = wait_until(lambda: self._registered(), timeout)
        if not self.pid:
            self.stop()
            raise SystemExit("instance did not register with the watcher in time:\n"
                             + self.stderr())
        self.ready_after = time.monotonic() - self.started_at
        return self

    def _registered(self):
        pid = app_pid()
        if pid and sni_name(pid) in watcher_items():
            return pid
        return None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stderr(self):
        try:
            with open(self.log_path) as f:
                return f.read()
        except OSError:
            return ""

    def stop(self):
        if self.alive():
            subprocess.run(launcher_command() + ["--quit"], env=self.env, cwd=REPO,
                           capture_output=True, timeout=15)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.owns_tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


class Report:
    def __init__(self):
        self.results = []

    def check(self, ac, ok, detail=""):
        self.results.append((ac, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {ac}  {detail}", flush=True)
        return ok

    def finish(self):
        failed = [r for r in self.results if not r[1]]
        print("RESULT:", "PASS" if not failed else f"FAIL ({len(failed)})")
        return 1 if failed else 0


def leftovers(pid):
    """AC-25: everything that must be gone after the process exits."""
    names = bus_names()
    problems = []
    if os.path.exists(f"/proc/{pid}") and _not_zombie(pid):
        problems.append(f"process {pid} still exists")
    if APP_ID in names:
        problems.append(f"bus name {APP_ID} still owned")
    if sni_name(pid) in names:
        problems.append(f"bus name {sni_name(pid)} still owned")
    items = [i for i in watcher_items() if sni_name(pid) in i]
    if items:
        problems.append(f"watcher still lists {items}")
    return problems


def _not_zombie(pid):
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read()
        return stat[stat.rindex(b")") + 2:stat.rindex(b")") + 3] != b"Z"
    except OSError:
        return False


def desktop_app_info():
    try:
        return Gio.DesktopAppInfo.new(DESKTOP_FILE)
    except TypeError:  # PyGObject raises when the constructor returns NULL
        return None
