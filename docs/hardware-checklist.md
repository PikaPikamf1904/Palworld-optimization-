# What to test on real machines

Nothing in this list has been done yet. Do the parts in order; each one decides whether the next makes sense.

**For every machine:** copy the saves first (`palkit backup-saves`). Never test on official servers. Send the `.zip` that Diagnose makes.

## Yoga 7i (Windows, Iris Xe)

| # | Do | Why | Good result |
|---|---|---|---|
| 1 | Run `diagnostics\ammo\Check-PalAmmo.cmd`. Delete nothing. | A mod loader is in the game folder and nobody knows why | The report names the loader files and any mods |
| 2 | Menu > **Diagnose my game**, 10 minutes of normal play | First real run of Diagnose; it also records the program's exact size | It starts and stops by itself, you hear the sounds, and `report.html` opens |
| 3 | Close the game, move `dwmapi.dll` to the Desktop, test ammo and jumping in an old and a new world | Finds out whether the loader causes them. Moving it back undoes this. | A clear yes or no |
| 4 | **Optimize** > goal 30 FPS > make a plan, do its first step, record again, **Compare** | First real use of AutoTune | It names the graphics chip, puts FSR first, and says "suggested", not "tested", after one recording |
| 5 | Diagnose at one busy base, without teleporting: FSR off, then on, twice each | The graphics chip was the limit in both earlier recordings | Compare steady play only |
| 6 | `palkit diagnose --watch recommend --fps 30` once, and once without `--watch` | The watcher must not cost frames | The same frame rate within a few percent, and a `live.json` with sensible limits |
| 7 | `palkit saves backup`, then `palkit saves check` on it | First real saves | It says every file matches |
| 8 | `palkit session travel --arms vanilla,manual-fsr` (about an hour) | This laptop already plays at Low, so most of a profile is left out. FSR is the lever that remains. | A report in `results` |

## Steam Machine (SteamOS)

| # | Do | Why | Good result |
|---|---|---|---|
| 1 | Parts 1 and 2 of [steam-machine.md](steam-machine.md) | Baseline before any change | No FAIL lines in `check` |
| 2 | Diagnose from Desktop Mode | First run under Proton | Frames, memory and the graphics chip's share are in the report |
| 3 | Diagnose in Gaming Mode, started from Desktop Mode if needed | The menu windows and MangoHud may act differently there | A recording, or a note of what failed |
| 4 | `palkit bundle` | Holds the program size and the Proton version | One `.zip` |

## Modules, only after the steps above

An optimization module refuses to run until the exact program has been tried. That is on purpose.

1. The developer reads the program's size from the `.zip` and tests on a **new, throwaway world** with a clean installation.
2. Profiler only, 10 minutes: no crash, and the frame rate stays about the same.
3. One module at a time, on and off while playing: the values change, and go back.
4. At least 5 recordings with it on and 5 with it off. Without a clear difference, the module stays off or is dropped.
5. Only then is the size added to `mod/PalkitRuntime/modules.json`.

Stop and run `palkit restore` if the game crashes, a base loads late, Pals stop working, or players do not see the same things.
