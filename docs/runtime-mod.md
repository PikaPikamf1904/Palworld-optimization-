# PalkitRuntime: how it fits together

**Status:** experimental. Every module is off until someone turns it on. No FPS gain has been measured.

The runtime is a UE4SS Lua mod in `mod/PalkitRuntime/`. palkit (Python) installs it, turns modules on
and off, and reads what it wrote. The two sides share only the files below, so either can change alone.
A native C++ mod was not possible: the engine headers UE4SS needs are in a restricted repository.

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
