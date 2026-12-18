# Battery Tracker

A small Windows tray app that records the battery percentage into SQLite and
notifies you when it leaves your preferred range: below **30%** (plug in) and
above **85%** (unplug). It starts automatically when you sign in, checks every
**5 minutes**, and shows the history as a graph.

![Dashboard](docs/dashboard.png)

## What it does

- **Samples the battery** every 5 minutes via the Windows power API and stores
  each reading in SQLite (WAL mode) at
  `%LOCALAPPDATA%\BatteryTracker\battery.db`.
- **Notifies once per crossing**, not on every check: a low alert fires when
  the level drops under the threshold and stays quiet until the battery has
  recovered (5 points of hysteresis), so you are not spammed while it hovers
  on the line. The same applies to the high threshold.
- **Lives in the notification area**: the tray icon is a battery glyph whose
  fill level and colour (red / green / amber) mirror the current charge, and
  the tooltip shows percentage and power state. Left-click opens the
  dashboard; right-click has *Check now*, *Pause alerts* and *Quit*.
- **Dashboard graph** with 12 h / 24 h / 3 d / 7 d / 30 d / All ranges (opens on 12 h). Green line =
  plugged in, blue = on battery, gaps mean the tracker was not running. The
  red/amber bands mark the threshold zones, alert crossings are dotted onto
  the curve, and hovering shows the exact reading. Drag across the chart to
  select a range and see its duration, net change, charge/discharge rate and
  the time a 60-point charge or discharge would take at that rate. Follows the
  Windows light / dark theme.
- **Single instance**: launching it again while it is already running just
  opens the dashboard.

Thresholds and interval can be changed on the command line; see
`python -m battery_tracker --help`. They apply to the running app, so pass
them in the shortcut/startup command if you change them permanently.

## Run it

First-time setup (installs the venv and the autostart entry):

```bat
setup.bat
start.bat
```

`setup.bat` needs Python 3.8+ on PATH (`py`). The app itself only needs the
project venv: `pystray` and `Pillow`; everything else (battery API, SQLite,
graph, notifications) uses the standard library.

## Command line

```text
python -m battery_tracker                 start the background app
python -m battery_tracker --once          take one reading, save it, exit
python -m battery_tracker --status        show database / runtime state
python -m battery_tracker --install-autostart    start at sign-in (HKCU Run)
python -m battery_tracker --uninstall-autostart  remove the autostart entry
```

Autostart uses the per-user `HKCU\...\Run` key (no admin rights), so it can
also be toggled in Task Manager → Startup apps.

## Development

```bat
.venv\Scripts\python.exe -m unittest discover -s tests
```

Layout: `battery_tracker/battery.py` (Windows power API via ctypes),
`db.py` (SQLite store), `alerts.py` (threshold + hysteresis logic),
`tracker.py` (sampling loop), `notify.py` / `tray.py` (toasts, tray icon),
`gui.py` (tkinter dashboard), `autostart.py` (Run key), `app.py` (wiring).
