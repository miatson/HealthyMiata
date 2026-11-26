"""
checks.py - the "brain" of HealthyMiata.

Each check function asks Windows for some information (with run_powershell),
decides how healthy that part of the PC is, and returns a CheckResult.
The window (app.py) only displays these results.

Every result has:
  - summary : one plain-language sentence anyone can understand
  - fix     : step-by-step hints to solve the problem (only for warnings/issues)
  - actions : buttons that open the right Windows tool, e.g. Device Manager
  - details : technical info, hidden behind "Show details" in the window

Tip: run this file on its own (py checks.py) to see the results as plain text.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote_plus

from powershell import as_list, run_powershell

# Possible statuses for a check.
OK = "ok"      # all good
WARN = "warn"  # worth keeping an eye on
BAD = "bad"    # something is wrong
INFO = "info"  # just information, or the check couldn't run


@dataclass
class CheckResult:
    title: str
    status: str
    summary: str
    fix: list[str] = field(default_factory=list)
    actions: list[tuple] = field(default_factory=list)   # (button text, what to open)
    details: list[str] = field(default_factory=list)


# Buttons that open Windows tools. The second item is what gets opened:
# a text is opened like double-clicking it, a list is run as a program + arguments.
DEVICE_MANAGER = ("Open Device Manager", "devmgmt.msc")
STORAGE_SETTINGS = ("Open Storage settings", "ms-settings:storagesense")
TASK_MANAGER = ("Open Task Manager", "taskmgr.exe")
WINDOWS_UPDATE = ("Open Windows Update", "ms-settings:windowsupdate")
WINDOWS_SECURITY = ("Open Windows Security", "windowsdefender:")
STARTUP_APPS = ("Open Startup apps", "ms-settings:startupapps")
RELIABILITY = ("Open Reliability history", ["perfmon.exe", "/rel"])
EVENT_VIEWER = ("Open Event Viewer", "eventvwr.msc")
MEMORY_TEST = ("Open Memory Diagnostic", "mdsched.exe")

# How long without new errors before we treat a problem as "probably stopped".
QUIET_HOURS = 3


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def days_since(date_text: str) -> int:
    return (datetime.now() - datetime.strptime(date_text, "%Y-%m-%d")).days


def hours_since(time_text: str) -> float:
    return (datetime.now() - datetime.strptime(time_text, "%Y-%m-%d %H:%M")).total_seconds() / 3600


def short_time(time_text: str) -> str:
    """'2026-11-26 12:07' -> '12:07' if it's today, otherwise '24 Nov 12:07'."""
    moment = datetime.strptime(time_text, "%Y-%m-%d %H:%M")
    return f"{moment:%H:%M}" if moment.date() == datetime.now().date() else f"{moment:%d %b %H:%M}"


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def gpu_software(info: dict) -> str:
    """The name of the graphics control app for this GPU brand."""
    name = info.get("gpu", "").lower()
    if any(word in name for word in ("nvidia", "geforce", "rtx", "gtx")):
        return "the NVIDIA App"
    if any(word in name for word in ("amd", "radeon")):
        return "AMD Software: Adrenalin Edition"
    if "intel" in name:
        return "Intel Graphics Software"
    return "your graphics software"


def bios_flash_tool(info: dict) -> str:
    """The name of the built-in BIOS update tool for this motherboard brand."""
    board = info.get("board", "").lower()
    for brand, tool in (("gigabyte", "Q-Flash"), ("asus", "EZ Flash"),
                        ("micro-star", "M-Flash"), ("msi", "M-Flash"), ("asrock", "Instant Flash")):
        if brand in board:
            return f"the BIOS's built-in {tool} tool"
    return "the BIOS's built-in update tool"


# --------------------------------------------------------------------------
# System info (read once, used by several checks)
# --------------------------------------------------------------------------

