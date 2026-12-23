# Dedicated server performance

Palworld v1.1.1.106792, Linux, 2026-12-23. Server pinned to 2 cores of a shared 4-core virtual
machine. Labels: **Runtime** (observed), **Static** (read from binary or source), **Hypothesis**.

**This is not multiplayer evidence and not client FPS evidence.** No player ever connected.

**Server owner: change nothing.** No setting tested gave a clear speed-up without a catch.

## 1. The most important finding

With nobody online, the server loads the bases but **never spawns the base worker Pals**. Runtime.

- The worker Pals are in the save (for example 15 and 14 in the two bases of one test world).
- Each base's worker director stays in "wait for loading around". The one condition that fails is a
  world-streaming check within 10 m of the worker spawn point (8 of 8 checks observed in a
  debugger; three other conditions passed). That it is Unreal's "is streaming completed" call is
  read from the machine code (Static).
- The bases update every **10 seconds** instead of every 0.1 s. The game's own distance table:

| Nearest player | Base update every |
|---|---|
| inside the base | 0.1 s |
| 5 m or more | 1.5 s |
| 25 m or more | 2.5 s |
| 45 m or more | 5 s |
| 65 m or more, or nobody online | 10 s, "simple" update, drops merged |

So an idle server's numbers say little about a server people are playing on. To measure working
Pals at all, the harness can skip that one check in a **disposable** test server (synthetic, see
`tools/server/synthetic.py`, source repository only). The Pals then spawn with AI and do base work (approach, work, wait).
It resembles "a player visited each base once and left". That real bases behave like this after a
visit is a **Hypothesis**.

## 2. Test workloads

| Name | World | Bases | Pals running | Stands for | Does not stand for |
|---|---|---|---|---|---|
| Empty | new world | 0 | 0 | an idle server | anything with players |
| Medium (synthetic) | `larger-saves` sample | 2 | 29 | a small group's server, all away | combat, networking, wild Pals, players |
| Heavy (synthetic) | `v0.3.2/Level-1` sample | 28 | 122 | many bases, all away | the same |

The sample worlds come from the MIT-licensed `palworld-save-tools` test data. They are not included
here. v1.1.1 drops part of these old worlds when loading and saving them. In `larger-saves`, map
objects went from 21,053 to 1,155 (loose items, rocks and eggs go; buildings stay) and characters
from 675 to 262 (the Pals of the two players whose save files are not in the sample go; base workers
stay). So only the counts of what actually runs are given.

## 3. How it was measured

`tools/server/` (see its README). Every run uses a fresh copy of the server and world, checks that
overrides are live, warms up, then samples.

- **Tick timing** is read from the engine's frame counter about 2,000 times a second. The REST API's
  `serverframetime` is a smoothed average: it stayed at 16.8-16.9 ms while single ticks took over
  100 ms. Do not use it to find stutter.
- **CPU** is the server's CPU time per tick. The machine has no hardware counters.
- Runs are interleaved in random order, 5 per arm, judged by `palkit.stats` (exact permutation
  test, p < 0.05 and at least 2% change).
- **The main metric, chosen before the runs, is CPU time per tick.** About 16 metrics are compared
  for each arm, so **one p-value under 0.05 among them can easily be chance.** Several candidates
  were tried as well, so treat a main-metric p just under 0.05 as a lead, not a proof.
- The harness is in the source repository only; it is not part of the release packages.

## 4. Measurements

Shipped settings. CPU is per cent of one core. All **Runtime**.

