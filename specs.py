"""
specs.py - collects the PC's specs for the "System" tab.

collect_specs() returns:
  {
    "overview": [ (title, main value, small detail), ... ]   # the "At a glance" tiles
    "sections": [ (section title, [ (label, value), ... ]), ... ],
    "summary":  [ (label, value), ... ]   # a short version used in the copied report
  }
A row whose value is None is a small sub-heading (e.g. one RAM stick or one disk).

All labels come from i18n.py (English / Polish). Values that come straight from
Windows (model names, driver versions, ...) are shown as they are.
Things like IP and MAC addresses are left out on purpose, so the copied
specs are safe to paste on a forum when asking for help.
"""

import re

from i18n import t, tn
from powershell import as_list, run_powershell

SPECS_SCRIPT = r"""
function Get-WmiText($codes) {
    if ($codes) { (($codes | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '').Trim() } else { '' }
}
function Format-Date($date) { if ($date) { $date.ToString('yyyy-MM-dd') } else { '' } }

$cs    = Get-CimInstance Win32_ComputerSystem
$os    = Get-CimInstance Win32_OperatingSystem
$cv    = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$cpu   = Get-CimInstance Win32_Processor | Select-Object -First 1
$board = Get-CimInstance Win32_BaseBoard
$bios  = Get-CimInstance Win32_BIOS
$slots = (Get-CimInstance Win32_PhysicalMemoryArray | Measure-Object -Property MemoryDevices -Sum).Sum

# Graphics memory: Windows only reports it correctly in the registry.
$vram = @{}
Get-ChildItem 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' -ErrorAction SilentlyContinue | ForEach-Object {
    $p = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
    if ($p -and $p.'HardwareInformation.qwMemorySize') {
        $vram[[string]$p.DriverDesc] = [math]::Round($p.'HardwareInformation.qwMemorySize' / 1GB, 0)
    }
}
$secureBoot = try { [int](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' -ErrorAction Stop).UEFISecureBootEnabled } catch { -1 }
# powercfg prints in the old "OEM" text encoding, so switch to it just for this call.
$powerPlan = try {
    [Console]::OutputEncoding = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
    $line = powercfg /getactivescheme
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    if ("$line" -match '\((.+)\)\s*$') { $matches[1] } else { '' }
} catch { '' }

# Monitor names: the detailed list needs admin rights, so fall back to Device Manager names.
$monitors = @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = (Get-WmiText $_.UserFriendlyName); maker = (Get-WmiText $_.ManufacturerName); year = $_.YearOfManufacture; disabled = $false }
})
if (-not $monitors) {
    $monitors = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Monitor'" -ErrorAction SilentlyContinue | ForEach-Object {
        $n = [string]$_.Name
        [pscustomobject]@{
            name     = $(if ($n -match '\((.+)\)') { $matches[1] } else { $n }); maker = ''; year = $null
            disabled = ($_.ConfigManagerErrorCode -eq 22)
        }
    })
}

[pscustomobject]@{
    manufacturer = [string]$cs.Manufacturer
    model        = [string]$cs.Model
    osName       = ([string]$os.Caption) -replace '^Microsoft ', ''
    osVersion    = [string]$cv.DisplayVersion
    osBuild      = "$($cv.CurrentBuild).$($cv.UBR)"
    is64         = [Environment]::Is64BitOperatingSystem
    installDate  = Format-Date $os.InstallDate
    lastBoot     = $os.LastBootUpTime.ToString('yyyy-MM-dd HH:mm')
    secureBoot   = $secureBoot
    powerPlan    = $powerPlan
    cpu = [pscustomobject]@{
        name = ([string]$cpu.Name).Trim(); cores = $cpu.NumberOfCores; threads = $cpu.NumberOfLogicalProcessors
        mhz = $cpu.MaxClockSpeed; socket = [string]$cpu.SocketDesignation
        l2 = $cpu.L2CacheSize; l3 = $cpu.L3CacheSize; virt = [bool]$cpu.VirtualizationFirmwareEnabled
    }
    gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object {
        [pscustomobject]@{
            name = [string]$_.Name; driver = [string]$_.DriverVersion; driverDate = Format-Date $_.DriverDate
            vramGB = $vram[[string]$_.Name]
            res = $(if ($_.CurrentHorizontalResolution) { "$($_.CurrentHorizontalResolution) x $($_.CurrentVerticalResolution)" } else { '' })
            hz = $_.CurrentRefreshRate
        }
    })
    ram = @(Get-CimInstance Win32_PhysicalMemory | ForEach-Object {
        [pscustomobject]@{
            slot = ("$($_.BankLabel)  ·  $($_.DeviceLocator)" -replace '^P0 ', '').Trim(' ·'); maker = [string]$_.Manufacturer; part = ([string]$_.PartNumber).Trim()
            gb = [math]::Round($_.Capacity / 1GB, 0); rated = $_.Speed; running = $_.ConfiguredClockSpeed
        }
    })
    ramSlots = $slots
    board = [pscustomobject]@{
        maker = [string]$board.Manufacturer; model = [string]$board.Product; version = [string]$board.Version
        bios = [string]$bios.SMBIOSBIOSVersion; biosDate = Format-Date $bios.ReleaseDate
    }
    disks = @(Get-PhysicalDisk | ForEach-Object {
        [pscustomobject]@{
            name = [string]$_.FriendlyName; type = [string]$_.MediaType; bus = [string]$_.BusType
            gb = [math]::Round($_.Size / 1GB, 0); health = [string]$_.HealthStatus; firmware = [string]$_.FirmwareVersion
        }
    })
    volumes = @(Get-Volume | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' -and $_.Size -gt 1GB } | Sort-Object DriveLetter | ForEach-Object {
        [pscustomobject]@{
            letter = [string]$_.DriveLetter; label = [string]$_.FileSystemLabel; fs = [string]$_.FileSystem
            gb = [math]::Round($_.Size / 1GB, 0); free = [math]::Round($_.SizeRemaining / 1GB, 1)
        }
    })
    network = @(Get-NetAdapter -ErrorAction SilentlyContinue | Sort-Object Status -Descending | ForEach-Object {
        [pscustomobject]@{
            name = [string]$_.Name; desc = [string]$_.InterfaceDescription; status = [string]$_.Status
            speed = [string]$_.LinkSpeed; driver = [string]$_.DriverVersion; driverDate = [string]$_.DriverDate
        }
    })
    audio = @(Get-CimInstance Win32_SoundDevice | ForEach-Object { [string]$_.Name })
    monitors = $monitors
} | ConvertTo-Json -Compress -Depth 4
"""

