#!/usr/bin/env python3
"""Acceptance checks for the Dock: AC-10, AC-11, AC-12, AC-26, AC-31.

Requires scripts/install.sh. Launches the installed desktop file the same
way the Dock does (Gio.DesktopAppInfo.launch) with an isolated config
directory, and closes the window like the Dock's own "Quit" item does
(_NET_CLOSE_WINDOW via libwnck). A running instance is stopped first and
restarted in the background at the end.
"""

import os
import shutil
import subprocess
import tempfile
import time

import _harness as h
from gi.repository import Gio, GLib

from ssd_monitor import APP_ID, DESKTOP_FILE

WNCK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_wnck.py")


def _wnck(command):
    out = subprocess.run(["/usr/bin/python3", WNCK, command, APP_ID],
                         capture_output=True, text=True, timeout=10)
    return int(out.stdout.strip() or 0)


def windows():
    return _wnck("count")


def close_windows():
    return _wnck("close")


def pump():
    ctx = GLib.MainContext.default()
    while ctx.pending():
        ctx.iteration(False)


def df_used_fraction(mount="/"):
    out = subprocess.run(["df", "-B1", "--output=avail,used", mount],
                         capture_output=True, text=True, check=True).stdout.split()
    avail, used = int(out[-2]), int(out[-1])
    return used / (avail + used)


def dnd_enabled():
    return not Gio.Settings.new("org.gnome.desktop.notifications").get_boolean("show-banners")


def launch(info, ctx, devnull, saved):
    """Launch like the Dock, without leaking our stdout/stderr to the child."""
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    try:
        info.launch([], ctx)
    finally:
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)


def main():
    h.require_current_install()
    report = h.Report()
    info = h.desktop_app_info()
    if info is None:
        raise SystemExit("not installed; run scripts/install.sh first")

    was_running = h.app_pid() is not None
    if was_running:
        subprocess.run([h.INSTALLED_LAUNCHER, "--quit"], check=False)
        h.wait_until(lambda: h.app_pid() is None, 8)

    tmp = tempfile.mkdtemp(prefix="ssdm-verify-")
    os.makedirs(os.path.join(tmp, "ssd-monitor"))
    with open(os.path.join(tmp, "ssd-monitor", "config.json"), "w") as f:
        f.write('{"interval_sec": 5}')
    ctx = Gio.AppLaunchContext()
    ctx.setenv("XDG_CONFIG_HOME", tmp)
    # The launched app would otherwise inherit our stdout and keep pipes open.
    devnull = os.open(os.devnull, os.O_WRONLY)
    saved = os.dup(1), os.dup(2)

    try:
        print("AC-10: app grid and Dock")
        favorites = Gio.Settings.new("org.gnome.shell").get_strv("favorite-apps")
        in_grid = any(a.get_id() == DESKTOP_FILE for a in Gio.AppInfo.get_all())
        report.check("AC-10", DESKTOP_FILE in favorites and in_grid and info.should_show(),
                     f"favorite-apps contains it: {DESKTOP_FILE in favorites}, "
                     f"in app grid: {in_grid}")

        print("AC-12: click while not running -> starts and opens the window")
        updates = []
        sub = h.bus().signal_subscribe(
            None, "com.canonical.Unity.LauncherEntry", "Update", None, None, 0,
            lambda *a: updates.append((a[1], a[5].unpack())))
        launch(info, ctx, devnull, saved)
        pid = h.wait_until(h.app_pid, 5)
        win = h.wait_until(windows, 5)
        time.sleep(2.0)
        count = h.pgrep_count()
        report.check("AC-12 (not running)", pid and win and count == 1,
                     f"pid={pid} windows={win} pgrep={count}")

        print("AC-11: Dock progress bar (LauncherEntry Update)")
        sender = h.dbus("GetNameOwner", APP_ID)
        deadline = time.monotonic() + 7
        mine = []
        while time.monotonic() < deadline and not mine:
            pump()
            mine = [p for s, p in updates if s == sender and p[1].get("progress-visible")]
            time.sleep(0.05)
        if mine:
            uri, props = mine[-1]
            expected = df_used_fraction()
            report.check("AC-11 (signal)",
                         uri == "application://" + DESKTOP_FILE
                         and abs(props["progress"] - expected) < 0.002,
                         f"uri={uri} progress={props['progress']:.4f} df={expected:.4f} "
                         f"urgent={props.get('urgent')}")
        else:
            report.check("AC-11 (signal)", False, "no Update within one poll interval")
        print(f"  note: Do Not Disturb is {'ON' if dnd_enabled() else 'off'}; while it is on "
              "the Dock hides all icon emblems and progress bars (appIconIndicators.js:53)")

        print("AC-26: Dock's built-in Quit (close all windows) keeps the app resident")
        close_windows()
        gone = h.wait_until(lambda: not windows(), 3)
        time.sleep(1.0)
        alive = h.app_pid() == pid and h.sni_name(pid) in h.watcher_items()
        report.check("AC-26", gone and alive,
                     f"window closed: {bool(gone)}, still resident with tray icon: {alive}")

        print("AC-12: click while resident -> window opens, still one process")
        launch(info, ctx, devnull, saved)
        win = h.wait_until(windows, 5)
        time.sleep(2.0)
        count = h.pgrep_count()
        report.check("AC-12 (resident)", win and h.app_pid() == pid and count == 1,
                     f"windows={win} same pid={h.app_pid() == pid} pgrep={count}")

        print("AC-31: second start exits at once and the first one shows the window")
        close_windows()
        h.wait_until(lambda: not windows(), 3)
        t0 = time.monotonic()
        second = subprocess.run([h.INSTALLED_LAUNCHER], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                env=dict(os.environ, XDG_CONFIG_HOME=tmp), timeout=10)
        elapsed = time.monotonic() - t0
        win = h.wait_until(windows, 5)
        count = h.pgrep_count()
        report.check("AC-31", second.returncode == 0 and elapsed < 3 and win
                     and h.app_pid() == pid and count == 1,
                     f"second process exited {second.returncode} after {elapsed:.2f}s, "
                     f"window={bool(win)}, pgrep={count}")
        h.bus().signal_unsubscribe(sub)
    finally:
        subprocess.run([h.INSTALLED_LAUNCHER, "--quit"], capture_output=True)
        os.close(devnull)
        shutil.rmtree(tmp, ignore_errors=True)
        if was_running:
            subprocess.Popen(["setsid", "-f", h.INSTALLED_LAUNCHER, "--background"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
