<#
.SYNOPSIS
  Read-only check of this PC for Palworld performance problems.
.DESCRIPTION
  Changes nothing: no settings, registry values, power plans or game files.
  It reads facts about this PC and Palworld, turns them into plain advice,
  shows the most important points and saves a full text report next to this
  script. No administrator rights are needed. Works in Windows PowerShell 5.1.
  -FactsFile reads recorded facts (JSON) instead of this PC, so the advice
  rules can be tested on any computer.
.EXAMPLE
  .\Check-PalPC.ps1
#>
[CmdletBinding()]
param(
    [string]$FactsFile,
    [string]$OutputFolder
)

$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 can leave $PSScriptRoot empty inside param(), so the defaults are set here.
if (-not $OutputFolder) { $OutputFolder = $PSScriptRoot }
if (-not $OutputFolder) { $OutputFolder = (Get-Location).Path }

$script:AppId = '1623730'
$script:ReportName = 'PalPC-report.txt'
$script:GroupOrder = @('System fixes', 'In-game settings', 'Worth testing')
$script:SettingPattern = '(?i)(sg\.|resolution|quality|framerate|frame|vsync|fullscreen|windowmode|scal|dlss|fsr|xess|upscal|antialias)'
$script:OverlayNames = @('Discord', 'GameBar', 'GameBarFTServer', 'obs64', 'obs32', 'MSIAfterburner', 'RTSS',
    'RTSSHooksLoader64', 'Medal', 'XSplit.Core', 'Overwolf')
$script:PlanNames = @{
    '381b4222-f694-41f0-9685-ff5bb260df2e' = 'Balanced'
    'a1841308-3541-4fab-bc81-f71556f20b4a' = 'Power saver'
    '8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c' = 'High performance'
    'e9a42b02-d5df-448d-aa00-03f14749eb61' = 'Ultimate Performance'
    '961cc777-2547-4f9d-8174-7d86181b8a7a' = 'Best power efficiency'
}

# Every fact the report can show, in report order. Other keys in a facts file are ignored.
$script:FactLabels = [ordered]@{
    cpu_name                  = 'CPU'
    cpu_cores                 = 'CPU cores'
    cpu_threads               = 'CPU threads'
    cpu_max_mhz               = 'CPU rated speed (MHz)'
    cpu_performance_pct       = 'CPU speed in the snapshot (% of rated)'
    gpu_names                 = 'Graphics adapters'
    gpu_driver_version        = 'Graphics driver version'
    gpu_driver_date           = 'Graphics driver date'
    gpu_resolution            = 'Display resolution'
    gpu_refresh_hz            = 'Refresh rate (Hz)'
    display_scale_pct         = 'Display scaling (%)'
    ram_total_gb              = 'Memory total (GB)'
    ram_free_gb               = 'Memory free (GB)'
    commit_used_gb            = 'Memory and page file in use (GB)'
    commit_limit_gb           = 'Memory and page file limit (GB)'
    memory_devices            = 'Memory modules reported'
    memory_total_gb           = 'Memory modules total (GB)'
    memory_type               = 'Memory type'
    memory_speed_mts          = 'Memory speed (MT/s)'
    on_ac_power               = 'Plugged in'
    battery_present           = 'Battery present'
    battery_percent           = 'Battery charge (%)'
    battery_saver_on          = 'Battery saver on'
    power_plan                = 'Power plan'
    power_mode                = 'Power mode (Windows 11)'
    system_drive              = 'System drive'
    system_size_gb            = 'System drive size (GB)'
    system_free_gb            = 'System drive free (GB)'
    game_drive                = 'Game drive'
    game_free_gb              = 'Game drive free (GB)'
    disk_media                = 'Disk type (only when the PC has one disk)'
    pagefile_auto             = 'Page file managed by Windows'
    pagefile_size_gb          = 'Page file size (GB)'
    pagefile_used_gb          = 'Page file in use (GB)'
    top_cpu_programs          = 'Top programs by CPU (3 second sample)'
    top_memory_programs       = 'Top programs by memory'
    overlays_running          = 'Overlays or recorders running'
    windows_build             = 'Windows build'
    windows_display_version   = 'Windows version'
    windows_11                = 'Windows 11'
    game_mode_on              = 'Game Mode on'
    hags_on                   = 'Hardware-accelerated GPU scheduling on'
    memory_integrity_on       = 'Memory Integrity on (security feature: leave it on)'
    pending_restart           = 'Restart pending'
    uptime_hours              = 'Hours since Windows last started'
    thermal_passive_limit_pct = 'Heat limit (% of full speed, 0 = none)'
    palworld_installed        = 'Palworld installed'
    palworld_build_id         = 'Palworld build number'
    game_settings             = 'Palworld display and quality settings'
}

# ---------------------------------------------------------------- collecting facts

function Add-PalFact {
    param(
        [System.Collections.IDictionary]$Facts,
        [string]$Name,
        [scriptblock]$Read
    )
    try {
        $Facts[$Name] = & $Read
    } catch {
        $Facts[$Name] = $null
        Write-Verbose ('{0} could not be read: {1}' -f $Name, $_.Exception.Message)
    }
}

function Get-PalCim {
    param(
        [string]$ClassName,
        [string]$Filter,
        [string]$Namespace = 'root/cimv2'
    )
    if ($Filter) {
        $found = @(Get-CimInstance -Namespace $Namespace -ClassName $ClassName -Filter $Filter)
    } else {
        $found = @(Get-CimInstance -Namespace $Namespace -ClassName $ClassName)
    }
    if ($found.Count -eq 0) { throw "$ClassName returned nothing" }
    return $found
}

