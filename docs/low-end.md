# Low-end laptops (Intel Iris Xe)

For the Lenovo Yoga 7i with an Intel Core i7-1355U, Iris Xe graphics and 16 GB of memory.

**Status:** three short recordings show what limits this laptop ([results](yoga-7i-results.md)). No setting has been tested on it. Every target is a hypothesis until a benchmark on the Yoga 7i confirms it.

**Labels:** *Static* = from a linked source or project file ([sources](low-end-sources.md)). *Runtime* = observed in this project's runs, with the build named. *Hypothesis* = expected, not measured. *Untested* = a suggestion with no evidence yet.

**Corrected in 0.5.0:** the `low-end` profile of earlier versions could make a PC draw *more*. The game's own Low level already sets most of the same values, and for small plants and texture filtering it is lower still (0, against 0.6 and 2 in the profile). A line in `Engine.ini` wins over the game's menu, so the profile raised them. palkit now reads the levels chosen in the menu and leaves out every line that would not save anything (Static, S12). The profile is now called `potato`; the old name still works.

**What that means here:** this laptop was recorded with every level at Low, FSR off and 1920x1200. Little is left for `Engine.ini` to save. FSR and the resolution are the levers that remain, and both are in the game's menu.

**What to expect:** Intel lists 96 execution units for this chip's Iris Xe graphics (Static, S1). Integrated graphics share the 16 GB with the CPU. The GPU is probably the limit, so resolution and graphics settings should matter most (Hypothesis). Do not plan on 60 FPS. A steady 30 is a first target (Untested).

## Run these first

1. Double-click `diagnostics\pc\Check-PalPC.cmd` and read the report.
2. Double-click `Start-Here.cmd`, record a **Standard** diagnosis of normal play, then open **Optimize** and ask for a plan. It uses the recording to say what the limit is and what to try first.
3. For a stricter test, try these by hand, one at a time, before a profile. Each one is a `manual-` arm, so palkit asks you to switch it:
   - `.\palkit session dx12 --arms vanilla,manual-dx12`: put `-dx12` in Steam's launch options when asked.
   - `.\palkit session fsr --arms vanilla,manual-fsr`: turn FSR on in the graphics menu when asked.
   - `.\palkit session size --arms vanilla,manual-1280x800`: lower the resolution when asked.

   Each test takes about 55 minutes and needs the game started 11 times.

## 1. Genuine runtime optimizations

These change how the game does its work and should lose no visible detail. None has been tested on this laptop yet.

- `stream-actor-budget` and `stream-priority-time` (the `vanilla-plus` profile) spread world loading over more frames (Hypothesis; `config/settings.json`, S7).
- Measure the profile with the same in-game settings in every run. Palkit runs five launches per arm by default, with two 60 s recordings in each:

  ```powershell
  .\palkit session travel --arms vanilla,vanilla-plus,potato
  ```

  The real gain is untested here.
- Steam lists a second launch option, "Palworld (DirectX 12)". It is a choice to test, not a setting (Static, S9; its effect here is untested).
- The Windows server build uses TSR anti-aliasing (`r.AntiAliasingMethod=4`) at 50% screen percentage (`r.ScreenPercentage=50`). The game may already draw at half resolution and upscale. The client can differ (Runtime, server build, S8).

## 2. Optional graphics compromises

These trade visual quality for speed. Each one is your choice.

- **FSR:** the server build has `FSRMode=Off` by default (Runtime, server build, S8). Its allowed values are not known, so test it in the graphics menu (Untested).
- **Resolution:** try 1280x800 or 1280x720. Set every graphics option to Low first (Untested; the PC check suggests 1280 x 800).
- **Upscaling:** DLSS needs an NVIDIA card, so it does not apply here (Static, S5). TSR is the anti-aliasing setting the server build uses (Runtime, S8).
- **Frame cap:** cap at 30 for play. Turn the cap off for benchmarks, or it hides any gain (Untested for feel; the benchmark rule is project policy).
- **Frame generation:** leave FSR frame generation off. AMD does not recommend it below a base of 60 FPS, and says a base below 30 should be avoided (Static, S4). The PC check flags it when on.
- **Lumen:** both Lumen settings were already off in the Windows server build (Runtime, server build, S8). Nothing to change there.

### What each setting costs

Visual cost and risk come from `config/settings.json` (Static, S7). None has been measured in Palworld (Hypothesis).

