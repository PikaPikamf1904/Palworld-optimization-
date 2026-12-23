# Low-end laptops (Intel Iris Xe)

For the Lenovo Yoga 7i with an Intel Core i7-1355U, Iris Xe graphics and 16 GB of memory.

**Status:** nothing here has been measured on this laptop yet. Every target is a hypothesis until a benchmark on the Yoga 7i confirms it.

**Labels:** *Static* = from a linked source or project file (see [low-end-sources.md](low-end-sources.md)). *Hypothesis* = expected, not measured. *Untested* = a suggestion with no evidence yet.

**What to expect:** Intel lists 96 execution units for this chip's Iris Xe graphics (Static, S1). Integrated graphics share the 16 GB with the CPU (Static, a definition). The GPU is probably the limit, so resolution and graphics settings should matter most (Hypothesis). Do not plan on 60 FPS. A steady 30 is a first target (Untested).

## 1. Genuine runtime optimizations

These change how the game does its work and are meant to lose no visible detail. None is measured on this laptop yet.

- `stream-actor-budget` and `stream-priority-time` (the `vanilla-plus` profile) spread world loading over more frames, for smaller hitches (Hypothesis; settings in `config/settings.json`, S7).
- Measure them with the same in-game settings in every run:

  ```powershell
  .\palkit session travel --arms vanilla,vanilla-plus,low-end --runs 5
  ```

  The real gain is untested here.

## 2. Optional graphics compromises

These trade visual quality for speed. Each one is your choice.

- **Resolution:** try 1280x800 or 1280x720. Set every graphics option to Low first (Untested; the PC check suggests 1280 x 800).
- **Upscaling:** check the Graphics menu on your build. Game guides say DLSS needs an NVIDIA card, so it does not apply to Iris Xe (Static, S5). The guides list TSR as an anti-aliasing option and disagree about FSR (Static, S5, secondary sources). Use whichever your build offers, and test it (Untested).
- **Frame cap:** cap at 30 for play. Turn the cap off for benchmarks, or it hides any gain (Untested for feel; the benchmark rule is project policy).
- **Frame generation:** leave it off. AMD does not recommend it when the base frame rate is below 60, and says a base below 30 should be avoided (Static, S4).

### What each setting costs

Visual cost and risk come from `config/settings.json` (Static, S7). None of these costs has been measured in Palworld (Hypothesis).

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

Leave any of these out with `--skip`, for example `.\palkit apply low-end --skip volumetric-fog foliage-density`.

## 3. System-level recommendations

Change these by hand, one at a time. The project does not change Windows, driver or power settings.

- **Power:** plug in and use performance mode. On battery, use power saving (Static, S3). On Lenovo laptops, Fn+Q cycles the modes, and Lenovo Vantage, Lenovo Smart Engine or Lenovo PC Manager can switch them too (Static, S3). Lenovo's guide covers the "Yoga 7 series" and does not name this model, so check your own user guide.
- **Driver:** install Intel's graphics driver for 11th to 14th Gen processors from Intel's download page. The package on that page is 32.0.101.7095 (Static, S2). Lenovo may ship its own driver. Compare dates before you install (Untested).
- **Memory:** `.\palkit info` lists `ram_modules` on Windows (Static, S7). One module likely means single-channel memory, and Intel says the Iris Xe name needs dual-channel (128-bit) memory (Static, S1). Whether that changes speed here is untested.
- **Background programs:** close browsers and launchers. Memory is shared, so free RAM also helps graphics (Untested).

## 4. Unverified experimental candidates

Not in any profile. Test one at a time on this laptop, after parts 2 and 3 are measured.

- `gc-interval`: runs memory cleanup less often. It uses more RAM between cleanups, so do not try it on 16 GB before testing (Hypothesis; S7).
- `texture-pool`: caps texture memory. The settings file says a v1.0.5 texture fix could return with it (Untested; that version claim has no link here; S7).
- `volumetric-clouds`: a large visual change, so no profile includes it (Hypothesis; S7).
- A base with fewer working Pals and fewer placed objects should lower CPU load. That is a play choice, not a setting (Untested).

### Which limit is it?

A standard way to read a report, not checked on this laptop (Hypothesis). The 1.5 GB threshold is untested.

| Report shows | Limit | Try first |
|---|---|---|
| GPU use near 100% | GPU | Resolution, upscaling, `low-end` |
| GPU use well below 100% | CPU | Base size, `vanilla-plus` |
| Free RAM under about 1.5 GB | Memory | Close programs, then `texture-pool` |
| CPU speed falling between runs | Heat | Power mode, cooling, frame cap |
