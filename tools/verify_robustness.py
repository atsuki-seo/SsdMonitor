#!/usr/bin/env python3
"""Acceptance checks for robustness: AC-30 and AC-32.

AC-30 briefly disables the AppIndicator extension (every tray icon in the
session disappears for a moment) and always re-enables it.
AC-32 uses a target that is not mounted, which is what an unplugged USB
SSD looks like to the probe (a bare directory or nothing at all).
"""

import argparse
import subprocess
import time

import _harness as h

KNOWN_EXTENSIONS = ("ubuntu-appindicators@ubuntu.com", "appindicatorsupport@rgcjonas.gmail.com")


def appindicator_extension():
    enabled = subprocess.run(["gnome-extensions", "list", "--enabled"], capture_output=True,
                             text=True, check=True).stdout.split()
    for uuid in KNOWN_EXTENSIONS:
        if uuid in enabled:
            return uuid
    raise SystemExit("no enabled AppIndicator extension; AC-30 needs one")


def extensions(action, uuid):
    subprocess.run(["gnome-extensions", action, uuid], check=True)


def watcher_present():
    return "org.kde.StatusNotifierWatcher" in h.bus_names()


def ac30(report):
    print("AC-30: disable and re-enable the AppIndicator extension")
    uuid = appindicator_extension()
    with h.Instance() as inst:
        name = h.sni_name(inst.pid)
        try:
            extensions("disable", uuid)
            vanished = h.wait_until(lambda: not watcher_present(), 5)
        finally:
            extensions("enable", uuid)
        t0 = time.monotonic()
        back = h.wait_until(lambda: watcher_present() and name in h.watcher_items(), 10,
                            interval=0.05)
        elapsed = time.monotonic() - t0
        label = h.sni_prop(inst.pid, "XAyatanaLabel") if back else None
        report.check("AC-30", vanished and back and elapsed <= 5.0 and inst.alive(),
                     f"watcher vanished: {bool(vanished)}, re-registered after "
                     f"{elapsed:.2f}s, label={label!r}, process alive: {inst.alive()}")


def ac32(report):
    print("AC-32: monitored target that is not mounted")
    missing = "/mnt/ssdm-verify-unplugged"
    cfg = {"targets": ["/", missing], "label_target": missing}
    with h.Instance(cfg, lang="ja") as inst:
        time.sleep(1.0)
        _root, _props, children = h.menu_layout(inst.pid)
        labels = [c[1].get("label", "") for c in children]
        row = next((label for label in labels if label.startswith(missing)), "")
        label = h.sni_prop(inst.pid, "XAyatanaLabel")
        h.call(h.sni_name(inst.pid), "/StatusNotifierItem", "org.kde.StatusNotifierItem",
               "SecondaryActivate", (0, 0), "(ii)")  # force another refresh cycle
        time.sleep(0.5)
        report.check("AC-32", "未接続" in row and label == "--" and inst.alive()
                     and "Traceback" not in inst.stderr(),
                     f"menu row={row!r}, top-bar label={label!r}, alive={inst.alive()}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=("ac30", "ac32"))
    args = parser.parse_args()
    report = h.Report()
    if args.only in (None, "ac32"):
        ac32(report)
    if args.only in (None, "ac30"):
        ac30(report)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