# Placeholder texts some manufacturers leave in the firmware.
JUNK_VALUES = {"", "to be filled by o.e.m.", "default string", "system product name",
               "system manufacturer", "not applicable", "none", "o.e.m.", "x.x", "default"}


def clean(value) -> str:
    text = str(value).strip() if value is not None else ""
    return "" if text.lower() in JUNK_VALUES else text


def network_status(status):
    return t("net_" + status) if status in ("Up", "Disconnected", "Disabled") else status


def collect_specs() -> dict:
    d = run_powershell(SPECS_SCRIPT, timeout=120)
    cpu, board = d["cpu"], d["board"]
    gpus, ram = as_list(d["gpus"]), as_list(d["ram"])
    disks, volumes = as_list(d["disks"]), as_list(d["volumes"])
    network, audio, monitors = as_list(d["network"]), as_list(d["audio"]), as_list(d["monitors"])

    windows = f"{d['osName']} {d['osVersion']}".strip()
    arch = t("s_64bit") if d["is64"] else t("s_32bit")
    total_ram = sum(stick["gb"] or 0 for stick in ram)
    secure_state = {1: "On", 0: "Off"}.get(d["secureBoot"], "Unknown")
    secure_text = {"On": t("s_on"), "Off": t("s_off")}.get(secure_state, t("s_legacy"))
    model = " ".join(filter(None, [clean(d["manufacturer"]), clean(d["model"])])) or t("s_custom_pc")
    cores_threads = f"{tn('s_cores', cpu['cores'])} / {tn('s_threads', cpu['threads'])}"

    sections = []

    sections.append((t("s_windows"), [
        (t("s_edition"), windows),
        (t("s_build"), d["osBuild"]),
        (t("s_arch"), arch),
        (t("s_installed"), d["installDate"]),
        (t("s_last_restart"), d["lastBoot"]),
        (t("s_secure_boot"), secure_text),
        (t("s_power_plan"), d["powerPlan"] or t("s_unknown")),
        (t("s_pc_model"), model),
    ]))

    sections.append((t("s_processor"), [
        (t("s_model"), cpu["name"]),
        (t("s_cores_threads"), cores_threads),
        (t("s_base_clock"), f"{cpu['mhz'] / 1000:.2f} GHz" if cpu["mhz"] else t("s_unknown")),
        (t("s_socket"), cpu["socket"] or t("s_unknown")),
        (t("s_cache"), f"L2 {cpu['l2'] / 1024:.0f} MB  ·  L3 {cpu['l3'] / 1024:.0f} MB" if cpu["l3"] else t("s_unknown")),
        (t("s_virtualization"), t("s_enabled") if cpu["virt"] else t("s_disabled_bios")),
    ]))

    rows = []
    for gpu in gpus:
        rows.append((gpu["name"], None))
        rows.append((t("s_vram"), f"{gpu['vramGB']} GB" if gpu["vramGB"] else t("s_unknown")))
        rows.append((t("s_driver"), f"{gpu['driver']}  ({gpu['driverDate']})"))
        if gpu["res"]:
            rows.append((t("s_current_display"), f"{gpu['res']} @ {gpu['hz']} Hz"))
    sections.append((t("s_graphics"), rows))

    rows = [(t("s_total"), f"{total_ram} GB"),
            (t("s_slots_used"), t("s_x_of_y", used=len(ram), total=d["ramSlots"]) if d["ramSlots"] else str(len(ram)))]
    for stick in ram:
        rows.append((stick["slot"] or t("s_memory_stick"), None))
        rows.append((t("s_module"), f"{clean(stick['maker'])} {stick['part']}".strip() or t("s_unknown")))
        rows.append((t("s_size"), f"{stick['gb']} GB"))
        speed = f"{stick['running']} MT/s"
        if stick["rated"] and stick["rated"] != stick["running"]:
            speed += "  " + t("s_rated", speed=stick["rated"])
        rows.append((t("s_speed"), speed))
    sections.append((t("s_memory"), rows))

    sections.append((t("s_motherboard"), [
        (t("s_manufacturer"), board["maker"]),
        (t("s_model"), board["model"]),
        (t("s_revision"), clean(board["version"]) or t("s_unknown")),
        (t("s_bios_version"), board["bios"]),
        (t("s_bios_date"), board["biosDate"]),
    ]))

    rows = []
    for disk in disks:
        rows.append((disk["name"], None))
        rows.append((t("s_type"), f"{disk['type']}  ·  {disk['bus']}"))
        rows.append((t("s_capacity"), f"{disk['gb']} GB"))
        health = disk["health"]
        rows.append((t("s_health"), t("health_" + health) if health in ("Healthy", "Warning", "Unhealthy") else health))
        rows.append((t("s_firmware"), disk["firmware"] or t("s_unknown")))
    if volumes:
        rows.append((t("s_drive_letters"), None))
        for v in volumes:
            name = t("s_drive", letter=v["letter"]) + (f"  ({v['label']})" if v["label"] else "")
            rows.append((name, t("s_drive_free", free=v["free"], total=v["gb"], fs=v["fs"])))
    sections.append((t("s_storage"), rows))

    if monitors:
        rows = []
        for i, m in enumerate(monitors, start=1):
            text = f"{m['maker']} {m['name']}".strip()
            if m.get("year"):
                text += f"  ({m['year']})"
            if m.get("disabled"):
                text += "  ·  " + t("s_monitor_disabled")
            rows.append((t("s_display_n", n=i), text))
        sections.append((t("s_displays"), rows))

    rows = []
    for adapter in network:
        rows.append((adapter["desc"], None))
        rows.append((t("s_name"), adapter["name"]))
        status = network_status(adapter["status"])
        if adapter["status"] == "Up" and adapter["speed"]:
            status = f"{t('s_connected')}  ·  {adapter['speed']}"
        rows.append((t("s_status"), status))
        rows.append((t("s_driver"), f"{adapter['driver']}  ({adapter['driverDate']})"))
    sections.append((t("s_network"), rows))

    if audio:
        sections.append((t("s_audio"), [(t("s_device"), name) for name in audio]))

    # "At a glance": the 8 things people ask about most. (title, main value, small detail)
    main_gpu = next((g for g in gpus if not any(w in g["name"] for w in ("Microsoft", "Virtual", "Parsec"))),
                    gpus[0] if gpus else None)
    total_storage = sum(disk["gb"] or 0 for disk in disks)
    free_storage = sum(v["free"] or 0 for v in volumes)
    short_cpu = re.sub(r"\s+\d+-Core Processor$", "", cpu["name"])
    gpu_detail = []
    if main_gpu and main_gpu["vramGB"]:
        gpu_detail.append(t("o_vram", gb=main_gpu["vramGB"]))
    if main_gpu and main_gpu["driverDate"]:
        gpu_detail.append(t("o_driver_from", date=main_gpu["driverDate"]))
    overview = [
        (t("s_windows"), windows, f"{t('s_build')} {d['osBuild']}  ·  {arch}"),
        (t("s_processor"), short_cpu, f"{tn('s_cores', cpu['cores'])}  ·  {tn('s_threads', cpu['threads'])}"),
        (t("s_graphics"), main_gpu["name"] if main_gpu else t("s_unknown"), "  ·  ".join(gpu_detail)),
        (t("s_memory"), f"{total_ram} GB",
         f"{tn('o_sticks', len(ram))}  ·  {ram[0]['running']} MT/s" if ram else t("s_unknown")),
        (t("s_storage"), f"{total_storage / 1000:.1f} TB" if total_storage >= 1000 else f"{total_storage} GB",
         f"{tn('o_drives', len(disks))}  ·  {t('o_free', gb=f'{free_storage:.0f}')}"),
        (t("s_motherboard"), board["model"], f"BIOS {board['bios']}  ·  {board['biosDate']}"),
        (t("o_display"), f"{main_gpu['res']} @ {main_gpu['hz']} Hz" if main_gpu and main_gpu["res"] else t("s_unknown"),
         ", ".join(m["name"] for m in monitors if m["name"])),
        (t("o_security"), t("o_sb_" + secure_state), t("o_power_plan", plan=d["powerPlan"] or t("s_unknown"))),
    ]

    summary = [
        ("Windows", f"{windows} ({t('r_build', build=d['osBuild'])})"),
        (t("r_cpu"), cpu["name"]),
        (t("r_gpu"), ", ".join(g["name"] for g in gpus)),
        (t("r_ram"), f"{total_ram} GB"),
        (t("s_motherboard"), f"{board['maker']} {board['model']} (BIOS {board['bios']}, {board['biosDate']})"),
    ]
    return {"overview": overview, "sections": sections, "summary": summary}


if __name__ == "__main__":
    import sys
    from i18n import set_language
    set_language(sys.argv[1] if len(sys.argv) > 1 else "en")
    specs = collect_specs()
    print("== " + t("at_a_glance") + " ==")
    for title, value, detail in specs["overview"]:
        print(f"  {title}: {value}   ({detail})")
    for title, rows in specs["sections"]:
        print(f"\n== {title} ==")
        for label, value in rows:
            print(f"  -- {label}" if value is None else f"  {label}: {value}")