def get_system_info() -> dict:
    return run_powershell(r"""
$os    = Get-CimInstance Win32_OperatingSystem
$gpu   = Get-CimInstance Win32_VideoController | Where-Object Name -notmatch 'Microsoft|Virtual|Parsec' | Select-Object -First 1
$cpu   = Get-CimInstance Win32_Processor | Select-Object -First 1
$bios  = Get-CimInstance Win32_BIOS
$board = Get-CimInstance Win32_BaseBoard
[pscustomobject]@{
    totalGB       = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
    freeGB        = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
    uptimeHours   = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1)
    gpu           = [string]$gpu.Name
    gpuDriver     = [string]$gpu.DriverVersion
    gpuDriverDate = $(if ($gpu.DriverDate) { $gpu.DriverDate.ToString('yyyy-MM-dd') } else { '' })
    cpu           = ([string]$cpu.Name).Trim()
    board         = "$($board.Manufacturer) $($board.Product)"
    boardModel    = [string]$board.Product
    bios          = [string]$bios.SMBIOSBIOSVersion
    biosDate      = $(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('yyyy-MM-dd') } else { '' })
} | ConvertTo-Json -Compress
""")


# --------------------------------------------------------------------------
# Stability checks
# --------------------------------------------------------------------------

def check_unexpected_restarts(info: dict) -> CheckResult:
    """Kernel-Power 41 = the PC restarted without shutting down properly."""
    times = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-Kernel-Power'; Id=41; StartTime=(Get-Date).AddDays(-7)} -ErrorAction SilentlyContinue
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object { $_.TimeCreated.ToString('yyyy-MM-dd HH:mm') })
"""))
    title = "Unexpected restarts"
    if not times:
        return CheckResult(title, OK, "Your PC hasn't frozen or lost power in the last 7 days.")
    count = len(times)
    board = info.get("boardModel") or "motherboard"
    return CheckResult(
        title, WARN if count <= 2 else BAD,
        f"Your PC froze or lost power and had to be restarted {plural(count, 'time')} in the last 7 days.",
        fix=[
            "Save your work often until this is solved.",
            f"Update the BIOS for your {board} from the manufacturer's support website.",
            "If it keeps happening, turn off EXPO/XMP (memory overclocking) in the BIOS "
            "to test whether your RAM is the cause.",
            "Make sure the graphics card is powered by two separate cables from the power supply.",
        ],
        actions=[RELIABILITY],
        details=[f"Kernel-Power event 41 at {t}" for t in times[:10]],
    )


def check_blue_screens() -> CheckResult:
    """BugCheck events = blue screens (BSOD)."""
    crashes = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'; Id=1001; StartTime=(Get-Date).AddDays(-30)} -ErrorAction SilentlyContinue
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object {
    [pscustomobject]@{
        time = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm')
        code = $(if ($_.Message -match '0x[0-9a-fA-F]{8}') { $matches[0] } else { 'unknown' })
    }
})
"""))
    title = "Blue screens"
    if not crashes:
        return CheckResult(title, OK, "No blue-screen crashes in the last 30 days.")
    return CheckResult(
        title, WARN if len(crashes) == 1 else BAD,
        f"Windows crashed with a blue screen {plural(len(crashes), 'time')} in the last 30 days.",
        fix=[
            "Open 'Show details' and note the stop code.",
            "Search that code online together with your graphics card and processor model.",
            "Install the latest graphics and chipset drivers.",
            "Run Windows Update.",
        ],
        actions=[RELIABILITY, WINDOWS_UPDATE],
        details=[f"{c['time']}  —  stop code {c['code']}" for c in crashes[:10]],
    )


def check_hardware_errors() -> CheckResult:
    """WHEA = errors reported by the processor, memory or PCIe hardware itself."""
    events = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WHEA-Logger'; StartTime=(Get-Date).AddDays(-30)} -ErrorAction SilentlyContinue