function Get-PalRegistryValue {
    param([string]$Path, [string]$Name)
    try {
        return (Get-ItemProperty -LiteralPath $Path -Name $Name -ErrorAction Stop).$Name
    } catch {
        return $null
    }
}

function Get-PalMemoryTypeName {
    param($Code)
    switch ([int]$Code) {
        0 { return 'not reported' }
        26 { return 'DDR4' }
        34 { return 'DDR5' }
        35 { return 'LPDDR5' }
        default { return "type code $Code" }
    }
}

function Get-PalPowerStatus {
    # GetSystemPowerStatus is read-only and needs no rights. It gives AC state, battery and battery saver.
    if (-not ('PalPc.PowerNative' -as [type])) {
        Add-Type -Namespace 'PalPc' -Name 'PowerNative' -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern bool GetSystemPowerStatus(byte[] status);'
    }
    $status = New-Object byte[] 12
    if (-not [PalPc.PowerNative]::GetSystemPowerStatus($status)) { throw 'GetSystemPowerStatus failed' }
    return ,$status
}

function Get-PalPowerName {
    param([string]$Option)
    $output = @(& powercfg.exe $Option 2>$null)
    if ($LASTEXITCODE -ne 0) { throw "powercfg $Option is not available" }
    $text = $output -join "`n"
    $guid = [regex]::Match($text, '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
    if (-not $guid.Success) { throw "powercfg $Option gave no GUID" }
    $key = $guid.Value.ToLowerInvariant()
    if ($script:PlanNames.ContainsKey($key)) { return $script:PlanNames[$key] }
    $name = [regex]::Match($text, '\(([^)\r\n]+)\)')
    if (-not $name.Success) { throw "powercfg $Option gave no name" }
    return $name.Groups[1].Value
}

function Find-PalSteamApp {
    # Returns the steamapps folder that holds Palworld, or nothing.
    $roots = @()
    try {
        $steam = Get-ItemProperty -LiteralPath 'HKCU:\Software\Valve\Steam' -ErrorAction Stop
        if ($steam.SteamPath) { $roots += [string]$steam.SteamPath }
    } catch {
        Write-Verbose 'No Steam registry key.'
    }
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} 'Steam') }
    $libraries = @()
    foreach ($root in $roots) {
        $vdf = Join-Path $root 'steamapps\libraryfolders.vdf'
        if (Test-Path -LiteralPath $vdf) {
            $text = Get-Content -LiteralPath $vdf -Raw
            foreach ($match in [regex]::Matches($text, '"path"\s+"([^"]+)"')) {
                $libraries += ($match.Groups[1].Value -replace '\\\\', '\')
            }
        }
    }
    foreach ($library in @($roots + $libraries)) {
        $steamapps = Join-Path $library 'steamapps'
        if (Test-Path -LiteralPath (Join-Path $steamapps "appmanifest_$($script:AppId).acf")) {
            return $steamapps
        }
    }
    return $null
}

function Read-PalGameSetting {
    # Keeps only short display and quality lines, never anything that looks like a path, address or mail.
    $path = Join-Path $env:LOCALAPPDATA 'Pal\Saved\Config\Windows\GameUserSettings.ini'
    if (-not (Test-Path -LiteralPath $path)) { throw 'GameUserSettings.ini not found' }
    $table = [ordered]@{}
    foreach ($line in @(Get-Content -LiteralPath $path)) {
        if ($line -match '^\s*([^=;#\[]+?)\s*=\s*(.*?)\s*$') {
            $key = $Matches[1]
            $value = $Matches[2]
            if ($key -match $script:SettingPattern -and $value.Length -le 40 -and $value -notmatch '[\\/:@]') {
                $table[$key] = $value
            }
        }
    }
    return $table
}

function Get-PalTopProgram {
    # Two samples 3 seconds apart give CPU use. Only program names are returned.
    $cores = [Environment]::ProcessorCount
    $start = @{}
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {
        try { $start[$process.Id] = $process.TotalProcessorTime.TotalSeconds } catch { Write-Verbose 'CPU time not readable for one program.' }
    }
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    Start-Sleep -Seconds 3
    $seconds = $watch.Elapsed.TotalSeconds
    $cpu = @{}
    $memory = @{}
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {
        if ($process.Id -eq 0 -or $process.ProcessName -eq 'Idle') { continue }
        $name = $process.ProcessName
        try {
            if ($start.ContainsKey($process.Id)) {
                $used = $process.TotalProcessorTime.TotalSeconds - $start[$process.Id]
                $cpu[$name] = [double]$cpu[$name] + (100.0 * $used / $seconds / $cores)
            }
            $memory[$name] = [double]$memory[$name] + [double]$process.WorkingSet64
        } catch {
            Write-Verbose 'Program details not readable.'
        }
    }
    $cpuTop = @($cpu.GetEnumerator() | Where-Object { $_.Value -ge 0.5 } | Sort-Object Value -Descending | Select-Object -First 5 |
        ForEach-Object { '{0}: {1}%' -f $_.Key, [math]::Round($_.Value) })
    $memoryTop = @($memory.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 5 |
        ForEach-Object { '{0}: {1} GB' -f $_.Key, [math]::Round($_.Value / 1GB, 1) })
    return @{ Cpu = $cpuTop; Memory = $memoryTop }
}

