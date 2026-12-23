# PC check for Palworld

A read-only check for a Windows PC. It looks at the hardware, Windows settings and Palworld's settings, then tells you what to fix. It was written for a Lenovo Yoga 7i (Intel Core i7-1355U, Iris Xe, 16 GB, 512 GB SSD, Windows 11), but it works on any Windows PC.

**Status: not run on Windows yet.** The advice rules were tested with recorded facts on PowerShell 7 under Linux. See "Not tested" below.

## How to use it

1. Double-click `Check-PalPC.cmd`. Windows PowerShell runs `Check-PalPC.ps1`.
2. Wait about 5 seconds. The window shows the most important findings.
3. Open `PalPC-report.txt`, saved in the same folder. It has every finding and every fact that was read.

No administrator rights are needed. The check does not change any setting, registry value, power plan or game file. It writes one text file, next to the script.

## What it checks

- Processor, graphics driver and display resolution and refresh rate
- Memory: how many modules, their type and speed, and how much is free
- Power: plugged in or on battery, battery saver, power plan and Windows 11 power mode
- Disks: free space on the system and game drives, and whether the disk is an SSD or a hard disk
- Page file, Game Mode, hardware-accelerated GPU scheduling, pending restart and time since the last start
- Programs using the most processor time and memory (names only), and overlays or recorders that are running
- Heat limits, if Windows reports them
- Palworld's build number, and the display and quality lines from `GameUserSettings.ini`

## Findings

Each finding has a title, a confidence word, **What**, **Why it matters** and **What to do**.

| Confidence | Meaning |
|---|---|
| Confirmed | Read directly from a setting or a measured value |
| Likely | The facts point that way, but one check cannot prove it |
| Worth checking | A hint, or a test to run yourself |

Findings are grouped as:

- **System fixes**: standard Windows settings. All are safe to change and can be undone.
- **In-game settings**: Palworld options. The Palworld guide `docs/low-end.md` explains the trade-offs.
- **Worth testing**: things that depend on the PC, where the right answer needs a test.

The check never advises turning a security feature off. Memory Integrity is only reported.

## Privacy

The report leaves out user names, computer names, account ids, serial numbers, network details and full folder paths. The check reads only the facts listed above. As a last line of defence, the output also hides anything that looks like a path, an address, a mail address or a Steam id.

## Not tested

- **Real Windows.** The script was not run on Windows. The development machine runs Linux, so the tests use recorded facts, and the Windows commands are unverified until someone runs the check on a real PC. Run it once and send back the report if something looks wrong.
- **Windows PowerShell 5.1** is the target. The PowerShell 5.1 compatibility rules of PSScriptAnalyzer report no findings. Nothing was run on 5.1 itself.
- **Names that were not checked on Windows.** These come from memory of the Windows and Palworld files, not from a tested source:
  - The performance counter classes `Win32_PerfFormattedData_Counters_ProcessorInformation` and `..._ThermalZoneInformation`. Microsoft's page for the thermal class could not be confirmed, so a thermal read failure shows as unknown.
  - The registry values for Game Mode, hardware-accelerated GPU scheduling, Memory Integrity and display scaling.
  - `powercfg /getactiveoverlay`, which is not on Microsoft's current powercfg page. If it fails, the power mode shows as unknown.
  - The memory type codes 26 (DDR4), 34 (DDR5) and 35 (LPDDR5). These come from third-party SMBIOS tables. The check never says "single channel" from the type alone.
  - Palworld's setting names (`ResolutionSizeX`, `FrameRateLimit`, `sg.*`). These are the standard Unreal Engine names. They were not checked in Palworld's file. A frame limit of 0 is taken to mean no limit.
- **Intel naming.** Intel's support article [000094617](https://www.intel.com/content/www/us/en/support/articles/000094617/graphics.html) says Iris Xe works as UHD on single-channel memory. The check uses that only as a hint ("Graphics is named UHD"). It cannot prove the memory layout. The laptop manual and Lenovo's support page are the places to check.
- **Heat and speed** are one snapshot taken while the check runs. Re-run it while the game is running to see them under load.
- **Nothing here measures frame rate.** Use `palkit` for measured results.

## Files

- `Check-PalPC.ps1`: the check. Facts are collected by `Get-PalPcFact`. Advice comes from `Get-PalPcAdvice`, which only reads facts and returns findings.
- `Check-PalPC.cmd`: the double-click starter.
- `../../tests/test_pc_check.py`: runs the script on recorded facts.

To test the advice without Windows, pass a JSON file of facts:

```powershell
.\Check-PalPC.ps1 -FactsFile my-facts.json -OutputFolder .
```
