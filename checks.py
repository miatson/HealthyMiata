"""
checks.py - the "brain" of HealthyMiata.

Each check function asks Windows for some information (with run_powershell),
decides how healthy that part of the PC is, and returns a CheckResult.
The window only displays these results.

Every result has:
  - summary : one plain-language sentence anyone can understand
  - fix     : step-by-step hints to solve the problem (only for warnings/issues)
  - actions : buttons that open the right Windows tool, e.g. Device Manager
  - details : technical info, hidden behind "Show details" in the window

All texts come from i18n.py, so they appear in the language the user chose.
Tip: run this file on its own (py checks.py) to see the results as plain text.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote_plus

from i18n import t, tn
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
    key: str = ""                                         # which check this is (set by run_all_checks)
    extra: dict = field(default_factory=dict)             # facts the Diagnosis uses (see diagnosis.py)


# What each button opens: a text is opened like double-clicking it,
# a list is run as a program + arguments.
ACTION_TARGETS = {
    "device_manager": "devmgmt.msc",
    "storage": "ms-settings:storagesense",
    "task_manager": "taskmgr.exe",
    "windows_update": "ms-settings:windowsupdate",
    "security": "windowsdefender:",
    "startup": "ms-settings:startupapps",
    "reliability": ["perfmon.exe", "/rel"],
    "event_viewer": "eventvwr.msc",
    "memory_test": "mdsched.exe",
}


def action(name):
    """A button: (translated text, what it opens)."""
    return (t("act_" + name), ACTION_TARGETS[name])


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
    """'2026-11-26 12:07' -> '12:07' if it's today, otherwise '24.11 12:07'."""
    moment = datetime.strptime(time_text, "%Y-%m-%d %H:%M")
    return f"{moment:%H:%M}" if moment.date() == datetime.now().date() else f"{moment:%d.%m %H:%M}"


def gpu_software(info: dict) -> str:
    """The name of the graphics control app for this GPU brand."""
    name = info.get("gpu", "").lower()
    if any(word in name for word in ("nvidia", "geforce", "rtx", "gtx")):
        return "NVIDIA App"
    if any(word in name for word in ("amd", "radeon")):
        return "AMD Software: Adrenalin Edition"
    if "intel" in name:
        return "Intel Graphics Software"
    return t("gpu_software_fallback")


def bios_flash_tool(info: dict) -> str:
    """The name of the built-in BIOS update tool for this motherboard brand."""
    board = info.get("board", "").lower()
    for brand, tool in (("gigabyte", "Q-Flash"), ("asus", "EZ Flash"),
                        ("micro-star", "M-Flash"), ("msi", "M-Flash"), ("asrock", "Instant Flash")):
        if brand in board:
            return t("bios_tool", tool=tool)
    return t("bios_tool_generic")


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
    title = t("t_restarts")
    if not times:
        return CheckResult(title, OK, t("restarts_ok"))
    count = len(times)
    board = info.get("boardModel") or t("board_fallback")
    return CheckResult(
        title, WARN if count <= 2 else BAD, tn("restarts_bad", count),
        fix=[t("fix_save_work"), t("fix_update_bios_board", board=board), t("fix_expo"), t("fix_psu_cables")],
        actions=[action("reliability")],
        details=[t("restarts_detail", time=x) for x in times[:10]],
        extra={"count": count},
    )