| Setting | What you lose | Risk |
|---|---|---|
| `volumetric-fog` | Fog loses light shafts and depth; haze looks flatter. | None known. |
| `shadow-resolution` | Shadow edges look blocky and soft. | None known. |
| `shadow-cascades` | Sun shadows are blurrier and end closer to you. | None known. |
| `shadow-distance` | Shadows fade out closer to the camera. | None known. |
| `contact-shadows` | Small shadows where objects touch are missing. | None known. |
| `capsule-shadows` | Characters and Pals lose soft indirect shadows. | None known. |
| `distance-field-ao` | Areas under cliffs and trees look brighter and flatter. | None known. |
| `ambient-occlusion` | Corners and creases lose soft darkening. | None known. |
| `screen-reflections` | Water and shiny surfaces reflect less. | None known. |
| `lumen-gi` | Bounced light is gone, so caves and interiors look flatter. | No effect if the in-game preset already turns it off. |
| `lumen-reflections` | Reflections look simpler. | No effect if the in-game preset already turns it off. |
| `depth-of-field` | No background blur. | None known. |
| `motion-blur` | No motion blur. | None known. |
| `lens-flare` | No lens flares. | None known. |
| `refraction` | Water, glass and heat effects do not distort what is behind them. | None known. |
| `translucent-lighting` | Smoke and spell effects are lit less precisely. | None known. |
| `texture-filtering` | Ground textures blur sooner at shallow angles. | None known. |
| `foliage-density` | Sparser grass and small plants. | Sparser grass can make targets easier to see; avoid in PvP. |

Leave any of these out with `--skip`, for example `.\palkit apply potato --skip volumetric-fog foliage-density`.

## 3. System-level recommendations

Change these by hand, one at a time. The project does not change Windows, driver or power settings.

- **Power:** plug in and use performance mode. On battery, use power saving (Static, S3). Fn+Q cycles the modes on Lenovo laptops, and Lenovo Vantage, Smart Engine or PC Manager can switch them too (Static, S3). Lenovo's guide covers the "Yoga 7 series", so check your own user guide for this model.
- **Driver:** install Intel's graphics driver for 11th to 14th Gen processors from Intel's download page. The package there is 32.0.101.7095 (Static, S2). Lenovo may ship its own driver, so compare dates first (Untested).
- **Memory:** `.\palkit info` lists `ram_modules` on Windows (Static, S7). One module likely means single-channel memory, and Intel says the Iris Xe name needs dual-channel memory (Static, S1). Whether that changes speed here is untested.
- **Background programs:** close browsers and launchers. Memory is shared, so free RAM also helps graphics (Untested).

## 4. Unverified experimental candidates

None is in a profile for daily play. Test one at a time, after parts 2 and 3 are measured. The first two aim at hitches, not at average FPS:

- `experimental` (a small profile of its own): sends textures to the graphics chip one per frame instead of all at once. Integrated graphics share memory with the processor, so a burst of textures may cause a hitch. An Epic engineer says Fortnite uses these values on PCs with little memory (Static, S10). In Palworld: Hypothesis. Test with `.\palkit session textures --arms vanilla,experimental`.
- `shader-precache`: prepares shaders before they are first drawn. The server build has this switched off (Runtime, S8). Epic calls it experimental in this engine version and made it for DirectX 12 (Static, S11), so put `-dx12` in the launch options for the *whole* test: `.\palkit session shaders --arms vanilla,shader-precache` (Hypothesis).

- `tsr-quality`: cheaper TSR, which may shimmer on thin moving detail. The in-game quality may already do this (Hypothesis; S7).
- `grass-distance`: grass ends closer to you. Targets are easier to see at range, so avoid it in PvP (Hypothesis; S7).
- `cloud-samples`: fewer cloud samples, so clouds look grainier near the horizon. The game may ignore it (Hypothesis; S7).
- `gc-interval`: runs memory cleanup less often. It uses more RAM between cleanups, so do not try it on 16 GB before testing (Hypothesis; S7).
- `texture-pool`: caps texture memory. The settings file says a v1.0.5 texture fix could return with it (Untested; S7).
- `volumetric-clouds`: a large visual change (Hypothesis; S7).
- A base with fewer working Pals and fewer placed objects should lower CPU load. That is a play choice, not a setting (Untested).

### Which limit is it?

A standard way to read a report, not checked on this laptop (Hypothesis). The 1.5 GB threshold is untested.

| Report shows | Limit | Try first |
|---|---|---|
| GPU use near 100% | GPU | FSR, resolution, then `potato` |
| GPU use well below 100% | CPU | Base size, `vanilla-plus` |
| Free RAM under about 1.5 GB | Memory | Close programs, then `texture-pool` |
| CPU speed falling between runs | Heat | Power mode, cooling, frame cap |
