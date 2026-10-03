# Acceptance record — 2026-10-03

Environment: Ubuntu 24.04.5, GNOME Shell 46.0 on X11 (HiDPI, proprietary GPU
driver), Python 3.12.3, GTK 4.14.5, libadwaita 1.5.0,
`ubuntu-appindicators@ubuntu.com` and `ubuntu-dock@ubuntu.com` enabled.
Root filesystem: ext4 on an NVMe SSD partition. **Do Not Disturb was on** for
the whole run.

The criterion IDs (AC-xx) come from the project's acceptance criteria; each
row below states what was checked and how. Home directory paths in the
console output are shortened to `~`.

Every automated check below was run on the final code (the commit that adds
this file) with `tools/verify_*.py`; the full console output is reproduced in the
appendix.

Legend: **PASS** automated check, **PASS (visual)** confirmed from a
screenshot taken during the run, **USER** needs one look by a person at the
desktop (checklist below).

## Results

### Display (R1)

| ID | Kind | Result | Evidence |
| --- | --- | --- | --- |
| AC-01 | required | PASS + PASS (visual) | Registered with the watcher 0.12 s after start, `XAyatanaLabel='735 GB'`; screenshot of the top bar shows the SSD icon and `738 GB` |
| AC-02 | required | PASS | Label `735 GB` equals `df -B1 --output=avail /` formatted with the 6.1 rules; `--probe` matches `df` byte for byte |
| AC-03 | required | PASS | `fallocate -l 2G`: `735 GB → 733 GB` after 10.0 s, back after 10.0 s (interval 10 s) |
| AC-04 | required | PASS | With a 600 s interval the label did not change for 1 s after `fallocate`; `AboutToShow(0)` produced `XAyatanaNewLabel('733 GB', …)` 10 ms later |
| AC-05 | recommended | PASS | warn above free %: `dialog-warning-symbolic`/`Active`; crit above: `NeedsAttention`; defaults: SSD icon/`Active` |

### Dock (R2)

| ID | Kind | Result | Evidence |
| --- | --- | --- | --- |
| AC-10 | required | PASS + PASS (visual) | `favorite-apps` contains `jp.s_atsuki.SsdMonitor.desktop`, listed in `Gio.AppInfo.get_all()`; screenshot shows the pinned icon |
| AC-11 | required | PASS (signal) + **USER** | `Update('application://jp.s_atsuki.SsdMonitor.desktop', progress=0.2120)` matches `df` (0.2120). The bar itself is not drawn while Do Not Disturb is on (see finding F2) |
| AC-12 | required | PASS | Launching the desktop entry like the Dock: not running → started with a window; resident → window opened. One resident process both times |
| AC-13 | recommended | **USER** | Code path (watcher reappears → re-register + resend `Update`) is covered by AC-30 and `test_reregisters_when_watcher_returns` |

### Quit (R3)

