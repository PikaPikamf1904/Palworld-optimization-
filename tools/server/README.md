# Dedicated-server measurement harness

Linux only, Python 3.9+, standard library. Results and method: `docs/server-performance.md`.

**It only ever writes to copies it made itself** (marked `.palbench-disposable.json`). The clean
install and your worlds are read, never written. Large game files are hard-linked; everything the
server can write to is a real copy.

```bash
export PALWORLDS=/folder/with/test/worlds          # used by ${PALWORLDS} in a plan
sudo -E python3 bench.py compare --plan plans/loaded-ab.json --runs 5 --save --out /tmp/ab
python3 bench.py report /tmp/ab                     # rebuild report.md from the raw runs
```

Edit `pristine`, `work`, `user` and `cpus` in the plan for your machine. Run as root so the server
can run as its own user and its memory can be read. Use one measured server at a time.

| File | Purpose |
|---|---|
| `bench.py` | one run, or interleaved A/B runs judged with `palkit.stats` |
| `palsrv.py` | make, configure, start and stop a disposable server |
| `sampler.py` | per-tick interval and CPU time, memory, garbage-collection ticks |
| `mem.py` | live console variables, frame counter, count of live game objects |
| `synthetic.py` | **synthetic** test loads that change the running test process (see the file) |
| `profile.py` | `perf` sampling with names recovered from the live process |
| `build_cvindex.py` | rebuild the variable index after a game update (needs `capstone`, `pyelftools`) |

`cvindex-*.json` and the patch in `synthetic.py` belong to one server build. After a game update
the harness refuses to patch and unverifiable overrides fail the run.