| Workload | Runs | CPU % | CPU ms/tick | Tick ms: typical / 99th / longest | Memory | Start-up |
|---|---|---|---|---|---|---|
| Empty (new world) | 5 | 15 | 2.5 | 17 / 18 / 40-64 | 1.0 GB | 9 s |
| Heavy (synthetic, 28 bases, 122 Pals) | 5 | 90 | 15.3 | 16 / 27 / 113 | 2.6 GB | 14 s |
| Medium (synthetic, 2 bases, 29 Pals) | 1 rough probe | 29 | not measured | held 60 ticks/s | 1.4 GB | not measured |
| 44 bases (`v0.3.7` sample, synthetic) | 1 cut-off run, 20 s | 140 | 26.8 | 18 / 45 / 297 (only 52 ticks/s) | about 5 GB | not measured |

- **Garbage collection** (memory tidy-up) runs every 30 s. On the heavy world it stops the server
  for about a tenth of a second each time. The stop goes away from a 30 s sample when the interval
  is set to 120 s, which is how it was identified. None was detected in the 30 s samples of the empty server.
- **Saving**: one tick of about 27 ms on the heavy world (request to reply, 5 runs). The server
  autosaves every 30 s by default.
- **What the synthetic Pals add** (medium world, one rough probe): CPU 24% of a core with the Pals
  not spawned, 29% with them.
- **On an empty server**, about 18% of CPU samples were in Steam's own library, not in the game.

## 5. A/B results (heavy synthetic world)

Main metric: **CPU time per tick**. Every arm ran 5 times; all 50 runs started, spawned what they
should and stopped cleanly. "p" is the chance of a difference this large with no real effect. With the run-to-run noise seen
here, 5 runs can only be relied on to show a CPU change of about 8 to 12% or more, so "no clear
difference" means "nothing that large", not "exactly the same".

**Settings** (30 s sample after 25 s warm-up, no save):

| Arm | CPU ms/tick (main) | CPU % of a core | Longest tick ms | Memory MB | Verdict |
|---|---|---|---|---|---|
| baseline | 15.33 | 90 | 113 | 2564 | |
| `gc.TimeBetweenPurgingPendingKillObjects=120` | 14.84 (-3%, p 0.21) | 88 (p 0.25) | 51 (see below) | 2587 (+1%) | no clear difference |
| `-mimalloc` launch flag (other memory allocator) | 14.55 (-5%, p 0.040) | 86 (-5%, p 0.048) | 108 (p 0.23) | 2772 (+8%, p 0.008) | small gain, **more memory**; a lead only |
| reuse streaming results longer (`wp.Runtime.AsyncWorldPartitionSpatialHashStreamingResultMaxFrameAge=30`) | 14.92 (-3%, p 0.36) | 88 (p 0.36) | 118 (p 0.58) | 2565 | no clear difference |
| 30 ticks/s (`NetServerMaxTickRate=30`) | 18.17 (+19%, p 0.008) | 54 (-40%, p 0.008) | 142 | 2565 | **trade-off, not an optimisation:** half as many updates per second |

The 120 s arm's shorter "longest tick" only means that **no garbage collection fell inside the
30 s sample**. The pause still happens, a quarter as often; its length is measured in section 5a.

**Launch flags and streaming** (30 s sample after 30 s warm-up, one manual save at the end):

| Arm | CPU ms/tick | Game-thread ms | Tick p99 ms | Memory MB | Verdict |
|---|---|---|---|---|---|
| baseline | 15.12 | 7.81 | 27.5 | 2568 | |
| legacy flags (`-useperfthreads -NoAsyncLoadingThread -UseMultithreadForDS`) | 14.48 (-4%, p 0.17) | 7.43 (p 0.18) | 26.0 (p 0.34) | 2541 (-1%) | no clear difference |
| World Partition gather forced onto the game thread (`wp.Runtime.AsyncWorldPartitionSpatialHashStreaming=0`) | 15.13 (+0%, p 1.0) | 8.98 (+15%, p 0.016) | 26.3 (p 0.48) | 2562 | **worse** (keep the default) |
| SYNTHETIC: distant-scenery streaming source off on each base | 13.38 (-12%, p 0.024) | 7.05 (-10%, p 0.024) | 25.5 (p 0.23) | 2411 (-6%, p 0.008) | better, but **not a setting** |

