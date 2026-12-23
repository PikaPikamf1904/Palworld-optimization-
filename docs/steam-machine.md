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
| Game under Proton | Steam rates Palworld Deck Verified | Use Steam's default Proton first; change it only for a specific fault |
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
- [ ] Write down the SteamOS version, Proton version, output resolution and refresh rate.

### 2. Set up the kit (15 min, Desktop Mode, keyboard connected)

- [ ] Copy this folder to the home folder.
- [ ] `python3 --version` shows 3.9 or newer.
- [ ] `./palkit.sh info` shows a `game_build_id`, a `proton` version, and a GPU with about 8 GB VRAM.
- [ ] `./palkit.sh steamos`, then paste the launch option into Steam.
- [ ] Start the game, press Left Shift + F2, and check that a CSV appears in `mangohud-logs`.
- [ ] If none appears in Gaming Mode, try Desktop Mode and note which one works.

### 3. Baseline (45 min)

- [ ] Copy `SaveGames` somewhere safe. The game autosaves during benchmarks.
- [ ] Choose a 2-minute travel route and a fixed spot in your biggest base.
- [ ] `./palkit.sh session travel --arms vanilla --runs 5`
- [ ] `./palkit.sh session large-base --arms vanilla --runs 5`
- [ ] Look at GPU use, VRAM and P99 frame time.

### 4. First comparison (1 hour)

- [ ] `./palkit.sh session travel-compare --arms vanilla,steam-machine --runs 5`
- [ ] Watch for late-loading ground or buildings.
- [ ] `./palkit.sh remove`, then `./palkit.sh status` says nothing is applied.

### 5. Optional: UE4SS (30 min)

- [ ] Install UE4SS and PalkitProbe, then use this single launch option (it replaces the logging one): `WINEDLLOVERRIDES="dwmapi=n,b" %command%`. Load a world.
- [ ] `./palkit.sh verify path/to/UE4SS.log`
- [ ] Check the controller still works.
- [ ] Remove the UE4SS files and put the logging launch option back. Check that the game starts normally.

### Send back

- The `results` folder and the output of `./palkit.sh info`
- Anything that crashed or looked wrong, with the time it happened
