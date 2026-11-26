# HealthyMiata

**A friendly Windows PC health checker.** HealthyMiata scans your system logs and hardware for the problems that usually hide behind freezes, stutters and crashes, then explains each one in plain language, with clear steps to fix it.

Available in **English** and **Polish**.

## Download

Get **`HealthyMiata.exe`** from the [latest release](https://github.com/miatson/HealthyMiata/releases/latest). No installation or Python needed, just double-click it.

> Windows SmartScreen may warn about the unsigned .exe the first time ("More info → Run anyway").

## What it checks

| Stability | Storage | Windows & security |
|---|---|---|
| Unexpected restarts (hard freezes) | Disk health | Windows Update status |
| Blue screens (BSOD) | Disk read/write errors | Antivirus & firewall |
| Hardware errors (CPU, RAM, PCIe) | Free space | Startup programs |
| Graphics driver hangs | | Memory usage |
| Drivers spamming errors | | Uptime |
| Devices that aren't working | | BIOS & driver age |
| App crashes | | |

Every result has:
- a **plain-language summary** anyone can understand
- **"How to fix" steps**, using your actual hardware where it helps (e.g. your motherboard model)
- **buttons that open the right Windows tool** (Device Manager, Windows Update, Storage settings, …)
- **technical details** in a dropdown, for when you ask someone for help

## Features

- **HealthyMiata rating**: one score from 0 to 100% for the whole PC. Every issue and warning lowers it, weighted by how much it matters.
- **Diagnosis**: a short, ordered to-do list at the top, built from all the results, with the most useful step first and related problems merged into one.
- **System tab** with an "At a glance" overview and full specs (Windows, CPU, GPU, RAM sticks, motherboard/BIOS, drives, displays, network, audio). Click any value to copy it.
- **Copy report / Copy specs**: a ready-to-paste text report for forums or Discord (no IP or MAC addresses).
- **Light (beige) and dark themes**, smooth scrolling and transitions.
- **Single `.exe`**: no Python needed to run it.
- Runs as a normal user, with no admin rights needed.

## Running from source

Requires Windows 10/11 and Python 3.11+.

```
py -m pip install -r requirements.txt
py app.py
```

## Building the .exe

```
build_exe.bat
```

The app is created at `dist\HealthyMiata.exe`.

## Project structure

| File | What it does |
|---|---|
| `app.py` | The window: tabs, buttons, start-up, settings |
| `checks.py` | The 16 health checks |
| `diagnosis.py` | Turns the results into the ordered "Diagnosis" steps |
| `rating.py` | The HealthyMiata rating (score and animated ring) |
| `specs.py` | Collects the PC specs for the System tab |
| `canvas_list.py` | The scrolling lists, drawn on one canvas (no ghosting) |
| `transitions.py` | Splash screen, language picker, cross-fades |
| `ui_effects.py` | Fast labels, animations, tabs, pop-up messages |
| `i18n.py` | All texts in English and Polish |
| `theme.py` | Colours and font |
| `powershell.py` | Runs the PowerShell queries the checks use |
| `make_icon.py` | Draws the app icon |

## Status

Early version (v0.9), made as a learning project. Feedback and ideas are welcome.

## License

[MIT](LICENSE): free to use, change and share, as long as the copyright notice is kept.
