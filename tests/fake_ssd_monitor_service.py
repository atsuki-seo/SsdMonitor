"""Stand-in for the resident app on a private bus (used by test_quit_client).

The file name contains "ssd_monitor" on purpose: quit_client checks the
command line before signalling a PID.

Usage: fake_ssd_monitor_service.py normal|ignore|ignore-term
  normal       quits when org.gtk.Actions.Activate("quit") arrives
  ignore       ignores the action (SIGTERM still kills it)
  ignore-term  ignores the action and SIGTERM (only SIGKILL works)
"""

import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gi.repository import Gio, GLib  # noqa: E402

from ssd_monitor import APP_ID, OBJECT_PATH  # noqa: E402

XML = """<node><interface name="org.gtk.Actions">
  <method name="Activate">
    <arg type="s" direction="in"/><arg type="av" direction="in"/>
    <arg type="a{sv}" direction="in"/>
  </method></interface></node>"""

mode = sys.argv[1]
if mode == "ignore-term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
loop = GLib.MainLoop()
conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)


def on_call(_c, _sender, _path, _iface, method, params, invocation):
    invocation.return_value(None)
    if method == "Activate" and params.unpack()[0] == "quit" and mode == "normal":
        loop.quit()


conn.register_object(OBJECT_PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0],
                     on_call, None, None)
Gio.bus_own_name_on_connection(conn, APP_ID, Gio.BusNameOwnerFlags.NONE,
                               lambda *_: print("ready", flush=True), None)
loop.run()
