# Low-end laptops (Intel Iris Xe)

For the Lenovo Yoga 7i: i7-1355U, Iris Xe, 16 GB shared between CPU and GPU.

**What to expect:** the GPU is probably the limit, which would make resolution and GPU settings matter most. The first benchmark will confirm or refute this. Notebookcheck's database reportedly lists an 80-unit Iris Xe at 16 FPS average, 1080p Low, in an article from January 2024. That is an older game version and not this laptop. Do not expect 60 FPS. A steady 30 is a sensible first target.

## Do these first

They are free and need no mod. None has been measured on this laptop yet, but I expect them to help more than any profile. Change one at a time.

1. **Plug in** and choose the performance power mode (Fn+Q on many Lenovo laptops; Windows Settings > Power).
2. **Check memory:** `.\palkit info` lists `ram_modules`. One module means half the memory bandwidth, which hurts integrated graphics badly.
3. **Update the Intel graphics driver** from Intel or Lenovo.
4. **Lower the resolution** to 1280x800 (or 1280x720). I expect this to help most.
5. Set every graphics option to its lowest, then turn on upscaling (FSR or TSR) in Performance mode.
6. **Cap at 30 FPS.** An even 30 usually feels better than swinging between 25 and 45. This is for playing: **turn the cap off for benchmarks**, or it hides any gain.
7. Leave frame generation off. It adds delay at low frame rates.
8. Close browsers and launchers. With 16 GB shared, free memory is graphics memory.
9. In a big base, fewer working Pals and fewer placed objects reduce CPU load. That is a play choice, so no profile changes it.

## Then test the profile

```powershell
.\palkit session travel --arms vanilla,vanilla-plus,low-end --runs 5
```

In-game settings must be identical for all runs.

## Every visual cost

The profile also includes the two Vanilla+ settings, which should have no visual cost. Pal AI, production, spawns and world simulation are not touched.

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

## Kept out of every profile

Test these alone.

| Setting | Visual cost | Risk |
|---|---|---|
| `gc-interval` | None. | Uses more RAM between cleanups. Do not use on 16 GB shared-memory laptops before testing. |
| `volumetric-clouds` | Clouds disappear, leaving a plain sky. | Large visual change, so it is not in any profile. |
| `texture-pool` | Textures may stay blurry, sometimes badly. | v1.0.5 fixed a low-resolution texture bug, so this could bring back the symptom. Not in any profile. |

## Which limit is it?

| Report shows | Limit | Look at |
|---|---|---|
| GPU use near 100% | GPU | Resolution, upscaling, `low-end` |
| GPU use well below 100% | CPU | Base size, `vanilla-plus` |
| Free RAM under about 1.5 GB | Memory | Close programs, then try `texture-pool` |
| CPU speed falling between runs | Heat | Power mode, cooling, FPS cap |