function Get-PalPcFact {
    $facts = [ordered]@{}

    # Processor
    Add-PalFact -Facts $facts -Name 'cpu_name' -Read { (Get-PalCim -ClassName Win32_Processor | Select-Object -First 1).Name.Trim() }
    Add-PalFact -Facts $facts -Name 'cpu_cores' -Read { (Get-PalCim -ClassName Win32_Processor | Select-Object -First 1).NumberOfCores }
    Add-PalFact -Facts $facts -Name 'cpu_threads' -Read { (Get-PalCim -ClassName Win32_Processor | Select-Object -First 1).NumberOfLogicalProcessors }
    Add-PalFact -Facts $facts -Name 'cpu_max_mhz' -Read { (Get-PalCim -ClassName Win32_Processor | Select-Object -First 1).MaxClockSpeed }
    Add-PalFact -Facts $facts -Name 'cpu_performance_pct' -Read {
        (Get-PalCim -ClassName Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" | Select-Object -First 1).PercentProcessorPerformance
    }

    # Graphics and display
    Add-PalFact -Facts $facts -Name 'gpu_names' -Read { ,@(Get-PalCim -ClassName Win32_VideoController | ForEach-Object { $_.Name }) }
    Add-PalFact -Facts $facts -Name 'gpu_driver_version' -Read { (Get-PalCim -ClassName Win32_VideoController | Select-Object -First 1).DriverVersion }
    Add-PalFact -Facts $facts -Name 'gpu_driver_date' -Read {
        $date = (Get-PalCim -ClassName Win32_VideoController | Select-Object -First 1).DriverDate
        if (-not $date) { throw 'no driver date' }
        $date.ToString('yyyy-MM-dd')
    }
    Add-PalFact -Facts $facts -Name 'gpu_resolution' -Read {
        $video = Get-PalCim -ClassName Win32_VideoController | Where-Object { $_.CurrentHorizontalResolution } | Select-Object -First 1
        if (-not $video) { throw 'no display mode' }
        '{0}x{1}' -f $video.CurrentHorizontalResolution, $video.CurrentVerticalResolution
    }
    Add-PalFact -Facts $facts -Name 'gpu_refresh_hz' -Read {
        (Get-PalCim -ClassName Win32_VideoController | Where-Object { $_.CurrentRefreshRate } | Select-Object -First 1).CurrentRefreshRate
    }
    Add-PalFact -Facts $facts -Name 'display_scale_pct' -Read {
        $dpi = Get-PalRegistryValue -Path 'HKCU:\Control Panel\Desktop\WindowMetrics' -Name 'AppliedDPI'
        if (-not $dpi) { throw 'no DPI value' }
        [math]::Round(([double]$dpi) * 100 / 96)
    }

    # Memory
    Add-PalFact -Facts $facts -Name 'ram_total_gb' -Read { [math]::Round((Get-PalCim -ClassName Win32_OperatingSystem | Select-Object -First 1).TotalVisibleMemorySize / 1MB, 1) }
    Add-PalFact -Facts $facts -Name 'ram_free_gb' -Read { [math]::Round((Get-PalCim -ClassName Win32_OperatingSystem | Select-Object -First 1).FreePhysicalMemory / 1MB, 1) }
    Add-PalFact -Facts $facts -Name 'commit_used_gb' -Read {
        $os = Get-PalCim -ClassName Win32_OperatingSystem | Select-Object -First 1
        [math]::Round(($os.TotalVirtualMemorySize - $os.FreeVirtualMemory) / 1MB, 1)
    }
    Add-PalFact -Facts $facts -Name 'commit_limit_gb' -Read { [math]::Round((Get-PalCim -ClassName Win32_OperatingSystem | Select-Object -First 1).TotalVirtualMemorySize / 1MB, 1) }
    Add-PalFact -Facts $facts -Name 'memory_devices' -Read { @(Get-PalCim -ClassName Win32_PhysicalMemory).Count }
    Add-PalFact -Facts $facts -Name 'memory_total_gb' -Read {
        $sum = 0.0
        foreach ($module in @(Get-PalCim -ClassName Win32_PhysicalMemory)) { $sum += [double]$module.Capacity }
        [math]::Round($sum / 1GB, 1)
    }
    Add-PalFact -Facts $facts -Name 'memory_type' -Read {
        Get-PalMemoryTypeName (Get-PalCim -ClassName Win32_PhysicalMemory | Select-Object -First 1).SMBIOSMemoryType
    }
    Add-PalFact -Facts $facts -Name 'memory_speed_mts' -Read {
        (Get-PalCim -ClassName Win32_PhysicalMemory | Measure-Object -Property ConfiguredClockSpeed -Maximum).Maximum
    }

    # Power
    Add-PalFact -Facts $facts -Name 'on_ac_power' -Read {
        $status = Get-PalPowerStatus
        switch ($status[0]) {
            0 { $false }
            1 { $true }
            default { $null }
        }
    }
    Add-PalFact -Facts $facts -Name 'battery_present' -Read {
        $flag = (Get-PalPowerStatus)[1]
        if ($flag -eq 255) { $null } else { (($flag -band 128) -eq 0) }
    }
    Add-PalFact -Facts $facts -Name 'battery_percent' -Read {
        $level = (Get-PalPowerStatus)[2]
        if ($level -eq 255) { $null } else { [int]$level }
    }
    Add-PalFact -Facts $facts -Name 'battery_saver_on' -Read { (((Get-PalPowerStatus)[3] -band 1) -eq 1) }
    Add-PalFact -Facts $facts -Name 'power_plan' -Read { Get-PalPowerName -Option '/getactivescheme' }
    Add-PalFact -Facts $facts -Name 'power_mode' -Read { Get-PalPowerName -Option '/getactiveoverlay' }

    # Disks
    Add-PalFact -Facts $facts -Name 'system_drive' -Read { $env:SystemDrive }
    Add-PalFact -Facts $facts -Name 'system_size_gb' -Read {
        $disk = Get-PalCim -ClassName Win32_LogicalDisk -Filter "DeviceID='$($env:SystemDrive)'" | Select-Object -First 1
        [math]::Round($disk.Size / 1GB, 1)
    }
    Add-PalFact -Facts $facts -Name 'system_free_gb' -Read {
        $disk = Get-PalCim -ClassName Win32_LogicalDisk -Filter "DeviceID='$($env:SystemDrive)'" | Select-Object -First 1
        [math]::Round($disk.FreeSpace / 1GB, 1)
    }
    $steamapps = $null
    try { $steamapps = Find-PalSteamApp } catch { Write-Verbose 'Steam libraries could not be searched.' }
    Add-PalFact -Facts $facts -Name 'game_drive' -Read { if ($steamapps) { Split-Path -Qualifier $steamapps } else { throw 'Palworld not found' } }
    Add-PalFact -Facts $facts -Name 'game_free_gb' -Read {
        $drive = Split-Path -Qualifier $steamapps
        $disk = Get-PalCim -ClassName Win32_LogicalDisk -Filter "DeviceID='$drive'" | Select-Object -First 1
        [math]::Round($disk.FreeSpace / 1GB, 1)
    }
    Add-PalFact -Facts $facts -Name 'disk_media' -Read {
        $disks = @(Get-PalCim -Namespace 'root/Microsoft/Windows/Storage' -ClassName MSFT_PhysicalDisk)
        if ($disks.Count -ne 1) { throw 'the PC has more than one disk' }
        switch ([int]$disks[0].MediaType) {
            3 { 'HDD' }
            4 { 'SSD' }
            default { 'unknown' }
        }
    }
    Add-PalFact -Facts $facts -Name 'pagefile_auto' -Read { (Get-PalCim -ClassName Win32_ComputerSystem | Select-Object -First 1).AutomaticManagedPagefile }
    Add-PalFact -Facts $facts -Name 'pagefile_size_gb' -Read {
        $sum = 0.0
        foreach ($file in @(Get-CimInstance -ClassName Win32_PageFileUsage)) { $sum += [double]$file.AllocatedBaseSize }
        [math]::Round($sum / 1024, 1)
    }
    Add-PalFact -Facts $facts -Name 'pagefile_used_gb' -Read {
        $sum = 0.0
        foreach ($file in @(Get-CimInstance -ClassName Win32_PageFileUsage)) { $sum += [double]$file.CurrentUsage }
        [math]::Round($sum / 1024, 1)
    }

    # Programs: names only
    $programs = $null
    try { $programs = Get-PalTopProgram } catch { Write-Verbose 'Programs could not be listed.' }
    $facts['top_cpu_programs'] = if ($programs) { @($programs.Cpu) } else { $null }
    $facts['top_memory_programs'] = if ($programs) { @($programs.Memory) } else { $null }
    Add-PalFact -Facts $facts -Name 'overlays_running' -Read {
        $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $script:OverlayNames -contains $_.ProcessName } |
            ForEach-Object { $_.ProcessName } | Sort-Object -Unique)
        ,$running
    }

    # Windows
    Add-PalFact -Facts $facts -Name 'windows_build' -Read {
        $version = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop
        '{0}.{1}' -f $version.CurrentBuild, $version.UBR
    }
    Add-PalFact -Facts $facts -Name 'windows_display_version' -Read {
        (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop).DisplayVersion
    }
    Add-PalFact -Facts $facts -Name 'windows_11' -Read {
        [int](Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop).CurrentBuild -ge 22000
    }
    Add-PalFact -Facts $facts -Name 'game_mode_on' -Read {
        $value = Get-PalRegistryValue -Path 'HKCU:\Software\Microsoft\GameBar' -Name 'AutoGameModeEnabled'
        if ($null -eq $value) { $null } else { [int]$value -ne 0 }
    }
    Add-PalFact -Facts $facts -Name 'hags_on' -Read {
        $value = Get-PalRegistryValue -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' -Name 'HwSchMode'
        if ($value -eq 2) { $true } elseif ($value -eq 1) { $false } else { $null }
    }
    Add-PalFact -Facts $facts -Name 'memory_integrity_on' -Read {
        $value = Get-PalRegistryValue -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity' -Name 'Enabled'
        if ($null -eq $value) { $null } else { [int]$value -eq 1 }
    }
    Add-PalFact -Facts $facts -Name 'pending_restart' -Read {
        if (-not (Test-Path -LiteralPath 'HKLM:\SOFTWARE')) { throw 'registry not available' }
        $update = Test-Path -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
        $renames = Get-PalRegistryValue -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name 'PendingFileRenameOperations'
        [bool]($update -or ($null -ne $renames))
    }
    Add-PalFact -Facts $facts -Name 'uptime_hours' -Read {
        $boot = (Get-PalCim -ClassName Win32_OperatingSystem | Select-Object -First 1).LastBootUpTime
        [math]::Round(((Get-Date) - $boot).TotalHours, 1)
    }
    Add-PalFact -Facts $facts -Name 'thermal_passive_limit_pct' -Read {
        $rows = @(Get-PalCim -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation)
        $limits = @($rows | Where-Object { $_.PercentPassiveLimit -gt 0 } | ForEach-Object { $_.PercentPassiveLimit })
        if ($limits.Count -gt 0) { ($limits | Measure-Object -Minimum).Minimum } else { 0 }
    }

    # Palworld
    $facts['palworld_installed'] = [bool]$steamapps
    Add-PalFact -Facts $facts -Name 'palworld_build_id' -Read {
        if (-not $steamapps) { throw 'Palworld not found' }
        $text = Get-Content -LiteralPath (Join-Path $steamapps "appmanifest_$($script:AppId).acf") -Raw
        $match = [regex]::Match($text, '"buildid"\s+"(\d+)"')
        if (-not $match.Success) { throw 'no build id in the manifest' }
        $match.Groups[1].Value
    }
    Add-PalFact -Facts $facts -Name 'game_settings' -Read { Read-PalGameSetting }
    return $facts
}

