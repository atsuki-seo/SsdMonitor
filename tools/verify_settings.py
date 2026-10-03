#!/usr/bin/env python3
"""Acceptance checks for thresholds, notifications, quit shortcut and autostart:
AC-05, AC-27, AC-34 and AC-35 (all except the actual re-login), plus
persistence of settings across restarts and a removed autostart entry.

Every instance runs with an isolated XDG_CONFIG_HOME, so the user's
settings and ~/.config/autostart are not touched.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time

import _harness as h
import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio  # noqa: E402

from ssd_monitor import APP_ID, DESKTOP_FILE  # noqa: E402

WNCK = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "_wnck.py")]


def wnck(*args):
    return subprocess.run(["/usr/bin/python3"] + WNCK + list(args),
                          capture_output=True, text=True, timeout=10).stdout.strip()


def free_percent():
    out = subprocess.run(["df", "-B1", "--output=avail,used", "/"],
                         capture_output=True, text=True, check=True).stdout.split()
    avail, used = int(out[-2]), int(out[-1])
    return 100 * avail / (avail + used)


class NotificationMonitor:
    """Counts org.gtk.Notifications.AddNotification calls for our app id."""

    def __init__(self):
        self.proc = subprocess.Popen(
            ["dbus-monitor", "--session",
             "type='method_call',interface='org.gtk.Notifications'"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.buffer = ""
        time.sleep(0.5)

    def calls(self):
        try:
            chunk = self.proc.stdout.read()
        except (BlockingIOError, TypeError):
            chunk = None
        if chunk:
            self.buffer += chunk
        events = []
        for block in self.buffer.split("method call ")[1:]:
            member = re.search(r"member=(\w+)", block)
            ids = re.findall(r'string "([^"]*)"', block)
            if member and ids[:1] == [APP_ID]:
                events.append((member.group(1), ids[1] if len(ids) > 1 else ""))
        return events

    def close(self):
        self.proc.terminate()
        self.proc.wait()


def ac05(report):
    print("AC-05: warning icon and NeedsAttention at the thresholds")
    free = free_percent()
    warn = min(99, int(free) + 5)
    with h.Instance({"warn_free_percent": warn, "crit_free_percent": 1}) as inst:
        icon, status = h.sni_prop(inst.pid, "IconName"), h.sni_prop(inst.pid, "Status")
        report.check("AC-05 (warning)", icon == "dialog-warning-symbolic" and status == "Active",
                     f"free={free:.1f}% warn={warn}: IconName={icon} Status={status}")
    with h.Instance({"warn_free_percent": 99, "crit_free_percent": 98}) as inst:
        icon, status = h.sni_prop(inst.pid, "IconName"), h.sni_prop(inst.pid, "Status")
        report.check("AC-05 (critical)", icon == "dialog-warning-symbolic"
                     and status == "NeedsAttention",
                     f"crit=98: IconName={icon} Status={status}")
    with h.Instance() as inst:
        icon, status = h.sni_prop(inst.pid, "IconName"), h.sni_prop(inst.pid, "Status")
        report.check("AC-05 (normal)", icon == "drive-harddisk-solidstate-symbolic"
                     and status == "Active", f"defaults: IconName={icon} Status={status}")


def ac34(report):
    print("AC-34: one notification while below the threshold")
    monitor = NotificationMonitor()
    try:
        with h.Instance({"warn_free_percent": 99, "crit_free_percent": 1,
                         "interval_sec": 5}) as inst:
            time.sleep(12)  # at least two more poll cycles below the threshold
            adds = [c for c in monitor.calls() if c[0] == "AddNotification"]
            report.check("AC-34 (once)", len(adds) == 1 and adds[0][1] == "severity-/",
                         f"AddNotification calls: {adds}")
    finally:
        monitor.close()
    print("  re-notification after recovery is covered by "
          "tests/test_model.py SeverityTrackerTest")


def ac27(report):
    print("AC-27: Ctrl+Q in the details window quits")
    inst = h.Instance(background=False).start()
    try:
        time.sleep(2.0)
        previous = wnck("raise", APP_ID)
        time.sleep(1.0)
        Atspi.init()
        control_mask = 1 << 2
        Atspi.generate_keyboard_event(control_mask, None, Atspi.KeySynthType.LOCKMODIFIERS)
        try:
            Atspi.generate_keyboard_event(ord("q"), None, Atspi.KeySynthType.SYM)
        finally:
            Atspi.generate_keyboard_event(control_mask, None,
                                          Atspi.KeySynthType.UNLOCKMODIFIERS)
        try:
            code = inst.proc.wait(3)
        except subprocess.TimeoutExpired:
            code = None
        if previous and previous != "0":
            wnck("focus", previous)
        report.check("AC-27 (Ctrl+Q)", code == 0, f"exit={code}")
    finally:
        inst.stop()


def ac35(report):
    print("AC-35: start at login (menu toggle, autostart entry, --background)")
    with h.Instance(lang="en") as inst:
        path = os.path.join(inst.tmp, "autostart", DESKTOP_FILE)
        item = h.menu_item_id(inst.pid, "Start at login")
        h.menu_event(inst.pid, item)
        created = h.wait_until(lambda: os.path.exists(path), 3)
        content = open(path).read() if created else ""
        valid = subprocess.run(["desktop-file-validate", path], capture_output=True,
                               text=True) if created else None
        exec_line = next((l for l in content.splitlines() if l.startswith("Exec=")), "")
        report.check("AC-35 (enable)", created and exec_line.endswith(" --background")
                     and "Actions=" not in content and "X-GNOME-Autostart-enabled=true" in content
                     and valid.returncode == 0,
                     f"{exec_line!r}, validate={'ok' if valid and valid.returncode == 0 else valid}")
        h.menu_event(inst.pid, item)
        removed = h.wait_until(lambda: not os.path.exists(path), 3)
        report.check("AC-35 (disable)", removed, "autostart file removed")
        h.menu_event(inst.pid, item)
        h.wait_until(lambda: os.path.exists(path), 3)
        entry = Gio.DesktopAppInfo.new_from_filename(path)
        autostart_env = dict(inst.env)
    # Launch the autostart entry the way the session does at login.
    ctx = Gio.AppLaunchContext()
    for key in ("XDG_CONFIG_HOME", "PYTHONPATH"):
        ctx.setenv(key, autostart_env[key])
    entry.launch([], ctx)
    pid = h.wait_until(h.app_pid, 5)
    time.sleep(2.0)
    windows = int(wnck("count", APP_ID) or 0)
    report.check("AC-35 (login launch)", pid and windows == 0,
                 f"resident pid={pid}, windows={windows} (re-login itself: see checklist)")
    subprocess.run(h.launcher_command() + ["--quit"], cwd=h.REPO,
                   env=dict(os.environ, PYTHONPATH=h.REPO), capture_output=True)


def persistence(report):
    print("Settings persistence: restart and a removed autostart entry (uninstall)")
    home = tempfile.mkdtemp(prefix="ssdm-verify-")
    cfg_path = os.path.join(home, "ssd-monitor", "config.json")
    entry = os.path.join(home, "autostart", DESKTOP_FILE)
    try:
        with h.Instance(lang="en", config_home=home) as inst:
            h.menu_event(inst.pid, h.menu_item_id(inst.pid, "Start at login"))
            h.wait_until(lambda: os.path.exists(entry), 3)
            # What the details window does: write config.json, ask for a reload.
            env = dict(os.environ, XDG_CONFIG_HOME=home, PYTHONPATH=h.REPO)
            subprocess.run(["/usr/bin/python3", "-P", "-c",
                            "from ssd_monitor import config; "
                            "config.update({'label_format': 'free_percent'})"],
                           env=env, check=True)
            h.call(APP_ID, "/" + APP_ID.replace(".", "/"), "org.gtk.Actions", "Activate",
                   ("reload-config", [], {}), "(sava{sv})")
            label = h.wait_until(lambda: h.sni_prop(inst.pid, "XAyatanaLabel").endswith("%")
                                 and h.sni_prop(inst.pid, "XAyatanaLabel"), 3)
        with open(cfg_path) as f:
            saved = json.load(f)
        report.check("PERSIST (save)", saved.get("autostart") is True
                     and saved.get("label_format") == "free_percent" and label,
                     f"config.json autostart={saved.get('autostart')} "
                     f"label_format={saved.get('label_format')}, live label={label!r}")
        os.unlink(entry)  # what uninstall.sh does
        with h.Instance(lang="en", config_home=home) as inst:
            label = h.sni_prop(inst.pid, "XAyatanaLabel")
            checked = any(c[1].get("label") == "Start at login"
                          and c[1].get("toggle-state") == 1
                          for c in h.call(h.sni_name(inst.pid), "/MenuBar",
                                          "com.canonical.dbusmenu", "GetLayout",
                                          (0, -1, ["label", "toggle-state"]), "(iias)")[1][2])
            report.check("PERSIST (restart)", os.path.exists(entry) and label.endswith("%")
                         and checked,
                         f"autostart entry recreated: {os.path.exists(entry)}, "
                         f"label={label!r}, menu checkmark: {checked}")
    finally:
        shutil.rmtree(home, ignore_errors=True)


def main():
    import sys
    report = h.Report()
    if sys.argv[1:] == ["ac27"]:
        ac27(report)
        return report.finish()
    if sys.argv[1:] == ["persist"]:
        persistence(report)
        return report.finish()
    ac05(report)
    ac34(report)
    ac27(report)
    ac35(report)
    persistence(report)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
