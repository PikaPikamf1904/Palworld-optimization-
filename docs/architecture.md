# How palkit 0.5 fits together

For people who work on the code. Each part below is the agreement between parts, so either side can
change alone. If an agreement has to change, change this page first.

```
recorder ─► frames.csv, counters.csv, watch.csv, events.jsonl
               │
               ├─► live (while recording) ─► tuner ─► live-settings module, or "next launch"
               ▼
           analysis ─► report.json / report.txt ─► history ─► regress ─► autotune ─► profiles ─► Engine.ini
```

Where things are kept: recordings in `results/`, copies of saves in `save-backups/`, own profiles (`profiles.json`) and
AutoTune's state (`tuning.json`) in `my-settings/`. None of them is committed or packed for sending, except a recording.

Rules for every part: standard library only, Python 3.9 or newer, no network, plain dicts and lists between
parts, decisions in functions that touch neither the disk nor the game, `None` for "not measured" (never 0).

## Files that own a job

| File | Job |
|---|---|
| `palkit/tuner.py` | Decide from numbers alone: which limit, whether to act, which setting next |
| `palkit/autotune.py` | The user's tuning: baseline, plan, apply, compare, keep or undo |
| `palkit/hardware.py` | What kind of PC this is and which target suits it |
| `palkit/regress.py` | Compare recordings and say better, worse or cannot tell |
| `palkit/live.py` | Watch a running game and pass the numbers to the tuner |
| `palkit/profiles.py`, `config/settings.json` | Settings, profiles, custom profiles, undo |
| `palkit/backup.py` | Copies of saves |
| `palkit/pressure.py` | Memory measurements and memory pressure states |
| `palkit/modules.py`, `mod/PalkitRuntime/` | The mod in the game ([runtime-mod.md](runtime-mod.md)) |
| `palkit/commands.py` | The terminal commands `tune` and `saves` |
| `palkit/diagnose.py`, `analysis.py`, `captures.py`, `recorder.py` | Record and analyse |
| `palkit/history.py`, `crashes.py`, `facts.py`, `webreport.py` | Past sessions, crashes, inventory, report page |
| `palkit/menu.py`, `dialogs.py`, `__main__.py` | What the user sees: the menu in the terminal, and the commands |
| `palkit/webui.py`, `palkit/web/` | The same jobs on pages in a browser. Only the command `window` loads them |

## The result of an analysis (`report.json`)

Every key of 0.4 stays. New keys:

- `limit`: one of `graphics`, `processor`, `memory`, `heat`, `storage`, `frame-limit`, `background`, `loading`,
  `mod-conflict`, `mixed`, `not-gameplay`, `unknown`. The one thing that holds the frame rate back.
- `record`: the history record below.

## History record

`history.record(result) -> dict` makes one. `history.records() -> [dict]`, newest first, reads them from the
recordings. Any number may be `None`.

```json
{"format": 1, "id": "diagnose-20261224-120000", "when": "2026-12-24T12:00:00", "scenario": "",
 "limit": "graphics", "confidence": "high", "play_s": 580, "steady_s": 520,
 "metrics": {"avg_fps": 0, "median_fps": 0, "low_1pct_fps": 0, "low_01pct_fps": 0, "p95_ms": 0, "p99_ms": 0,
             "hitches_per_min": 0, "stutters_per_min": 0, "gpu_busy_pct": 0, "ram_free_min_gb": 0,
             "game_ram_max_gb": 0, "launch_s": 0},
 "blocks_ms": [33.1, 33.4],
 "context": {"palkit": "0.5.0", "game_build": "", "hardware": "", "resolution": "", "settings_sha": "",
             "profile": "", "modules": {"profiler": {"level": "low"}}, "mods": [], "frame_limit": null, "on_battery": null,
             "live_changes": false}}
```

- `metrics` come from steady play. `blocks_ms` is the mean frame time of each full 10 s of steady play, in order.
- `history.differences(a, b) -> [str]`: plain sentences on why two records are not directly comparable. Empty
  means nothing speaks against it; it does not prove that the same thing was played.

- `live_changes` is true when palkit changed settings during the recording (from `live.json`). Such a recording is
  no starting point for a tuning and is not compared.

## What the tuner sees

`tuner.Window`: `seconds`, `frames`, `median_ms`, `p95_ms`, `p99_ms`, `gpu_busy_pct`, `cap`, `state`
(`play`, `menu`, `loading`, `unknown`), `memory` (a pressure state), `heat` (true, false or `None`),
`background_pct`. Live windows and finished recordings both turn into this.

## Watching while recording