ConvertTo-Json -Compress -InputObject @($ev | Select-Object -First 50 | ForEach-Object {
    [pscustomobject]@{
        time  = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm')
        id    = $_.Id
        level = [int]$_.Level
        text  = ((([string]$_.Message) -split "`n")[0]).Trim()
    }
})
"""))
    title = "Hardware errors"
    if not events:
        return CheckResult(title, OK, "Your processor, memory and expansion cards report no errors (last 30 days).")
    serious = [e for e in events if e["level"] <= 2]
    return CheckResult(
        title, BAD if serious else WARN,
        f"Your hardware reported {plural(len(events), 'error')} in the last 30 days"
        + (", including serious ones." if serious else " (corrected automatically, but a sign of instability)."),
        fix=[
            "Reset any CPU, memory (EXPO/XMP) or graphics overclock to default.",
            "Update the BIOS.",
            "If the details mention PCI Express, turn off and unplug the PC, then reseat the graphics card firmly.",
            "If errors continue, test your RAM with Windows Memory Diagnostic.",
        ],
        actions=[MEMORY_TEST, EVENT_VIEWER],
        details=[f"{e['time']}  —  WHEA {e['id']}  —  {e['text'][:110]}" for e in events[:10]],
    )


GPU_CODE_NAMES = {
    "141": "GPU stopped responding and was reset",
    "117": "display driver timed out and was restarted",
}


def check_gpu_hangs(info: dict) -> CheckResult:
    """LiveKernelEvent reports = the graphics driver got stuck and recovered."""
    reports = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Windows Error Reporting'; StartTime=(Get-Date).AddHours(-24)} -ErrorAction SilentlyContinue |
      Where-Object { $_.Message -match 'LiveKernelEvent' }
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object {
    [pscustomobject]@{
        # When Windows logged the report (it sometimes sends old reports in a batch later)
        logged = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm')
        # When the hang really happened - taken from the dump file name, e.g. WATCHDOG-20261126-1203.dmp
        time   = $(if ($_.Message -match '-(\d{8})-(\d{4})\.dmp') {
                     [datetime]::ParseExact($matches[1] + $matches[2], 'yyyyMMddHHmm', $null).ToString('yyyy-MM-dd HH:mm')
                 } else { $null })
        code   = $(if ($_.Message -match 'P1:\s*(\S+)') { $matches[1] } else { '?' })
    }
})
"""))
    title = "Graphics driver"
    # Skip reports whose real hang time is older than 24 hours (sent late in a batch).
    reports = [r for r in reports if not r["time"] or hours_since(r["time"]) <= 24]
    if not reports:
        return CheckResult(title, OK, "The graphics driver has been running smoothly for the last 24 hours.")

    count = len(reports)
    real_times = [r["time"] for r in reports if r["time"]]
    # Prefer the real hang time; fall back to the logged time if no report has one.
    last = max(real_times) if real_times else max(r["logged"] for r in reports)
    quiet_for = hours_since(last)
    details = [f"Last hang: {last}"]
    for code, n in Counter(r["code"] for r in reports).most_common():
        meaning = GPU_CODE_NAMES.get(code.lower(), "graphics diagnostic report")
        details.append(f"{n}×  LiveKernelEvent {code}  —  {meaning}")

    if quiet_for >= QUIET_HOURS:
        return CheckResult(
            title, WARN,
            f"The graphics driver got stuck {plural(count, 'time')} earlier, but not in the last "
            f"{quiet_for:.0f} hours, so the problem may already be fixed.",
            fix=[
                "If you fixed something recently, no action is needed. This card turns green within 24 hours.",
                "If your screen starts freezing again, scan again and check the 'Device errors' card.",
            ],
            details=details,
        )
    return CheckResult(
        title, WARN if count < 10 else BAD,
        f"The graphics driver got stuck {plural(count, 'time')} in the last 24 hours "
        f"(most recently at {short_time(last)}). This causes freezes and black screens.",
        fix=[
            "Check the 'Device errors' card first. A different faulty device can make the graphics card look stuck.",
            f"Open {gpu_software(info)} and reset any overclock or undervolt to default.",
            f"Reinstall the latest graphics driver using {gpu_software(info)}.",
        ],
        actions=[RELIABILITY],
        details=details,
    )


# Event sources that log lots of harmless warnings - we skip these.
HARMLESS_SOURCES = {"Microsoft-Windows-DistributedCOM"}


