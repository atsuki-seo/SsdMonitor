"""`ssd-monitor --quit`: stop the resident instance, escalating if it hangs.

Runs without creating a GApplication: a GApplication would try to forward
the command line to the (possibly frozen) primary instance and wait on it.

Exit codes: 0 stopped, 1 failed, 3 was not running.
"""

import logging
import os
import signal
import sys
import time

from gi.repository import Gio, GLib

from . import APP_ID, OBJECT_PATH

log = logging.getLogger(__name__)

EXIT_STOPPED = 0
EXIT_FAILED = 1
EXIT_NOT_RUNNING = 3

CMDLINE_MARKER = b"ssd_monitor"


def pid_alive(pid):
    """True while the process exists and is not a zombie."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            stat = f.read()
        return stat[stat.rindex(b")") + 2:stat.rindex(b")") + 3] != b"Z"
    except (OSError, ValueError):
        return True


def wait_gone(pid, timeout, interval=0.1):
    deadline = time.monotonic() + timeout
    while True:
        if not pid_alive(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def is_our_process(pid, marker=CMDLINE_MARKER):
    """Guard against PID reuse: same UID and our module in the command line."""
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return False
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return marker in f.read()
    except OSError:
        return False


def _bus_call(conn, method, args, signature, timeout_ms=2000):
    return conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                          "org.freedesktop.DBus", method, GLib.Variant(signature, args),
                          None, Gio.DBusCallFlags.NONE, timeout_ms, None).unpack()[0]


def stop(conn, app_id=APP_ID, object_path=OBJECT_PATH, marker=CMDLINE_MARKER,
         graceful_wait=2.0, term_wait=2.0, kill_wait=1.0, out=sys.stdout):
    if not _bus_call(conn, "NameHasOwner", (app_id,), "(s)"):
        print("not running", file=out)
        return EXIT_NOT_RUNNING
    try:
        pid = _bus_call(conn, "GetConnectionUnixProcessID", (app_id,), "(s)")
    except GLib.Error:
        # The owner vanished between the two calls.
        print("not running", file=out)
        return EXIT_NOT_RUNNING

    try:
        conn.call_sync(app_id, object_path, "org.gtk.Actions", "Activate",
                       GLib.Variant("(sava{sv})", ("quit", [], {})), None,
                       Gio.DBusCallFlags.NO_AUTO_START, int(graceful_wait * 1000), None)
    except GLib.Error as exc:
        log.info("graceful quit request failed: %s", exc.message)
    if wait_gone(pid, graceful_wait):
        return EXIT_STOPPED

    if not is_our_process(pid, marker):
        log.error("PID %d does not look like ssd-monitor; refusing to signal it", pid)
        return EXIT_FAILED
    log.warning("PID %d did not quit; sending SIGTERM", pid)
    _signal(pid, signal.SIGTERM)
    if wait_gone(pid, term_wait):
        return EXIT_STOPPED
    log.warning("PID %d ignored SIGTERM; sending SIGKILL", pid)
    _signal(pid, signal.SIGKILL)
    if wait_gone(pid, kill_wait):
        return EXIT_STOPPED
    log.error("PID %d is still alive", pid)
    return EXIT_FAILED


def _signal(pid, sig):
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


def main(bus_address=None, **kwargs):
    try:
        if bus_address:
            conn = Gio.DBusConnection.new_for_address_sync(
                bus_address,
                Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        else:
            conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        log.error("cannot connect to the session bus: %s", exc.message)
        return EXIT_FAILED
    return stop(conn, **kwargs)
