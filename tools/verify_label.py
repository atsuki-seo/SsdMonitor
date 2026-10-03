#!/usr/bin/env python3
"""Acceptance checks for the top-bar label: AC-01, AC-02, AC-03, AC-04.

Usage: tools/verify_label.py [--skip-change] [--interval SEC]

AC-03 and AC-04 create and delete a 2 GB file with fallocate on the
monitored filesystem (/ by default).
"""

import argparse
import os
import subprocess
import tempfile
import time

import _harness as h
from gi.repository import GLib

from ssd_monitor import model

TWO_GB = 2 * 10 ** 9


def df_avail(mount):
    out = subprocess.run(["df", "-B1", "--output=avail", mount],
                         capture_output=True, text=True, check=True).stdout
    return int(out.split()[-1])


def scratch_dir(mount):
    """A writable directory on the same filesystem as `mount`."""
    dev = os.stat(mount).st_dev
    for candidate in (os.path.expanduser("~/.cache"), os.path.expanduser("~"), "/var/tmp"):
        if os.path.isdir(candidate) and os.stat(candidate).st_dev == dev \
                and os.access(candidate, os.W_OK):
            return candidate
    raise SystemExit(f"no writable directory on {mount}")


class SignalWaiter:
    def __init__(self, sender, member):
        self.events = []
        self._id = h.bus().signal_subscribe(
            sender, None, member, None, None, 0,
            lambda *args: self.events.append((time.monotonic(), args[5].unpack())))

    def wait(self, timeout):
        ctx = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while not self.events and time.monotonic() < deadline:
            ctx.iteration(False)
            time.sleep(0.01)
        return self.events[0] if self.events else None

    def clear(self):
        self.events.clear()

    def close(self):
        h.bus().signal_unsubscribe(self._id)


def label_for(mount, units="si"):
    return model.format_bytes(df_avail(mount), units)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-change", action="store_true", help="skip AC-03/AC-04")
    parser.add_argument("--interval", type=int, default=10,
                        help="poll interval used for AC-03 (seconds)")
    args = parser.parse_args()
    report = h.Report()
    mount = "/"

    print("AC-01 / AC-02: label on start-up")
    with h.Instance({"interval_sec": args.interval}) as inst:
        label = h.sni_prop(inst.pid, "XAyatanaLabel")
        report.check("AC-01", inst.ready_after <= 3.0 and label,
                     f"registered after {inst.ready_after:.2f}s, label={label!r}")
        for units in ("si",):
            expected = label_for(mount, units)
            report.check("AC-02", label == expected, f"label={label!r} df={expected!r}")

        if not args.skip_change:
            path = os.path.join(scratch_dir(mount), "ssdm-verify-2g.bin")
            print(f"AC-03: fallocate 2 GB at {path}, wait <= interval+2s")
            try:
                before = h.sni_prop(inst.pid, "XAyatanaLabel")
                subprocess.run(["fallocate", "-l", str(TWO_GB), path], check=True)
                t0 = time.monotonic()
                changed = h.wait_until(
                    lambda: h.sni_prop(inst.pid, "XAyatanaLabel") != before,
                    args.interval + 2, interval=0.2)
                after = h.sni_prop(inst.pid, "XAyatanaLabel")
                report.check("AC-03 (create)", changed and after == label_for(mount),
                             f"{before!r} -> {after!r} in {time.monotonic() - t0:.1f}s")
                os.unlink(path)
                t0 = time.monotonic()
                changed = h.wait_until(
                    lambda: h.sni_prop(inst.pid, "XAyatanaLabel") != after,
                    args.interval + 2, interval=0.2)
                final = h.sni_prop(inst.pid, "XAyatanaLabel")
                report.check("AC-03 (delete)", changed and final == label_for(mount),
                             f"{after!r} -> {final!r} in {time.monotonic() - t0:.1f}s")
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    if not args.skip_change:
        print("AC-04: AboutToShow re-measures immediately (poll interval 600s)")
        with h.Instance({"interval_sec": 600}) as inst:
            path = os.path.join(scratch_dir(mount), "ssdm-verify-2g.bin")
            # The AppIndicator extension sends one AboutToShow(0) while it builds
            # the menu right after registration (dbusMenu.js); let that pass.
            time.sleep(3.0)
            waiter = SignalWaiter(h.sni_name(inst.pid), "XAyatanaNewLabel")
            try:
                before = h.sni_prop(inst.pid, "XAyatanaLabel")
                subprocess.run(["fallocate", "-l", str(TWO_GB), path], check=True)
                time.sleep(1.0)
                still = h.sni_prop(inst.pid, "XAyatanaLabel")
                t0 = time.monotonic()
                h.call(h.sni_name(inst.pid), "/MenuBar", "com.canonical.dbusmenu",
                       "AboutToShow", (0,), "(i)")
                event = waiter.wait(2.0)
                latency = (event[0] - t0) if event else None
                report.check("AC-04", still == before and event is not None,
                             f"no change before AboutToShow ({still!r}); "
                             f"XAyatanaNewLabel{event[1] if event else ''} "
                             f"after {latency:.3f}s" if event else "no XAyatanaNewLabel signal")
            finally:
                waiter.close()
                if os.path.exists(path):
                    os.unlink(path)
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