The stop of about 0.1 s every 30 s is garbage collection (it vanished from the sample with the 120 s
interval). Two differences for legacy flags looked large but are **artifacts**, so they are not claimed:
memory growth (-99%) and save stall (-71%) came from where the 30 s garbage-collection tick fell
inside the sample window. With the save window narrowed to request-to-reply, the save tick was
27 ms (baseline) against 35 ms (legacy, p 0.12).

The synthetic arm changes a property on 28 game objects in the test process. It does not reduce
Pals or production ticks by design, but that was **not verified**, nor was anything checked about
what a player would see or whether cells load correctly afterwards. It is a lead for a future mod,
not a recommendation.

## 5a. The garbage-collection pause, measured directly

`tools/server/gcprobe.py` (source repository only) puts kernel breakpoints on the engine's collect function, so each pause is
timed at its own start and end. Heavy synthetic world, 2 cores, **Runtime**. Main metric, chosen
before the runs: **length of that call in ms**.

**Does a longer interval make each pause longer? Yes, somewhat, in both series.** Two series, each in one server, interval changed live in random order:

| Series | Pause at 30 s, ms | Pause at 120 s, ms |
|---|---|---|
| 1 (96 probes; totals read about 25 ms high, probably from the probes) | 110, 109, 102, 118 (10 s: 120, 111, 131, 84) | 187, 129 |
| 2 (`gcprobe.py`, 4 probes; the accurate one) | 69, 70 | 90, 77 |

In both series every 120 s pause was longer than every 30 s pause in the same server: +48 ms (44%)
in series 1 and +14 ms (20%) in series 2. An exact test that keeps the two series apart gives
p 0.011 (series 2 alone: p 0.33). Only two 120 s pauses were timed in each series, so the size of
the increase is poorly known. The reason is not known; the object count was nearly the same.

**Total stopped time still falls.** Series 2: 2 pauses a minute of 70 ms make 139 ms per minute at
30 s; half a pause a minute of 84 ms makes 42 ms at 120 s (-70%; series 1: -64%). So a longer
interval means fewer but somewhat longer stops. Memory effect over hours: not measured.

**What the pause is made of.** Marking (walking every reachable object) is nearly all of it: series 2
gives 96% of the pause (66-86 ms of 69-90 ms). Removing and destroying garbage happens in later frames, not in this call.
Series 1 showed a second part of about 25 ms. It is gone with 4 probes, so it was most likely the
cost of series 1's own probes. The shipping binary has no garbage-collection log messages to
compare with (Static).

**Settings that might shorten it** (marking time, series with 96 probes):

| Variable | Result | Verdict |
|---|---|---|
| `gc.AllowParallelGC=0` (live) | 116 against 71 ms (6 collections each, p 0.002) | **worse**; parallel marking is already on |
| `gc.MinDesiredObjectsPerSubTask=32` (live, default 128) | 74 against 71 ms (6 each, p 0.69) | no shorter; rejected |
| `gc.BlueprintClusteringEnabled=1` (at start, default 0) | objects in clusters 32,300 → 118,200; marking, mean per run: 57, 68, 85 against 97, 98, 261 ms (3 runs each, p 0.1) | **a lead only** (no crash, 122 Pals in every run) |

Not tested: `gc.ActorClusteringEnabled` (already 1), `gc.IncrementalBeginDestroyEnabled` and
`gc.MultithreadedDestructionEnabled` (already 1; they act on later frames),
`gc.FlushStreamingOnGC` and `gc.MinGCClusterSize` (current values not read).

Clustering needs more runs before anyone should use it: 3 against 3 cannot give p below 0.1, the
261 ms run was disturbed by other load, and nothing was checked over a long session.

## 6. Long run

Two servers ran for 25 minutes each, **side by side** for about 20 of them (heavy synthetic world on
two cores; empty server and the measuring scripts on the other two). So **only memory, crashes and
warnings count here; ignore any timing.** One run each, **Runtime**.

