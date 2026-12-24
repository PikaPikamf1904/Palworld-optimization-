# PalkitRuntime: how it fits together

**Status:** experimental. Every module is off until someone turns it on. No FPS gain has been measured.

The runtime is a UE4SS Lua mod in `mod/PalkitRuntime/`. palkit (Python) installs it, turns modules on
and off, and reads what it wrote. The two sides share only the files below, so either can change alone.
A native C++ mod was not possible: the engine headers UE4SS needs are in a restricted repository.

**No optimization can run on a player's game yet.** Optimizations are switched on only for a program
file whose exact size has been tried. So far that is the Windows dedicated server alone. A player's
program gets the profiler and nothing else until its size is known and tested. This is intended.

## Files

| File | Written by | Read by |
|---|---|---|
| `mod/PalkitRuntime/modules.json` | developers | palkit |
| `Mods/PalkitRuntime/settings.txt` | palkit, or by hand | the runtime |
| `Mods/PalkitRuntime/events.jsonl`, `events.old.jsonl` | the runtime | palkit |
| `Mods/PalkitRuntime/enabled.txt` | palkit | UE4SS (loads the mod) |

## modules.json

A list under `"modules"`. Each entry:

| Key | Meaning |
|---|---|
| `id` | same as the file name in `Scripts/modules/`, small letters, digits and `-` |
| `title`, `description` | plain words for the menu |
| `kind` | `profiler` (only reads) or `optimization` (changes something) |
| `sides` | list of `client`, `listen`, `server`. The runtime refuses anywhere else |
| `experimental` | `true` until a benchmark on real hardware says otherwise |
| `risk` | one sentence: what could go wrong |
| `evidence` | one sentence: what was and was not tested |
| `options` | object: option name → `{"type": "number" or "choice", "default", "min", "max", "choices", "help"}` |

Also at the top level: `"runtime"` (version), `"format": 1`, and `"game_files"`: tested program file
name → size in bytes. The runtime and palkit both refuse to turn on optimizations for any other size.

Two things an entry may also have:

- An option may have `"default": null` (no default in the Lua file either). It is then **absent** unless
  `settings.txt` names it.
- A module may set `live_options = true` in its Lua file. When only its options change, it is not
  restarted: `ctx.opts` is replaced and the next `step` runs at once. Restarting would put its console
  variables back and set them again. A value out of range still turns the module off. A module that
  was refused is tried again when its options change, and the same refusal is written only once.

## settings.txt

UTF-8 or ASCII, one `name=value` per line. `#` starts a comment. Unknown names, repeated names and values out of range are
reported as events and ignored; a bad value turns that one module off, never the game.

```
format=1
profiler=on
profiler.level=low
far-sources=off
```

A module not named is off. A missing file, or a `format` other than 1, means everything is off. The
runtime looks at the file again every 10 seconds or so, so a module can be switched off while playing.

## events.jsonl

One JSON object per line, in ASCII. Always `t` (Unix seconds), `up` (seconds since the runtime started, 3 decimals),
`ev` (name) and, for module events, `mod`. When the file reaches 1 MB it becomes `events.old.jsonl`
and a new one starts, so there are never more than 2 MB. A last line cut short by a crash must be ignored.

| `ev` | Extra keys |
|---|---|
| `start` | `runtime`, `format`, `side`, `game_file`, `game_size`, `known_game` (true or false) |
| `module` | `state`: `on`, `off`, `refused` or `failed`; `why` |
| `setting` | `name`, `why`: a line of settings.txt that was not used |
| `sample` | `level`, and measured numbers. A number that is an estimate has a name ending in `_est` |
| `action` | `what`, `count`, and optionally `why`: an optimization changed something |
| `cost` | `ms_total`, `calls`, `ms_max`: time spent in this module since the last `cost` event |
| `world` | `state`: `changed` |
| `stop` | none. Written when UE4SS unloads the mod, if it gives the chance |

A module that fails is switched off, undoes what it can, and reports `failed`. The others go on.

## Details palkit can rely on

- `side` is `server`, `listen` (hosting, or playing alone) or `client`. It is `unknown` if no world
  appeared within two minutes.
- A name written twice counts the first time only. The second is reported.
- `mod` is `core` for the runtime itself, in `module` and `cost` events.
- Some `action` events carry more keys: `total` and `scan_ms` (far-sources), `actor_ms` and
  `priority_ms` (stream-pacing).
- A `failed` module stays off until the game restarts.
- While a world loads, modules that only change settings put them back (`off`, then `on` again).
  `far-sources` waits, and never touches an object from a world that is gone.

## Console variables: who set a value matters

The engine ranks who set a console variable (a named engine setting). A value set by a console
command outranks the one set by the game's own menu (**Static**: Unreal Engine's set-by priority;
not tried with Palworld's menu here).

- A setting that palkit changed while the game runs **cannot be changed from the game's menu
  again until the game is restarted**.
- Putting a value back is also done by command, so it restores the value but not the menu's say over it.