def check_device_errors() -> CheckResult:
    """Finds drivers spamming errors - this is how we found the network adapter bug."""
    groups = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2,3; StartTime=(Get-Date).AddHours(-24)} -ErrorAction SilentlyContinue
$top = $ev | Group-Object ProviderName | Sort-Object Count -Descending | Select-Object -First 8
ConvertTo-Json -Compress -InputObject @($top | ForEach-Object {
    [pscustomobject]@{
        source = $_.Name
        count  = $_.Count
        last   = $_.Group[0].TimeCreated.ToString('yyyy-MM-dd HH:mm')
        sample = ((([string]$_.Group[0].Message) -split "`n")[0]).Trim()
    }
})
"""))
    groups = [g for g in groups if g["source"] not in HARMLESS_SOURCES][:5]
    title = "Device errors"
    details = [f"{g['count']}×  {g['source']}  (last {short_time(g['last'])})  —  {g['sample'][:100]}"
               for g in groups]

    if not groups or groups[0]["count"] < 50:
        return CheckResult(title, OK, "None of your devices are reporting repeated errors.", details=details)

    worst = groups[0]
    quiet_for = hours_since(worst["last"])
    fix = [
        "Open Device Manager.",
        "Find the device named in 'Show details' (it may have a yellow warning sign).",
        "Update its driver from the manufacturer's website.",
        "If you don't use the device (for example an unplugged network port), "
        "right-click it → Disable device.",
    ]
    if quiet_for >= QUIET_HOURS:
        return CheckResult(
            title, WARN,
            f"A device reported {worst['count']} errors earlier, but none in the last "
            f"{quiet_for:.0f} hours, so it may already be fixed.",
            fix=["If you fixed or disabled a device recently, no action is needed. "
                 "This card turns green within 24 hours."],
            actions=[DEVICE_MANAGER],
            details=details,
        )
    return CheckResult(
        title, BAD if worst["count"] >= 200 else WARN,
        f"A device is reporting errors over and over ({worst['count']} in 24 hours). "
        "This can cause stutters and audio glitches.",
        fix=fix, actions=[DEVICE_MANAGER], details=details,
    )


# Device Manager error codes, in plain words.
DEVICE_CODES = {
    1: "isn't set up correctly", 3: "has a broken driver", 10: "can't start",
    12: "doesn't have enough resources", 14: "needs a restart", 18: "needs its driver reinstalled",
    19: "has broken settings", 28: "has no driver installed", 31: "isn't working properly",
    39: "has a missing or damaged driver", 43: "was stopped because it reported problems",
    52: "has an unsigned driver",
}


def check_problem_devices() -> CheckResult:
    """Devices with a yellow warning sign in Device Manager."""
    devices = as_list(run_powershell(r"""
