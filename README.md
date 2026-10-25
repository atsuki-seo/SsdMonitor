# SSD Monitor

Shows the remaining space of your SSD in the GNOME top bar and as a usage
bar on the Ubuntu Dock icon. Built for Ubuntu 24.04 / GNOME 46 with only the
packages that ship with the desktop: no `sudo`, no `apt install`, no build step.

- **Top bar**: an SSD icon with the free space next to it (for example `737 GB`).
  Left-click opens a menu with every monitored volume, *Refresh now*,
  *Open details…*, *Start at login* and *Quit*. Middle-click refreshes.
- **Dock**: the app is pinned to the Dock. The icon carries a progress bar for
  the used space; right-click → *Quit SSD Monitor* stops the app even when no
  window is open or the process hangs.
- **Details window**: usage per volume and all settings. Closing the window
  keeps the app running in the top bar.

The resident process does not load GTK (about 25 MB RSS). The details window
is a short-lived child process (`ssd-monitor --window`) that exits when the
window is closed, so opening it never makes the resident process grow. Settings
changed in the window are saved to the JSON file and the resident process is
told to reload them over D-Bus.

## Install

```bash
scripts/install.sh
```

Options: `--no-pin` (do not pin to the Dock), `--autostart` (start at login).
The installer copies the app to `~/.local/share/ssd-monitor/`, writes the
launcher `~/.local/bin/ssd-monitor` and the desktop entry
`~/.local/share/applications/jp.s_atsuki.SsdMonitor.desktop`, pins it and
starts it in the background. Running it again updates an existing install.

Requirements (all preinstalled on Ubuntu 24.04 desktop): the system Python 3
(`/usr/bin/python3`, used on purpose so that a pip or pyenv Python without
PyGObject is never picked up), `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`
and `gir1.2-dbusmenu-glib-0.4`. The top-bar indicator needs an AppIndicator
host: Ubuntu's *Ubuntu AppIndicators* extension, or *AppIndicator and
KStatusNotifierItem Support* on other GNOME distributions. Without one the app
still runs (Dock, window, quit) and the window says what is missing.
`tools/check_env.sh` verifies all of this.

Tested on Ubuntu 24.04 (GNOME 46, X11). Nothing is X11-specific in the app
itself; some acceptance scripts in `tools/` drive windows through X11.

## Uninstall

```bash
scripts/uninstall.sh
```

Removes everything the installer created, the Dock pin and the autostart
entry. Settings in `~/.config/ssd-monitor/` are kept unless `--purge` is given,
so a later install comes back with the same settings, including start at login.

## Command line

| Argument | Effect |
| --- | --- |
| *(none)* | Stay resident and open the window (or just open it if already running) |
| `--background` | Stay resident without a window (used for autostart) |
| `--quit` | Stop the running instance: asks it to quit, then SIGTERM, then SIGKILL (exit 0 stopped, 1 failed, 3 not running) |
| `--probe` | Print the measurements as JSON and exit |
| `--version` | Print the version |

Logs go to stderr (the journal when started from the Shell):
`journalctl --user -t ssd-monitor -f`. Set `SSD_MONITOR_DEBUG=1` for debug output.

## Settings

`~/.config/ssd-monitor/config.json`, edited from the details window:

| Key | Default | Meaning |
| --- | --- | --- |
| `targets` | `["/"]` | Mount points to monitor |
| `label_target` | `"/"` | Volume shown in the top bar and on the Dock |
| `label_format` | `"free"` | `free`, `free_percent`, `free_and_percent`, `used_percent` |
| `label_caption` | `false` | Prefix the top-bar value with `SSD Free` (or `SSD Used` for `used_percent`), e.g. `SSD Free 59%` |
| `units` | `"si"` | `si` (GB, like Files) or `iec` (GiB, like `df -h`) |
| `interval_sec` | `30` | Poll interval, 5–600 s |
| `warn_free_percent` / `crit_free_percent` | `15` / `5` | Free-space thresholds for the warning icon, notification and urgent Dock state |
| `notify` | `true` | Notify once when a threshold is crossed |
| `autostart` | `null` | Start at login. `null` means "not decided yet": the first start takes it over from an existing autostart entry |

Every setting, including *Start at login*, lives in this one file. Changes
from the details window and from the top-bar menu are written immediately
(atomically, re-reading the file first so neither undoes the other) and
survive restarts, updates and an uninstall/reinstall. The autostart entry
`~/.config/autostart/jp.s_atsuki.SsdMonitor.desktop` is generated from the
`autostart` value each time the app starts or the setting changes, so it is
recreated after a reinstall and always points at the current launcher.
Invalid values fall back to their defaults; a corrupt file is moved to
`config.json.bak`.

## Notes

- Free space is `f_bavail × f_frsize`, the same number as the *Avail* column of `df`.
- Only local filesystems (`ext4 btrfs xfs f2fs vfat exfat ntfs3 ntfs zfs`) on
  non-rotational disks are offered as targets; network and FUSE filesystems are
  never queried. A target that is not mounted shows as *Not connected*.
- With **Do Not Disturb** on, Ubuntu Dock hides every icon emblem and progress
  bar (`appIconIndicators.js`), including ours; the top-bar label is unaffected.
- The Dock's built-in *Quit* entry only closes windows; use *Quit SSD Monitor*.

## Development

```bash
python3 -m unittest discover -s tests     # unit and private-bus integration tests
tools/check_env.sh                        # dependency check
```

Acceptance checks run against the real GNOME session (see
`docs/acceptance-*.md` for the last results):

| Script | Criteria |
| --- | --- |
| `tools/verify_label.py` | AC-01 to AC-04 (label, `df` match, refresh on change and on menu open) |
| `tools/verify_dock.py` | AC-10, AC-11, AC-12, AC-26, AC-31 (needs a current install) |
| `tools/verify_quit.py` | AC-20 to AC-25 (every quit path, frozen process, leftovers) |
| `tools/verify_robustness.py` | AC-30, AC-32 (extension re-enable, unmounted target) |
| `tools/verify_settings.py` | AC-05, AC-27, AC-34, AC-35 |
| `tools/verify_soak.py` | AC-33 (one hour of RSS and CPU sampling) |
| `tools/verify_uninstall.sh` | AC-36 |

Most scripts start their own instance with a throw-away `XDG_CONFIG_HOME` and
refuse to run while another instance is active.

Layout: `ssd_monitor/` (application), `data/` (desktop entry template and SNI
introspection XML), `scripts/` (install/uninstall), `tools/` (checks),
`tests/` (unittest, fixtures with fake `/proc` and `/sys` trees).

## License

MIT
