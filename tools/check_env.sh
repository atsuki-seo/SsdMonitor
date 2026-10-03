#!/usr/bin/env bash
# Verify that every runtime dependency is already installed.
# Uses only packages shipped with Ubuntu 24.04 desktop; never calls sudo or apt.
set -u

fail=0
ok()   { printf '  [PASS] %s\n' "$1"; }
ng()   { printf '  [FAIL] %s\n' "$1"; fail=1; }
warn() { printf '  [WARN] %s\n' "$1"; }

echo "SSD Monitor environment check"

if [ -x /usr/bin/python3 ]; then
    ok "/usr/bin/python3 ($(/usr/bin/python3 -c 'import sys; print(sys.version.split()[0])'))"
else
    ng "/usr/bin/python3 not found"
fi

if /usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    ok "Python >= 3.10"
else
    ng "Python >= 3.10 required"
fi

check_gi() {
    local ns=$1 ver=$2
    if /usr/bin/python3 - "$ns" "$ver" >/dev/null 2>&1 <<'PY'
import sys, gi
gi.require_version(sys.argv[1], sys.argv[2])
__import__("gi.repository." + sys.argv[1])
PY
    then ok "gi: $ns $ver"; else ng "gi: $ns $ver (missing typelib)"; fi
}
check_gi GLib 2.0
check_gi Gio 2.0
check_gi Gtk 4.0
check_gi Adw 1
check_gi Dbusmenu 0.4

for cmd in gsettings update-desktop-database; do
    if command -v "$cmd" >/dev/null 2>&1; then ok "command: $cmd"; else ng "command: $cmd"; fi
done

# The top-bar indicator needs a StatusNotifierItem host. On GNOME that is the
# AppIndicator extension (Ubuntu ships it as ubuntu-appindicators@ubuntu.com,
# elsewhere it is appindicatorsupport@rgcjonas.gmail.com). Without it the app
# still runs (Dock, window, quit), so this is only a warning.
if command -v gdbus >/dev/null 2>&1 && gdbus call --session -d org.freedesktop.DBus \
        -o /org/freedesktop/DBus -m org.freedesktop.DBus.NameHasOwner \
        org.kde.StatusNotifierWatcher 2>/dev/null | grep -q true; then
    ok "StatusNotifierItem host is running (top-bar indicator available)"
else
    found=""
    for uuid in ubuntu-appindicators@ubuntu.com appindicatorsupport@rgcjonas.gmail.com; do
        for dir in /usr/share/gnome-shell/extensions "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions"; do
            [ -d "$dir/$uuid" ] && found="$uuid"
        done
    done
    if [ -n "$found" ]; then
        warn "AppIndicator extension $found is installed but not running; enable it for the top-bar indicator"
    else
        warn "no AppIndicator extension found; the top-bar indicator will not be shown"
    fi
fi

if [ "$fail" -eq 0 ]; then
    echo "RESULT: PASS"
else
    echo "RESULT: FAIL"
fi
exit "$fail"