function ConvertTo-PalFactTable {
    # Turns the parsed JSON of a facts file into ordered tables and lists.
    param($Value)
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        $table = [ordered]@{}
        foreach ($property in $Value.PSObject.Properties) {
            $table[$property.Name] = ConvertTo-PalFactTable $property.Value
        }
        return $table
    }
    if ($Value -is [System.Collections.IList]) {
        return ,@($Value | ForEach-Object { ConvertTo-PalFactTable $_ })
    }
    return $Value
}

# ---------------------------------------------------------------- advice rules (pure: facts in, findings out)

function Test-PalFalse {
    param($Value)
    return ($Value -is [bool] -and -not $Value)
}

function Test-PalTrue {
    param($Value)
    return ($Value -is [bool] -and $Value)
}

function ConvertTo-PalNumber {
    param($Value)
    if ($null -eq $Value) { return $null }
    $number = 0.0
    if ([double]::TryParse([string]$Value, [System.Globalization.NumberStyles]::Float,
            [System.Globalization.CultureInfo]::InvariantCulture, [ref]$number)) {
        return $number
    }
    return $null
}

function Get-PalSetting {
    param($Facts, [string]$Name)
    $table = $Facts['game_settings']
    if ($table -is [System.Collections.IDictionary]) {
        foreach ($key in @($table.Keys)) {
            if ($key -ieq $Name) { return $table[$key] }
        }
    }
    return $null
}

