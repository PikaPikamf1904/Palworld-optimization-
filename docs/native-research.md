# Native optimisation research

Palworld v1.1.1.106792, Linux dedicated server, Unreal 5.1. Date: 2026-12-23.
Labels: **Runtime** (observed on the running server), **Static** (read from a binary or source), **Hypothesis**.

## Verdict

**No native module is justified for the Linux server.** Nothing was built under `native/`. One small
UE4SS Lua prototype for a **Windows** server is in `mod/PalkitFarSources/`, off by default.

- The largest costs are inside the engine of a closed, stripped, frequently updated binary. Replacing
  them means patching machine code at fixed addresses, which every update breaks.
- Upstream UE4SS cannot yet be built natively for Linux (its README; some pieces are being added),
  and the official mod loader does not run on Linux servers.
- The two ideas that needed no patching were tested or checked first (below).

## Where the time goes

`perf` at 499 Hz for 20 s, heavy synthetic world (28 bases, 122 Pals), one run. The binary has no
symbols; names come from the live process (`tools/server/profile.py`). **Runtime**, approximate.

| Area | Share of CPU samples | How it was identified |
|---|---|---|
| World Partition (deciding which map cells to load) | about 36% (any frame in the call chain) | class vtables and engine strings in one address range |
| Navigation mesh generation | about 10% (any frame) | engine strings |
| Memory allocator (`FMallocBinned2`), own time | about 9% | one function carries its error text; two neighbours read the same pool header |
| Kernel | about 11% | perf |

Every base's Pal Box is a streaming source for three map grids (28 bases give 84 sources), so this
cost grows with the number of bases, even with nobody online.

On an **empty** server, the Steam IPC thread (`steamclient.so`, not part of the game) was about 18%
of samples. The server's own main thread was about 45%.

## Candidates

| Candidate | Evidence | Outcome |
|---|---|---|
| `LD_PRELOAD` shim to stop a busy-wait between ticks | Unreal can spin while waiting for the next tick | **Rejected, not built.** 0 `sched_yield` and 0 `nanosleep` calls in 10 s on an empty server; the game waits with `clock_nanosleep` (about 150 calls/s). Runtime |
| Replace the memory allocator by `LD_PRELOAD` | allocator is about 9% of samples | **Not built.** The default allocator is inside the game's binary, so a preload cannot replace it, and the binary already has `-mimalloc`, `-jemalloc` and `-ansimalloc` switches. `-mimalloc` (seen to be active only by the memory change): CPU per tick -5% (p 0.040), memory +208 MB (p 0.008), 5 runs each; not adopted. `-jemalloc`: the server crashes while starting (2 of 2). `-ansimalloc`: more time in allocation code (one profile). Runtime |
| Huge pages for the program code | large binary; transparent huge pages are in `madvise` mode on the test machine | **Not built.** This virtual machine has no hardware counters, so instruction-TLB misses cannot be measured, and remapping code is fragile. Hypothesis |
| Patch a hot function | World Partition is the largest area | **Rejected.** Engine code, stripped binary, address-specific |
| Switch off the distant-scenery streaming source on each base | one of three sources per base | **Prototype** (below): less memory, and less CPU in one of two series, on a Linux server with the same change made in memory. What goes missing for players is not known |

## Prototype: distant-scenery streaming source

**What it is** (read from the live Linux server's reflection data, **Runtime**): every Pal Box
(`BP_BuildObject_PalBoxV2_C`) has a component `WorldPartitionStreamingSource_FarMountain` of the
engine class `WorldPartitionStreamingSourceComponent`, property `bStreamingSourceEnabled`. The class
exposes `DisableStreamingSource()`, `EnableStreamingSource()` and `IsStreamingSourceEnabled()`, so
UE4SS Lua can call them without patching code. 28 bases gave 28 such components. The flag stayed
off for the whole 30 s window each time, so nothing was seen to reset it.

**Measured** on the Linux server, heavy synthetic world, by writing the same flag in memory (the Lua
mod cannot run there). Six runs, three with it off in a 30 s window and three untouched; then it was
switched back on and a 15 s window taken. **The Lua mod itself has no on/off measurement.** **Server numbers only; no client result.**

Main metric, chosen before the runs: CPU time per tick. **It showed no clear difference.**

| 30 s window, 3 runs each | Untouched | Switched off | p |
|---|---|---|---|
| CPU ms per tick (main) | 11.69 (10.90, 11.02, 13.14) | 12.57 (9.77, 13.40, 14.55) | 0.6 |
| same, divided by the run's own switched-back window (chosen **after** seeing the data) | 0.97 | 0.87 | 0.1 |
| Tick 99th percentile ms | 27.1 | 38.0 | 0.4 |
| Memory MB | 2528 (2522 to 2532) | 2426 (2424 to 2427) | 0.1 |
| Actors loaded | 26,442 to 26,471 | 26,130 to 26,160 | |
| Pals running | 122 | 122 | |
| Map objects / work objects | 27,388-27,393 / 832-837 | 27,388-27,391 / 834-840 | |
| Items in the saved world (millions) | 102.502 | 102.502 | |

- p 0.1 is the smallest that 3 against 3 can give, so **nothing here is proven by this series alone**.
  The earlier 5 against 5 series (same change, `docs/server-performance.md`) had CPU per tick -12%
  (p 0.024) and memory -6%.
- The machine's speed drifted between runs (other work was running on it), and one run (source
  switched off) ran at 50 ticks/s with collections three times as long. That is why the unpaired CPU figures are useless here.