| | Heavy | Empty |
|---|---|---|
| Crashes | none | none |
| Memory, average of first 5 → last 5 minutes | 2547 → 2566 MB | 992 → 991 MB |
| Memory, lowest and highest minute | 2527-2575 MB | 991-993 MB |
| Live game objects, first → last count | 608,861 → 608,581 | 144,621 → 144,621 |
| Pals running | 122 throughout | 0 |
| Warnings and errors in the log | 1 | 1 |

- No steady growth was seen. The heavy server stepped up by about 20 MB around minute 20 and then
  stayed level; 25 minutes cannot tell a one-off step from a very slow leak.
- The one log line in each is "failed to create socket, EAFNOSUPPORT": this test machine has no
  IPv6.
- Nothing here says how a server behaves over hours or days, or with players.

## 7. Rejected candidates

| Candidate | Result | Basis |
|---|---|---|
| Legacy launch flags | CPU/tick -4% (p 0.17) | 5 runs per arm |
| World Partition gather on the game thread | game-thread CPU +15% (p 0.016) | 5 runs per arm |
| Reusing streaming results for 30 frames instead of 2 | CPU/tick -3% (p 0.36) | 5 runs per arm |
| Garbage collection every 120 s, as a CPU saving | CPU/tick -3% (p 0.21) | 5 runs per arm |
| `-mimalloc` | CPU/tick -5% (p 0.040) but memory +208 MB (p 0.008) | 5 runs per arm |
| 30 ticks/s, as a speed-up | saves CPU only by updating half as often | 5 runs per arm |
| `-jemalloc` | server crashes while starting (SIGSEGV), 2 of 2 tries | Runtime |
| `-ansimalloc` (system allocator) | allocation code about 20% of CPU samples, against about 9% by default | one profile each; not an A/B run |
| Turning server streaming off (`wp.Runtime.EnableServerStreaming=0`) | server did not answer within 90 s (it loads the whole world) | one try |
| Tuning autosave or backup settings | a save costs one tick of about 27 ms every 30 s on the heavy world; not worth risking progress | not A/B tested |
| Incremental reachability garbage collection | does not exist in this engine version (no such variable) | Static |
| "Turn on" the engine's and game's optimisations | **already on**: `pal.AsyncMovement`, `pal.CustomURO.Enabled`, `pal.NavSharedCollisionData`, `pal.ObjectCollector.UseSpatialGrid`, parallel and multithreaded garbage collection, object clustering, the async loading thread, async streaming gather | Runtime (live values) |

## 8. Recommendations

- **Keep the shipped settings.** The engine's and game's main optimisations are already on.
- **Plan the machine instead.** Measured here: an empty server used 15% of a core and 1 GB. The
  heavy world used 90% of a core and 2.6 GB. The 44-base world (one short run) used 1.4 cores and
  about 5 GB and could not hold 60 ticks/s. Pals were switched on synthetically, and players will add to this.
- Trade-offs, only if you have the matching problem, and none tested with players:

| Problem | Change | Cost |
|---|---|---|
| Not enough CPU | `NetServerMaxTickRate=30` under `[/Script/OnlineSubsystemUtils.IpNetDriver]` in `Engine.ini` | half as many updates per second |
| A 0.1 s stop every 30 s with many bases | `gc.TimeBetweenPurgingPendingKillObjects=120` under `[ConsoleVariables]` in `Engine.ini` | a quarter as many stops, so less stopped time in total, but each one is probably longer (section 5a); memory effect over hours unknown |

## 9. Not done

- No players, so no networking, replication, combat or client cost.
- Windows dedicated server not tested.
- More than two 120 s collections per series, and any pause with players connected.
- The medium world was not measured with the harness.
- Base production rates were not compared, so no setting here is proven to leave gameplay unchanged.