## How it stays out of the game's way

A script fault inside the engine cannot be caught, so the design avoids the known ways to cause one.

| Rule | Why |
|---|---|
| Two threads take turns: the background loop ends when it asks for a turn on the game thread, and the turn starts it again | both share one script memory, and UE4SS 3.0.1 lets them run at the same moment. Seen in the server: 28 of 30 turns overlapped without a wait, 0 of 30 with it |
| The mod's own script memory is collected only at chosen moments | so that no collection runs while the other thread is busy |
| Shared variables only ever hold numbers | UE4SS frees the old value as the new value's type (see below) |
| No game object is kept from one turn to the next | the game can destroy it at any time |
| Nothing is asked for text | some text functions return rubbish (see below) |
| No hooks and nothing every frame | cost and risk |

Each call into UE4SS to run on the game thread leaves a small entry behind in UE4SS 3.0.1. In the
server this was about 63 bytes of script memory per turn: a few MB a day at one turn a second.

## Tested in a real server

**Runtime**, 2026-12-24. Windows v1.1.1.106792 dedicated server with UE4SS 3.0.1 under Wine, two CPU
cores, a synthetic world with 28 bases, **no player connected**. Nothing here says anything about a
player's game.

**Proof run** (one start, commit 19ac55b). A separate observer script read the live values itself, so
the table does not rest on the runtime's own log.

| Step | Far sources off (of 28) | GC interval s | Actor budget ms | Priority time ms |
|---|---|---|---|---|
| Before any module (world 28 s old) | 0 | 30 | 5 | 15 |
| All four modules on | 28 | 60 | 3 | 5 |
| Switched off while running | 0 | 30 | 5 | 15 |
| Switched on again | 28 | 60 | 3 | 5 |
| Bad values for profiler, gc-pacing and stream-pacing; far-sources left on | 28 | 30 | 5 | 15 |

- A test module that fails on purpose changed a fourth setting, was stopped after its error, and that
  setting went back. The other modules kept running.
- Each bad line was reported with a reason and turned off only its own module.
- The server shut down cleanly (12 s) with no crash folder. **No `stop` event was written**: this UE4SS
  does not tell the mod that it is closing.
- One `far-sources` search took about 0.1 s of the game thread, and so did one object count at level
  `high`. The other modules' calls took 0 to 2 ms.
- The profiler counted 84 streaming sources, 28 base camps and 841 work items.


**Stability runs** (commit 19ac55b, a second copy of the same server, every module on, profiler at `high`):

| Start | Length | Modules switched | Crashes |
|---|---|---|---|
| 1 | 300 s | all of them, off or on every 30 s, 10 times | 0 |
| 2 | 60 s | no | 0 |
| 3 | 60 s | no | 0 |

### What the mod itself costs

**Runtime**, 2026-12-24, same server and world, no player. Processor time of the whole server in percent of
one core; other test programs ran on the machine at the same time, so the numbers are rough.

| Setup | Windows measured | Average | Lowest to highest |
|---|---|---|---|
| No mod loader | 3 starts, 45 s each | 121.6 | 108.0 to 129.4 |
| UE4SS, no palkit mod | 3 starts, 45 s each | 121.8 | 103.8 to 135.6 |
| PalkitRuntime, every module off | 4 times 30 s in one start | 131.4 | 125.7 to 136.5 |
| Profiler, level low | 4 times 30 s in the same start | 133.4 | 130.6 to 134.5 |
| Profiler, level high | 4 times 30 s in the same start | 132.5 | 130.4 to 135.5 |

The differences are smaller than the spread, so no cost was shown and none is ruled out. Compare only rows from
the same kind of start: the mod rows come from one single start. Short pauses do exist: one call at level `high`
took 0.14 s. That is the cost of the mod, not a gain or loss in a player's game.

### A crash found in testing, and fixed

The first proof run crashed the server about a minute after start (access violation, reading
`0xffffffffffffffff`). It happened when a module was switched off and its setting was put back.

Cause: the runtime stored the old value in a UE4SS shared variable as a number, and later stored `""`
over it to mean "empty". UE4SS deletes the old value as the **new** value's type, which damages the
game's memory. The source of a newer UE4SS does the same.

| Test in the server | Result |
|---|---|
| number, then `""`, 200 times in one turn | crashed in the first turn, same error |
| numbers only, 4,000 writes | no crash |
| Stress: a turn every 20 ms, all modules, settings flipped every 6 s, old code | crashed 61 s after start |
| The same, fixed code | no crash in 216 s, 30 flips, over 6,000 turns |

Any mod that does this can crash the same way.

## Not tested

- Any player's game, any client program, any connected player.
- Teleport detection with a real player.
- Switching to another world (only in the fake game of the unit tests).
- A wrong program size in the real server (only in the unit tests).
- FPS, hitches as a player sees them, and whether anything goes missing near a base with `far-sources` on.
- Long sessions. The longest run above is five minutes.
- Frame time of the render thread and time per Pal or per function: scripts cannot reach them.
