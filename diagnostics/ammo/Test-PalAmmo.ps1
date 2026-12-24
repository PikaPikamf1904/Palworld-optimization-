<#
.SYNOPSIS
  Guided infinite-ammo test. Copies the world before and after 10 shots.
.DESCRIPTION
  Only reads the saves; every file it writes goes into a new folder next to this script.
  Works for single-player and for the player who hosts. A joining player's items are
  saved on the host's PC, so the host must run it.
#>
[CmdletBinding()]
param(
    [string]$SavedPath,
    [string]$OutputFolder,
    [int]$Shots = 10
)
$ErrorActionPreference = 'Stop'
if (-not $OutputFolder) { $OutputFolder = $PSScriptRoot }
if (-not $SavedPath) { $SavedPath = Join-Path $env:LOCALAPPDATA 'Pal\Saved' }

# Get-FileHash is missing when Windows PowerShell is started from PowerShell 7, so .NET does it.
function Get-Sha256 {
    param([string]$File)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::Open($File, 'Open', 'Read', 'ReadWrite')
    try { return ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '') }
    finally { $stream.Dispose(); $sha.Dispose() }
}

function Test-GameOpen { [bool](Get-Process -Name 'Palworld-Win64-Shipping' -ErrorAction SilentlyContinue) }

function Wait-GameClosed {
    while (Test-GameOpen) { $null = Read-Host 'Palworld is still open. Close it completely, then press Enter' }
}

function Get-NewestWorld {
    $games = Join-Path $SavedPath 'SaveGames'
    if (-not (Test-Path -LiteralPath $games)) { throw 'No Palworld saves were found on this PC.' }
    $level = Get-ChildItem -LiteralPath $games -Recurse -Filter 'Level.sav' -File |
        Where-Object { $_.FullName -notmatch '[\\/]backup[\\/]' } |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if (-not $level) { throw 'No world was found. If he joins somebody else''s world, run this on the host''s PC.' }
    $level.Directory
}

function Copy-World([System.IO.DirectoryInfo]$World, [string]$Target) {
    $null = New-Item -ItemType Directory -Path (Join-Path $Target 'Players') -Force
    $files = @(Get-ChildItem -LiteralPath $World.FullName -File | Where-Object { $_.Name -in 'Level.sav', 'WorldOption.sav' })
    $players = Join-Path $World.FullName 'Players'
    if (Test-Path -LiteralPath $players) { $files += @(Get-ChildItem -LiteralPath $players -Filter '*.sav' -File) }
    foreach ($file in $files) {
        $folder = if ($file.Directory.Name -eq 'Players') { Join-Path $Target 'Players' } else { $Target }
        $copy = Join-Path $folder $file.Name
        Copy-Item -LiteralPath $file.FullName -Destination $copy
        if ((Get-Sha256 -File $copy) -ne (Get-Sha256 -File $file.FullName)) {
            throw "Copying $($file.Name) failed. Close the game and try again."
        }
    }
}

try {
    Write-Output ''
    Write-Output 'AMMO TEST  (about 5 minutes. Your saves are only copied, never changed.)'
    Write-Output ''
    Write-Output 'Overheat Rifle, Beam Launcher, Marksman Revolver and Core Eject Shotgun have an endless'
    Write-Output 'magazine by design. If only those guns show the problem, it is probably not a bug.'
    Write-Output ''
    $null = Read-Host 'Step 1. Close Palworld completely, then press Enter'
    Wait-GameClosed
    $world = Get-NewestWorld
    $work = Join-Path $OutputFolder ('AmmoTest-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Copy-World $world (Join-Path $work 'before')
    $stamp = (Get-Item -LiteralPath (Join-Path $world.FullName 'Level.sav')).LastWriteTimeUtc
    Write-Output 'Copied the world you played last.'
    Write-Output ''
    Write-Output 'Step 2. In the game:'
    Write-Output '   a) Load that same world. Hold the gun with the bug.'
    Write-Output "   b) Fire exactly $Shots shots. Reload whenever the gun needs it."
    Write-Output '   c) Do NOT craft, pick up, drop or store any ammo.'
    Write-Output '   d) Return to the title screen, then quit the game.'
    Write-Output ''
    $null = Read-Host 'When the game is closed, press Enter'
    Wait-GameClosed
    $level = Get-Item -LiteralPath (Join-Path $world.FullName 'Level.sav')
    if ($level.LastWriteTimeUtc -le $stamp) {
        throw 'The world was not saved since step 1. Was another world loaded? Please start again.'
    }
    Copy-World $world (Join-Path $work 'after')
    Write-Output ''
    Write-Output 'Step 3. Five quick questions.'
    $answers = @(
        "shots asked: $Shots"
        'shots really fired: ' + (Read-Host "How many shots did you fire? (should be $Shots)")
        'gun: ' + (Read-Host 'Name of the gun')
        'magazine number on screen: ' + (Read-Host 'Magazine number: (1) went down  (2) never moved  (3) went down, then jumped back')
        'carried ammo on screen: ' + (Read-Host 'Carried ammo after reloading: (1) went down  (2) never moved  (3) did not reload')
        'playing: ' + (Read-Host 'Playing: (1) alone  (2) hosting friends')
    )
    Set-Content -LiteralPath (Join-Path $work 'answers.txt') -Value $answers -Encoding UTF8
    $zip = "$work.zip"
    Compress-Archive -Path (Join-Path $work '*') -DestinationPath $zip
    Write-Output ''
    Write-Output "Done. Send this file to the person helping you: $(Split-Path -Leaf $zip)"
    Write-Output '(It is in the same folder as this tool. It contains your world, so do not post it publicly.)'
} catch {
    Write-Output ''
    Write-Output "Stopped: $($_.Exception.Message)"
    Write-Output 'Nothing in your saves was changed.'
    exit 1
}