$devs = Get-CimInstance Win32_PnPEntity -Filter "ConfigManagerErrorCode <> 0" -ErrorAction SilentlyContinue
ConvertTo-Json -Compress -InputObject @($devs | ForEach-Object {
    [pscustomobject]@{ name = [string]$_.Name; code = [int]$_.ConfigManagerErrorCode }
})
"""))
    devices = [d for d in devices if d["code"] != 45]          # 45 = unplugged, that's fine
    disabled = [d for d in devices if d["code"] == 22]         # 22 = turned off on purpose
    broken = [d for d in devices if d["code"] != 22]
    title = "Problem devices"
    details = [f"{d['name']}  —  {DEVICE_CODES.get(d['code'], 'has a problem')} (code {d['code']})" for d in broken]
    details += [f"{d['name']}  —  disabled (code 22)" for d in disabled]

    if not broken:
        summary = "All your devices are working."
        if disabled:
            summary += f" {plural(len(disabled), 'device')} turned off on purpose."
        return CheckResult(title, OK, summary, details=details)
    first = broken[0]
    return CheckResult(
        title, BAD,
        f"{plural(len(broken), 'device')} {'is' if len(broken) == 1 else 'are'} not working. "
        f"For example, '{first['name']}' {DEVICE_CODES.get(first['code'], 'has a problem')}.",
        fix=[
            "Open Device Manager and find the device with a yellow warning sign.",
            "Right-click it → Update driver, or install the driver from the manufacturer's website.",
            "If that doesn't help, right-click → Uninstall device, then restart the PC so Windows reinstalls it.",
        ],
        actions=[DEVICE_MANAGER],
        details=details,
    )


def check_app_crashes() -> CheckResult:
    """Programs that crashed or stopped responding in the last 7 days."""
    events = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1002; StartTime=(Get-Date).AddDays(-7)} -ErrorAction SilentlyContinue |
      Where-Object { $_.ProviderName -in 'Application Error', 'Application Hang' }
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object {
    [pscustomobject]@{ app = [string]$_.Properties[0].Value; kind = $(if ($_.Id -eq 1000) { 'crash' } else { 'freeze' }) }
})
"""))
    title = "App crashes"
    if not events:
        return CheckResult(title, OK, "No programs crashed in the last 7 days.")
    counts = Counter(e["app"] for e in events)
    top_app, top_count = counts.most_common(1)[0]
    details = [f"{n}×  {app}" for app, n in counts.most_common(8)]
    if top_count < 3:
        return CheckResult(title, OK,
                           f"Only {plural(len(events), 'program crash')} this week, which is normal.",
                           details=details)
    return CheckResult(
        title, WARN,
        f"'{top_app}' crashed or froze {plural(top_count, 'time')} in the last 7 days.",
        fix=[
            f"Update {top_app}, or reinstall it if updating doesn't help.",
            "If it's a game, also check the 'Graphics driver' card.",
            "Reliability history shows exactly when each crash happened.",
        ],
        actions=[RELIABILITY],
        details=details,
    )


# --------------------------------------------------------------------------
# Storage checks
# --------------------------------------------------------------------------

def check_disk_health() -> CheckResult:
    disks = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-PhysicalDisk | ForEach-Object {
    [pscustomobject]@{ name = $_.FriendlyName; health = [string]$_.HealthStatus; type = [string]$_.MediaType;
                       sizeGB = [math]::Round($_.Size / 1GB, 0) }
})
"""))
    title = "Disk health"
    details = [f"{d['name']}  ({d['type']}, {d['sizeGB']} GB)  —  {d['health']}" for d in disks]
    unhealthy = [d for d in disks if d["health"] != "Healthy"]
    if unhealthy:
        return CheckResult(
            title, BAD,
            f"{plural(len(unhealthy), 'drive')} report a hardware problem and could fail.",
            fix=[
                "Back up your important files right away (external drive or cloud).",
                "Check the drive with its manufacturer's tool (for example Kingston SSD Manager).",
                "Plan to replace the drive.",
            ],
            details=details,
        )
    return CheckResult(title, OK, f"All {len(disks)} drives are healthy.", details=details)


DISK_SOURCES = ["disk", "Ntfs", "Microsoft-Windows-Ntfs", "stornvme", "storahci", "iaStorAC", "iaStorAVC"]


def check_disk_errors() -> CheckResult:
    """Read/write errors logged by the storage drivers."""
    sources = ",".join(f"'{s}'" for s in DISK_SOURCES)
    groups = as_list(run_powershell(rf"""
$names = @({sources})
$ev = Get-WinEvent -FilterHashtable @{{LogName='System'; Level=1,2,3; StartTime=(Get-Date).AddDays(-30)}} -ErrorAction SilentlyContinue |
      Where-Object {{ $names -contains $_.ProviderName }}
