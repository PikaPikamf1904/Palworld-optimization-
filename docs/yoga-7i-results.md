# Lenovo Yoga 7i: first results (23 December 2026)

**Status:** paused. These are quick looks, one recording each. They show what limits the laptop. They do not show that any setting helps, and **no FPS gain has been measured**.

**Labels:** *Runtime* = from the recordings on this laptop. *Hypothesis* = expected, not measured.

## The laptop (Runtime)

Intel Core i7-1355U, Iris Xe (driver 32.0.101.5542), 15.7 GB of memory, Windows 11 Home, plugged in. Palworld build 27405241 (v1.1.1), DirectX 11 or 12 not recorded.

In-game settings in every run: 1920 x 1200, nearly all quality options at the lowest, FSR off (not listed in the first run), V-Sync on, frame limit 30. No palkit setting was applied.

## Recordings (Runtime)

| Run | Average FPS | 1% low | Longest frame | Graphics chip busy | Least free memory | Use it? |
|---|---|---|---|---|---|---|
| 13:40, a light area of a new world | 25.5 | 14.5 | 0.16 s | 96% | 1.3 GB | Yes |
| 13:46 | 30.0 | 28.5 | 0.04 s | 32% | 6.2 GB | **No.** Memory use never changed, so this was probably the title screen |
| 18:32, two bases, with a teleport between them | 19.1 | 2.7 | 1.6 s | 89% | 0.7 GB | Yes, but it mixes two places |

Three more attempts at about 13:43 to 13:46 were rejected as too short; the game closed during one of them. Three sessions at 18:28 to 18:29 were stopped before recording.

The 18:32 run in parts:

| Part | FPS | Game memory |
|---|---|---|
| Before the teleport (0 to 15 s) | about 24 | 2.9 GB |
| Teleport (17 to 29 s) | 8 to 9 | rose from 3.0 to 4.5 GB |
| Last 25 s | about 20 | 4.9 GB |

## What this suggests

- The graphics chip is the main limit at 1920 x 1200 (Runtime). FSR or a lower resolution is the first thing to test (Hypothesis).
- The long freezes came while a new area loaded and little memory was free. Which of the two causes them is not known (Hypothesis).
- Windows heat limits were not reached in the recordings (Runtime).

## Open problems on this laptop

**Infinite ammo and being unable to jump: cause not confirmed. No fix is to be written until it is.**

- The PC check found `UE4SS.dll` and `dwmapi.dll` in the game folder (Runtime). These belong to UE4SS, a mod loader. A clean install has neither.
- The player reports having no mods. Steam does not remove extra files, so they may be left over from earlier (Hypothesis).
- A leftover mod is the main suspect for both problems (Hypothesis). Whether any mod really loads is not known.
- The game has saved 43 crash reports. Most are memory access errors, and two say the graphics device was lost. Their dates were not collected, so some may be old.
- If the installation turns out clean, the next suspect for the ammo is a damaged gun record in the save. See `diagnostics/ammo/README.md`.

## When testing resumes

1. Run `diagnostics\ammo\Check-PalAmmo.cmd` and read the `mods.*` lines. Delete nothing before that.
2. If a loader is there: close the game, move `dwmapi.dll` from `Pal\Binaries\Win64` to the Desktop, and test ammo and jumping in the old world and in a new one. Moving it back undoes this.
3. Only then measure performance, on a clean installation: two quick looks at one busy base without teleporting, FSR off and then on.
4. Run a full benchmark before calling any difference real.

Known tool problem: the start beep was not heard on this laptop, although the recordings were saved. The cause is unknown.