| ID | Kind | Result | Evidence |
| --- | --- | --- | --- |
| AC-20 | required | PASS | Menu *Quit* (`Event(id,'clicked')`): exit 0 after 0.02 s, last `Update` had `progress-visible=false` |
| AC-21 | required | PASS + PASS (visual) | `DesktopAppInfo.launch_action('quit')`: exit 0 after 0.06 s with the window closed and with it open; screenshot of the Dock context menu shows *SSD モニターを終了* with no window open |
| AC-22 | required | PASS | `kill -STOP` then the Dock action: gone after 6.07 s (SIGKILL) |
| AC-23 | required | PASS | `--quit` while not running: exit 3, no stderr, 0 processes afterwards |
| AC-24 | required | PASS | `kill -TERM`: exit 0 after 0.02 s, no traceback |
| AC-25 | required | PASS | After every path: no process, `jp.s_atsuki.SsdMonitor` and `org.kde.StatusNotifierItem-<pid>-1` released, not in `RegisteredStatusNotifierItems` |
| AC-26 | required | PASS | `_NET_CLOSE_WINDOW` on the window (what the Dock's own *Quit* sends) closed it; the process stayed resident and registered |
| AC-27 | recommended | PASS | Ctrl+Q in the window (synthesised with AT-SPI) ended the app with exit 0; the header menu uses the same action |

### Robustness

| ID | Kind | Result | Evidence |
| --- | --- | --- | --- |
| AC-30 | required | PASS | Extension disabled (watcher vanished) and re-enabled: re-registered after 0.06 s |
| AC-31 | required | PASS | Second `ssd-monitor` exited 0 after 0.06 s, the first one opened the window, one resident process |
| AC-32 | required | PASS | Unmounted target: menu row `… 未接続`, label `--`, no traceback; fixture tests cover unmount races |
| AC-33 | required | PASS | Installed instance, window opened and closed 10 times right after the baseline, then 60 min idle at the configured poll interval: RSS 23.0 → 23.2 MB (+0.27 MB, anonymous 10.7 → 10.7 MB), CPU average 0.002 % |
| AC-34 | recommended | PASS | One `AddNotification('severity-/')` over three polls below the threshold; re-notification after recovery: `SeverityTrackerTest` |
| AC-35 | required | PASS (simulated) + **USER** | Menu toggle creates/removes a valid autostart entry with `--background` and no `Actions`; launching that entry as the session would leaves the app resident with no window. A real re-login is on the checklist |
| AC-36 | required | PASS | `tools/verify_uninstall.sh` (and again with `--purge`): app files, launcher, desktop entry, autostart entry, Dock pin, process and bus name all gone; settings kept without `--purge`, removed with it. Running `install.sh` twice left exactly one Dock pin |

### Quality

| ID | Kind | Result | Evidence |
| --- | --- | --- | --- |
| AC-40 | required | PASS | `python3 -m unittest discover -s tests`: 65 tests OK, none skipped |
| AC-41 | required | PASS | `tools/check_env.sh`: all checks PASS; `install.sh` and `uninstall.sh` never call `sudo` or `apt` |

## Checklist for the person at the desktop

| ID | What to do | Expected |
| --- | --- | --- |
| AC-11 | Turn Do Not Disturb off (top-right menu → notifications) | A thin usage bar appears on the SSD icon in the Dock |
| AC-13 | Alt+F2, type `r`, Enter (X11 Shell restart) | Within 30 s the top-bar label and the Dock bar are back |
| AC-35 | Enable *Start at login* in the menu, log out and back in | The top-bar label appears, no window opens |

## Findings during acceptance

- **F1 — GTK in the resident process (memory).** With GTK 4 in
  the resident process the idle RSS was ~145 MB: on X11 GDK initialises GL at
  start-up (GPU driver and `libLLVM.so.20.1`, 42 MB). The first time the window
  was drawn RSS grew by another 61–63 MB, and it kept creeping with further
  open/close cycles (115 → 136 MB over eight cycles even with GL disabled). The
  first one-hour soak was invalidated by exactly this (148 → 212 MB after one
  window open). The resident process
  is now a plain `Gio.Application` (23–24 MB) and the window is a separate
  `--window` process that exits when closed. Quit paths are unchanged. As a
  consequence a second `python3 -m ssd_monitor --window` process exists while
  the window is open; the process counts in AC-12/AC-31 refer to resident
  instances (`tools/_harness.py: pgrep_count`), the window process is counted
  separately.
- **F2 — Do Not Disturb hides Dock progress bars.** Ubuntu Dock only creates
  the Unity indicator for an icon when DND is off
  (`ubuntu-dock@ubuntu.com/appIconIndicators.js:53-54`; the remote model is
  managed in `docking.js:1686-1702`). This is Dock behaviour, not ours; our
  `Update` signals are sent regardless.
- **F3 — one bus connection is enough.** `Dbusmenu.Server` and the Gio-published SNI share the
  application's session connection without problems.
- **F4 — when `AboutToShow` arrives.** The AppIndicator extension calls `AboutToShow(0)` on
  the root item once while building the menu right after registration
  (`dbusMenu.js:876-877`) and every time the menu opens (`dbusMenu.js:946-947`).
  Refreshing on `AboutToShow` (AC-04) therefore works as intended; `verify_label.py` waits for the initial
  call before measuring.
- **F5 — WM_CLASS.** GTK derives `WM_CLASS` from the prgname, which defaulted to
  the launcher name `ssd-monitor`; the Shell then could not tie the window to the
  desktop entry. The window process sets the prgname to the app id.
- **F6 — toolkit quirks fixed on the way:** `Dbusmenu.Server.set_root(None)`
  raises in PyGObject (it broke the first graceful shutdown; the `--quit`
  escalation still removed the process); passing `css_classes=` to
  `Gtk.LevelBar` drops its orientation classes and the bar collapses to zero
  height; `Adw.ComboRow` renders a one-character item such as `/` as blank, so
  target labels include the device name.

## Appendix: console output

### Unit tests and acceptance scripts

```
Ran 65 tests in 7.159s

OK
##### verify_label.py
AC-01 / AC-02: label on start-up
  [PASS] AC-01  registered after 0.12s, label='735 GB'
  [PASS] AC-02  label='735 GB' df='735 GB'
AC-03: fallocate 2 GB at ~/.cache/ssdm-verify-2g.bin, wait <= interval+2s
  [PASS] AC-03 (create)  '735 GB' -> '733 GB' in 10.0s
  [PASS] AC-03 (delete)  '733 GB' -> '735 GB' in 10.0s
AC-04: AboutToShow re-measures immediately (poll interval 600s)
  [PASS] AC-04  no change before AboutToShow ('735 GB'); XAyatanaNewLabel('733 GB', '999.9 GB') after 0.010s
RESULT: PASS
##### verify_quit.py
AC-23: quit action while not running
  [PASS] AC-23 (exit code)  exit=3 stdout='not running' stderr=''
not running
  [PASS] AC-23 (no process)  pgrep -fc ssd_monitor = 0 (desktop action)
AC-20: top-bar menu Quit
  [PASS] AC-20  exit=0 after 0.02s, last progress-visible=False
  [PASS] AC-25 (menu)  process, bus names and watcher entry are gone
AC-24: kill -TERM
  [PASS] AC-24  exit=0 after 0.02s, traceback=False
  [PASS] AC-25 (signal)  process, bus names and watcher entry are gone
AC-21: Dock action 'quit' (window closed)
  [PASS] AC-21 (window closed)  exit=0 after 0.06s
  [PASS] AC-25 (action, window closed)  process, bus names and watcher entry are gone
AC-21: Dock action 'quit' (window open)
  [PASS] AC-21 (window open)  exit=0 after 0.06s
  [PASS] AC-25 (action, window open)  process, bus names and watcher entry are gone
ssd-monitor[508326] WARNING ssd_monitor.quit_client: PID 508320 did not quit; sending SIGTERM
ssd-monitor[508326] WARNING ssd_monitor.quit_client: PID 508320 ignored SIGTERM; sending SIGKILL
AC-22: frozen instance (SIGSTOP), quit from the Dock action
  [PASS] AC-22  gone after 6.07s (returncode -9, -9 = SIGKILL)
  [PASS] AC-25 (hung)  process, bus names and watcher entry are gone
RESULT: PASS
##### verify_robustness.py
AC-32: monitored target that is not mounted
  [PASS] AC-32  menu row='/mnt/ssdm-verify-unplugged    未接続', top-bar label='--', alive=True
AC-30: disable and re-enable the AppIndicator extension
  [PASS] AC-30  watcher vanished: True, re-registered after 0.06s, label='735 GB', process alive: True
RESULT: PASS
##### verify_settings.py
AC-05: warning icon and NeedsAttention at the thresholds
  [PASS] AC-05 (warning)  free=78.8% warn=83: IconName=dialog-warning-symbolic Status=Active
  [PASS] AC-05 (critical)  crit=98: IconName=dialog-warning-symbolic Status=NeedsAttention
  [PASS] AC-05 (normal)  defaults: IconName=drive-harddisk-solidstate-symbolic Status=Active
AC-34: one notification while below the threshold
  [PASS] AC-34 (once)  AddNotification calls: [('AddNotification', 'severity-/')]
  re-notification after recovery is covered by tests/test_model.py SeverityTrackerTest
AC-27: Ctrl+Q in the details window quits
  [PASS] AC-27 (Ctrl+Q)  exit=0
AC-35: start at login (menu toggle, autostart entry, --background)
  [PASS] AC-35 (enable)  'Exec=~/.local/bin/ssd-monitor --background', validate=ok
  [PASS] AC-35 (disable)  autostart file removed
  [PASS] AC-35 (login launch)  resident pid=508921, windows=0 (re-login itself: see checklist)
RESULT: PASS
##### verify_dock.py
AC-10: app grid and Dock
  [PASS] AC-10  favorite-apps contains it: True, in app grid: True
AC-12: click while not running -> starts and opens the window
  [PASS] AC-12 (not running)  pid=508962 windows=1 pgrep=1
AC-11: Dock progress bar (LauncherEntry Update)
  [PASS] AC-11 (signal)  uri=application://jp.s_atsuki.SsdMonitor.desktop progress=0.2120 df=0.2120 urgent=False
  note: Do Not Disturb is ON; while it is on the Dock hides all icon emblems and progress bars (appIconIndicators.js:53)
AC-26: Dock's built-in Quit (close all windows) keeps the app resident
  [PASS] AC-26  window closed: True, still resident with tray icon: True
AC-12: click while resident -> window opens, still one process
  [PASS] AC-12 (resident)  windows=1 same pid=True pgrep=1
AC-31: second start exits at once and the first one shows the window
  [PASS] AC-31  second process exited 0 after 0.06s, window=True, pgrep=1
RESULT: PASS
```

### tools/verify_soak.py --duration 3600 --sample 60 --cycle-window 10

```
opening and closing the window 10 times
pid 509209: start RSS 23.0 MB; sampling every 60s for 3600s -> <repo>/.soak/soak.jsonl
  [PASS] AC-33 (RSS)  RSS 23.0 -> 23.2 MB (growth +0.27 MB, peak 23.2 MB)
  [INFO] anonymous RSS 10.7 -> 10.7 MB (file-backed pages are shared libraries and may be reclaimed/re-faulted)
  [PASS] AC-33 (CPU)  average CPU 0.002% over 60.0 min
RESULT: PASS
```

### tools/verify_uninstall.sh

```
AC-36: leftovers after uninstall
  [PASS] removed ~/.local/share/ssd-monitor/
  [PASS] removed ~/.local/bin/ssd-monitor
  [PASS] removed ~/.local/share/applications/jp.s_atsuki.SsdMonitor.desktop
  [PASS] removed ~/.config/autostart/jp.s_atsuki.SsdMonitor.desktop
  [PASS] not pinned in favorite-apps
  [PASS] no running process
  [PASS] bus name jp.s_atsuki.SsdMonitor released
  [INFO] settings kept at ~/.config/ssd-monitor (use --purge to remove)
RESULT: PASS
```

## Addendum — settings persistence

Added after the run above at the user's request: every setting, including
start at login, is now kept in `config.json` (written with a re-read of the
file first), and the autostart entry is regenerated from it whenever the app
starts or the setting changes. Previously the presence of the autostart file was the only record of
the choice, so an uninstall/reinstall lost it.

```
Settings persistence: restart and a removed autostart entry (uninstall)
  [PASS] PERSIST (save)  config.json autostart=True label_format=free_percent, live label='79%'
  [PASS] PERSIST (restart)  autostart entry recreated: True, label='79%', menu checkmark: True
```

All acceptance scripts were re-run after the change and passed (unit tests:
69 OK).
