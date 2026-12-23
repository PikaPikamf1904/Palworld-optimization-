# Benchmarking

## Set up on Windows (once)

1. Install Python: `winget install Python.Python.3.13`
2. Download the PresentMon **x64 console .exe** from its [releases page](https://github.com/GameTechDev/PresentMon/releases) into a `tools` folder here.
3. PresentMon needs permission to read frame data. Either open the terminal as administrator, or add your account to the "Performance Log Users" group and sign in again.

## Set up on SteamOS (once)

1. In Desktop Mode run `./palkit.sh steamos`.
2. Paste the line it prints into Steam > Palworld > Properties > Launch options.
3. Logging starts with **Left Shift + F2**. With no keyboard, use `./palkit.sh steamos --autostart 240` to start 240 seconds after launch.
4. `session` asks questions in a terminal, so use Desktop Mode for it. In Gaming Mode, play first and save the newest log afterwards with `./palkit.sh record travel vanilla`, before changing any setting.

## Run a benchmark

```powershell
.\palkit session travel --arms vanilla,vanilla-plus --runs 5
```

It asks you to open and close the game at the right moments, applies and removes the settings, mixes the order of the runs, and writes `results/travel/report.md`. Two arms at 5 runs is 11 launches, roughly an hour.

An arm can be `vanilla`, `framework`, a profile, or a single setting from `.\palkit list`:

| Question | Arms |
|---|---|
| A. How does the unmodified game run? | `vanilla` |
| B. What does UE4SS cost by itself? | `vanilla,framework` (you add and remove UE4SS when told) |
| C. What does one setting do? | `vanilla,stream-actor-budget` |
| D. What does the whole profile do? | `vanilla,low-end` |

## Fair runs

- **Copy the `SaveGames` folder somewhere safe first.** The game autosaves, and a session loads the world many times. Use a world you do not mind changing, and restore your copy afterwards.
- Use the same route: same start, path, mount and time of day.
- Laptop: plugged in, same power mode, same surface. Wait two minutes between runs so it cools.
- Close browsers, overlays and downloads.
- Turn off V-Sync, frame generation and every FPS limit, including one you normally play with. The game's default limit is 120.
- The first run only warms the shader cache and is not counted. After a game or driver update, start again.

Good scenarios: `travel` (fly one fixed 2-minute route), `small-base`, `large-base` (stand in one spot).

## Reading the report

| Term | Meaning |
|---|---|
| 1% low | Average FPS of the slowest 1% of frames |
| P99 frame time | 99% of frames were faster than this |
| Stutter | A frame at least twice as long as, and 8 ms above, the recent median |
| Hitch | Any frame over 50 ms |
| No clear difference | The change is under 2% or within normal variation |
| Not enough runs | Fewer than 4 runs in an arm |

The "Read this first" section lists anything that makes the runs unfair, such as battery power, an FPS cap, heat or a changed game version.

If GPU use is near 100%, the graphics card is the limit and CPU settings will not raise average FPS.

## Check that settings took effect

Shipping builds hide the console, so this needs UE4SS. Do it once per game version, not during benchmarks.

1. Install UE4SS for Palworld and copy `mod/PalkitProbe` into its `Mods` folder.
2. Apply a profile, load a world, wait a minute, and close the game.
3. Run `.\palkit verify "path\to\UE4SS.log"`. Do not benchmark settings marked IGNORED. A setting that does not exist also reads as 0, so "ok" is weaker evidence for settings wanted at 0.
4. Remove UE4SS.

## Dedicated servers

With `RESTAPIEnabled=True` and an admin password set:

```powershell
.\palkit server --seconds 300 --output server.csv
```

Start the server with `-enable-gamedata-api` to log how many Pals are active. Only counts are saved, never player names or addresses. Results from an empty server mean nothing.

## Other captures

`.\palkit import file.csv travel vanilla` accepts any PresentMon or MangoHud CSV. `.\palkit compare travel` rebuilds the report.