`diagnose.run(..., observer=None)`. If given: `observer.begin(folder, status)` once when recording starts,
`observer.look(now, sample)` at every look (`now` = seconds since `capture_epoch`, `sample` = the row written to
`watch.csv`), and `observer.close(reason)` once. An error inside the observer is reported once, ends the observer
and never the recording.

## Memory

`pressure.sample(pid) -> dict` with only what could be read: `ram_total_gb`, `ram_available_gb`,
`commit_used_gb`, `commit_limit_gb`, `game_ram_gb` (working set), `game_private_gb`, `vram_dedicated_gb`,
`vram_shared_gb`, `pages_in_per_s`. Shared graphics memory is ordinary memory: it is never added to anything.
`pressure.Monitor().add(t, sample) -> {"state", "why", "since"}` with the states `normal`, `elevated`, `high`,
`critical`, `unknown`.

## What the screens call

All in `palkit/autotune.py`, all return plain data, all raise `ValueError` or `RuntimeError` with a sentence that can
be shown. The caller holds `system.only_one()` for those marked *.

| Call | Gives |
|---|---|
| `overview()` | `hardware`, `profiles`, `applied`, `targets`, `priorities`, `choice`, `recommended`, `tuning` |
| `propose(target_fps, priority, floor)` * | a plan, saved but not applied |
| `apply_plan(plan_id)` * | applies it; the game must be closed |
| `evaluate()` * | compares the recordings made since with the baseline |
| `keep()` *, `undo()` * | ends the tuning, with or without the changes |
| `apply_profile(name, skip)` *, `restore()` * | profiles |
| `save_custom(name, title, values)` *, `delete_custom(name)` *, `export_custom(name)`, `import_custom(text)` * | own profiles |

Shapes:

- **profile**: `id`, `title`, `description`, `hardware`, `limitations`, `visual`, `validation`, `restore`,
  `experimental`, `custom`, `changes` (list of **change**).
- **change**: `id`, `cvar`, `value`, `usual`, `goal`, `visual_cost`, `risk`, `evidence`, `when` (`launch` or `live`),
  `cost` (0 to 3, how much is lost to the eye), `min`, `max`.
- **plan**: `id`, `state` (`needs-baseline`, `proposed`, `applied`, `kept`, `undone`), `target_fps`, `budget_ms`,
  `priority`, `floor`, `limit`, `headline`, `steps` (`kind` is `setting` or `in-game`, plus `title`, `why`,
  `visual_cost`, `when`, `done`), `explain` and `doubts` (lists of sentences), `next` (one sentence).
- **evaluation**: `verdict` (`better`, `worse`, `no-difference`, `cannot-tell`), `sure` (`tested`, `suggested`,
  `none`), `rows` (`metric`, `before`, `after`, `change_pct`, `verdict`), `doubts`, `advice` (`keep`, `undo`, `repeat`).

`propose` refuses while a plan is applied. Recordings of another situation, game version or PC never get a verdict
(`regress.unlike`). `evaluate` adds `suspects` (titles) when it got worse, and `target_met`.
`undo` returns `kept` (values the user changed by hand) and `menu` (what to put back in the game's menu).
`apply_profile` and each **profile** list `skipped`: `id`, `title` and `why` a line is left out.

## Save backups

`backup.everything()` lists them (`name`, `when`, `label`, `complete`, `files`, `mb`, `accounts`, `worlds`).
`backup.backup(label="")` *, `relabel(folder, label)` *, `verify(folder)`, `old(keep)`, `delete(names)` *,
`restore(name, confirmed)` *, `leftovers()`. `delete` and `restore` are called only after the user confirmed that exact
backup. Restoring renames the present saves and never deletes them.

## The live watcher

`palkit diagnose --watch observe|recommend|adapt --fps N` makes `live.observer(...)` the observer. It writes `live.json`
into the recording's folder every 4 seconds: `asked`, `mode` (what it really does), `note` (why that differs),
`state` (`running`, `ended`), `now` (`fps`, `p95_ms`, `gpu_busy_pct`, `limit`, `decision`, `why`), `events` and `summary`
(`limits_pct`, `over_budget_pct`, `in_use`, `next_start`: steps for the next start).

## Runtime mod additions

- A module may set `live_options = true`: when only its options change, it is not restarted. `ctx.opts` is replaced
  and the next `step` sees it.
- An option in `modules.json` may have `"default": null`. It is then absent unless `settings.txt` names it.
- `gc-pacing.pressure` (choice of the pressure states) tells the mod what palkit measured, because scripts cannot
  read memory. `unknown` and an old value both mean the game's own interval.
- `live-settings` applies picture settings that palkit's tuner asks for. They come with a time (`set-at`) and are given
  back two minutes after palkit was last heard from. Optimization rules apply: tested programs only.
