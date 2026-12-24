# palkit: find out what slows Palworld, and undo anything you try

palkit records Palworld while you play, says what holds the frame rate back, and suggests settings in the order that is worth trying. Everything it changes can be put back.

**Version 0.5.1, a test version.** Built against Palworld v1.1.1. Free, open source, no account, nothing is sent anywhere.

> **No FPS gain is claimed.** No setting has been compared in the game yet. palkit shows what limits *your* PC and lets you measure whether a change helped.

```text
Palworld optimization kit
  1. Diagnose my game
  2. Optimize my game
  3. Check PC
  4. Check mod conflicts
  5. Manage optimization modules
  6. View results
  7. Export diagnostics
  8. Restore original settings
  9. Exit
```

It is a plain text menu. No browser and no web server is started.

## What works where

| Platform | State |
|---|---|
| Windows 10 and 11 | An earlier version recorded real play on [one laptop](docs/yoga-7i-results.md) (Intel Iris Xe). Versions 0.5 and 0.5.1 have not been used with the game yet. Its automatic tests also run on Windows. |
| SteamOS and Linux | Recording was tested with MangoHud on a normal Linux PC and a test program, not with Palworld |
| Steam Machine | Not tested. There is a [first-day plan](docs/steam-machine.md). |
| GeForce NOW | Cannot work. The game runs on NVIDIA's computers, so palkit can neither measure nor change it. |

## Install and start

1. Get the package for your system and unpack it. Details are in [INSTALL.md](INSTALL.md).
2. Windows: double-click `Start-Here.cmd`. Linux: run `./palkit.sh`.
3. Choose **1. Diagnose my game** and play as usual. palkit finds the game, records five minutes of play, stops by itself and shows what slows the game. It also makes a `.zip` you can send to someone.
4. Close the game. Choose **2. Optimize my game** and make a plan for a steady 30 FPS. Apply it, diagnose again in the same place, then choose **Compare**.