- Switching back on reloaded the content: memory rose 107-116 MB in the next window (1-7 MB in the
  untouched runs).
- 45 to 90 seconds is far too short to compare base production. Equal item totals mean only that
  nothing large went missing.

**The mod itself runs, but its benefit is not measured** (**Runtime**, 2026-12-23). In the Windows
v1.1.1 server under Wine, with UE4SS 3.0.1 and the synthetic world, it switched off 28 of 28
sources, and `off.txt` switched all 28 back on while the server kept running. That run also showed
two faults the fake-game test had missed: UE4SS 3.0.1 returned garbage for the version text, so the
mod now compares the size of the server program, and it names the folder `scripts` in lower case.
An earlier draft crashed the server at start (access violation). Tried again on 2026-12-24: the first
committed draft did not crash in 3 starts (it read rubbish for the version text). Calling that version
function in the first second, with the placeholder world found then, crashed 3 of 3 starts (reading
`0x208`); after 10 s it did not crash but returned rubbish. That is not the original error address, so
the original cause is **not found**. The runtime never calls it and waits until a world has run 30 s.

The same module is now part of `mod/PalkitRuntime/` (`docs/runtime-mod.md`). The prototype folder has
not been removed yet.

**Do not use it yet.** The effect on a client is unknown and nothing here shows an FPS gain. Nobody has looked at a base with a player while it is on. Distant-scenery
cells hold hundreds of actors; which ones, and whether anything a player needs is among them, is
not known. A `bStreamingSourceEnabled` change is not written to the save.

## What a client-side UE4SS C++ mod could do that settings cannot (paper assessment)

Nothing here was built or tested. Upstream UE4SS (read at `a5e51d8`) builds for Windows.

| It could | Settings cannot because | Evidence needed first |
|---|---|---|
| Change values in the game's own tables (tick interval per distance for characters and bases) | they are object properties, not console variables | a client trace showing those ticks dominate; note this changes behaviour, so it is a trade-off, not a free speed-up |
| Switch streaming sources on or off per base | set per object in game code | client trace showing streaming cost, and proof that nothing disappears |
| Spread bursts of work over several frames (for example the 10 s base update) | no switch exists | hitches in a trace that line up with that function |
| Cache or skip repeated work in one game function | needs a hook | the function named and timed in a trace, and proof the result is unchanged |

Costs to subtract: UE4SS itself installs hooks on hot engine functions (see `assessment.md`,
section 3). Hooking a function that is not exposed to reflection needs a byte-pattern signature per
game version.

**Order of work:** Unreal Insights or ETW trace on a real client, then one named hot spot, then
vanilla / UE4SS-alone / UE4SS-plus-mod runs. Without that trace, a C++ mod has no target.

## Shader and PSO settings

A PSO (pipeline state object) is a compiled recipe for how the graphics card draws something. Building
one during play can cause a short freeze.

- Read in the **Windows server program** (**Runtime**). A server draws nothing, and the game you play may differ.
- `r.PSOPrecaching` reads 0. `r.PSOPrecache.Components` reads 1.
- `r.ShaderPipelineCache.Enabled` reads 1, `StartupMode` 1, `BatchSize` 50, `BatchTime` 16, `AutoSaveTime` 30.
- `D3D12.PSO.DiskCache` and its variants read 0. A variable that does not exist also reads 0, so this proves nothing.
- Nothing was found that a script could do about it that a setting cannot. No shader module was made.
- To learn more, read the same variables in the game itself with the profiler's approach, then compare freezes
  on a real laptop (**Untested**).

## Memory safety

No native code was written, so there is nothing to run under AddressSanitizer or UBSan. The only
in-memory changes were two synthetic test loads, and the interval
and probes of a pause timer. Those tools are not published. They acted on a
disposable server the harness started, check the server build and the original bytes first, and
were not a mod or an optimisation.
