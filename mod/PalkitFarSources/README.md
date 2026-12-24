# PalkitFarSources (experimental prototype)

**Replaced by the `far-sources` module of `mod/PalkitRuntime`.** Kept only because the measurements in `docs/` used it.

For a **Windows dedicated server** with [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS). **Off by
default.** Do not use it on a public or official server.

**What it does.** Every base's Pal Box asks the server to keep three kinds of map cells loaded
around it. This switches off the distant-scenery one, with the engine's own
`DisableStreamingSource()`. It changes no spawn rates, production, damage or items, and saves
nothing.

**The effect on a player's game is unknown, and nothing here shows an FPS gain.**

**What is not known.** What a player sees or misses near a base. No player was ever connected.
Test results and limits: `docs/native-research.md`.

**It works in a real server, but its benefit is not measured.** On 2026-12-23 it ran in the Windows
v1.1.1 server under Wine with UE4SS 3.0.1 and a synthetic world: it switched off 28 of 28 sources,
and `off.txt` switched all 28 back on. An earlier draft crashed the server at start; the cause was
not found, and this version did not crash in 3 short runs. The only on/off measurement is of the
same change made in memory on Linux, not of this script.

| To | Do this |
|---|---|
| Turn it on | copy this folder into UE4SS's `Mods` folder and create an empty file `enabled.txt` in it |
| Bases built while running | they are picked up at the next restart |
| Switch it off while running | create `off.txt` next to `enabled.txt` (takes up to 10 s) |
| Remove it | delete the folder and restart the server |

It refuses to act if the game version is not one it was tested with, or if the game is not a
dedicated server. Look for `[palkit-farsources]` in `UE4SS.log`.
