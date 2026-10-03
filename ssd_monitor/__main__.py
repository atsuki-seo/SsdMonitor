"""Command-line entry point.

--quit, --probe and --version are handled without creating the GTK
application, so they never wait on (or start) the resident instance.
"""

import argparse
import json
import logging
import os
import sys

from . import APP_NAME, VERSION


def _setup_logging():
    level = logging.DEBUG if os.environ.get("SSD_MONITOR_DEBUG") == "1" else logging.INFO
    logging.basicConfig(level=level, stream=sys.stderr,
                        format="ssd-monitor[%(process)d] %(levelname)s %(name)s: %(message)s")


def _parse_args(argv):
    parser = argparse.ArgumentParser(prog="ssd-monitor", description=APP_NAME)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--background", action="store_true",
                       help="stay resident without opening the window")
    group.add_argument("--quit", action="store_true",
                       help="stop the running instance (escalates to SIGTERM/SIGKILL)")
    group.add_argument("--probe", action="store_true",
                       help="print measurements as JSON and exit")
    group.add_argument("--version", action="store_true", help="print the version and exit")
    # Internal: the details window, started by the resident process.
    group.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _probe():
    from . import config, probe
    cfg = config.load()
    statuses = probe.measure(cfg["targets"])
    candidates = probe.discover()
    print(json.dumps({
        "targets": [s.to_dict() for s in statuses],
        "candidates": [{"mount_point": v.mount_point, "device": v.device,
                        "fstype": v.fstype, "model": v.model, "disks": v.disks}
                       for v in candidates],
    }, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = _parse_args(argv)
    _setup_logging()
    if args.version:
        print(f"ssd-monitor {VERSION}")
        return 0
    if args.probe:
        return _probe()
    if args.quit:
        from . import quit_client
        return quit_client.main()
    if args.window:
        from .window import run as run_window
        return run_window()
    from .app import run
    return run(background=args.background)


if __name__ == "__main__":
    sys.exit(main())