def check_blue_screens() -> CheckResult:
    """BugCheck events = blue screens (BSOD)."""
    crashes = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'; Id=1001; StartTime=(Get-Date).AddDays(-30)} -ErrorAction SilentlyContinue
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object {
    [pscustomobject]@{
        time = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm')
        code = $(if ($_.Message -match '0x[0-9a-fA-F]{8}') { $matches[0] } else { '?' })
    }
})
"""))
    title = t("t_bsod")
    if not crashes:
        return CheckResult(title, OK, t("bsod_ok"))
    return CheckResult(
        title, WARN if len(crashes) == 1 else BAD, tn("bsod_bad", len(crashes)),
        fix=[t("fix_note_code"), t("fix_search_code"), t("fix_drivers"), t("fix_run_update")],
        actions=[action("reliability"), action("windows_update")],
        details=[t("bsod_detail", time=c["time"], code=c["code"]) for c in crashes[:10]],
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
    title = t("t_hardware")
    if not events:
        return CheckResult(title, OK, t("hw_ok"))
    serious = [e for e in events if e["level"] <= 2]
    return CheckResult(
        title, BAD if serious else WARN,
        tn("hw_bad", len(events)) + (t("hw_serious") if serious else t("hw_corrected")),
        fix=[t("fix_reset_oc"), t("fix_update_bios"), t("fix_reseat_gpu"), t("fix_test_ram")],
        actions=[action("memory_test"), action("event_viewer")],
        details=[f"{e['time']}  —  WHEA {e['id']}  —  {e['text'][:110]}" for e in events[:10]],
    )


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
    title = t("t_gpu")
    # Skip reports whose real hang time is older than 24 hours (sent late in a batch).
    reports = [r for r in reports if not r["time"] or hours_since(r["time"]) <= 24]
    if not reports:
        return CheckResult(title, OK, t("gpu_ok"))

    count = len(reports)
    real_times = [r["time"] for r in reports if r["time"]]
    # Prefer the real hang time; fall back to the logged time if no report has one.
    last = max(real_times) if real_times else max(r["logged"] for r in reports)
    quiet_for = hours_since(last)
    details = [t("gpu_last", time=last)]
    for code, n in Counter(r["code"] for r in reports).most_common():
        meaning = t("gpu_" + code.lower()) if code.lower() in ("141", "117") else t("gpu_other")
        details.append(f"{n}×  LiveKernelEvent {code}  —  {meaning}")

    if quiet_for >= QUIET_HOURS:
        return CheckResult(
            title, WARN, tn("gpu_quiet", count, hours=f"{quiet_for:.0f}"),
            fix=[t("fix_quiet_gpu"), t("fix_freezing_again")],
            details=details, extra={"quiet": True},
        )
    software = gpu_software(info)
    return CheckResult(
        title, WARN if count < 10 else BAD, tn("gpu_bad", count, time=short_time(last)),
        fix=[t("fix_check_device_errors"), t("fix_reset_gpu_oc", software=software),
             t("fix_reinstall_gpu", software=software)],
        actions=[action("reliability")],
        details=details, extra={"quiet": False, "software": software},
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
    title = t("t_device_errors")
    details = [t("dev_detail", count=g["count"], source=g["source"], last=t("last"), time=short_time(g["last"]),
                 sample=g["sample"][:100]) for g in groups]

    if not groups or groups[0]["count"] < 50:
        return CheckResult(title, OK, t("dev_ok"), details=details)

    worst = groups[0]
    quiet_for = hours_since(worst["last"])
    if quiet_for >= QUIET_HOURS:
        return CheckResult(
            title, WARN, tn("dev_quiet", worst["count"], hours=f"{quiet_for:.0f}"),
            fix=[t("fix_quiet_device")], actions=[action("device_manager")], details=details,
            extra={"quiet": True},
        )
    return CheckResult(
        title, BAD if worst["count"] >= 200 else WARN, t("dev_bad", count=worst["count"]),
        fix=[t("fix_open_devmgr"), t("fix_find_device"), t("fix_update_driver"), t("fix_disable_device")],
        actions=[action("device_manager")], details=details,
        extra={"quiet": False, "source": worst["sample"][:70] or worst["source"]},
    )


def device_problem(code):
    """A Device Manager error code in plain words."""
    known = {1, 3, 10, 12, 14, 18, 19, 28, 31, 39, 43, 52}
    return t(f"code_{code}") if code in known else t("code_other")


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
    title = t("t_problem_devices")
    details = [t("pd_detail", name=d["name"], problem=device_problem(d["code"]), code=d["code"]) for d in broken]
    details += [t("pd_disabled", name=d["name"]) for d in disabled]

    if not broken:
        summary = t("pd_ok") + (tn("pd_ok_disabled", len(disabled)) if disabled else "")
        return CheckResult(title, OK, summary, details=details)
    first = broken[0]
    return CheckResult(
        title, BAD, tn("pd_bad", len(broken), name=first["name"], problem=device_problem(first["code"])),
        fix=[t("fix_find_yellow"), t("fix_update_driver_menu"), t("fix_uninstall_device")],
        actions=[action("device_manager")],
        details=details, extra={"name": first["name"]},
    )


def check_app_crashes() -> CheckResult:
    """Programs that crashed or stopped responding in the last 7 days."""
    events = as_list(run_powershell(r"""