ConvertTo-Json -Compress -InputObject @($ev | Group-Object ProviderName, Id | ForEach-Object {{
    [pscustomobject]@{{
        source = $_.Group[0].ProviderName
        id     = $_.Group[0].Id
        count  = $_.Count
        last   = $_.Group[0].TimeCreated.ToString('yyyy-MM-dd HH:mm')
        sample = ((([string]$_.Group[0].Message) -split "`n")[0]).Trim()
    }}
}})
"""))
    title = "Disk errors"
    if not groups:
        return CheckResult(title, OK, "No read or write errors on your drives in the last 30 days.")
    total = sum(g["count"] for g in groups)
    # disk 7 = bad block, disk 51 = paging error, Ntfs 55 = file system corruption
    serious = any((g["source"] == "disk" and g["id"] in (7, 51)) or g["id"] == 55 for g in groups)
    return CheckResult(
        title, BAD if serious else WARN,
        f"Your drives logged {plural(total, 'storage error')} in the last 30 days.",
        fix=[
            "Back up your important files.",
            "Check the drive with its manufacturer's tool.",
            "For SATA drives, check that the data and power cables are firmly connected.",
        ],
        actions=[EVENT_VIEWER],
        details=[f"{g['count']}×  {g['source']} {g['id']}  (last {short_time(g['last'])})  —  {g['sample'][:90]}"
                 for g in groups[:8]],
    )


def check_free_space() -> CheckResult:
    volumes = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.Size -gt 1GB } |
    Sort-Object DriveLetter | ForEach-Object {
    [pscustomobject]@{ letter = [string]$_.DriveLetter; sizeGB = [math]::Round($_.Size / 1GB, 0);
                       freeGB = [math]::Round($_.SizeRemaining / 1GB, 1) }
})
"""))
    title = "Storage space"
    status = OK
    fullest = None
    details = []
    for v in volumes:
        percent = v["freeGB"] / v["sizeGB"] * 100 if v["sizeGB"] else 0
        details.append(f"{v['letter']}:  {v['freeGB']} GB free of {v['sizeGB']} GB ({percent:.0f}%)")
        # Red: under 15 GB left. Yellow: under 50 GB, or under 10% of the drive.
        if v["freeGB"] < 15:
            level = BAD
        elif v["freeGB"] < 50 or percent < 10:
            level = WARN
        else:
            continue
        if status != BAD:
            status, fullest = level, (v, percent)

    if status == OK:
        return CheckResult(title, OK, "All drives have plenty of free space.", details=details)
    v, percent = fullest
    return CheckResult(
        title, status,
        f"Drive {v['letter']}: is getting full: {v['freeGB']} GB left ({percent:.0f}%).",
        fix=[
            "Open Storage settings and use 'Cleanup recommendations'.",
            "Uninstall games and programs you no longer use.",
            "Empty the Recycle Bin.",
        ],
        actions=[STORAGE_SETTINGS],
        details=details,
    )


# --------------------------------------------------------------------------
# Windows & security checks
# --------------------------------------------------------------------------

def check_windows_update() -> CheckResult:
    data = run_powershell(r"""
$hf = Get-HotFix -ErrorAction SilentlyContinue | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1
$pending = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
           (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
[pscustomobject]@{
    lastId   = [string]$hf.HotFixID
    lastDate = $(if ($hf) { $hf.InstalledOn.ToString('yyyy-MM-dd') } else { '' })
    pending  = [bool]$pending
} | ConvertTo-Json -Compress
""")
    title = "Windows Update"
    details = [f"Last installed update: {data['lastId'] or 'unknown'} on {data['lastDate'] or 'unknown date'}",
               f"Restart pending: {'yes' if data['pending'] else 'no'}"]
    age = days_since(data["lastDate"]) if data["lastDate"] else None

    if data["pending"]:
        return CheckResult(title, WARN, "Updates are installed but waiting for a restart to finish.",
                           fix=["Save your work and restart your PC."], actions=[WINDOWS_UPDATE], details=details)
    if age is not None and age > 60:
        return CheckResult(
            title, BAD if age > 120 else WARN,
            f"Windows hasn't installed an update in {age} days. You may be missing security fixes.",
            fix=["Open Windows Update and click 'Check for updates'.",
                 "If updates keep failing, run the Windows Update troubleshooter "
                 "(Settings → System → Troubleshoot)."],
            actions=[WINDOWS_UPDATE], details=details)
    when = f"{age} days ago" if age is not None else "recently"
    return CheckResult(title, OK, f"Windows is up to date (last update installed {when}).", details=details)


