"""SSD Monitor: show remaining SSD space in the GNOME top bar and Dock."""

# Single source of truth for the application identity.
APP_ID = "jp.s_atsuki.SsdMonitor"
APP_NAME = "SSD Monitor"
VERSION = "1.0.0"

# Derived identifiers (keep in sync with APP_ID automatically).
DESKTOP_FILE = APP_ID + ".desktop"
OBJECT_PATH = "/" + APP_ID.replace(".", "/")
