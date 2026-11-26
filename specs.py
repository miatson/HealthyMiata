"""
specs.py - collects the PC's specs for the "System" tab.

collect_specs() returns:
  {
    "sections": [ (section title, [ (label, value), ... ]), ... ],
    "summary":  [ (label, value), ... ]   # a short version used in the copied report
  }
A row whose value is None is a small sub-heading (e.g. one RAM stick or one disk).

Things like IP and MAC addresses are left out on purpose, so the copied
specs are safe to paste on a forum when asking for help.
"""

import re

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
    [pscustomobject]@{ name = (Get-WmiText $_.UserFriendlyName); maker = (Get-WmiText $_.ManufacturerName); year = $_.YearOfManufacture }
})
if (-not $monitors) {
    $monitors = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Monitor'" -ErrorAction SilentlyContinue | ForEach-Object {
        $n = [string]$_.Name
        [pscustomobject]@{
            name  = $(if ($n -match '\((.+)\)') { $matches[1] } else { $n }); maker = ''; year = $null
            note  = $(if ($_.ConfigManagerErrorCode -eq 22) { 'monitor driver disabled in Device Manager' } else { '' })
        }
    })
}

[pscustomobject]@{
    manufacturer = [string]$cs.Manufacturer
    model        = [string]$cs.Model
    osName       = ([string]$os.Caption) -replace '^Microsoft ', ''
    osVersion    = [string]$cv.DisplayVersion
    osBuild      = "$($cv.CurrentBuild).$($cv.UBR)"
    osArch       = $(if ([Environment]::Is64BitOperatingSystem) { '64-bit' } else { '32-bit' })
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


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def collect_specs() -> dict:
    d = run_powershell(SPECS_SCRIPT, timeout=120)
    cpu, board = d["cpu"], d["board"]
    gpus, ram = as_list(d["gpus"]), as_list(d["ram"])
    disks, volumes = as_list(d["disks"]), as_list(d["volumes"])
    network, audio, monitors = as_list(d["network"]), as_list(d["audio"]), as_list(d["monitors"])

    windows = f"{d['osName']} {d['osVersion']}".strip()
    total_ram = sum(stick["gb"] or 0 for stick in ram)
    secure_boot = {1: "On", 0: "Off"}.get(d["secureBoot"], "Unknown (legacy BIOS mode?)")
    model = " ".join(filter(None, [clean(d["manufacturer"]), clean(d["model"])])) or "Custom-built PC"

    sections = []

    sections.append(("Windows", [
        ("Edition", windows),
        ("Build", d["osBuild"]),
        ("Architecture", d["osArch"]),
        ("Installed on", d["installDate"]),
        ("Last restart", d["lastBoot"]),
        ("Secure Boot", secure_boot),
        ("Power plan", d["powerPlan"] or "Unknown"),
        ("PC model", model),
    ]))

    sections.append(("Processor", [
        ("Model", cpu["name"]),
        ("Cores / threads", f"{cpu['cores']} cores / {cpu['threads']} threads"),
        ("Base clock", f"{cpu['mhz'] / 1000:.2f} GHz" if cpu["mhz"] else "Unknown"),
        ("Socket", cpu["socket"] or "Unknown"),
        ("Cache", f"L2 {cpu['l2'] / 1024:.0f} MB  ·  L3 {cpu['l3'] / 1024:.0f} MB" if cpu["l3"] else "Unknown"),
        ("Virtualization", "Enabled" if cpu["virt"] else "Disabled in BIOS"),
    ]))

    rows = []
    for gpu in gpus:
        rows.append((gpu["name"], None))
        rows.append(("Video memory", f"{gpu['vramGB']} GB" if gpu["vramGB"] else "Unknown"))
        rows.append(("Driver", f"{gpu['driver']}  ({gpu['driverDate']})"))
        if gpu["res"]:
            rows.append(("Current display", f"{gpu['res']} @ {gpu['hz']} Hz"))
    sections.append(("Graphics", rows))

    rows = [("Total", f"{total_ram} GB"),
            ("Slots used", f"{len(ram)} of {d['ramSlots']}" if d["ramSlots"] else str(len(ram)))]
    for stick in ram:
        rows.append((stick["slot"] or "Memory stick", None))
        rows.append(("Module", f"{clean(stick['maker'])} {stick['part']}".strip() or "Unknown"))
        rows.append(("Size", f"{stick['gb']} GB"))
        speed = f"{stick['running']} MT/s"
        if stick["rated"] and stick["rated"] != stick["running"]:
            speed += f"  (rated {stick['rated']} MT/s)"
        rows.append(("Speed", speed))
    sections.append(("Memory", rows))

    sections.append(("Motherboard", [
        ("Manufacturer", board["maker"]),
        ("Model", board["model"]),
        ("Revision", clean(board["version"]) or "Unknown"),
        ("BIOS version", board["bios"]),
        ("BIOS date", board["biosDate"]),
    ]))

    rows = []
    for disk in disks:
        rows.append((disk["name"], None))
        rows.append(("Type", f"{disk['type']}  ·  {disk['bus']}"))
        rows.append(("Capacity", f"{disk['gb']} GB"))
        rows.append(("Health", disk["health"]))
        rows.append(("Firmware", disk["firmware"] or "Unknown"))
    if volumes:
        rows.append(("Drive letters", None))
        for v in volumes:
            name = f"Drive {v['letter']}" + (f"  ({v['label']})" if v["label"] else "")
            rows.append((name, f"{v['free']} GB free of {v['gb']} GB  ·  {v['fs']}"))
    sections.append(("Storage", rows))

    if monitors:
        rows = []
        for i, m in enumerate(monitors, start=1):
            text = f"{m['maker']} {m['name']}".strip()
            if m.get("year"):
                text += f"  ({m['year']})"
            if m.get("note"):
                text += f"  ·  {m['note']}"
            rows.append((f"Display {i}", text))
        sections.append(("Displays", rows))

    rows = []
    for adapter in network:
        rows.append((adapter["desc"], None))
        rows.append(("Name", adapter["name"]))
        status = adapter["status"]
        if status == "Up" and adapter["speed"]:
            status = f"Connected  ·  {adapter['speed']}"
        rows.append(("Status", status))
        rows.append(("Driver", f"{adapter['driver']}  ({adapter['driverDate']})"))
    sections.append(("Network", rows))

    if audio:
        sections.append(("Audio", [("Device", name) for name in audio]))

    # "At a glance": the 8 things people ask about most. (title, main value, small detail)
    main_gpu = next((g for g in gpus if not any(w in g["name"] for w in ("Microsoft", "Virtual", "Parsec"))),
                    gpus[0] if gpus else None)
    total_storage = sum(disk["gb"] or 0 for disk in disks)
    free_storage = sum(v["free"] or 0 for v in volumes)
    short_cpu = re.sub(r"\s+\d+-Core Processor$", "", cpu["name"])
    overview = [
        ("Windows", windows, f"Build {d['osBuild']}  ·  {d['osArch']}"),
        ("Processor", short_cpu, f"{cpu['cores']} cores  ·  {cpu['threads']} threads"),
        ("Graphics", main_gpu["name"] if main_gpu else "Unknown",
         (f"{main_gpu['vramGB']} GB video memory  ·  " if main_gpu and main_gpu["vramGB"] else "")
         + (f"driver from {main_gpu['driverDate']}" if main_gpu else "")),
        ("Memory", f"{total_ram} GB",
         f"{plural(len(ram), 'stick')}  ·  {ram[0]['running']} MT/s" if ram else "Unknown"),
        ("Storage", f"{total_storage / 1000:.1f} TB" if total_storage >= 1000 else f"{total_storage} GB",
         f"{plural(len(disks), 'drive')}  ·  {free_storage:.0f} GB free"),
        ("Motherboard", board["model"], f"BIOS {board['bios']}  ·  {board['biosDate']}"),
        ("Display", f"{main_gpu['res']} @ {main_gpu['hz']} Hz" if main_gpu and main_gpu["res"] else "Unknown",
         ", ".join(m["name"] for m in monitors if m["name"]) or ""),
        ("Security", f"Secure Boot {secure_boot.split(' ')[0].lower()}",
         f"Power plan: {d['powerPlan'] or 'unknown'}"),
    ]

    summary = [
        ("Windows", f"{windows} (build {d['osBuild']})"),
        ("CPU", cpu["name"]),
        ("GPU", ", ".join(g["name"] for g in gpus)),
        ("RAM", f"{total_ram} GB"),
        ("Motherboard", f"{board['maker']} {board['model']} (BIOS {board['bios']}, {board['biosDate']})"),
    ]
    return {"overview": overview, "sections": sections, "summary": summary}


if __name__ == "__main__":
    specs = collect_specs()
    print("== At a glance ==")
    for title, value, detail in specs["overview"]:
        print(f"  {title}: {value}   ({detail})")
    for title, rows in specs["sections"]:
        print(f"\n== {title} ==")
        for label, value in rows:
            print(f"  -- {label}" if value is None else f"  {label}: {value}")
