#!/usr/bin/env python3
"""One-shot window helper (libwnck keeps stale objects in long-lived processes).

Usage: _wnck.py count|close|geometry|raise|maximize WM_CLASS
       _wnck.py focus XID
"""

import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, GdkX11, Gtk, Wnck  # noqa: E402

Gtk.init([])
command, wm_class = sys.argv[1], sys.argv[2]
screen = Wnck.Screen.get_default()
screen.force_update()
timestamp = GdkX11.x11_get_server_time(Gdk.get_default_root_window())
if command == "focus":
    for window in screen.get_windows():
        if window.get_xid() == int(wm_class):
            window.activate(timestamp)
    Gdk.flush()
    sys.exit(0)
matches = [w for w in screen.get_windows() if w.get_class_group_name() == wm_class]
if command == "close":
    # Same request the Dock's "Quit" item ends up sending (_NET_CLOSE_WINDOW).
    for window in matches:
        window.close(timestamp)
    Gdk.flush()
elif command == "geometry":
    for window in matches:
        print(*window.get_client_window_geometry())
    sys.exit(0)
elif command == "maximize":
    for window in matches:
        window.maximize()
    Gdk.flush()
elif command == "raise":
    active = screen.get_active_window()
    for window in matches:
        window.activate(timestamp)
    Gdk.flush()
    print(active.get_xid() if active else 0)
    sys.exit(0)
print(len(matches))