$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000,1002; StartTime=(Get-Date).AddDays(-7)} -ErrorAction SilentlyContinue |
      Where-Object { $_.ProviderName -in 'Application Error', 'Application Hang' }
ConvertTo-Json -Compress -InputObject @($ev | ForEach-Object {
    [pscustomobject]@{ app = [string]$_.Properties[0].Value }
})
"""))
    title = t("t_crashes")
    if not events:
        return CheckResult(title, OK, t("crash_ok"))
    counts = Counter(e["app"] for e in events)
    top_app, top_count = counts.most_common(1)[0]
    details = [f"{n}×  {app}" for app, n in counts.most_common(8)]
    if top_count < 3:
        return CheckResult(title, OK, tn("crash_few", len(events)), details=details)
    return CheckResult(
        title, WARN, tn("crash_bad", top_count, app=top_app),
        fix=[t("fix_update_app", app=top_app), t("fix_game_gpu"), t("fix_reliability")],
        actions=[action("reliability")],
        details=details, extra={"app": top_app},
    )


# --------------------------------------------------------------------------
# Storage checks
# --------------------------------------------------------------------------

def disk_health_word(health):
    return t("health_" + health) if health in ("Healthy", "Warning", "Unhealthy") else health


def check_disk_health() -> CheckResult:
    disks = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-PhysicalDisk | ForEach-Object {
    [pscustomobject]@{ name = $_.FriendlyName; health = [string]$_.HealthStatus; type = [string]$_.MediaType;
                       sizeGB = [math]::Round($_.Size / 1GB, 0) }
})
"""))
    title = t("t_disk_health")
    details = [t("disk_detail", name=d["name"], type=d["type"], size=d["sizeGB"], health=disk_health_word(d["health"]))
               for d in disks]
    unhealthy = [d for d in disks if d["health"] != "Healthy"]
    if unhealthy:
        return CheckResult(
            title, BAD, tn("disk_bad", len(unhealthy)),
            fix=[t("fix_backup_now"), t("fix_disk_tool_example"), t("fix_replace_disk")],
            details=details,
        )
    return CheckResult(title, OK, tn("disk_ok", len(disks)), details=details)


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
    title = t("t_disk_errors")
    if not groups:
        return CheckResult(title, OK, t("derr_ok"))
    total = sum(g["count"] for g in groups)
    # disk 7 = bad block, disk 51 = paging error, Ntfs 55 = file system corruption
    serious = any((g["source"] == "disk" and g["id"] in (7, 51)) or g["id"] == 55 for g in groups)
    return CheckResult(
        title, BAD if serious else WARN, tn("derr_bad", total),
        fix=[t("fix_backup"), t("fix_disk_tool"), t("fix_sata_cables")],
        actions=[action("event_viewer")],
        details=[t("derr_detail", count=g["count"], source=g["source"], id=g["id"], last=t("last"),
                   time=short_time(g["last"]), sample=g["sample"][:90]) for g in groups[:8]],
    )


