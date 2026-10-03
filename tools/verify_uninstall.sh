#!/usr/bin/env bash
# AC-36: after scripts/uninstall.sh nothing from scripts/install.sh remains.
# Runs the uninstaller itself unless --no-run is given (then it only checks).
# Settings (~/.config/ssd-monitor) are expected to survive unless --purge.
set -u

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
APP_ID=$(PYTHONPATH="$REPO" /usr/bin/python3 -P -c 'import ssd_monitor; print(ssd_monitor.APP_ID)')
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}

run=1
purge=0
for arg in "$@"; do
    case "$arg" in
        --no-run) run=0 ;;
        --purge) purge=1 ;;
        *) echo "unknown option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$run" -eq 1 ]; then
    if [ "$purge" -eq 1 ]; then "$REPO/scripts/uninstall.sh" --purge; else "$REPO/scripts/uninstall.sh"; fi
fi

fail=0
check() {  # check <description> <command...>: command must succeed
    local what=$1; shift
    if "$@"; then printf '  [PASS] %s\n' "$what"; else printf '  [FAIL] %s\n' "$what"; fail=1; fi
}
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }

echo "AC-36: leftovers after uninstall"
check "removed $DATA_HOME/ssd-monitor/" absent "$DATA_HOME/ssd-monitor"
check "removed ~/.local/bin/ssd-monitor" absent "$HOME/.local/bin/ssd-monitor"
check "removed $DATA_HOME/applications/$APP_ID.desktop" absent "$DATA_HOME/applications/$APP_ID.desktop"
check "removed $CONFIG_HOME/autostart/$APP_ID.desktop" absent "$CONFIG_HOME/autostart/$APP_ID.desktop"
check "not pinned in favorite-apps" \
    bash -c "! gsettings get org.gnome.shell favorite-apps | grep -q \"'$APP_ID.desktop'\""
# [p] keeps this bash -c command line itself from matching.
check "no running process" bash -c "! pgrep -f '[p]ython3 -P -m ssd_monitor' >/dev/null"
check "bus name $APP_ID released" bash -c \
    "! gdbus call --session -d org.freedesktop.DBus -o /org/freedesktop/DBus \
       -m org.freedesktop.DBus.NameHasOwner $APP_ID | grep -q true"
if [ "$purge" -eq 1 ]; then
    check "removed $CONFIG_HOME/ssd-monitor/ (--purge)" absent "$CONFIG_HOME/ssd-monitor"
else
    echo "  [INFO] settings kept at $CONFIG_HOME/ssd-monitor (use --purge to remove)"
fi

if [ "$fail" -eq 0 ]; then echo "RESULT: PASS"; else echo "RESULT: FAIL"; fi
exit "$fail"