function Add-PalFinding {
    param(
        [System.Collections.ArrayList]$List,
        [string]$Group,
        [int]$Priority,
        [string]$Title,
        [string]$Confidence,
        [string]$What,
        [string]$Why,
        [string]$ToDo
    )
    [void]$List.Add([pscustomobject]@{
        Group = $Group; Priority = $Priority; Title = $Title; Confidence = $Confidence
        What = $What; Why = $Why; ToDo = $ToDo
    })
}

function Get-PalPcAdvice {
    param([System.Collections.IDictionary]$Facts)
    $f = $Facts
    $list = New-Object System.Collections.ArrayList
    $system = 'System fixes'
    $inGame = 'In-game settings'
    $testing = 'Worth testing'

    # Power and battery
    if (Test-PalFalse $f['on_ac_power']) {
        Add-PalFinding -List $list -Group $system -Priority 10 -Title 'The laptop is running on battery' -Confidence 'Confirmed' `
            -What 'The charger is not connected.' `
            -Why 'On battery, Windows limits the processor and graphics to save power, so frame rates drop.' `
            -ToDo 'Plug in the charger before you play or test.'
    }
    if (Test-PalTrue $f['battery_saver_on']) {
        Add-PalFinding -List $list -Group $system -Priority 12 -Title 'Battery saver is on' -Confidence 'Confirmed' `
            -What 'Windows battery saver is turned on.' `
            -Why 'It limits background activity and can slow the game.' `
            -ToDo 'Turn it off while you play: Settings > System > Power & battery > Battery saver.'
    }
    $plan = [string]$f['power_plan']
    $mode = [string]$f['power_mode']
    if ($plan -match 'Power saver' -or $mode -match 'efficien|saver') {
        Add-PalFinding -List $list -Group $system -Priority 14 -Title 'Power mode saves power instead of speed' -Confidence 'Confirmed' `
            -What "Power plan: $(if ($plan) { $plan } else { 'unknown' }). Power mode: $(if ($mode) { $mode } else { 'unknown' })." `
            -Why 'This mode limits how fast the processor and graphics can run, even when the charger is connected.' `
            -ToDo 'Settings > System > Power & battery > Power mode: choose Best performance while plugged in.'
    }

    # Restart and memory
    if (Test-PalTrue $f['pending_restart']) {
        Add-PalFinding -List $list -Group $system -Priority 20 -Title 'Windows is waiting for a restart' -Confidence 'Confirmed' `
            -What 'An update or install needs a restart to finish.' `
            -Why 'Until then some changes are not active, and the PC can behave oddly.' `
            -ToDo 'Choose Start > Power > Restart, then run this check again.'
    }
    $ramFree = ConvertTo-PalNumber $f['ram_free_gb']
    if ($null -ne $ramFree -and $ramFree -lt 2) {
        Add-PalFinding -List $list -Group $system -Priority 22 -Title 'Little memory is free' -Confidence 'Likely' `
            -What "Only $ramFree GB of memory is free." `
            -Why 'Intel graphics uses the same memory as the processor, so a full memory slows the game and causes stutter.' `
            -ToDo 'Close the programs in the list of top programs by memory, especially browsers, then run the check again.'
    }
    $commitUsed = ConvertTo-PalNumber $f['commit_used_gb']
    $commitLimit = ConvertTo-PalNumber $f['commit_limit_gb']
    if ($null -ne $commitUsed -and $null -ne $commitLimit -and $commitLimit -gt 0 -and ($commitUsed / $commitLimit) -ge 0.9) {
        Add-PalFinding -List $list -Group $system -Priority 24 -Title 'Memory and page file are nearly full' -Confidence 'Likely' `
            -What "$commitUsed GB of $commitLimit GB is in use." `
            -Why 'When this runs out, Windows cannot start new work and programs slow down or fail.' `
            -ToDo 'Close programs and restart. If the page file is small or off, see the page file finding.'
    }

    # Disks
    $systemFree = ConvertTo-PalNumber $f['system_free_gb']
    if ($null -ne $systemFree -and $systemFree -lt 15) {
        Add-PalFinding -List $list -Group $system -Priority 30 -Title 'System drive is low on space' -Confidence 'Confirmed' `
            -What "Only $systemFree GB is free on $($f['system_drive'])." `
            -Why 'Windows needs free space for updates, temporary files and the page file, so it slows down when space is short.' `
            -ToDo 'Settings > System > Storage: remove temporary files and unused apps. Do not delete anything in the Windows folder.'
    }
    $gameFree = ConvertTo-PalNumber $f['game_free_gb']
    if ($null -ne $gameFree -and $f['game_drive'] -and $f['game_drive'] -ne $f['system_drive'] -and $gameFree -lt 10) {
        Add-PalFinding -List $list -Group $system -Priority 32 -Title 'Game drive is low on space' -Confidence 'Confirmed' `
            -What "Only $gameFree GB is free on $($f['game_drive'])." `
            -Why 'The game needs room for its updates and for the files it writes while it runs.' `
            -ToDo 'Free space on that drive, or move Palworld to a drive with more room in Steam.'
    }
    if ($f['disk_media'] -eq 'HDD') {
        Add-PalFinding -List $list -Group $system -Priority 36 -Title 'The disk is a hard disk, not an SSD' -Confidence 'Likely' `
            -What 'The only disk is reported as a hard disk.' `
            -Why 'Loading the world and new areas takes much longer on a hard disk.' `
            -ToDo 'If you can, move Palworld to an SSD: in Steam, right-click Palworld > Manage > Move install folder.'
    }

    # Programs running now
    if ($f['overlays_running'] -is [System.Collections.IList] -and $f['overlays_running'].Count -gt 0) {
        Add-PalFinding -List $list -Group $system -Priority 40 -Title 'Overlays or recorders are running' -Confidence 'Likely' `
            -What "Running now: $(@($f['overlays_running']) -join ', ')." `
            -Why 'Each one draws on the screen or records frames, which takes processor and graphics time.' `
            -ToDo 'Close them while you test. If you keep one open, note it with your results.'
    }
    $busy = $null
    if ($f['top_cpu_programs'] -is [System.Collections.IList]) {
        foreach ($entry in @($f['top_cpu_programs'])) {
            $match = [regex]::Match([string]$entry, '^(.+): (\d+)%$')
            if ($match.Success -and [int]$match.Groups[2].Value -ge 20 -and
                $match.Groups[1].Value -notmatch '^(Palworld|steam|steamwebhelper|Steam)') {
                $busy = $entry
                break
            }
        }
    }
    if ($busy) {
        Add-PalFinding -List $list -Group $system -Priority 42 -Title 'A program is using much of the processor' -Confidence 'Worth checking' `
            -What "$busy, during the check." `
            -Why 'That processor time is not available to the game.' `
            -ToDo 'Close it before you play. If you do not know it, look it up in Task Manager first.'
    }

    # Windows settings
    $uptime = ConvertTo-PalNumber $f['uptime_hours']
    if ($null -ne $uptime -and $uptime -gt 168) {
        Add-PalFinding -List $list -Group $system -Priority 46 -Title "No full restart for $([math]::Round($uptime / 24)) days" -Confidence 'Worth checking' `
            -What "Windows has been running for about $([math]::Round($uptime / 24)) days since it last started." `
            -Why 'A restart clears memory that programs have not released.' `
            -ToDo 'Choose Restart, not Shut down. Fast Startup can keep part of the old session alive after a shut down.'
    }
    if (Test-PalFalse $f['game_mode_on']) {
        Add-PalFinding -List $list -Group $system -Priority 48 -Title 'Game Mode is off' -Confidence 'Worth checking' `
            -What 'Windows Game Mode is turned off.' `
            -Why 'Game Mode can reduce background work while a game runs. Its effect differs between PCs, so test it.' `
            -ToDo 'Settings > Gaming > Game Mode: turn it on, then compare two play runs on the same route.'
    }
    $pageSize = ConvertTo-PalNumber $f['pagefile_size_gb']
    if ((Test-PalFalse $f['pagefile_auto']) -and $null -ne $pageSize -and $pageSize -lt 4) {
        Add-PalFinding -List $list -Group $system -Priority 50 -Title 'Page file is small or off' -Confidence 'Worth checking' `
            -What "The page file is $pageSize GB and Windows does not manage it." `
            -Why 'The page file gives Windows room when memory fills. A small or missing one causes errors under load.' `
            -ToDo 'Settings > System > About > Advanced system settings > Performance > Settings > Advanced > Virtual memory: choose System managed size. Do not turn it off.'
    }

    # In-game settings
    $qualityHigh = @()
    if ($f['game_settings'] -is [System.Collections.IDictionary]) {
        foreach ($key in @($f['game_settings'].Keys)) {
            if ($key -match '^sg\.' -and $key -ine 'sg.ResolutionQuality') {
                $level = ConvertTo-PalNumber $f['game_settings'][$key]
                if ($null -ne $level -and $level -ge 2) { $qualityHigh += $key }
            }
        }
    }
    if ($qualityHigh.Count -ge 1) {
        Add-PalFinding -List $list -Group $inGame -Priority 60 -Title 'Graphics quality is set high' -Confidence 'Confirmed' `
            -What "$($qualityHigh.Count) quality setting(s) are High or above: $(($qualityHigh | ForEach-Object { $_ -replace '^sg\.', '' }) -join ', ')." `
            -Why 'Each high setting adds graphics work, and integrated graphics runs out of power first.' `
            -ToDo 'Set the quality options to Low, then raise one at a time. docs/low-end.md lists what each one costs.'
    }
    $frameLimit = ConvertTo-PalNumber (Get-PalSetting $f 'FrameRateLimit')
    if ($null -ne $frameLimit -and ($frameLimit -eq 0 -or $frameLimit -gt 60)) {
        Add-PalFinding -List $list -Group $inGame -Priority 62 -Title 'Frame rate is not capped' -Confidence 'Confirmed' `
            -What "The in-game frame limit is $frameLimit (0 means no limit)." `
            -Why 'Without a cap the graphics runs flat out, which adds heat and fan noise and makes frame times less steady.' `
            -ToDo 'Set the limit to 30 for play (see the frame rate advice in docs/low-end.md). Turn the cap off only for benchmarks.'
    } elseif ($null -eq $frameLimit -and $f['game_settings'] -is [System.Collections.IDictionary] -and $f['game_settings'].Count -gt 0) {
        Add-PalFinding -List $list -Group $inGame -Priority 63 -Title 'Frame limit is not in the settings file' -Confidence 'Worth checking' `
            -What 'The settings file does not show a frame limit.' `
            -Why 'Without a limit the game can run as fast as it can, which adds heat.' `
            -ToDo 'Set a frame limit of 30 in the game options for play.'
    }
    $width = ConvertTo-PalNumber (Get-PalSetting $f 'ResolutionSizeX')
    $height = ConvertTo-PalNumber (Get-PalSetting $f 'ResolutionSizeY')
    if ($null -ne $width -and $null -ne $height -and ($width * $height) -gt 2304000) {
        Add-PalFinding -List $list -Group $inGame -Priority 64 -Title 'Game resolution is high for this graphics chip' -Confidence 'Likely' `
            -What "The game draws $width x $height pixels." `
            -Why 'Each pixel adds graphics work. Integrated graphics has far less power than a gaming graphics card.' `
            -ToDo 'Set 1280 x 800 (see docs/low-end.md), then turn on FSR or TSR upscaling in Performance mode.'
    }

    # Worth testing
    $heat = ConvertTo-PalNumber $f['thermal_passive_limit_pct']
    if ($null -ne $heat -and $heat -gt 0 -and $heat -lt 100) {
        Add-PalFinding -List $list -Group $testing -Priority 72 -Title 'Heat is limiting the processor' -Confidence 'Likely' `
            -What "Windows held the processor at $heat% of full speed to control heat during the check." `
            -Why 'Frame rates drop after a while when the laptop gets hot.' `
            -ToDo 'Plug in, use Best performance, keep the vents clear and use a hard, flat surface. Run the check again during play.'
    }
    if (Test-PalFalse $f['hags_on']) {
        Add-PalFinding -List $list -Group $testing -Priority 70 -Title 'Hardware-accelerated GPU scheduling is off' -Confidence 'Worth checking' `
            -What 'Windows is not using hardware-accelerated GPU scheduling.' `
            -Why 'Its effect depends on the graphics driver and the game. It can help or hurt.' `
            -ToDo 'Settings > System > Display > Graphics > Change default graphics settings. Flip it, restart, play the same route for 10 minutes, and compare.'
    }
    $gpuNames = @($f['gpu_names'] | Where-Object { $_ })
    $memoryType = [string]$f['memory_type']
    if ($f['memory_devices'] -eq 1 -and $memoryType -match '^DDR[45]$') {
        Add-PalFinding -List $list -Group $testing -Priority 75 -Title 'One memory module is fitted' -Confidence 'Likely' `
            -What "Windows reports one memory module ($memoryType, $($f['memory_total_gb']) GB)." `
            -Why 'Intel says Iris Xe graphics needs dual-channel memory. With single-channel memory it works as UHD graphics.' `
            -ToDo 'Check the memory layout in the laptop manual or on Lenovo support. If a slot is free, a matching second module may enable dual channel. Ask before you buy.'
    }
    $cpuName = [string]$f['cpu_name']
    $uhd = @($gpuNames | Where-Object { $_ -match 'UHD' -and $_ -match 'Intel' })
    if ($uhd.Count -gt 0 -and $cpuName -match 'i[3579]-1[123]\d{2}[UPG]') {
        Add-PalFinding -List $list -Group $testing -Priority 76 -Title 'Graphics is named UHD, not Iris Xe' -Confidence 'Worth checking' `
            -What "Windows shows the graphics as '$($uhd[0])'." `
            -Why 'Intel names Iris Xe graphics UHD when memory is single channel (Intel support article 000094617). This is a hint, not proof.' `
            -ToDo 'Check the memory layout in the laptop manual or on Lenovo support before you change anything.'
    }
    if ($f['palworld_installed'] -eq $false) {
        Add-PalFinding -List $list -Group $testing -Priority 82 -Title 'Palworld was not found' -Confidence 'Worth checking' `
            -What 'The check could not find Palworld in any Steam library.' `
            -Why 'Its build number and settings cannot be read, so the game advice is missing.' `
            -ToDo 'Install Palworld in Steam, then run the check again.'
    }
    $unknown = @()
    foreach ($name in $script:FactLabels.Keys) {
        if ($name -match '^(palworld_build_id|game_settings)$' -and $f['palworld_installed'] -ne $true) { continue }
        if ($null -eq $f[$name]) { $unknown += $script:FactLabels[$name] }
    }
    if ($unknown.Count -gt 0) {
        $shown = @($unknown | Select-Object -First 8) -join ', '
        Add-PalFinding -List $list -Group $testing -Priority 80 -Title 'Some facts could not be read' -Confidence 'Worth checking' `
            -What "$($unknown.Count) fact(s) are unknown, for example: $shown." `
            -Why 'The advice skips anything it cannot read, so it may miss a problem.' `
            -ToDo 'Run the check again from a normal window. If facts stay unknown, send the report back.'
    }

    return @($list | Sort-Object Priority)
}