def check_free_space() -> CheckResult:
    volumes = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.Size -gt 1GB } |
    Sort-Object DriveLetter | ForEach-Object {
    [pscustomobject]@{ letter = [string]$_.DriveLetter; sizeGB = [math]::Round($_.Size / 1GB, 0);
                       freeGB = [math]::Round($_.SizeRemaining / 1GB, 1) }
})
"""))
    title = t("t_storage")
    status = OK
    fullest = None
    details = []
    for v in volumes:
        percent = v["freeGB"] / v["sizeGB"] * 100 if v["sizeGB"] else 0
        details.append(t("space_detail", letter=v["letter"], free=v["freeGB"], size=v["sizeGB"],
                         percent=f"{percent:.0f}"))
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
        return CheckResult(title, OK, t("space_ok"), details=details)
    v, percent = fullest
    return CheckResult(
        title, status, t("space_bad", letter=v["letter"], free=v["freeGB"], percent=f"{percent:.0f}"),
        fix=[t("fix_storage_cleanup"), t("fix_uninstall_unused"), t("fix_recycle_bin")],
        actions=[action("storage")],
        details=details, extra={"letter": v["letter"]},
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
    title = t("t_update")
    details = [t("upd_last", id=data["lastId"] or t("unknown"), date=data["lastDate"] or t("unknown")),
               t("upd_pending_detail", answer=t("yes") if data["pending"] else t("no"))]
    age = days_since(data["lastDate"]) if data["lastDate"] else None

    if data["pending"]:
        return CheckResult(title, WARN, t("upd_pending"), fix=[t("fix_restart_save")],
                           actions=[action("windows_update")], details=details, extra={"problem": "pending"})
    if age is not None and age > 60:
        return CheckResult(title, BAD if age > 120 else WARN, t("upd_old", days=age),
                           fix=[t("fix_check_updates"), t("fix_update_troubleshooter")],
                           actions=[action("windows_update")], details=details, extra={"problem": "old"})
    when = tn("days_ago", age) if age is not None else t("recently")
    return CheckResult(title, OK, t("upd_ok", when=when), details=details)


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
    title = t("t_security")
    antiviruses = as_list(data.get("av"))
    profiles = as_list(data.get("fw"))

    # productState packs flags into a number: the middle byte says on/off,
    # the last byte says whether the virus definitions are up to date.
    def is_on(state): return ((state >> 8) & 0xFF) in (0x10, 0x11)
    def is_current(state): return (state & 0xFF) == 0x00

    def profile_name(name):
        return t("profile_" + name) if name in ("Domain", "Private", "Public") else name

    active = [a for a in antiviruses if is_on(a["state"])]
    details = [t("av_detail", name=a["name"], state=t("on") if is_on(a["state"]) else t("off"),
                 defs=t("defs_current") if is_current(a["state"]) else t("defs_old")) for a in antiviruses]
    details += [t("fw_detail", profile=profile_name(p["name"]), state=t("fw_on") if p["enabled"] else t("fw_off_state"))
                for p in profiles]
    firewall_off = [p["name"] for p in profiles if not p["enabled"] and p["name"] in ("Private", "Public")]

    if antiviruses and not active:
        return CheckResult(title, BAD, t("av_none"), fix=[t("fix_av_on")],
                           actions=[action("security")], details=details, extra={"problem": "no_av"})
    if any(not is_current(a["state"]) for a in active):
        return CheckResult(title, WARN, t("av_old", name=active[0]["name"]), fix=[t("fix_av_update")],
                           actions=[action("security")], details=details, extra={"problem": "old_defs"})
    if firewall_off:
        names = t("and").join(profile_name(n) for n in firewall_off)
        return CheckResult(title, WARN, t("fw_off", profiles=names), fix=[t("fix_fw_on")],
                           actions=[action("security")], details=details, extra={"problem": "firewall"})
    name = active[0]["name"] if active else t("av_fallback")
    return CheckResult(title, OK, t("sec_ok", name=name), details=details)


def check_startup_programs() -> CheckResult:
    names = as_list(run_powershell(r"""
ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue |
    ForEach-Object { [string]$_.Name } | Sort-Object -Unique)
