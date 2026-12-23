# Palworld optimization

Tools for finding out what makes Palworld slow, and settings profiles that can be undone completely. Built against v1.1.1.

**No client benchmark has been run yet.** Every setting here is a hypothesis until a report in `results/` says otherwise.

| Part | What it does |
|---|---|
| [`diagnostics/ammo`](diagnostics/ammo/README.md) | Finds the cause of the infinite-ammo bug. Read-only. |
| [`palkit`](docs/benchmarking.md) | Records, compares and applies settings |
| [`docs/low-end.md`](docs/low-end.md) | Intel Iris Xe laptops |
| [`docs/steam-machine.md`](docs/steam-machine.md) | Steam Machine plan and first-day checklist |
| [`mod/PalkitProbe`](mod/PalkitProbe) | Optional UE4SS script that checks whether settings took effect |
| [`docs/assessment.md`](docs/assessment.md) | Background research |

## Quick start

Needs Python 3.9 or newer and nothing else. On Windows: `winget install Python.Python.3.13`. SteamOS should already have it.

Open a terminal in this folder. On SteamOS, use `./palkit.sh` in place of `.\palkit`.

```powershell
.\palkit info                 show this PC and the Steam build number
.\palkit list                 show profiles and what each setting costs visually
.\palkit apply low-end        apply a profile (close Palworld first)
.\palkit apply low-end --skip foliage-density
.\palkit status               show what is applied
.\palkit remove               undo everything
```

Only `Engine.ini` is changed. Saves and game files are never touched. `palkit remove` is the way to undo changes. As a spare, the file as it was before the last fresh `apply` is kept beside it as `Engine.ini.palkit-backup`.

Do not use the UE4SS script on official servers: Pocketpair prohibits mods there and may ban accounts.

## Tests

```sh
python3 -m unittest discover -s tests
```

PowerShell and Lua tests are skipped when those programs are not installed.

No third-party code or game files are included.
