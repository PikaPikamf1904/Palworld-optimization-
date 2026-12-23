# Palworld optimization mod: initial assessment

Date: 2026-12-23. Target: Palworld v1.1.1.106792 (released 2026-12-21).

Evidence labels: **Runtime** (observed on the dedicated server running in a Linux container), **Static** (read from a binary or source), **Official** (Pocketpair or Steam), **Reported** (community, not reproduced), **Hypothesis**, **Blocked**.

No client was run. There are no client FPS results in this document.

> **Corrected 2026-12-23.** The first version said foliage time slicing was off and ranked it first. That was wrong: it read the compiled default, but the game's own configuration turns the setting **on**. Sections 5, 9 and 12 are updated from live values.

## 1. Feasibility

**Verdict: feasible, but the size of the gain is unknown until a client is profiled.**

- Pocketpair has already done much of the obvious work. Animation update throttling, a spatial grid for collectors, shared navigation collision data and optimized map-object collection are all present and on by default in v1.1.1 (Runtime/Static, section 5).
- The remaining gain has to come from specific hot spots found by profiling. Generic tweaks are unlikely to help much.
- Palworld's Steam minimum GPU is a GTX 1660 and its recommended RAM is 32 GB (Official). On hardware below that, the GPU is the likely limit, and a CPU-side mod will not raise average FPS much (Hypothesis).

## 2. Compatibility matrix

| Target | Official mod loader | UE4SS | Engine.ini cvars | Plan |
|---|---|---|---|---|
| Windows client (Steam) | Yes (Official) | Yes, Palworld fork (Reported) | Expected, not tested | Primary target |
| Windows dedicated server | Yes, `IsServer: true` (Official) | Yes (Reported) | Expected, not tested | Second |
| Linux dedicated server | **No** (Official) | No upstream support (Static); one unaudited third-party port | **Works** (Runtime) | Config only |
| Steam Deck / Proton | Not stated | `WINEDLLOVERRIDES="dwmapi=n,b"` (Reported); some Proton versions reportedly fail | Expected, not tested | Best effort |
| Xbox / PS5 / Mac | Out of scope | No | No | None |

- Engine: UE 5.1, from the `++UE5+Release-5.1` string in the server binary (Static). The client defaults to DX11 (Reported).
- Steam rates the game Deck Verified (Official).
- Official servers prohibit mods, and connecting with them risks a ban (Official). The mod must say so clearly.
- Every game update can break native hooks. Two updates shipped in the week before this was written.

## 3. Language and framework comparison

| Option | Strengths | Weaknesses here | Decision |
|---|---|---|---|
| Engine.ini cvars | No runtime cost, no hooks, trivial rollback, works on Linux servers | Limited to switches the developers left in; some are overridden by the game | **Use first** |
| Lua on UE4SS | Fast iteration, accepted by the official Workshop loader | Too slow for per-frame work | Use for probes and event-driven fixes |
| C++ on UE4SS | Native speed, direct engine access | MSVC 19.43+; tied to the exact UE4SS build; engine headers need an Epic-linked GitHub account; no C++ mod type in the Workshop loader | **Use only for a proven hot spot** |
| Rust | Memory safety | UE4SS mods return a C++ object with a vtable, so a C++ shim is needed anyway | Reject for now |
| PalSchema / Paks | Officially accepted | Data and assets only; no scheduling control | Not needed |
| Rattle | Machine-checked proofs, C FFI | See below | **Reject** |

### Rattle

Read from the repository at `3237c14` (2026-12-17, "Initial release").

- The README calls it a "research preview", "not maintained and not accepting contributions", and says not to use it for production.
- It targets x86-64 Linux only, with no glibc. It cannot build a Windows DLL, which the client mod needs.
- Calls into C take their contract as an axiom, so the risky part (engine interop) would be unproven anyway.
- No package registry; Bazel-based build.

It offers no practical benefit here. An offline benchmark parser does not justify it when Python's standard library is enough.

### UE4SS has its own cost

All 14 hooks in its default `[Hooks]` settings are on, including `ProcessEvent`, `ProcessInternal` and `AActorTick`. It also registers a callback for every object constructed, which walks the class chain and takes locks even when no mod is listening (Static, `UE4SS/src/Mod/LuaMod.cpp:6679`). Object construction peaks while assets stream in, so an optimization mod could make traversal stutter worse. The benchmark therefore needs three arms: vanilla, UE4SS alone, and UE4SS with the mod.

## 4. Recommended architecture

Build each tier only if the one before it leaves a measured problem.

1. **Tier 0: config profile.** A small, documented set of cvars, each tested alone. No code runs in the game.
2. **Tier 1: one C++ UE4SS mod.** Each module fixes one profiled hot spot and has its own on/off setting. It ships with a UE4SS config that turns off unused hooks.
3. **Bug fixes** stay in a separate module, off by default.

Safeguards for Tier 1:

- Check the game version at start. On an unknown version, do nothing and log one line.
- Resolve every function before enabling a module. If one is missing, disable that module only.
- Never write to save data or replicated state.
- Validate settings, with out-of-range values falling back to the default.
- Log to a local file only. No telemetry, overlay, launcher or service.
- Uninstall by deleting one folder.

## 5. Ranked optimization opportunities

Measured or read from v1.1.1 (server build; the client may ship different values):

| Developer cvar | Shipped value | Evidence |
|---|---|---|
| `pal.CustomURO.Enabled`, `.ParallelUpdate` | on | Runtime |
| `pal.ObjectCollector.UseSpatialGrid` | on | Runtime |
| `pal.StepUpUpSweepShrink.*` (4) | on | Runtime |
| `pal.AsyncMovement` | 2 | Runtime |
| `pal.NavSharedCollisionData` | on | Runtime |
| `pal.MapObjectManagerOptimizeCollect.Enabled` | on, forced by code | Runtime |
| `pal.BuildObjectPhysicsBudget.Enabled` | on | Static |
| `pal.Foliage.RegisterInstances.TimeSlicing` | on | Runtime |
| `pal.Foliage.UpdateCullDistanceOnRegister` | on | Runtime |
| `pal.SignificanceManager.EnableSort` | off | Runtime |
| `s.LevelStreamingActorsUpdateTimeLimit` | 5 ms | Runtime |
| `s.PriorityAsyncLoadingExtraTime` | 15 ms | Runtime |

Override test (Runtime): of 61 settings, 57 accepted a value from `[SystemSettings]` in `Engine.ini`. The game's own values won for the two foliage settings and `pal.AsyncMovement`, but all three accepted a value from `[ConsoleVariables]`. Only `pal.MapObjectManagerOptimizeCollect.Enabled` could not be changed. Profiles therefore use `[ConsoleVariables]`.

| Rank | Opportunity | Goal | Evidence | Risk | Next check |
|---|---|---|---|---|---|
| 1 | Smaller per-frame streaming budgets | Traversal stutter | Up to 5 ms for adding actors, plus 15 ms for urgent loading, may land in one frame (Runtime values; the link to stutter is a Hypothesis) | Objects may appear slightly later | Client A/B on a fixed route |
| 2 | Remove outdated server launch flags | Server FPS | Official docs say leaving `-useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS` unset may improve v1.0+ performance | Very low | Server A/B under real load |
| 3 | Shader compilation (`r.PSOPrecaching` exists in the binary) | First-visit stutter | Hypothesis; usefulness under DX11 unproven | Low | Compare cold and warm shader cache |
| 4 | Garbage collection pacing | 1% and 0.1% lows | Hypothesis | Medium: memory growth | Match hitches to GC in a trace |
| 5 | Large-base AI and work assignment | Base FPS | Reported as CPU-bound; no controlled test found | High: may change production | Profile a populated base |
| 6 | Party passive-skill processing | Combat stutter | v1.0.4 reduced it (Official); an existing mod also targets it (Reported) | Medium | Check whether it still occurs |
| 7 | Server memory growth | Long uptime | Reported only | Low to investigate | 6+ hour run under load |

Rejected: forced garbage collection, working-set trimming (it hides memory use without freeing a leak), lower tick rates for Pals, and any quality reduction presented as an optimization.

Existing mods are mostly cvar packs. A few use native code for narrow fixes. No published benchmarks were found for any of them (Reported).

## 6. Infinite-ammo diagnostic plan

What is known:

- No ammo setting exists in the server's default configuration file (Static).
- None of the passive-skill effect types in the game binary saves ammo (Static). Partner skills with their own scripts cannot be ruled out this way.
- **Base defense structures use no ammo since v1.0.** This is intended (Official, 2026-07-10).
- Two display or sync bugs were fixed: server ammo count sync (v1.0) and a HUD count stuck at 0 (v1.0.4) (Official).
- "Infinite ammo" mods exist (Reported). Old mod files can still load after being disabled (Official), and servers allow client mods by default (`bAllowClientMod=True`, Static).
- Six vanilla weapons have an endless magazine by design, among them the Overheat Rifle and Beam Launcher (Runtime, server build). See `diagnostics/ammo/README.md`.
- No confirmed vanilla infinite-ammo bug was found.

Most likely cause: a leftover mod (Hypothesis). Test in this order and stop at the first positive:

1. Record the game version, weapon, ammo type, and whether it is single-player, co-op or a dedicated server. Rule out base defenses.
2. Fire one full magazine and reload. Note the magazine count and the inventory count separately.
3. Drop or store the ammo and pick it up, then rejoin the world. If the count corrects itself, it is a display or sync problem.
4. Look for mod files: `Mods\`, and under `Pal\Binaries\Win64\` for `dwmapi.dll` and `ue4ss\`, plus extra `.pak` files under `Pal\Content\Paks\`.
5. Back up saves, move those files out, verify game files in Steam, and repeat step 2 in a **new** world. If ammo is now used, it was a mod.
6. If it persists, repeat on a second PC in the same world. Following the player suggests save state; following the PC suggests the installation.
7. Only if it reproduces on a clean install in a new world is it a vanilla bug. Report it to Pocketpair, then design a fix.

## 7. Proposed repository structure

```text
docs/assessment.md
palkit/           capture, analysis, server sampler, settings profiles
config/           Tier 0 settings, each with its visual cost and risk
diagnostics/      infinite-ammo check
mod/              optional settings probe; a C++ mod only when justified
tests/            parser and settings tests, synthetic data only
results/          raw captures with hardware and version metadata
```

The repository is public, so no game files, dumps or save files should be committed. It also needs a licence; MIT would match UE4SS.

## 8. Benchmarking methodology

- **Client:** PresentMon or CapFrameX on Windows, MangoHud on Linux. Record average, median, 1% and 0.1% lows, P95/P99 frame time, and hitches over 50 ms.
- **Server:** the REST `/v1/api/metrics` endpoint gives FPS, frame time, player count and base count. With `-enable-gamedata-api`, `/v1/api/game-data` lists every actor with type and AI action, so load can be recorded with each sample. Both endpoints were confirmed working here (Runtime).
- **Design:** same save copy, route, settings and game version. One discarded warm-up run, then at least five runs per arm in alternating order.
- **Decision rule:** keep a change only if the gain is larger than normal run-to-run variation and no other metric gets worse.
- Cold-shader runs are reported separately. Visual changes are reported separately, with screenshots.
- The game's 120 FPS default cap (v1.0.4) must be lifted or noted.

Baseline collected here, for an **empty server with no players**, on a 4-vCPU 2.1 GHz Xeon VM (Runtime):

| Metric | Value |
|---|---|
| Server FPS | 58-59 (60 cap) |
| Frame time | 16.8-17.0 ms |
| CPU | about 18% of one core (one 20 s sample) |
| Memory (RSS) | 1.04-1.13 GB |

This shows that an empty server is not a bottleneck. It says nothing about populated servers.

## 9. Milestones

1. **Measure:** benchmark kit and vanilla baselines (travel route, small base, large base).
2. **Tier 0:** test ranks 1-4 one at a time and publish raw results, including failures.
3. **Profile:** capture a CPU trace of the worst remaining scenario.
4. **Tier 1:** one module for the largest proven hot spot, then an independent review.
5. **Harden:** multiplayer, long sessions, popular mods, Proton, rollback.
6. **Release:** only with approval.

Stop after milestone 2 if the config profile delivers the available gain.

## 10. Required local testing resources

- A Windows PC with Palworld on Steam. Ideally one that meets the minimum spec, so CPU limits are visible.
- A **copy** of a save with a large populated base.
- PresentMon or CapFrameX, and the unmodified game first.
- For Tier 1 only: Visual Studio 2022 17.13+, and a GitHub account linked to Epic Games.
- For server load tests: at least one real client, because an empty server simulates almost nothing.

## 11. Known limitations and risks

- **Blocked here:** all client testing, large bases, multiplayer, Windows and Proton.
- Shipped cvar values come from the Linux **server** build. The client may differ.
- Nexus and Workshop rules for native DLLs were not confirmed. The game's EULA was not reviewed. Both need checking before release.
- Whether a C++ mod can be packaged for the Workshop is unknown; its listed types are Lua, Paks, LogicMods, UE4SS and PalSchema.
- The third-party Linux UE4SS port is unaudited and should not be used.
- One server segfault on shutdown occurred during testing. The test directory had lost its permissions at the time, and two clean reruns exited normally, so it is **not** treated as a game bug.

## 12. Recommended first task

Build a benchmark kit: a standard-library Python script that turns PresentMon, CapFrameX and MangoHud captures into the metrics above, plus a server sampler for the REST endpoints, with tests on synthetic data. Then capture a vanilla baseline and test the streaming budgets against it. (The kit is now built; see `docs/benchmarking.md`.)

## Sources

- Official: [server arguments](https://docs.palworldgame.com/settings-and-operation/arguments), [server mods](https://docs.palworldgame.com/settings-and-operation/mod), [game-data API](https://docs.palworldgame.com/api/rest-api/game-data/), [metrics API](https://docs.palworldgame.com/api/rest-api/metrics/), [mod guideline](https://guideline.palworldgame.com/palworld-mod-guideline), [Steam page](https://store.steampowered.com/app/1623730/Palworld/), and Steam patch notes for v1.0 through v1.1.1
- Source code: [UE4SS](https://github.com/UE4SS-RE/RE-UE4SS) at `a5e51d8`, [Rattle](https://github.com/anthropics/rattle) at `3237c14`, [PalworldModUploader](https://github.com/PocketpairJP/PalworldModUploader)
- Reported: [PC Games Hardware analysis](https://www.pcgameshardware.de/Palworld-Spiel-74505/Specials/LOD-draw-distance-problem-1-launch-ue4-ue5-nanite-opinion-1548204/), [infinite-ammo mod listing](https://www.nexusmods.com/palworld/mods/3810), [Stutter Fix Pack](https://www.nexusmods.com/palworld/mods/4087)