# ---------------------------------------------------------------- output

function Protect-PalText {
    # Last line of defence: hides paths, addresses, mail addresses, Steam ids and the user and computer names.
    param([string]$Text)
    $clean = [regex]::Replace($Text, '\\\\[^\s\\]+\\[^\s]*', '(path hidden)')
    $clean = [regex]::Replace($clean, '[A-Za-z]:\\[^\s"'']*', '(path hidden)')
    $clean = [regex]::Replace($clean, '\b\d{1,3}(\.\d{1,3}){3}\b', '(address hidden)')
    $clean = [regex]::Replace($clean, '[^\s@]+@[^\s@]+\.[A-Za-z]{2,}', '(email hidden)')
    $clean = [regex]::Replace($clean, '\b7656119\d{10}\b', '(id hidden)')
    if ($env:USERNAME -and $env:USERNAME.Length -ge 3) { $clean = $clean -replace [regex]::Escape($env:USERNAME), '(name hidden)' }
    if ($env:COMPUTERNAME -and $env:COMPUTERNAME.Length -ge 3) { $clean = $clean -replace [regex]::Escape($env:COMPUTERNAME), '(name hidden)' }
    return $clean
}

function Format-PalFactValue {
    param($Value)
    if ($null -eq $Value) { return 'unknown' }
    if ($Value -is [bool]) { if ($Value) { return 'yes' } else { return 'no' } }
    if ($Value -is [System.Collections.IDictionary]) {
        $pairs = @($Value.Keys | ForEach-Object { '{0} = {1}' -f $_, $Value[$_] })
        if ($pairs.Count -eq 0) { return 'none read' }
        return ($pairs -join '; ')
    }
    if ($Value -is [System.Collections.IList]) {
        $items = @($Value | Where-Object { $null -ne $_ })
        if ($items.Count -eq 0) { return 'none' }
        return ($items -join '; ')
    }
    return [string]$Value
}

