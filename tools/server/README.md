# Dedicated-server measurement harness

Linux only, Python 3.9+, standard library. Results and method: `docs/server-performance.md`.

The published results also used two tools that write into a running test server's memory: synthetic
test loads that make Pals work without a player, and a timer for garbage-collection pauses. **They are
not published.** Without them this harness measures a world where no Pals are working.

**It only ever writes to copies it made itself** (marked `.palbench-disposable.json`). The clean
install and your worlds are read, never written. Large game files are hard-linked; everything the
server can write to is a real copy.

```bash
export PALWORLDS=/folder/with/test/worlds          # used by ${PALWORLDS} in a plan
sudo -E python3 bench.py compare --plan plans/loaded-ab.json --runs 5 --save --out /tmp/ab
sudo -E python3 bench.py soak --plan plans/loaded-ab.json --arm baseline --minutes 45 --out /tmp/long
python3 bench.py report /tmp/ab                     # rebuild report.md from the raw runs
```

Keep the sample window a whole multiple of 30 s: garbage collection and autosave both run every
30 s, so other lengths count them unevenly. Memory growth from a 30 s run is meaningless (it
saw-tooths between collections); use `soak`.

Edit `pristine`, `work`, `user` and `cpus` in the plan for your machine. Run as root so the server
can run as its own user and its memory can be read. Use one measured server at a time.

| File | Purpose |
|---|---|
| `bench.py` | one run, interleaved A/B runs judged with `palkit.stats`, or one long `soak` run |
| `plans/` | `loaded-ab.json`, `config-ab.json` (the two published series), `empty.json` |
| `palsrv.py` | make, configure, start and stop a disposable server |
| `sampler.py` | per-tick interval and CPU time, memory, garbage-collection ticks |
| `mem.py` | live console variables, frame counter, count of live game objects |
| `profile.py` | `perf` sampling with names recovered from the live process |
| `build_cvindex.py` | rebuild the variable index after a game update (needs `capstone`, `pyelftools`) |

`cvindex-*.json` belongs to one server build. After a game update, unverifiable overrides fail the run.
