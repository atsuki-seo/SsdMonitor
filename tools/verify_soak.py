#!/usr/bin/env python3
"""AC-33: long-running resource check of the resident instance.

Samples /proc/<pid>/status (VmRSS) and /proc/<pid>/stat (utime + stime) of
the running ssd-monitor and passes when, over the whole run, RSS grows by
less than 10 MB and the average CPU use stays below 0.5 %.

Usage: tools/verify_soak.py [--duration SEC] [--sample SEC] [--log FILE]
                            [--cycle-window N]

--cycle-window opens and closes the details window N times right after the
baseline sample (via the app's D-Bus actions and libwnck), so the one-off cost
of showing the window and any leak in that path count as RSS growth.
"""

import argparse
import json
import os
import subprocess
import time

import _harness as h

from ssd_monitor import APP_ID, OBJECT_PATH

CLK_TCK = os.sysconf("SC_CLK_TCK")
RSS_LIMIT_KB = 10 * 1024
CPU_LIMIT_PERCENT = 0.5


def status_kb(pid, key):
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            if line.startswith(key + ":"):
                return int(line.split()[1])
    raise RuntimeError(f"{key} not found")


def rss_kb(pid):
    return status_kb(pid, "VmRSS")


def cpu_seconds(pid):
    with open(f"/proc/{pid}/stat", "rb") as f:
        fields = f.read().rsplit(b")", 1)[1].split()
    # fields[0] is state (field 3); utime and stime are fields 14 and 15.
    return (int(fields[11]) + int(fields[12])) / CLK_TCK


def activate(action):
    h.call(APP_ID, OBJECT_PATH, "org.gtk.Actions", "Activate", (action, [], {}),
           "(sava{sv})")


def cycle_window(times):
    wnck = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_wnck.py")
    for _ in range(times):
        activate("open")
        h.wait_until(lambda: subprocess.run(
            ["/usr/bin/python3", wnck, "count", APP_ID], capture_output=True,
            text=True).stdout.strip() not in ("", "0"), 5)
        subprocess.run(["/usr/bin/python3", wnck, "close", APP_ID], capture_output=True)
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=int, default=3600)
    parser.add_argument("--sample", type=int, default=60)
    parser.add_argument("--log", default=os.path.join(h.REPO, ".soak", "soak.jsonl"))
    parser.add_argument("--cycle-window", type=int, default=0)
    args = parser.parse_args()

    pid = h.app_pid()
    if pid is None:
        raise SystemExit("ssd-monitor is not running; start it first "
                         "(ssd-monitor --background)")
    os.makedirs(os.path.dirname(args.log), exist_ok=True)
    report = h.Report()
    # The baseline is taken before any window cycling, so whatever opening the
    # window costs counts towards the growth limit.
    start = time.monotonic()
    rss0, cpu0 = rss_kb(pid), cpu_seconds(pid)
    anon0 = status_kb(pid, "RssAnon")
    if args.cycle_window:
        print(f"opening and closing the window {args.cycle_window} times")
        cycle_window(args.cycle_window)
    peak = rss0
    print(f"pid {pid}: start RSS {rss0 / 1024:.1f} MB; sampling every {args.sample}s "
          f"for {args.duration}s -> {args.log}", flush=True)
    with open(args.log, "a") as log:
        while True:
            elapsed = time.monotonic() - start
            if not os.path.exists(f"/proc/{pid}"):
                report.check("AC-33", False, "process disappeared during the run")
                return report.finish()
            rss, cpu = rss_kb(pid), cpu_seconds(pid)
            peak = max(peak, rss)
            anon = status_kb(pid, "RssAnon")
            log.write(json.dumps({"t": round(elapsed, 1), "pid": pid, "rss_kb": rss,
                                  "rss_anon_kb": anon, "cpu_s": round(cpu, 3)}) + "\n")
            log.flush()
            if elapsed >= args.duration:
                break
            time.sleep(min(args.sample, args.duration - elapsed))

    growth = rss - rss0
    cpu_pct = 100 * (cpu - cpu0) / elapsed
    report.check("AC-33 (RSS)", growth < RSS_LIMIT_KB,
                 f"RSS {rss0 / 1024:.1f} -> {rss / 1024:.1f} MB "
                 f"(growth {growth / 1024:+.2f} MB, peak {peak / 1024:.1f} MB)")
    print(f"  [INFO] anonymous RSS {anon0 / 1024:.1f} -> {anon / 1024:.1f} MB "
          "(file-backed pages are shared libraries and may be reclaimed/re-faulted)")
    report.check("AC-33 (CPU)", cpu_pct < CPU_LIMIT_PERCENT,
                 f"average CPU {cpu_pct:.3f}% over {elapsed / 60:.1f} min")
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
