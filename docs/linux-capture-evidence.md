# Linux capture evidence

This page says what the Linux capture path was tested against, what passed, and what failed.

**Evidence label: Runtime.** The checks ran on this machine, not on a real gaming PC.

## What was tested

- Linux only, with MangoHud. Not a Steam Machine, not SteamOS itself, not Proton, not Palworld.
- Xvfb (a virtual screen with no monitor) and vkcube (a small Vulkan demo) as the game.
- Software Vulkan (lavapipe, CPU rendering) because there is no GPU here. Temperature sensors read 0 here, so temperature data is not checked.
- The exact launch line that `palkit steamos` prints, with vkcube in place of `%command%`.

## How to run it

```
tests/live/linux_capture.sh
```

It needs `python3`, `Xvfb`, `xdotool`, `vkcube`, `mangohud` and the lavapipe driver. If one is missing it prints SKIPPED and exits with 77. It works in a temporary folder that is deleted on exit, so the repository is not changed. A passing run exits with 0.

## Last run

Final run of the script, one machine (Ubuntu 24.04, CPU-only Vulkan, 15.7 GB RAM):

| Check | Result |
|---|---|
| Launch line matches the settings written to `mangohud.conf` | PASS |
| Two arms (640x480 and 1280x720), two runs each, recorded and imported | PASS |
| Four saved runs, one folder per run | PASS |
| `palkit compare` writes a report that names both arms | PASS |
| Left Shift + F2 tap starts and stops one log | PASS (one log, 3.2 s between taps) |
| No log when nothing was recorded: `record` refuses with a clear message | PASS |
| A folder with only a `_summary.csv` gives no log | PASS |
| A folder path with spaces | PASS |
| A HOME folder like `/home/deck`: palkit runs and writes nothing under HOME | PASS |
| Old log that was never saved is not recorded again | **FAIL** (defect 1) |
| `record --seconds 60` with a 4 s log warns or refuses | **FAIL** (defect 2) |
| `record` on a log that is still being written is refused | **FAIL** (defect 3) |

Result: 10 passed, 3 failed. The three failures are palkit defects. The script was not changed to hide them.

## Measured numbers from that run

These are one run on one machine with software rendering. They show that the capture and compare work. They are not Palworld numbers and not Steam Machine numbers.

| Metric | Small (640x480), 2 runs | Large (1280x720), 2 runs |
|---|---|---|
| Average FPS | 456.3 (437.3 to 475.4) | 252.1 |
| 1% low FPS | 209.0 | 139.2 |
| P95 frame time | 2.9 ms | 5.0 ms |

palkit says "not enough runs" for every comparison: it needs 4 runs per arm for a verdict. The stutter count varied from 0 to 15.6 per minute between runs, so it is noisy at this length.

## palkit defects (reported, not fixed)

Code is in `palkit/__main__.py` (`cmd_record`) and `palkit/recorder.py` (`newest_mangohud_log`). Nothing in `palkit/` was edited.

1. **Old unsaved log is saved as a new run.** On Linux, `palkit record` takes the newest log with no time limit, because `cmd_record` calls `newest_mangohud_log()` without a start time. The session path (`record_once`) passes a start time.
   Reproduce: run `./palkit.sh steamos --autostart 1 --seconds 4`, run vkcube with the printed launch line for 8 s, do not record. Then run `./palkit.sh record linux-capture-test yesterday`. It prints `Saved ...` and exits 0 with no new play.

2. **`--seconds` is ignored on Linux.** `cmd_record` never reads `args.seconds` on Linux. The session path does check the length (at least 90% of the time), but the standalone `record` does not.
   Reproduce: the same 4 s log, then `./palkit.sh record linux-capture-test short --seconds 60`. It saves a 4.0 s run and exits 0.

3. **A log still being written is saved.** Nothing checks whether MangoHud has finished. The MangoHud summary file is written only at a normal end.
   Reproduce: `./palkit.sh steamos --autostart 1 --seconds 30`, run vkcube for 40 s, and run `./palkit.sh record linux-capture-test live` at about 6 s. It saves a run covering 6.1 s of 30 s and exits 0.

Suggested fixes, not done: pass the start time to the standalone `record`, check the run length against `--seconds` on Linux, and wait for the `_summary.csv` file before saving.

## Notes on keys and timing

- A short tap of Left Shift + F2 (0.15 s) worked. In early trials a hold of 0.6 s gave two logs of about 0.4 s each, so the script uses the short tap.
- vkcube failed with `demo_create_surface: Assertion failed` when started before Xvfb was ready. The script waits until `xdotool getdisplaygeometry` works.

## Not covered

- Real GPUs, real sensors, real SteamOS sessions, Steam Machine, Proton, and Palworld itself.
- Windows (see `diagnostics/pc/README.md` for the Windows PC check).
