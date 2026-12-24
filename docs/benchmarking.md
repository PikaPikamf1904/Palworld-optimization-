# Benchmarking

Set up first: [INSTALL.md](../INSTALL.md). To find out what slows the game, use **Diagnose my game** instead: it needs no route and no key presses.

## Quick look first (about 5 minutes)

Double-click `Start-Here.cmd` and choose **Benchmark**, then **Quick look**, or type `.\palkit session look --quick`. It starts the game once, records 60 seconds and changes no settings. The report says what seems to hold the PC back: the graphics chip, the processor, memory, heat or a frame limit. That tells you what to test first.

Right after a game or driver update, play for a few minutes first. The game prepares its graphics programs then, which would spoil the recording.

It is one recording judged by rules of thumb. It cannot show whether a change helps.

## Run a benchmark

Double-click `Start-Here.cmd` and choose **Benchmark**, then the route you want to test, or type:

```powershell
.\palkit session travel --arms vanilla,vanilla-plus
```

What it does without asking:

1. Checks the PC and stops if something would spoil the test (battery power, no permission, damaged settings file).
2. Copies your saves and verifies the copy.
3. For each launch: applies the settings, starts the game through Steam, and removes the settings afterwards.
4. Mixes the order, repeats a launch if the game crashes, and writes `results/travel/report.md`.

What you do for each launch:

1. Load your world and go to the start point.
2. Press **F9** (one beep) and play the route. Two beeps mean it is recorded. Do this twice.
3. Quit the game.

Three beeps mean a recording failed; press F9 to repeat it. On Linux press **Left Shift + F2** instead. There are no beeps in the game; the terminal shows each finished recording.

Two arms are 11 launches, **about 55 minutes**. Ctrl+C stops safely. So does closing the window, if the game is closed first. `--resume` continues later, and the menu offers it too.

An arm can be `vanilla`, `framework`, a profile, or a single setting from `.\palkit list`:

| Question | Arms |
|---|---|
| A. How does the unmodified game run? | `vanilla` |
| B. What does UE4SS cost by itself? | `vanilla,framework` (you add and remove UE4SS when told) |
| C. What does one setting do? | `vanilla,stream-actor-budget` |
| D. What does the whole profile do? | `vanilla,potato` |
| E. What does something I switch by hand do? | `vanilla,manual-fsr`, `vanilla,manual-dx12` or any other name after `manual-` |

For E the kit tells you before each launch which way to set it. Useful examples: FSR or resolution in the graphics menu, or DirectX 12 (put `-dx12` in Steam > Palworld > Properties > Launch options).

