# Linux capture evidence

**Evidence label: Runtime.** What was tested: palkit's Linux path with real MangoHud output, under Xvfb (a virtual screen) with software Vulkan (lavapipe). The "game" is vkcube, a small Vulkan demo.

**Not covered:** Steam Machine, a real SteamOS session, Proton, Palworld, a real GPU, real temperature sensors (they read 0 here), and Windows.

## How to run it

```
tests/live/linux_capture.sh
```

Needs `python3`, `Xvfb`, `xdotool`, `vkcube`, `mangohud` and the lavapipe driver. A missing tool gives SKIPPED and exit 77, which is not a pass. The script works in a temporary folder that it deletes, so the repository is not changed. Exit 0 means every check passed.

## Results

| Check | Run 1 (commit cf8b4b9) | Run 2 (commit 8dcc4c3) |
|---|---|---|
| Launch line matches `mangohud.conf` | PASS | PASS |
| Two arms (640x480, 1280x720), two runs each, recorded with `record --seconds 4` | PASS | PASS |
| Four saved runs, one folder each | PASS | PASS |
| `palkit compare` names both arms | PASS | PASS |
| Left Shift + F2 tap starts and stops one log | PASS | PASS |
| `record` with no log: clear refusal | PASS | PASS |
| A folder with only a `_summary.csv` gives no log | PASS | PASS |
| Folder path with spaces | PASS | PASS |
| HOME like `/home/deck`: nothing written under HOME | **FAIL** (see below) | PASS |
| Log older than a day is refused | PASS | PASS |
| `record --seconds 60` on a 4 s log is refused | PASS | PASS |
| Log still being written is refused | PASS | PASS |
| `palkit session` completes on Linux (vkcube stands in for the game) | PASS | PASS |
| **Total** | **13 passed, 1 failed** | **14 passed, 0 failed** |

A third run on 2026-12-23, after the undo and length rules were rewritten (commit 71e06a9), also gave 14 passed, 0 failed.

### The one failure (run 1)

The HOME check failed with "the log covers only 4 of 4 seconds". palkit's rule is that a log must cover at least 90% of `--seconds`, which is 3.6 s for 4 s. Six more 4 s logs were measured afterwards, three with a normal HOME and three with a fresh one: each covered 3.77 to 3.84 s of 4.0 s elapsed (94 to 96%). So the 90% rule leaves a margin of about 5%. Run 1's log covered roughly 3.5 to 3.6 s and was refused. This is a real edge of the rule, not a script error. It was loosened afterwards (see "What is left").

### Numbers from run 2

One run on one machine, software rendering. These show that capture and compare work. They are not Palworld numbers.

| Metric | Small, 640x480 (2 runs) | Large, 1280x720 (2 runs) |
|---|---|---|
| Average FPS | 403.3 (379.4 to 427.2) | 213.4 |
| 1% low FPS | 126.7 | 107.9 |
| P95 frame time | 3.4 ms | 6.4 ms |

palkit says "needs 4 runs" for every verdict. Stutter counts varied from 15.8 to 31.2 per minute between runs, so they are noisy at this length.

### Session check

`palkit session --arms vanilla --runs 1 --laps 1 --seconds 4 --no-check --no-backup` runs two launches (one warm-up, one counted), saves two runs with a report, and exits 0. The test replaces two things, both in the test script and not in palkit: the launch hook, which starts a stand-in, and the process check, which looks for a process named like the game. The stand-in is a symlink to vkcube with the game's process name. The stand-in starts MangoHud logging 8 s after launch, so each lap has begun before its log starts. The session used a temporary Engine.ini and no real saves.

## Second system: Arch Linux with a newer MangoHud

SteamOS is based on Arch, so the same path was tried once by hand in an Arch container with MangoHud 0.8.4 and Python 3.14.10 (Runtime; still not SteamOS, and still vkcube without a graphics card).

| Check | Result |
|---|---|
| The package unpacks and runs; `steamos --autostart` records | PASS |
| Left Shift + F2 records | PASS |
| `record` and `compare` read the 0.8.4 log format | PASS |

MangoHud 0.8.4 crashed when `/sys/class/drm` did not exist. The container had no graphics devices, so an empty folder was put there. A real PC has it.

## What is left

- A log from earlier the same day is accepted if nothing new was played. `record` prints the log's name and time so this can be noticed. `session` is not affected: it only takes logs that start after the lap began.
- After run 1, the length rule was loosened for short logs: up to 10% or one second may be missing, whichever is more. For 60-second recordings nothing changed.

## Notes on keys and timing

- A short tap of Left Shift + F2 (0.15 s) worked. In early trials a 0.6 s hold gave two logs of about 0.4 s each, so the script taps.
- vkcube failed with `demo_create_surface: Assertion failed` when started before Xvfb was ready. The script waits until `xdotool getdisplaygeometry` works.
