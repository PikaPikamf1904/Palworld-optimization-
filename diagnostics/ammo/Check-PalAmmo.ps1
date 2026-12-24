<#
.SYNOPSIS
  Collects facts about a Palworld installation for the infinite-ammo bug.
.DESCRIPTION
  Read-only: it changes no game, save or Steam file. It writes one text report
  next to this script. Names and account ids are left out. Of the config files it
  shows section and key names, and only values that are numbers or true/false.
.EXAMPLE
  .\Check-PalAmmo.ps1 -Label brother
.EXAMPLE
  .\Check-PalAmmo.ps1 -Compare PalAmmo-mine.txt -With PalAmmo-brother.txt
#>
[CmdletBinding(DefaultParameterSetName = 'Collect')]
param(
    [Parameter(ParameterSetName = 'Collect')][ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Label = 'pc',
    [Parameter(ParameterSetName = 'Collect')][string]$GamePath,
    [Parameter(ParameterSetName = 'Collect')][string]$SavedPath,
    [Parameter(ParameterSetName = 'Collect')][string]$OutputFolder,
    [Parameter(ParameterSetName = 'Compare', Mandatory = $true)][string]$Compare,
    [Parameter(ParameterSetName = 'Compare', Mandatory = $true)][string]$With
)
$ErrorActionPreference = 'Stop'
$AppId = '1623730'
# Windows PowerShell 5.1 can leave $PSScriptRoot empty inside param().
if (-not $OutputFolder) { $OutputFolder = $PSScriptRoot }

# Get-FileHash is missing when Windows PowerShell is started from PowerShell 7, so .NET does it.
function Get-Sha256 {
    param([string]$File)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::Open($File, 'Open', 'Read', 'ReadWrite')
    try { return ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '') }
    finally { $stream.Dispose(); $sha.Dispose() }
}