def check_security() -> CheckResult:
    data = run_powershell(r"""
$av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = [string]$_.displayName; state = [int]$_.productState }
})
$fw = @(Get-NetFirewallProfile -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = [string]$_.Name; enabled = ([string]$_.Enabled -eq 'True') }
})
ConvertTo-Json -Compress -Depth 3 -InputObject ([pscustomobject]@{ av = $av; fw = $fw })
""")
    title = "Antivirus & firewall"
    antiviruses = as_list(data.get("av"))
    profiles = as_list(data.get("fw"))

    # productState packs flags into a number: the middle byte says on/off,
    # the last byte says whether the virus definitions are up to date.
    def is_on(state): return ((state >> 8) & 0xFF) in (0x10, 0x11)
    def is_current(state): return (state & 0xFF) == 0x00

    active = [a for a in antiviruses if is_on(a["state"])]
    details = [f"{a['name']}  —  {'on' if is_on(a['state']) else 'off'}, "
               f"definitions {'up to date' if is_current(a['state']) else 'out of date'}" for a in antiviruses]
    details += [f"Firewall ({p['name']} networks): {'on' if p['enabled'] else 'off'}" for p in profiles]
    firewall_off = [p["name"] for p in profiles if not p["enabled"] and p["name"] in ("Private", "Public")]

    if antiviruses and not active:
        return CheckResult(title, BAD, "No antivirus is turned on. Your PC is unprotected.",
                           fix=["Open Windows Security → Virus & threat protection and turn on real-time protection."],
                           actions=[WINDOWS_SECURITY], details=details)
    if any(not is_current(a["state"]) for a in active):
        return CheckResult(title, WARN, f"{active[0]['name']} is on, but its virus definitions are out of date.",
                           fix=["Open Windows Security → Virus & threat protection → Protection updates."],
                           actions=[WINDOWS_SECURITY], details=details)
    if firewall_off:
        return CheckResult(title, WARN, f"The firewall is off for {' and '.join(firewall_off)} networks.",
                           fix=["Open Windows Security → Firewall & network protection and turn it on."],
                           actions=[WINDOWS_SECURITY], details=details)
    name = active[0]["name"] if active else "Your antivirus"
    return CheckResult(title, OK, f"Protected by {name}. Firewall is on.", details=details)


def check_startup_programs() -> CheckResult:
    names = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue |
    ForEach-Object { [string]$_.Name } | Sort-Object -Unique)