function Format-PalPcSummary {
    param($Findings, [int]$Top = 5)
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('Palworld PC check. Read only: nothing on this PC was changed.')
    [void]$lines.Add('')
    $all = @($Findings)
    if ($all.Count -eq 0) {
        [void]$lines.Add('No important problems were found. The full report lists the facts that were checked.')
    } else {
        [void]$lines.Add('Most important first:')
        $number = 0
        foreach ($finding in @($all | Select-Object -First $Top)) {
            $number++
            [void]$lines.Add('')
            [void]$lines.Add(('{0}. {1}  [{2}]  ({3})' -f $number, $finding.Title, $finding.Confidence, $finding.Group))
            [void]$lines.Add('   What: ' + $finding.What)
            [void]$lines.Add('   Why it matters: ' + $finding.Why)
            [void]$lines.Add('   What to do: ' + $finding.ToDo)
        }
        $counts = foreach ($group in $script:GroupOrder) {
            '{0} {1}' -f $group, @($all | Where-Object { $_.Group -eq $group }).Count
        }
        [void]$lines.Add('')
        [void]$lines.Add('Findings: ' + ($counts -join ', ') + '.')
    }
    [void]$lines.Add('Full report saved as ' + $script:ReportName + ' (every finding, and the facts that were read).')
    return @($lines | ForEach-Object { Protect-PalText $_ })
}