Useful options: `--runs 4` (the minimum for a verdict; saves 10 minutes, see [below](#how-long-is-long-enough)), `--key F10`, `--no-launch` (start the game yourself).

## Fair runs

- Use a world you do not mind changing. The game autosaves, and a session loads it many times.
- Use the same route: same start, path, mount and time of day. About 60 seconds long.
- Laptop: plugged in, same power mode, same surface. If the report says runs got slower over time, wait two minutes between launches.
- Close browsers, overlays and downloads.
- Turn off V-Sync, frame generation and every FPS limit, including one you normally play with. The game's default limit is 120.
- The first launch only warms the shader cache and is not counted. After a game or driver update, start again.

Good scenarios: `travel` (fly one fixed route), `small-base`, `large-base` (stand in one spot).

## How long is long enough?

Two 60-second recordings per launch replace one of 120 seconds. In simulation that detects at least as many real differences in the same time, because the luck of a single lap averages out. **The noise levels below are assumptions, not measurements of Palworld.** The report shows the real noise of your PC in its "Smallest change you could see" column.

Chance to detect a real 5% slowdown with 5 launches per arm (300 simulated comparisons each, so give or take 6 points):

| Recordings per launch | Minutes per arm | Quiet PC: average FPS | Quiet PC: P99 | Noisy PC: average FPS | Noisy PC: P99 |
|---|---|---|---|---|---|
| 1 x 120 s | 22 | 99% | 86% | 65% | 58% |
| 1 x 60 s | 18 | 98% | 76% | 60% | 46% |
| **2 x 60 s** | **22** | **100%** | **94%** | **77%** | **61%** |
| 1 x 30 s | 15 | 96% | 55% | 60% | 41% |
| 3 x 40 s | 22 | 100% | 91% | 78% | 60% |

Quiet: 1% variation between launches and between laps. Noisy: 2%. A launch costs about 2.5 minutes before recording starts, so shorter recordings save little and hide stutter differences. Fewer than 4 launches can never give a verdict. False alarms stayed at 1% to 7%, against a target of 5%.

**4 or 5 launches?** With `--runs 4` two arms take 9 launches, about 45 minutes. That is enough when you expect a big change, such as `potato` on a PC at High. Simulated chance to detect a real change (6,000 comparisons each):

| Change, compared with the usual difference between two launches | 4 launches | 5 launches |
|---|---|---|
| None (false alarm) | 3% | 5% |
| 2 times as big | 50% | 77% |
| 3 times as big | 82% | 98% |
| 4 times as big | 97% | 100% |

Stopping a 5-launch test early when the first 4 already look clear was tried in the same simulation. It saved time only for big changes and missed more medium ones (89% instead of 93%), so palkit does not do it.

## Reading the report

| Term | Meaning |
|---|---|
| 1% low | Average FPS of the slowest 1% of frames |
| P99 frame time | 99% of frames were faster than this |
| Stutter | A frame at least twice as long as, and 8 ms above, the recent median |
| Hitch | Any frame over 50 ms |
| Smallest change you could see | Differences below this would probably be missed. More launches lower it. |
| No clear difference | The change is under 2% or within normal variation |
| Not enough runs | Fewer than 4 launches in an arm |

The "Read this first" section lists anything that makes the runs unfair: battery power, an FPS cap, heat, other busy programs, runs that got slower over time, or a changed game version. Crashes and repeated recordings are listed at the end.

If GPU use is near 100%, the graphics card is the limit and CPU settings will not raise average FPS.

## Check that settings took effect

The released game hides its console, so this needs UE4SS. Do it once per game version, not during benchmarks.

**Already checked on 23 December 2026:** the Windows v1.1.1 dedicated server ran under Wine with UE4SS 3.0.1 and the probe. All 29 settings in `config/settings.json` read back as wanted. Before that, 27 of them had other values, so those settings exist and the file really changes them. The two Lumen settings were already 0. The game client itself is untested, and its graphics menu could still override something.

1. Install UE4SS for Palworld and copy `mod/PalkitProbe` into its `Mods` folder.
2. Apply a profile, load a world, wait a minute, and close the game.
3. Run `.\palkit verify "path\to\UE4SS.log"`. Do not benchmark settings marked IGNORED. A setting that does not exist also reads as 0, so "ok" is weaker evidence for settings wanted at 0.
4. Remove UE4SS.

## Dedicated servers

With `RESTAPIEnabled=True` and an admin password set:

```powershell
.\palkit server --seconds 300 --output server.csv
```

Start the server with `-enable-gamedata-api` to log how many Pals are active. Only counts are saved, never player names or addresses.

- **It cannot show stutter.** The server reports a smoothed frame time: it said 17 ms while single updates took over 100 ms.
- **Measure with players online.** With nobody near a base, the server does not spawn the Pals that work there, so an idle server looks far lighter than a busy one.

What was measured so far is in [`server-performance.md`](server-performance.md). In short: keep the shipped settings.

## Send results to someone

`.\palkit bundle` makes one `.zip` with reports, frame data and a PC summary. It never contains saves. It removes your account and PC name, Steam ids, mail and network addresses, and the names in home folder paths. It cannot recognise other names, such as a friend's name in a test name, so look inside before posting it.

## Other captures

`.\palkit import file.csv travel vanilla` accepts any PresentMon or MangoHud CSV. `.\palkit compare travel` rebuilds the report.
