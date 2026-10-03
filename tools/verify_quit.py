#!/usr/bin/env python3
"""Acceptance checks for the quit paths: AC-20 to AC-25.

Usage:
  tools/verify_quit.py                 # every check below
  tools/verify_quit.py --path menu     # AC-20 top-bar menu "Quit"
  tools/verify_quit.py --path action   # AC-21 Dock "Quit SSD Monitor" (window open and closed)
  tools/verify_quit.py --path signal   # AC-24 kill -TERM
  tools/verify_quit.py --hung          # AC-22 SIGSTOPped instance quit from the Dock action
  tools/verify_quit.py --not-running   # AC-23
AC-25 (nothing left behind) is checked after every path.
The "action" path launches the installed desktop file exactly like the Dock
does (Gio.DesktopAppInfo.launch_action), so run scripts/install.sh first.
"""

import argparse
import os
import signal
import subprocess
import time

import _harness as h
from gi.repository import Gio, GLib


class UpdateWatcher:
    """Records LauncherEntry Update signals from one sender."""

    def __init__(self):
        self.updates = []
        self._id = h.bus().signal_subscribe(
            None, "com.canonical.Unity.LauncherEntry", "Update", None, None, 0,
            lambda *a: self.updates.append(a[5].unpack()))

    def pump(self):
        ctx = GLib.MainContext.default()
        while ctx.pending():
            ctx.iteration(False)

    def last_visible(self):
        self.pump()
        for _uri, props in reversed(self.updates):
            if "progress-visible" in props:
                return props["progress-visible"]
        return None

    def close(self):
        h.bus().signal_unsubscribe(self._id)


def wait_exit(inst, timeout):
    t0 = time.monotonic()
    try:
        code = inst.proc.wait(timeout)
    except subprocess.TimeoutExpired:
        code = None
    return code, time.monotonic() - t0


def check_clean(report, ac, pid, budget=1.0):
    h.wait_until(lambda: not h.leftovers(pid), budget)
    problems = h.leftovers(pid)
    report.check(ac, not problems, "; ".join(problems) or "process, bus names and "
                 "watcher entry are gone")


def launch_quit_action():
    h.require_current_install()
    info = h.desktop_app_info()
    if info is None:
        raise SystemExit("desktop file not installed; run scripts/install.sh first")
    if "quit" not in info.list_actions():
        raise SystemExit("installed desktop file has no 'quit' action")
    info.launch_action("quit", Gio.AppLaunchContext())


def path_menu(report):
    print("AC-20: top-bar menu Quit")
    inst = h.Instance(lang="en").start()
    watcher = UpdateWatcher()
    try:
        time.sleep(1.0)
        item = h.menu_item_id(inst.pid, "Quit")
        t0 = time.monotonic()
        h.menu_event(inst.pid, item)
        code, _ = wait_exit(inst, 3)
        elapsed = time.monotonic() - t0
        visible = watcher.last_visible()
        report.check("AC-20", code == 0 and elapsed <= 1.0 and visible is False,
                     f"exit={code} after {elapsed:.2f}s, last progress-visible={visible}")
        check_clean(report, "AC-25 (menu)", inst.pid)
    finally:
        watcher.close()
        inst.stop()


def path_action(report):
    for window in (False, True):
        state = "window open" if window else "window closed"
        print(f"AC-21: Dock action 'quit' ({state})")
        inst = h.Instance(background=not window).start()
        try:
            time.sleep(1.5 if window else 0.5)
            t0 = time.monotonic()
            launch_quit_action()
            code, _ = wait_exit(inst, 8)
            elapsed = time.monotonic() - t0
            report.check(f"AC-21 ({state})", code == 0,
                         f"exit={code} after {elapsed:.2f}s")
            check_clean(report, f"AC-25 (action, {state})", inst.pid)
        finally:
            inst.stop()


def path_signal(report):
    print("AC-24: kill -TERM")
    inst = h.Instance().start()
    try:
        os.kill(inst.pid, signal.SIGTERM)
        code, elapsed = wait_exit(inst, 5)
        log = inst.stderr()
        report.check("AC-24", code == 0 and "Traceback" not in log,
                     f"exit={code} after {elapsed:.2f}s, traceback={'Traceback' in log}")
        check_clean(report, "AC-25 (signal)", inst.pid)
    finally:
        inst.stop()


def path_hung(report):
    print("AC-22: frozen instance (SIGSTOP), quit from the Dock action")
    inst = h.Instance().start()
    try:
        os.kill(inst.pid, signal.SIGSTOP)
        t0 = time.monotonic()
        try:
            launch_quit_action()
        except SystemExit as exc:
            print(f"  ({exc}; falling back to the launcher)")
            subprocess.Popen(h.launcher_command() + ["--quit"], env=inst.env, cwd=h.REPO)
        code, _ = wait_exit(inst, 10)
        elapsed = time.monotonic() - t0
        report.check("AC-22", code is not None and elapsed <= 8.0,
                     f"gone after {elapsed:.2f}s (returncode {code}, -9 = SIGKILL)")
        check_clean(report, "AC-25 (hung)", inst.pid, budget=2.0)
    finally:
        if inst.alive():
            os.kill(inst.pid, signal.SIGCONT)
        inst.stop()


def not_running(report):
    print("AC-23: quit action while not running")
    if h.app_pid() is not None:
        raise SystemExit("ssd-monitor is running; quit it first")
    out = subprocess.run(h.launcher_command() + ["--quit"], cwd=h.REPO,
                         env=dict(os.environ, PYTHONPATH=h.REPO),
                         capture_output=True, text=True, timeout=10)
    report.check("AC-23 (exit code)", out.returncode == 3 and not out.stderr.strip(),
                 f"exit={out.returncode} stdout={out.stdout.strip()!r} "
                 f"stderr={out.stderr.strip()!r}")
    try:
        launch_quit_action()
        time.sleep(2.0)
        launched = "desktop action"
    except SystemExit:
        launched = "launcher only"
    report.check("AC-23 (no process)", h.pgrep_count() == 0 and h.app_pid() is None,
                 f"pgrep -fc ssd_monitor = {h.pgrep_count()} ({launched})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", choices=("menu", "action", "signal"))
    parser.add_argument("--hung", action="store_true")
    parser.add_argument("--not-running", action="store_true")
    args = parser.parse_args()
    report = h.Report()
    run_all = not (args.path or args.hung or args.not_running)
    if run_all or args.not_running:
        not_running(report)
    if run_all or args.path == "menu":
        path_menu(report)
    if run_all or args.path == "signal":
        path_signal(report)
    if run_all or args.path == "action":
        path_action(report)
    if run_all or args.hung:
        path_hung(report)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
