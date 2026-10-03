#!/usr/bin/env bash
# Remove everything install.sh created. Settings (including "start at login",
# which is restored by the next install) are kept unless --purge.
#
# Usage: scripts/uninstall.sh [--purge]
set -euo pipefail

APP_ID=jp.s_atsuki.SsdMonitor
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [ -f "$REPO/ssd_monitor/__init__.py" ]; then
    APP_ID=$(PYTHONPATH="$REPO" /usr/bin/python3 -P -c 'import ssd_monitor; print(ssd_monitor.APP_ID)')
fi
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}
DEST="$DATA_HOME/ssd-monitor"
BIN="$HOME/.local/bin/ssd-monitor"
APPS="$DATA_HOME/applications"

purge=0
for arg in "$@"; do
    case "$arg" in
        --purge) purge=1 ;;
        -h|--help) sed -n '2,4p' "$0"; exit 0 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done

echo "==> Stopping SSD Monitor"
if [ -x "$BIN" ]; then
    "$BIN" --quit || true
elif [ -d "$DEST" ]; then
    PYTHONPATH="$DEST" /usr/bin/python3 -P -m ssd_monitor --quit || true
fi

echo "==> Removing files"
rm -rf "$DEST"
rm -f "$BIN" "$APPS/$APP_ID.desktop" "$CONFIG_HOME/autostart/$APP_ID.desktop"

echo "==> Unpinning from the Dock"
/usr/bin/python3 -P - "$APP_ID.desktop" <<'UNPIN'
import sys
from gi.repository import Gio
settings = Gio.Settings.new("org.gnome.shell")
favorites = settings.get_strv("favorite-apps")
if sys.argv[1] in favorites:
    settings.set_strv("favorite-apps", [f for f in favorites if f != sys.argv[1]])
    Gio.Settings.sync()
UNPIN

if [ "$purge" -eq 1 ]; then
    echo "==> Removing settings"
    rm -rf "$CONFIG_HOME/ssd-monitor"
fi

update-desktop-database "$APPS" 2>/dev/null || true
echo "Uninstalled."
