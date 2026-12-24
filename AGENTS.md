# Notes for AI agents

Read this before you change anything. It applies to every agent, including Codex and Claude sessions.

## What this repo is

Tools and settings profiles for testing Palworld v1.1.1 performance. No settings have been compared in the game client yet; `docs/yoga-7i-results.md` holds the first recordings. Every setting is a hypothesis until a report in `results/` says otherwise.

## Layout

- `palkit/`: standard-library Python tool (run `python3 -m palkit --help` for its commands).
- `palkit.sh`, `palkit.cmd`: launchers.
- `config/settings.json`: profiles and setting values. Changed by the coordinator only.
- `my-settings/`, `results/`, `save-backups/`: made on the user's PC. Never commit them.
- `.github/workflows/tests.yml`: the tests on GitHub's free runners, on Linux and Windows.
- `diagnostics/ammo/`, `diagnostics/pc/`: read-only PowerShell checks for Windows.
- `docs/`: guides. `docs/architecture.md` says which file owns which job and what they pass to each other. `docs/low-end.md` has its sources in `docs/low-end-sources.md`.
- `tests/`: unittest files. `tests/live/`: shell checks that need Xvfb, MangoHud and Vulkan. unittest does not run them.
- `mod/PalkitProbe/`: optional UE4SS script. Never use it on official servers.
- `mod/PalkitRuntime/`: modular UE4SS Lua mod, every module off by default. `docs/runtime-mod.md` is the agreement between it and `palkit/modules.py`.
- `mod/PalkitFarSources/`: older server prototype, replaced by the `far-sources` module. Off by default and not in the packages.
- `tools/measure_palkit.py`: how fast palkit itself is. Synthetic data only.
- `tools/server/`: Linux harness that measures the dedicated server. Works only on its own copies.
- `packaging/build.py`: builds the Windows and Linux packages from the last commit.

## Hard rules

- Never push, merge into `main`, open a pull request, publish a release or make anything public without the owner's approval.
- Never touch real save files or the real `Engine.ini`. Tests use temporary folders and synthetic data.
- No anti-cheat or DRM bypass. No game assets in the repo.
- Never advise disabling security features, editing the registry for tuning, running debloat scripts, undervolting, or installing driver mods.
- No model names in any file.
- Do not invent results. Show what ran, with the real output. Say what was not run.
- Edit only the paths your task names. If you find a problem elsewhere, report it instead of fixing it.

## Code rules

- palkit uses the standard library only, and must run on Python 3.9 or newer.
- PowerShell scripts must run on Windows PowerShell 5.1 and PowerShell 7. Keep `.ps1` and `.cmd` files ASCII and CRLF (`.gitattributes` sets this). Other text files use LF.
- Name parameters in PowerShell calls. PSScriptAnalyzer flags positional ones.
- Keep diffs focused. No reformatting of code you did not change.

## Tests

Run these from the repository root:

```sh
python3 -m unittest discover -s tests
PATH=$PATH:/opt/pwsh python3 -W error -m unittest discover -s tests
```

The PowerShell tests are skipped when no PowerShell is found. A skipped test is not a pass, so say so in your report. Run only one palkit at a time in a checkout, tests and live checks included: they share palkit's lock.

Live Linux check (needs Xvfb, xdotool, vkcube, MangoHud and the lavapipe driver; exits 77 when a tool is missing):

```sh
tests/live/linux_capture.sh
```

## Evidence labels

- **Runtime**: run here, with the output shown.
- **Static**: read from a file or a linked source. Cite it.
- **Simulated**: from synthetic data or a model, not from the game.
- **Hypothesis**: expected, not measured.
- **Untested**: a suggestion with no evidence yet.

## Git

- One branch and one worktree per task, named `sprint/<task>`.
- Make focused commits. Use the trailer lines the owner gives.
- Do not run `git push`.

## Style

- Short, plain sentences. The reader is not an expert, so explain a term the first time you use it.
- Lead with the answer. Use a table for comparisons.