function Format-PalPcReport {
    param($Findings, $Facts, [string]$Stamp)
    $lines = New-Object System.Collections.ArrayList
    [void]$lines.Add('Palworld PC check, ' + $Stamp)
    [void]$lines.Add('Read only: nothing on this PC was changed. This is one snapshot of the PC when the check ran.')
    [void]$lines.Add('')
    [void]$lines.Add('FINDINGS')
    $all = @($Findings)
    foreach ($group in $script:GroupOrder) {
        [void]$lines.Add('')
        [void]$lines.Add($group.ToUpperInvariant())
        $items = @($all | Where-Object { $_.Group -eq $group })
        if ($items.Count -eq 0) { [void]$lines.Add('  Nothing found.') }
        $number = 0
        foreach ($item in $items) {
            $number++
            [void]$lines.Add(('  {0}. [{1}] {2}' -f $number, $item.Confidence, $item.Title))
            [void]$lines.Add('     What: ' + $item.What)
            [void]$lines.Add('     Why it matters: ' + $item.Why)
            [void]$lines.Add('     What to do: ' + $item.ToDo)
        }
    }
    [void]$lines.Add('')
    [void]$lines.Add('FACTS THAT WERE READ')
    foreach ($key in $script:FactLabels.Keys) {
        [void]$lines.Add(('  {0}: {1}' -f $script:FactLabels[$key], (Format-PalFactValue $Facts[$key])))
    }
    [void]$lines.Add('')
    [void]$lines.Add('LIMITS')
    [void]$lines.Add('  Confirmed: read directly from a setting or a measured value.')
    [void]$lines.Add('  Likely: the facts point that way, but one check cannot prove it.')
    [void]$lines.Add('  Worth checking: a hint or a test to run yourself.')
    [void]$lines.Add('  Heat, speed and running programs change during play. Re-run the check while the game runs for those lines.')
    [void]$lines.Add('  Nothing here measures frame rate. Use palkit for measured results.')
    [void]$lines.Add('  unknown means the value could not be read on this PC. The advice does not use it.')
    return @($lines | ForEach-Object { Protect-PalText $_ })
}

# ---------------------------------------------------------------- main

if ($FactsFile) {
    $facts = ConvertTo-PalFactTable (Get-Content -LiteralPath $FactsFile -Raw -Encoding UTF8 | ConvertFrom-Json)
} else {
    $facts = Get-PalPcFact
}
$findings = @(Get-PalPcAdvice -Facts $facts)
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
$report = Join-Path $OutputFolder $script:ReportName
Set-Content -LiteralPath $report -Value @(Format-PalPcReport -Findings $findings -Facts $facts -Stamp $stamp) -Encoding UTF8
Format-PalPcSummary -Findings $findings
