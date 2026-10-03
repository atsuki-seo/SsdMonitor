"""A private session bus for tests (no dependency on the desktop session)."""

import os
import shutil
import subprocess
import time
import unittest

from gi.repository import Gio, GLib


class PrivateBus:
    def __init__(self):
        if not shutil.which("dbus-daemon"):
            raise unittest.SkipTest("dbus-daemon not available")
        self.proc = subprocess.Popen(
            ["dbus-daemon", "--session", "--nofork", "--print-address=1"],
            stdout=subprocess.PIPE, text=True)
        self.address = self.proc.stdout.readline().strip()
        if not self.address:
            self.proc.kill()
            raise unittest.SkipTest("could not start dbus-daemon")

    def connect(self):
        return Gio.DBusConnection.new_for_address_sync(
            self.address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

    def env(self):
        return dict(os.environ, DBUS_SESSION_BUS_ADDRESS=self.address)

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)
        self.proc.stdout.close()


def spin_until(predicate, timeout=5.0):
    """Iterate the default main context until predicate() is truthy."""
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    return predicate()


def call_async(conn, *args):
    """conn.call(dest, path, iface, method, params, reply_type) without blocking
    the main context; returns the unpacked result."""
    box = {}

    def done(c, result):
        try:
            box["value"] = c.call_finish(result).unpack()
        except GLib.Error as exc:
            box["error"] = exc
    conn.call(*args, Gio.DBusCallFlags.NONE, 3000, None, done)
    spin_until(lambda: box)
    if "error" in box:
        raise box["error"]
    return box["value"]
