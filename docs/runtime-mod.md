# PalkitRuntime: how it fits together

**Status:** experimental. Every module is off until someone turns it on. No FPS gain has been measured.

The runtime is a UE4SS Lua mod in `mod/PalkitRuntime/`. palkit (Python) installs it, turns modules on
and off, and reads what it wrote. The two sides share only the files below, so either can change alone.
A native C++ mod was not possible: the engine headers UE4SS needs are in a restricted repository.

**No optimization can run on a player's game yet.** Optimizations are switched on only for a program
file that has been tried (see "Which game programs are trusted"). So far that is the Windows dedicated
server alone. A player's program gets the profiler and nothing else until it has been tested. This is
intended.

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

Also at the top level: `"runtime"` (version), `"format": 1`, `"game_files"` (tested program file name →
size in bytes) and `"game_headers"` (the same name → three numbers from the file's header).

Three things an entry may also have:

- An option may have `"default": null` (no default in the Lua file either). It is then **absent** unless
  `settings.txt` names it.
- A module may set `live_options = true` in its Lua file. When only its options change, it is not
  restarted: `ctx.opts` is replaced and the next `step` runs at once. Restarting would put its console
  variables back and set them again. A value out of range still turns the module off. A module that
  was refused is tried again when its options change, and the same refusal is written only once.
- An option may have `"stamp_of": "<other option>"`. palkit sets it to the current time (Unix seconds)
  whenever it sends that other option. The Lua file does not have this key.

## Which game programs are trusted

A program is trusted only when its **size** and three numbers from its Windows header all match:
the link time stamp, the size in memory and the checksum. The runtime reads them in `engine.lua`,
palkit in `modules.py`. A game update changes them, so optimizations stop by themselves until the new
build has been tried. These numbers are no proof that a file is unchanged: a patch that keeps the
size and leaves the header alone still matches.

A refusal says which kind it is. In the events the word is `reason`; palkit uses the same words.

| `reason` | Meaning |
|---|---|
| `version` | the right program name, but another size or header |
| `untested` | a program that was never tried (a player's game) |
| `file` | the program or a module file was not found |
| `side` | the module is not made for this kind of game |
| `start` | the module itself said no, or failed while starting |
| `error` | the module failed while running |

palkit has further words for what only it can see (`running`, `loader`, `platform`).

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
| `start` | `runtime`, `format`, `side`, `game_file`, `game_size`, `game_time_stamp`, `game_image_size`, `game_checksum`, `known_game` (true or false) |
| `module` | `state`: `on`, `off`, `refused` or `failed`; `why`; on `refused` and `failed` also `reason` |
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
- Some `action` events carry more keys: `total`, `scan_ms` and, when a base could not be read,
  `unread` (far-sources); `actor_ms`, `priority_ms`, `reason_text` and `speed_m_s` (stream-pacing, where
  `why` is the state); `state` (gc-pacing).
- A line of settings.txt that was not used is reported once, not again each time the file is written.
- A `failed` module stays off until the game restarts.
- While a world loads, modules that only change settings put them back (`off`, then `on` again).
  `far-sources` waits, and never touches an object from a world that is gone.

## How `stream-pacing` decides

It looks once a second at where each player's character is. The rules are in `stream-policy.lua`,
which calls nothing in the game. Values are the defaults (actor / priority, in ms per frame).

| State | When | Budgets |
|---|---|---|
| `idle` | nobody there for 3 s | the game's (5 / 15) |
| `normal` | standing, walking, running | 3 / 5 |
| `fast` | 14 m/s or more, held for some seconds | 4 / 10; from 28 m/s: 5 / 15 |
| `recovery` | after a jump of 150 m or more, or 20 new map areas within 5 s: 20 s, then down in steps | 5 / 15, then 4 / 10 |
| new world | the runtime stops every module, so all goes back, and starts it again | the game's, then as above |
| `unknown` | players there, but no position readable | the game's |

- A speed is the middle value of the last 6 seconds of looks, with real time stamps. A late look, a new
  character (mounting, respawn) or a lost position does not count as speed.
- It rises after 1 s and falls after 5 s, one step at a time, and only below 70% of the limit that
  raised it. So it does not flap around a limit.
- With several players the fastest one decides.
- The raise never goes above the values the game itself uses (5 / 15), unless you set `burst-*-ms`
  higher.
- **Hypothesis:** the speeds that count as fast (14 and 28 m/s) are guesses about mounts and flying.
  Nothing here was tried with a moving player.

## How `gc-pacing` decides

It looks every 5 s. The rules are in `gc-policy.lua`, which calls nothing in the game.

| State | When | Interval |
|---|---|---|
| `active` | players connected | `busy-interval` (60 s), never shorter than the game's |
| `idle` | nobody connected, or they cannot be counted | the game's (30 s) |
| `loading` | 20 new map areas within 6 s: for `calm-seconds` | the game's |
| `pressure` | memory `high`, `critical`, `unknown`, or a measurement older than 120 s | the game's |
| `recovery` | for `calm-seconds` after memory was short | the game's |
| new world | the runtime stops every module, so all goes back, and starts it again | the game's, then as above |

- Memory `elevated` gives half the raise (45 s). With no `pressure` option at all, nothing measures
  memory and only the other rules apply.
- A shorter interval is applied at once. A longer one waits at least 30 s after the last change.
- If a clean-up is already overdue when the interval is shortened, the engine does it on the next
  frame (**Static**: how the engine's timer works; not timed here).
- Scripts cannot read the game's memory use. palkit measures it (`palkit/pressure.py`) and sends
  `pressure`; `pressure-at` is when.

The trade-off, measured on the **Linux** server with 122 Pals and no players
(`docs/server-performance.md`, 5a): at 120 s instead of 30 s each pause was longer (+20% and +44% in
two series of a few pauses each), while the total stopped time still fell (by 70% and 64%). That is why
the raise is moderate and is taken back whenever memory use or a longer pause would matter.
**Not measured:** 60 s, this module's effect on the Windows server's pauses, or any run with players.

## `live-settings`

palkit's tuner asks for picture settings by naming them as options (`live-settings.shadow-distance=0.6`).
The module sets **one a second**, so a set of changes is spread out. An option that is taken away gives
that setting its old value back, and switching the module off gives all of them back. It has no default
for anything: without options it changes nothing. If the game does not accept one value, the whole
module stops and everything it changed goes back.

palkit sends the time with its values (`set-at`) and repeats it every 45 seconds. The module gives back values
that it has not heard about for **two minutes**, so nothing stays when palkit is closed by force. Values you
write by hand have no `set-at` line and stay until you take them away.
The two are never mixed: while values written by hand are there, palkit does not change settings during play.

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

**Proof run** (one start, the mod as in commit 21b8060). A separate observer script read the live values itself, so
the table does not rest on the runtime's own log.

| Step | Far sources off (of 28) | GC interval s | Actor budget ms | Priority time ms |
|---|---|---|---|---|
| Before any module | 0 | 30 | 5 | 15 |
| All modules on | 28 | 60 | 3 | 5 |
| Switched off while running | 0 | 30 | 5 | 15 |
| Switched on again | 28 | 60 | 3 | 5 |
| Bad values for profiler, gc-pacing and stream-pacing; far-sources left on | 28 | 30 | 5 | 15 |

- A test module that fails on purpose changed a fourth setting, was stopped after its error, and that
  setting went back. The other modules kept running.
- Each bad line was reported with a reason and turned off only its own module.
- Picture values of `live-settings` followed too: change, removal, all off, a bad value and values with a time 300 s
  old each gave the first values back.
- Values that palkit sent once and never repeated stayed for 100 s and were gone 125 to 130 s after their time.
- In an earlier run (commit 19ac55b) the server shut down cleanly (12 s) with no crash folder. **No `stop` event was written**: this UE4SS
  does not tell the mod that it is closing.
- One `far-sources` search took about 0.1 s of the game thread, and so did one object count at level
  `high`. The other modules' calls took 0 to 2 ms. (Also 19ac55b; the newer call times are below.)
- The profiler counted 84 streaming sources, 28 base camps and 841 work items.

**Stability runs** (the earlier commit 19ac55b, a second copy of the same server, every module on, profiler at `high`):

| Start | Length | Modules switched | Crashes |
|---|---|---|---|
| 1 | 300 s | all of them, off or on every 30 s, 10 times | 0 |
| 2 | 60 s | no | 0 |
| 3 | 60 s | no | 0 |

**Switching run** (the mod as in commit 21b8060, one start). For 625 s the settings were replaced every 12 s, 52
times: all modules on, other values, profiler at `high` with object counts, bad values, an old time, all off.

- The server stayed up and left no crash folder. No module failed, except the test module that fails on purpose.
- The observer's 124 readings held only first values or values that had been asked for.
- With everything off at the end, all 22 variables had their first values and all 28 far sources were on.
- Longest calls in this run: `far-sources` 174 ms, profiler 73 ms, the others 7 ms or less.

### What the mod itself costs

**How long its calls take.** **Runtime**, 2026-12-24, same server and world, no player, two alternating runs of about
250 s for each version, with modules switched much more often than in real use. Milliseconds per call, middle / longest.
"Before" is the first version of 0.5 (commit 96a8142), "after" is commit 4759e53, whose measured code is still in use.

| Call | Before | After, object counts off (default) | After, object counts on |
|---|---|---|---|
| profiler, one look | 0.022 / 233 | 0.022 / 4 | 0.024 / 310 |
| far-sources, one look | 0.019 / 201 | 0.025 / 192 | 0.029 / 121 |
| far-sources, start | 126 / 156 | 99 / 151 | 94 / 181 |
| far-sources, stop | 122 / 180 | 96 / 137 | 91 / 149 |
| stream-pacing, one look | 0.037 / 4.2 | 0.078 / 4.7 | 0.081 / 4.0 |
| gc-pacing, one look | 0.036 / 1.6 | 0.071 / 4.3 | 0.074 / 5.2 |
| All turns of one run together | 8.6 and 8.6 s | 2.5 and 1.7 s | 6.7 and 6.1 s |
| Turns over 100 ms in one run | 56 and 48 | 9 and 4 | 32 and 24 |

The gain comes from counting objects only when asked. The two pacing modules now do more and take about twice as long
per look, still under 0.1 ms. **Not fixed:** the longest `far-sources` calls stop the game thread for 0.1 to 0.2 s. This
is the cost of the mod on a server, not a gain in a player's game.

**Processor time of the whole server**, measured with the earlier commit 19ac55b and not repeated since.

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

## Base performance: what was looked at

Looked for a safe way to make bases cheaper that keeps Pals working, production, saves and what other
players see. **None was built.**

- On a server with nobody connected, base workers do not spawn and work is not done the normal way, so
  a change could not be checked against production (`docs/server-performance.md`, 1). A check needs a
  connected player.
- The game already spreads this work: its base manager holds
  `BaseCampTickInvokeMaxNumInOneTick = 5` and `UpdateIntervalSquaredDistanceFromPlayer` (**Runtime**:
  values read in the server; **Hypothesis**: what they do, from their names). Changing them would change
  how often bases are updated, which is exactly what could not be checked.
- `far-sources` stays as it is: it was not made more prominent, because what players see near a base
  with it on is still unchecked.

## Not tested

- Any player's game, any client program, any connected player.
- Teleport detection with a real player.
- Switching to another world (only in the fake game of the unit tests).
- A wrong program size in the real server (only in the unit tests).
- FPS, hitches as a player sees them, and whether anything goes missing near a base with `far-sources` on.
- Long sessions. The longest run above is about 20 minutes, with no player.
- Frame time of the render thread and time per Pal or per function: scripts cannot reach them.