"""))
    title = "Startup programs"
    details = names[:25]
    if len(names) > 12:
        return CheckResult(
            title, WARN,
            f"{len(names)} programs are set to start with Windows. This slows down booting.",
            fix=["Open Startup apps and turn off the ones you don't need right away (launchers, updaters, chat apps).",
                 "Leave your antivirus and audio/graphics drivers on."],
            actions=[STARTUP_APPS], details=details)
    return CheckResult(title, OK, f"{plural(len(names), 'program')} start with Windows. That's a reasonable amount.",
                       actions=[STARTUP_APPS] if names else [], details=details)


# --------------------------------------------------------------------------
# Quick checks that use the system info
# --------------------------------------------------------------------------

def check_memory(info: dict) -> CheckResult:
    used = info["totalGB"] - info["freeGB"]
    percent = used / info["totalGB"] * 100
    title = "Memory usage"
    summary = f"{used:.1f} GB of {info['totalGB']} GB in use ({percent:.0f}%)."
    if percent < 80:
        return CheckResult(title, OK, summary)
    return CheckResult(
        title, BAD if percent >= 90 else WARN, summary + " Your PC may feel slow.",
        fix=["Open Task Manager and click the 'Memory' column to sort.",
             "Close programs you aren't using, especially browsers with many tabs."],
        actions=[TASK_MANAGER],
    )


def check_uptime(info: dict) -> CheckResult:
    hours = info["uptimeHours"]
    text = f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"
    if hours > 24 * 7:
        return CheckResult(
            "Uptime", WARN, f"Your PC hasn't been restarted in {text}.",
            fix=["Restart your PC (Start → Power → Restart). This clears memory and finishes pending updates."],
        )
    return CheckResult("Uptime", OK, f"Last restarted {text} ago.")


def check_bios_and_drivers(info: dict) -> CheckResult:
    title = "BIOS & drivers"
    details = [
        f"Graphics driver: {info['gpuDriver']}  ({info['gpuDriverDate']})",
        f"Motherboard: {info['board']}",
        f"BIOS: {info['bios']}  ({info['biosDate']})",
    ]
    bios_old = bool(info["biosDate"]) and days_since(info["biosDate"]) > 365
    gpu_old = bool(info["gpuDriverDate"]) and days_since(info["gpuDriverDate"]) > 180

    if not bios_old and not gpu_old:
        return CheckResult(title, OK, "Your BIOS and graphics driver are reasonably up to date.", details=details)
    problems, fix, actions = [], [], []
    if bios_old:
        years = days_since(info["biosDate"]) / 365
        problems.append(f"your BIOS is {years:.0f}+ year{'s' if years >= 2 else ''} old")
        fix += [
            f"Download the newest BIOS for the {info['boardModel']} from the manufacturer's support page. "
            "Make sure the model name matches exactly.",
            f"Install it using {bios_flash_tool(info)}.",
            "Don't turn off the PC while the BIOS is updating.",
        ]
        search = quote_plus(f"{info['board']} BIOS download")
        actions.append(("Find BIOS download", f"https://www.google.com/search?q={search}"))
    if gpu_old:
        problems.append("your graphics driver is over 6 months old")
        fix.append(f"Update the graphics driver using {gpu_software(info)}.")
    sentence = " and ".join(problems)
    summary = sentence[0].upper() + sentence[1:] + ". Updates often fix crashes and freezes."
    return CheckResult(title, WARN, summary, fix=fix, actions=actions, details=details)


# --------------------------------------------------------------------------
# Run everything
# --------------------------------------------------------------------------

def run_all_checks(on_progress=None) -> list[CheckResult]:
    """Run every check (several at once, to be quick).

    on_progress(done, total, text) is called each time a check finishes.
    Results come back in the order of the list below.
    """
    try:
        info = get_system_info()
    except Exception:
        info = {}       # checks that need it will show "couldn't run" instead of crashing
    checks = [
        ("Unexpected restarts", lambda: check_unexpected_restarts(info)),
        ("Blue screens", check_blue_screens),
        ("Hardware errors", check_hardware_errors),
        ("Graphics driver", lambda: check_gpu_hangs(info)),
        ("Device errors", check_device_errors),
        ("Problem devices", check_problem_devices),
        ("Disk health", check_disk_health),
        ("Disk errors", check_disk_errors),
        ("Storage space", check_free_space),
        ("App crashes", check_app_crashes),
        ("Windows Update", check_windows_update),
        ("Antivirus & firewall", check_security),
        ("Startup programs", check_startup_programs),
        ("Memory usage", lambda: check_memory(info)),
        ("Uptime", lambda: check_uptime(info)),
        ("BIOS & drivers", lambda: check_bios_and_drivers(info)),
    ]

    def safe_run(name, check):
        try:
            return check()
        except Exception as error:      # one broken check shouldn't stop the rest
            return CheckResult(name, INFO, "This check couldn't run.", details=[str(error)])

    results = [None] * len(checks)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(safe_run, name, check): i for i, (name, check) in enumerate(checks)}
        for done, future in enumerate(as_completed(futures), start=1):
            i = futures[future]
            results[i] = future.result()
            if on_progress:
                on_progress(done, len(checks), f"Checked {checks[i][0].lower()}  ({done} of {len(checks)})")
    return results


if __name__ == "__main__":
    for r in run_all_checks(lambda d, t, text: print(text)):
        print(f"\n[{r.status.upper()}] {r.title}: {r.summary}")
        for i, step in enumerate(r.fix, 1):
            print(f"   {i}. {step}")
        for label, _ in r.actions:
            print(f"   [button] {label}")
        for line in r.details:
            print("   ·", line)
