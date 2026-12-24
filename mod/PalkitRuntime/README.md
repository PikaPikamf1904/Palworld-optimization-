# PalkitRuntime (experimental)

A small UE4SS Lua mod for Palworld. UE4SS is a third-party mod loader. Everything here is **off**
until you turn it on. **No FPS gain has been measured.** Do not use it on official servers.

## What it can do

| Module | What it does | Where it can run |
|---|---|---|
| `profiler` | Writes measurements to `events.jsonl`. Changes nothing | game and dedicated server |
| `far-sources` | Stops each base from keeping distant-scenery map areas loaded | dedicated server |
| `gc-pacing` | Spaces out the game's memory clean-ups while players are connected, not when memory is short | host or dedicated server |
| `stream-pacing` | Less loading work per frame in normal play, more during fast travel and after a teleport | game and dedicated server |
| `live-settings` | Lets palkit change picture settings while the game runs, and gives them back | game and dedicated server |

**No optimization can run on a player's game yet.** The mod switches optimizations on only for a
program file it has been tried with: the exact size and three numbers from the file's header. So far
that is the Windows dedicated server v1.1.1 alone. On any other program only the profiler runs. This
is on purpose.

## Turn it on

palkit can do this for you. By hand:

1. Copy the `PalkitRuntime` folder into the UE4SS `Mods` folder.
2. Copy `settings.example.txt` to `settings.txt` and change `off` to `on` for what you want.
3. Create an empty file named `enabled.txt` in the folder.

The file `settings.txt` is read again about every 10 seconds, so a module can be switched off while
the game runs. Switching it off puts back what it changed. One catch: a setting that was changed this
way cannot be changed from the game's own menu again until the game restarts. Delete `enabled.txt` to remove the mod at
the next start.

A new world must run for 30 seconds before any module starts. Changing only a module's options does
not restart it.

## Settings

`modules.json` lists every option, its range and what it means.

## What it wrote

`events.jsonl` holds one line per event: what started, what was refused and why, what changed, and
the measurements. It never grows past 1 MB plus one older file.

## If the game crashes

Delete `enabled.txt`, start again, and keep the crash folder. A script cannot catch a crash inside
the engine. One such crash was found and fixed during testing (see `docs/runtime-mod.md`).