There is no public download yet. To build the packages yourself, see [Development](#development).

## Features

| Part | What it does | State |
|---|---|---|
| **Diagnose** | Records 5 minutes of normal play, or as long as you choose. The report is plain text; a page with charts is optional (`--html`). Names the limit (graphics, processor, memory, heat, a frame limit and more), how sure it is, and what happened around each freeze. | Ready to use |
| **AutoTune** | Makes a plan for your goal from your own recordings, applies it, and compares before and after. Says "cannot tell" when it cannot. | Ready to use, not yet tried with the game |
| **Profiles** | Sets of graphics settings, and your own. Lines that would make your PC draw more are left out. | Ready to use, effect not measured |
| **Live watch** | Names the limit while you play, and what to change next time | Ready to use, not yet tried with the game |
| **Crashes and mods** | Groups crash reports, lists mod loaders and mods, and moves one aside for a test without deleting it | Ready to use |
| **Save copies** | Copies saves, checks each copy, restores one after you confirm it | Ready to use |
| **Benchmarks** | Repeated runs in mixed order with a test for chance. The strictest comparison palkit has. | Ready to use |
| **Modules in the game** | A UE4SS mod that can change settings while playing | [Experimental](docs/runtime-mod.md), off by default. Refuses to change anything in a player's game until that exact version was tested. |

## Profiles

| Profile | For | Settings |
|---|---|---|
| Vanilla+ | Smoother loading while travelling, same picture | 2 |
| Balanced | Small cuts that are hard to notice | 10 |
| Performance | Clear visual cuts | 22 |
| Potato | Integrated graphics; everything that can go | 25 |
| Steam Machine | A careful start, the same as Vanilla+ until tested | 2 |
| Experimental | Trying one idea about texture loading. Not for daily play. | 2 |
| Custom | Your own, as a file you can share (`palkit tune import FILE`) | you choose |

**Already at Low in the game's menu?** Then most lines of a profile are left out, because the game does the same already. Resolution and FSR (which draws a smaller picture and enlarges it) matter more there. See [low-end laptops](docs/low-end.md).

## What has been measured

| What | Result | Kind |
|---|---|---|
| One laptop with Iris Xe, 1920 x 1200, everything at Low | 19 to 26 FPS, graphics chip 89 to 96% busy. The graphics chip is the limit. | Real play, one recording each |
| Dedicated server settings | [No setting gave a clear speed-up without a catch](docs/server-performance.md) | Server without players |
| Effect of any palkit setting on FPS | **Not measured** | |

How a fair comparison works is in [docs/benchmarking.md](docs/benchmarking.md): the same route, at least four runs each, mixed order, and a test for chance.

## Safety

- Profiles change only `Engine.ini`. **Restore** puts it back; settings you or the game changed in between are kept.
- Saves are only copied. A restore needs your confirmation, does not run while the game is open, and keeps your present saves under another name.
- Files of the game are never changed. A mod is only moved if you confirm it, and can be put back.
- palkit starts no browser and no web server. The pages of 0.5.0 still exist, only as the command `palkit window`.
- A `.zip` for sending never holds saves. Account names, Steam ids, addresses and folder names are replaced.
- **Never use UE4SS or the modules on official servers.** Pocketpair prohibits mods there and may ban accounts.

## If something goes wrong

| Problem | Try |
|---|---|
| The game looks wrong or will not start after a change | Close it, then **Restore original settings**, or `palkit restore` |
| Crashes | **6. View results** > Crashes shows them grouped, with what to try |
| Endless ammo, or you cannot jump | **4. Check mod conflicts** has a guided test. The cause is not known, so palkit offers no fix. |
| Windows asks for another person's password | Do not enter it. See [INSTALL.md](INSTALL.md). |

## Commands

On Linux use `./palkit.sh` in place of `.\palkit`. `palkit --help` lists them all.

```powershell
.\palkit diagnose                      record 5 minutes of play (--mode detailed: 20)
.\palkit results --open NAME --html    a report as a page with charts, in your browser
.\palkit diagnose --watch recommend --fps 30
.\palkit tune plan --fps 30           make a plan; then: tune apply, tune compare, tune keep or undo
.\palkit apply potato                 apply a profile (close Palworld first)
.\palkit restore                      undo palkit's settings and turn its modules off
.\palkit saves backup                 copy your saves and check the copy
.\palkit troubleshoot                 crashes, mods and what to try
.\palkit session travel --arms vanilla,balanced
.\palkit bundle                       a .zip without private details
```

## Guides

[Install](INSTALL.md) · [Benchmarking](docs/benchmarking.md) · [Low-end laptops](docs/low-end.md) · [Steam Machine](docs/steam-machine.md) · [What to test on real machines](docs/hardware-checklist.md) · [Modules](docs/runtime-mod.md) · [Server measurements](docs/server-performance.md) · [Ammo test](diagnostics/ammo/README.md) · [PC check](diagnostics/pc/README.md) · [Research](docs/assessment.md)

## Roadmap

1. Use 0.5.1 on the first laptop: FSR off and on, then a full comparison.
2. First recordings on a Steam Machine.
3. Test the modules in a player's game on a throwaway world, one at a time.
4. A public release, once the first two are done.

## Development

Needs Python 3.9 or newer and nothing else.

```sh
python3 -m unittest discover -s tests    # PowerShell and Lua tests are skipped if those are missing
python3 packaging/build.py               # packages in dist/, built from the last commit
```

Contributions are welcome. Read `AGENTS.md` in the source repository for the rules and [`docs/architecture.md`](docs/architecture.md) for how the parts fit. Please send numbers from `palkit session` with any claim that a setting helps, and never send saves or game files.

## Licence

[MIT](LICENSE). Third-party software is listed in [THIRD_PARTY.md](THIRD_PARTY.md). Palworld belongs to Pocketpair, Inc., which has no connection with this project.