"""))
    title = t("t_startup")
    details = names[:25]
    if len(names) > 12:
        return CheckResult(title, WARN, tn("startup_bad", len(names)),
                           fix=[t("fix_startup_off"), t("fix_startup_keep")],
                           actions=[action("startup")], details=details)
    return CheckResult(title, OK, tn("startup_ok", len(names)),
                       actions=[action("startup")] if names else [], details=details)


# --------------------------------------------------------------------------
# Quick checks that use the system info
# --------------------------------------------------------------------------

def check_memory(info: dict) -> CheckResult:
    used = info["totalGB"] - info["freeGB"]
    percent = used / info["totalGB"] * 100
    title = t("t_memory")
    summary = t("mem_summary", used=f"{used:.1f}", total=info["totalGB"], percent=f"{percent:.0f}")
    if percent < 80:
        return CheckResult(title, OK, summary)
    return CheckResult(title, BAD if percent >= 90 else WARN, summary + t("mem_slow"),
                       fix=[t("fix_task_manager"), t("fix_close_programs")], actions=[action("task_manager")])


def check_uptime(info: dict) -> CheckResult:
    hours = info["uptimeHours"]
    title = t("t_uptime")
    if hours > 24 * 7:
        return CheckResult(title, WARN, t("uptime_bad", days=round(hours / 24)), fix=[t("fix_restart")])
    if hours < 48:
        return CheckResult(title, OK, tn("uptime_hours", round(hours)))
    return CheckResult(title, OK, tn("uptime_days", round(hours / 24)))


def check_bios_and_drivers(info: dict) -> CheckResult:
    title = t("t_bios")
    details = [
        t("bios_gpu_detail", version=info["gpuDriver"], date=info["gpuDriverDate"]),
        t("bios_board_detail", board=info["board"]),
        t("bios_detail", version=info["bios"], date=info["biosDate"]),
    ]
    bios_old = bool(info["biosDate"]) and days_since(info["biosDate"]) > 365
    gpu_old = bool(info["gpuDriverDate"]) and days_since(info["gpuDriverDate"]) > 180

    if not bios_old and not gpu_old:
        return CheckResult(title, OK, t("bios_ok"), details=details)
    problems, fix, actions = [], [], []
    if bios_old:
        problems.append(tn("bios_old", days_since(info["biosDate"]) // 365))
        fix += [t("fix_bios_download", model=info["boardModel"]), t("fix_bios_install", tool=bios_flash_tool(info)),
                t("fix_bios_power")]
        search = quote_plus(f"{info['board']} BIOS download")
        actions.append((t("act_bios_search"), f"https://www.google.com/search?q={search}"))
    if gpu_old:
        problems.append(t("gpu_driver_old"))
        fix.append(t("fix_gpu_driver_update", software=gpu_software(info)))
    sentence = t("and").join(problems)
    summary = sentence[0].upper() + sentence[1:] + t("bios_suffix")
    return CheckResult(title, WARN, summary, fix=fix, actions=actions, details=details,
                       extra={"bios_old": bios_old, "gpu_old": gpu_old, "board": info["boardModel"]})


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
        ("t_restarts", lambda: check_unexpected_restarts(info)),
        ("t_bsod", check_blue_screens),
        ("t_hardware", check_hardware_errors),
        ("t_gpu", lambda: check_gpu_hangs(info)),
        ("t_device_errors", check_device_errors),
        ("t_problem_devices", check_problem_devices),
        ("t_disk_health", check_disk_health),
        ("t_disk_errors", check_disk_errors),
        ("t_storage", check_free_space),
        ("t_crashes", check_app_crashes),
        ("t_update", check_windows_update),
        ("t_security", check_security),
        ("t_startup", check_startup_programs),
        ("t_memory", lambda: check_memory(info)),
        ("t_uptime", lambda: check_uptime(info)),
        ("t_bios", lambda: check_bios_and_drivers(info)),
    ]

    def safe_run(title_key, check):
        try:
            result = check()
        except Exception as error:      # one broken check shouldn't stop the rest
            result = CheckResult(t(title_key), INFO, t("check_failed"), details=[str(error)])
        result.key = title_key          # e.g. "t_gpu" - lets the Diagnosis know which check this is
        return result

    results = [None] * len(checks)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(safe_run, key, check): i for i, (key, check) in enumerate(checks)}
        for done, future in enumerate(as_completed(futures), start=1):
            i = futures[future]
            results[i] = future.result()
            if on_progress:
                on_progress(done, len(checks), t("checked", name=t(checks[i][0]), done=done, total=len(checks)))
    return results


if __name__ == "__main__":
    import sys
    from i18n import set_language
    set_language(sys.argv[1] if len(sys.argv) > 1 else "en")
    for r in run_all_checks(lambda d, total, text: print(text)):
        print(f"\n[{r.status.upper()}] {r.title}: {r.summary}")
        for i, step in enumerate(r.fix, 1):
            print(f"   {i}. {step}")
        for label, _ in r.actions:
            print(f"   [button] {label}")
        for line in r.details:
            print("   ·", line)
