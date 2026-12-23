# Steam Machine

**Nothing here has been tested on a Steam Machine.** Specifications are from [Valve's page](https://store.steampowered.com/hardware/steammachine), checked 2026-12-23.

| Part | Steam Machine | Palworld recommended |
|---|---|---|
| CPU | AMD Zen 4, 6 cores / 12 threads, up to 4.8 GHz, 30 W | Core i5-12400 / Ryzen 5 5600X |
| GPU | AMD RDNA 3, 28 units, 110 W, 8 GB GDDR6 | RTX 3060 Ti / RX 6700 XT |
| RAM | 16 GB DDR5 | 32 GB |
| OS | SteamOS 3 (Arch-based) | Windows 11 |

Two things to watch: 16 GB RAM is the minimum rather than the recommended amount, and 8 GB of VRAM may not be enough at 4K with high textures. Both are untested.

## Plan

| Topic | What we know | Plan |
|---|---|---|
| Game under Proton | Steam's data rates Palworld Verified on Deck and on Steam Machine. Valve tested build 18990730 from July 2025, before v1.0. | Use Steam's default Proton first; change it only for a specific fault |
| `Engine.ini` | Same file inside the Proton prefix; `palkit` finds it | Confirm on day one |
| Shaders | Steam can pre-download compiled shaders | Leave shader pre-caching on; discard the first run |
| Frame pacing | SteamOS has its own frame limiter | Compare the in-game cap with the SteamOS cap. Use one, not both. |
| AMD graphics | Open-source driver, part of SteamOS | No tweaks until something is measured |
| UE4SS | Reported to need `WINEDLLOVERRIDES="dwmapi=n,b" %command%` | Optional; only for the settings check |
| Controller | Palworld lists full controller support | Test with the script loaded and without |

The `steam-machine` profile is the same as Vanilla+ for now. Settings will be added only when a benchmark supports them.

## Christmas checklist

### 1. Before changing anything (30 min)

- [ ] Finish SteamOS updates and restart.
- [ ] Install Palworld and let shader pre-caching finish.
- [ ] **Before the first launch:** copy the `SaveGames` folder from your current PC to a USB drive, in case Steam Cloud syncs the wrong way.
- [ ] Play 10 minutes. Note crashes, controller problems, sound, and sleep/wake.
- [ ] Write down the output resolution and refresh rate.

### 2. Set up the kit (10 min, Desktop Mode, keyboard connected)

- [ ] Follow "SteamOS and Linux" in [INSTALL.md](../INSTALL.md).
- [ ] `./palkit.sh check` has no FAIL lines.
- [ ] `./palkit.sh info` shows a GPU with about 8 GB VRAM and a `proton` version.
- [ ] Start the game, press Left Shift + F2, wait a minute, and check that a CSV appears in `mangohud-logs`.
- [ ] If none appears, see Troubleshooting.

### 3. Baseline (50 min)

Your saves are copied and checked before each session starts.

- [ ] Choose a 60-second travel route and a fixed spot in your biggest base.
- [ ] `./palkit.sh session look --quick` (1 launch, 5 minutes): proves that recording works and shows what the limit is
- [ ] `./palkit.sh session travel --arms vanilla` (6 launches)
- [ ] `./palkit.sh session large-base --arms vanilla --runs 4` (5 launches)
- [ ] Look at GPU use, VRAM and P99 frame time.

### 4. First comparison (1 hour)

- [ ] `./palkit.sh session travel-compare --arms vanilla,steam-machine`
- [ ] Watch for late-loading ground or buildings.
- [ ] `./palkit.sh status` says nothing is applied.

### 5. Optional: UE4SS (30 min)

- [ ] Install UE4SS and PalkitProbe, then use this single launch option (it replaces the logging one): `WINEDLLOVERRIDES="dwmapi=n,b" %command%`. Load a world.
- [ ] `./palkit.sh verify path/to/UE4SS.log`
- [ ] Check the controller still works.
- [ ] Remove the UE4SS files and put the logging launch option back. Check that the game starts normally.

### Send back

- [ ] `./palkit.sh bundle`, and send the `.zip` it makes
- [ ] Anything that crashed or looked wrong, with the time it happened

## Troubleshooting

| Problem | Try |
|---|---|
| No CSV in Gaming Mode | Record in Desktop Mode. Or run `./palkit.sh steamos --autostart 240`, which starts recording 240 seconds after launch. |
| No CSV anywhere | Run `mangohud vkcube` in Konsole and press Left Shift + F2 for a minute. If that makes a CSV, the launch option is wrong; if not, MangoHud is the problem. |
| Game does not start with the launch option | Clear it. If the game then starts, report the MangoHud version from `mangohud --version`. |
| Game does not start at all | Steam > Palworld > Properties > Compatibility: try the newest Proton, then Proton Experimental. Note which works. |
| Settings seem to do nothing | `./palkit.sh status`. If a line shows a missing value, the game dropped it. |
| Something broke after `apply` | Close the game, then `./palkit.sh remove`. |
| Stutter only in the first minutes | Shaders are still compiling. Play the route once and measure again. |
