# PC check for Palworld

A read-only check for a Windows PC. It looks at the hardware, Windows settings and Palworld's graphics settings, then says what to fix. Written for a Lenovo Yoga 7i (Intel Core i7-1355U, Iris Xe, 16 GB, 512 GB SSD, Windows 11), but it works on any Windows PC.

**Status: not run on Windows yet.** The advice rules were tested on recorded facts with PowerShell 7 on Linux.

## How to use it

1. Double-click `Check-PalPC.cmd`.
2. Wait about 5 seconds. The window shows the most important findings.
3. Open `PalPC-report.txt` in the same folder. It has every finding and every fact that was read.

No administrator rights are needed. The check changes no setting, registry value, power plan or game file. It writes one text file next to the script.

## What it checks

- Processor and graphics names
- Memory: modules, type, free memory, commit use and the page file
- Power: plugged in or on battery, battery saver, power plan and power mode
- Disks: free space on the system and game drives, and SSD or hard disk
- Game Mode, hardware-accelerated GPU scheduling, pending restart, time since the last start, heat limits
- Programs using the most processor time and memory (names only), and overlays or recorders
- Palworld's `GameUserSettings.ini` lines: `GraphicsLevel`, `GraphicsCommonQuality`, `AntiAliasingType`, `FSRMode`, `FSRFrameGenerationMode`, `DLSSFrameGenerationMode`, and `sg.*` lines when present

## Findings

Each finding has a title, a confidence word, **What**, **Why it matters** and **What to do**.

| Confidence | Meaning |
|---|---|
| Confirmed | Read directly from a setting or a measured value |
| Likely | The facts point that way, but one check cannot prove it |
| Worth checking | A hint, or a test to run yourself |

Groups: **System fixes** (standard Windows settings, all reversible), **In-game settings** (Palworld options; see `docs/low-end.md`), **Worth testing** (depends on the PC).

Rules that are easy to get wrong:

- A missing key is never a finding. The v1.1.1 server file has no frame-limit or resolution keys, and the client file has not been seen.
- Frame generation is flagged only when it is on. Generated frames hide the real frame rate (AMD advises against it below 60 FPS). DLSS is not flagged, because this PC has Intel graphics.
- Low free memory and a full memory-and-page-file share one finding.

The check never advises turning a security feature off, and it does not read Memory Integrity.

## Privacy

The check does not read user names, computer names, account ids, serial numbers or network details. As a last line of defence the report also hides anything that looks like a folder path, an address, a mail address or a Steam id, and the names of the signed-in user and of this PC. Another person's name could still appear, for example in a program's name.

## Not tested

- **Real Windows.** The script has not run on Windows. The tests use recorded facts.
- **Windows PowerShell 5.1.** Only static checks were run.
- **Names not checked on Windows:** the performance counter classes for processor and thermal data, the Game Mode and GPU scheduling registry values, `powercfg /getactiveoverlay`, the reboot flags (`WindowsUpdate\Auto Update\RebootRequired` and `Component Based Servicing\RebootPending`), and the memory type codes 26 (DDR4), 34 (DDR5) and 35 (LPDDR5), which come from third-party SMBIOS tables.
- **Palworld's key names.** They come from the v1.1.1 Windows server build run under Wine (Runtime, server build, not the client). `FSRMode` values are not known, so the check does not guess them.
- **Intel naming.** Intel's [support article 000094617](https://www.intel.com/content/www/us/en/support/articles/000094617/graphics.html) says Iris Xe needs dual-channel memory. The check uses that only as a hint.
- **Heat and speed** are a snapshot. Re-run during play to see them under load.
- **Frame rate** is not measured here. Use `palkit`.

## Files

- `Check-PalPC.ps1`: the check. Facts come from `Get-PalPcFact`. Advice comes from `Get-PalPcAdvice`, which reads facts and returns findings only.
- `Check-PalPC.cmd`: the double-click starter.
- `tests/test_pc_check.py` (source repository only): runs the script on recorded facts.

To test the advice without Windows, pass a JSON file of facts:

```powershell
.\Check-PalPC.ps1 -FactsFile my-facts.json -OutputFolder .
```
