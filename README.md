# Palworld optimization

Tools for finding out what makes Palworld slow, and settings profiles that can be undone completely. Built against v1.1.1.

**No settings have been compared in the game yet.** Three first recordings exist from [one laptop](docs/yoga-7i-results.md). Every setting here is a hypothesis until a report in `results/` says otherwise. No FPS gain is claimed.

**GeForce NOW:** the game runs on NVIDIA's computers, so palkit cannot measure it or change its settings. Use palkit on a PC or Steam Machine that runs the game itself.

**Start here:** [install](INSTALL.md), then double-click `Start-Here.cmd` (Windows) or run `./palkit.sh` (Linux) and choose **Diagnose my game**. Play as usual for a few minutes. palkit then says what slows the game, how sure it is, and the one thing to try next.

| Part | What it does |
|---|---|
| [`docs/runtime-mod.md`](docs/runtime-mod.md) | Experimental modules for the running game. All off by default, and not usable on a player's PC yet. |
| [`docs/hardware-checklist.md`](docs/hardware-checklist.md) | What to test on real machines, in order |
| [`docs/benchmarking.md`](docs/benchmarking.md) | Measure, compare and apply settings |
| [`diagnostics/ammo`](diagnostics/ammo/README.md) | 5-minute test for the infinite-ammo bug. Read-only. |
| [`diagnostics/pc`](diagnostics/pc/README.md) | Read-only check of a Windows PC, with advice |
| [`docs/low-end.md`](docs/low-end.md) | Intel Iris Xe laptops |
| [`docs/steam-machine.md`](docs/steam-machine.md) | Steam Machine plan, first-day checklist, troubleshooting |
| [`docs/server-performance.md`](docs/server-performance.md) | Dedicated server measurements |
| [`mod/PalkitProbe`](mod/PalkitProbe) | Optional UE4SS script that checks whether settings took effect |
| [`docs/assessment.md`](docs/assessment.md) | Background research |

## Commands

On Linux, use `./palkit.sh` in place of `.\palkit`.

```powershell
.\palkit diagnose             record normal play and say what slows the game
.\palkit results              list earlier diagnoses, or open one
.\palkit troubleshoot         show mods, crashes and what to try
.\palkit modules              list the experimental modules
.\palkit restore              undo palkit's settings and turn its modules off
.\palkit check                look for anything that would spoil a benchmark
.\palkit list                 show profiles and what each setting costs visually
.\palkit apply low-end        apply a profile (close Palworld first)
.\palkit apply low-end --skip foliage-density
.\palkit status               show what is applied
.\palkit remove               undo everything
.\palkit session travel --arms vanilla,low-end
.\palkit backup-saves         copy your saves and verify the copy
.\palkit bundle               pack results into one .zip without private details
```

Profiles change only `Engine.ini`, with a small record and a copy of the file beside it. The optional module mod adds its own folder to the game's `Mods` folder, only when you install it. Saves and the game's own files are never written to. `palkit remove` puts the file back exactly. If you or the game changed the file in between, those changes stay and only palkit's settings are undone.

Do not use UE4SS, the script or the modules on official servers: Pocketpair prohibits mods there and may ban accounts.

## Development

Needs Python 3.9 or newer and nothing else.

```sh
python3 -m unittest discover -s tests    # PowerShell and Lua tests are skipped if those are missing
python3 packaging/build.py               # packages in dist/, built from the last commit
```

`AGENTS.md` in the source repository describes the rules for contributors and coding agents. Third-party software is listed in [`THIRD_PARTY.md`](THIRD_PARTY.md).
