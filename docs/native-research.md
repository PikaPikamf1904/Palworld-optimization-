# Native optimisation research

Palworld v1.1.1.106792, Linux dedicated server, Unreal 5.1. Date: 2026-12-23.
Labels: **Runtime** (observed on the running server), **Static** (read from a binary or source), **Hypothesis**.

## Verdict

**No native module is justified for the Linux server.** Nothing was built under `native/`.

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
| Switch off the distant-scenery streaming source on each base | one of three sources per base | CPU per tick -12% (p 0.024), memory -6%, 5 runs each, heavy synthetic world, synthetic in-memory change. **A lead, not a recommendation:** nothing was checked about what goes missing, and there is no supported way to apply it on a Linux server today |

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

## Memory safety

No native code was written, so there is nothing to run under AddressSanitizer or UBSan. The only
in-memory changes are the two synthetic test loads in `tools/server/synthetic.py`. They act on a
disposable server the harness started, check the server build and the original bytes first, and
are not a mod or an optimisation.