function Read-Report([string]$Path) {
    $facts = [ordered]@{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^([^#=][^=]*)=(.*)$') { $facts[$Matches[1]] = $Matches[2] }
    }
    $facts
}

if ($PSCmdlet.ParameterSetName -eq 'Compare') {
    $a = Read-Report $Compare
    $b = Read-Report $With
    $different = 0
    foreach ($key in (@($a.Keys) + @($b.Keys) | Select-Object -Unique)) {
        if ($key -eq 'label' -or $a[$key] -ceq $b[$key]) { continue }
        $different++
        '{0}' -f $key
        '  {0}: {1}' -f $a['label'], $(if ($a.Contains($key)) { $a[$key] } else { '(absent)' })
        '  {0}: {1}' -f $b['label'], $(if ($b.Contains($key)) { $b[$key] } else { '(absent)' })
    }
    '{0} difference(s).' -f $different
    return
}

function Find-Game {
    $roots = @()
    try { $roots += (Get-ItemProperty 'HKCU:\Software\Valve\Steam').SteamPath } catch { Write-Verbose 'No Steam registry key' }
    if (${env:ProgramFiles(x86)}) { $roots += Join-Path ${env:ProgramFiles(x86)} 'Steam' }
    foreach ($root in @($roots)) {
        $vdf = Join-Path $root 'steamapps/libraryfolders.vdf'
        if (Test-Path -LiteralPath $vdf) {
            foreach ($m in [regex]::Matches((Get-Content -LiteralPath $vdf -Raw), '"path"\s+"([^"]+)"')) {
                $roots += $m.Groups[1].Value -replace '\\\\', '\'
            }
        }
    }
    foreach ($root in $roots | Select-Object -Unique) {
        if (Test-Path -LiteralPath (Join-Path $root "steamapps/appmanifest_$AppId.acf")) {
            return Join-Path $root 'steamapps/common/Palworld'
        }
    }
}

if (-not $GamePath) { $GamePath = Find-Game }
if (-not $GamePath -or -not (Test-Path -LiteralPath $GamePath)) { throw 'Palworld was not found. Pass -GamePath "...\steamapps\common\Palworld".' }
if (-not $SavedPath) { $SavedPath = Join-Path $env:LOCALAPPDATA 'Pal\Saved' }

$facts = [ordered]@{ label = $Label; report_version = 1 }
$steamapps = Split-Path (Split-Path $GamePath)

# Version
$manifest = Join-Path $steamapps "appmanifest_$AppId.acf"
if (Test-Path -LiteralPath $manifest) {
    $text = Get-Content -LiteralPath $manifest -Raw
    foreach ($name in 'buildid', 'TargetBuildID', 'StateFlags', 'BetaKey') {
        $m = [regex]::Match($text, "`"$name`"\s+`"([^`"]*)`"", 'IgnoreCase')
        if ($m.Success) { $facts["steam.$name"] = $m.Groups[1].Value }
    }
}
$exe = Join-Path $GamePath 'Pal/Binaries/Win64/Palworld-Win64-Shipping.exe'
if (Test-Path -LiteralPath $exe) { $facts['exe.sha256'] = (Get-Sha256 -File $exe).Substring(0, 16) }

# Anything a mod loader could use. An unmodded game has none of these.
$suspects = @()
foreach ($name in 'dwmapi.dll', 'xinput1_3.dll', 'd3d11.dll', 'dxgi.dll', 'version.dll', 'winmm.dll', 'dsound.dll', 'UE4SS.dll', 'ue4ss', 'Mods') {
    if (Test-Path -LiteralPath (Join-Path $GamePath "Pal/Binaries/Win64/$name")) { $suspects += "Win64/$name" }
}
foreach ($name in 'LogicMods', '~mods', '~WorkshopMods') {
    if (Test-Path -LiteralPath (Join-Path $GamePath "Pal/Content/Paks/$name")) { $suspects += "Paks/$name" }
}
$native = Join-Path $GamePath 'Mods/NativeMods'
if (Test-Path -LiteralPath $native) {
    $suspects += @(Get-ChildItem -LiteralPath $native | ForEach-Object { 'NativeMods/' + $_.Name })
}
$facts['mods.loader_files'] = if ($suspects) { ($suspects | Sort-Object) -join '; ' } else { 'none' }
$paks = Join-Path $GamePath 'Pal/Content/Paks'
$facts['paks'] = if (Test-Path -LiteralPath $paks) {
    (Get-ChildItem -LiteralPath $paks -Recurse -File | Sort-Object Name | ForEach-Object { '{0} ({1})' -f $_.Name, $_.Length }) -join '; '
} else { 'missing' }
$workshop = Join-Path $steamapps "workshop/content/$AppId"
$facts['mods.workshop_items'] = if (Test-Path -LiteralPath $workshop) { @(Get-ChildItem -LiteralPath $workshop -Directory).Count } else { 0 }
$modSettings = Join-Path $GamePath 'Mods/PalModSettings.ini'
$facts['mods.settings'] = if (Test-Path -LiteralPath $modSettings) {
    ((Get-Content -LiteralPath $modSettings | Where-Object { $_ -match '^(bGlobalEnableMod|ActiveModList)=' }) -join '; ')
} else { 'no file' }

# Config changes that could alter game behaviour
foreach ($name in 'Engine.ini', 'Game.ini', 'Input.ini') {
    $file = Join-Path $SavedPath "Config/Windows/$name"
    $lines = if (Test-Path -LiteralPath $file) {
        @(Get-Content -LiteralPath $file | Where-Object { $_.Trim() -and $_ -notmatch '^\s*[;#]' -and $_ -notmatch '^\+?Paths=' } |
            ForEach-Object {
                if ($_ -notmatch '=' -and $_ -notmatch '^\s*\[') { '(hidden)' }
                else { $_ -replace '=(?!\s*(-?\d{1,9}(\.\d{1,9})?|true|false)\s*$).*$', '=(hidden)' }
            })
    } else { @() }
    $facts["config.$name"] = if ($lines) { $lines -join ' | ' } else { 'empty or missing' }
}

# Saves: numbers only, so worlds can be matched between PCs without naming anyone
$worlds = @()
$saveRoot = Join-Path $SavedPath 'SaveGames'
if (Test-Path -LiteralPath $saveRoot) {
    $worlds = @(Get-ChildItem -LiteralPath $saveRoot -Recurse -File -Filter 'Level.sav' |
        Where-Object { $_.FullName -notmatch '[\\/]backup[\\/]' } | Sort-Object LastWriteTime -Descending)
}
$facts['worlds.count'] = $worlds.Count
$n = 0
foreach ($world in $worlds | Select-Object -First 5) {
    $n++
    $folder = $world.DirectoryName
    $players = @(Get-ChildItem -LiteralPath $folder -Recurse -File -Filter '*.sav' | Where-Object { $_.Directory.Name -eq 'Players' }).Count
    $facts["world$n"] = 'level {0} KB, players {1}, custom world settings {2}, last played {3:yyyy-MM-dd}' -f `
        [math]::Round($world.Length / 1KB), $players, $(if (Test-Path -LiteralPath (Join-Path $folder 'WorldOption.sav')) { 'yes' } else { 'no' }), $world.LastWriteTime
}

$report = Join-Path $OutputFolder "PalAmmo-$Label.txt"
$body = @("# Palworld ammo check, $(Get-Date -Format 'yyyy-MM-dd HH:mm')") + @($facts.Keys | ForEach-Object { "$_=$($facts[$_])" })
Set-Content -LiteralPath $report -Value $body -Encoding UTF8
$body
''
if ($suspects -or $facts['mods.workshop_items'] -gt 0) { 'NOTE: possible mod files were found. See mods.* above.' }
else { 'No known mod files were found.' }
"Saved $report"
