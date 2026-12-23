#!/usr/bin/env python3
"""Repeatable dedicated-server measurements on disposable copies (Linux, standard library).

    sudo python3 bench.py run     --plan plan.json --arm baseline --out results/one
    sudo python3 bench.py compare --plan plan.json --runs 5 --out results/ab
    sudo python3 bench.py soak    --plan plan.json --arm baseline --minutes 45 --out results/long
    python3 bench.py report results/ab

Root is only needed to start the server as its own user and to read its memory.
See docs/server-performance.md.
"""

import argparse
import contextlib
import csv
import json
import os
import random
import signal
import statistics
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

import mem  # noqa: E402
import palsrv  # noqa: E402
import sampler  # noqa: E402
import synthetic  # noqa: E402
from palkit.stats import ALPHA, MIN_EFFECT, MIN_RUNS, permutation_p  # noqa: E402

DEFAULT_INDEX = HERE / "cvindex-1.1.1.106792.json"

# metric -> True when higher is better. Tick rate is capped, so it can only get worse.
METRICS = {
    "cpu_ms_per_tick": False, "cpu_pct_of_core": False, "game_cpu_ms": False, "game_cpu_p99_ms": False,
    "tick_hz": True, "interval_p50_ms": False, "interval_p99_ms": False, "interval_max_ms": False,
    "over_25ms_per_min": False, "over_50ms_per_min": False, "rss_mb": False, "rss_mb_per_min": False,
    "startup_s": False, "save_stall_ms": False, "gc_tick_ms": False, "gc_per_min": False,
}
ARM_KEYS = {"description", "cvars", "world_settings", "args", "env", "sections", "world", "synthetic"}
SETTLE_S = 5.0  # after the REST API answers, before any synthetic patch


def load_plan(path):
    """Read and check a plan file. Unknown keys are errors so that typos cannot hide."""
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("pristine", "work", "arms"):
        if key not in plan:
            raise ValueError(f"the plan needs '{key}'")
    if not plan["arms"]:
        raise ValueError("the plan has no arms")
    for name, arm in plan["arms"].items():
        if not name or any(c in name for c in "/\\. "):
            raise ValueError(f"arm name {name!r} cannot be used in a file name")
        if set(arm) - ARM_KEYS:
            raise ValueError(f"arm {name}: unknown keys {sorted(set(arm) - ARM_KEYS)}")
    return plan


def _expand(path):
    if path is None:
        return None
    expanded = os.path.expandvars(path)
    if "$" in expanded:
        raise ValueError(f"environment variable not set in {path!r}")
    return expanded


def merged(plan, name):
    """An arm's settings on top of the plan's defaults."""
    if name not in plan["arms"]:
        raise ValueError(f"no arm called {name}; the plan has {sorted(plan['arms'])}")
    arm = plan["arms"][name]
    world = arm.get("world", plan.get("world"))
    if world:  # ${NAME} in a path is an environment variable, so plans hold no local paths
        world = {"level": _expand(world.get("level")), "players": [_expand(p) for p in world.get("players", [])]}
    result = {"world": world}
    for key in ("cvars", "world_settings", "env", "sections"):
        result[key] = {**plan.get(key, {}), **arm.get(key, {})}
    result["args"] = list(plan.get("args", [])) + list(arm.get("args", []))
    result["synthetic"] = arm.get("synthetic", plan.get("synthetic", []))
    return result


def session_order(arms, runs, seed):
    """Every arm once per round, shuffled within the round, so drift hits all arms equally."""
    generator = random.Random(seed)
    order = []
    for round_number in range(runs):
        block = list(arms)
        generator.shuffle(block)
        order += [(round_number, arm) for arm in block]
    return order


def _number(value):
    text = str(value).lower()
    return {"true": 1.0, "false": 0.0}.get(text, None) if text in ("true", "false") else float(value)


def verify_cvars(wanted, live):
    """Return {name: (wanted, live)} for every override that did not take effect."""
    wrong = {}
    for name, value in wanted.items():
        current = live.get(name)
        if current is None or abs(_number(value) - current) > 1e-4:
            wrong[name] = (value, current)
    return wrong


def verify_world(wanted, live):
    """Compare PalWorldSettings overrides with what the REST /settings endpoint reports."""
    wrong = {}
    lowered = {key.lower(): value for key, value in live.items()}
    for name, value in wanted.items():
        key = name.lower()
        current = lowered.get(key, lowered.get(key[1:] if key.startswith("b") else key))
        if current is None:
            wrong[name] = (value, None)
            continue
        try:
            same = abs(_number(value) - float(current)) <= 1e-4
        except (TypeError, ValueError):
            same = str(value).strip('"').lower() == str(current).lower()
        if not same:
            wrong[name] = (value, current)
    return wrong


@contextlib.contextmanager
def launched(plan, name, out, options, record):
    """A fresh copy, started, verified and warmed up. Always stopped and deleted afterwards."""
    spec = record["settings"] = merged(plan, name)
    world = spec["world"] or {}
    dest = Path(plan["work"]) / f"run-{os.getpid()}-{int(time.time() * 1000)}"
    user = plan.get("user")
    root = palsrv.make_server(plan["pristine"], dest, level=world.get("level"),
                              players=world.get("players", []), owner=user)
    server = process = None
    try:
        server = palsrv.Server(root, rest_port=plan.get("rest_port", 8214), game_port=plan.get("game_port", 8231),
                               args=spec["args"], user=user, cpus=set(plan.get("cpus", [])) or None,
                               cvars=spec["cvars"], world=spec["world_settings"], sections=spec["sections"],
                               env=spec["env"], keep_telemetry=plan.get("keep_telemetry", False),
                               log=Path(out) / "server.log")
        record["startup_s"] = server.wait_ready(plan.get("ready_timeout", 120))
        process = mem.Process(server.pid)
        time.sleep(min(SETTLE_S, options.warmup))
        if spec["synthetic"]:
            record["synthetic_changes"] = synthetic.apply(server.pid, root / palsrv.BINARY, spec["synthetic"])
        time.sleep(max(0.0, options.warmup - SETTLE_S))
        record["game_version"] = server.rest("info").get("version")
        index = json.loads(Path(plan.get("cvindex", DEFAULT_INDEX)).read_text(encoding="utf-8"))
        live = mem.read_cvars(process, index)
        record["cvars_live"] = {key: live.get(key) for key in spec["cvars"]}
        wrong = verify_cvars(spec["cvars"], live)
        wrong.update(verify_world(spec["world_settings"], server.rest("settings") if spec["world_settings"] else {}))
        if wrong:
            raise RuntimeError(f"override not in effect (wanted, live): {wrong}")
        record["command_line"] = Path(f"/proc/{server.pid}/cmdline").read_bytes().decode().split("\0")[1:-1]
        record["census"] = None if options.no_census else mem.census(process)
        if "spawn-base-workers" in spec["synthetic"] and record["census"] and not record["census"]["pal_characters"]:
            raise RuntimeError("synthetic patch applied but no Pals spawned; is there a base with workers?")
        yield server, process
    finally:
        if process:
            process.close()
        if server:
            record["clean_exit"] = server.stop()
        palsrv.destroy(root)


def _new_record(name, options):
    return {"arm": name, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "warmup_s": options.warmup, "ok": False}


def one_run(plan, name, out, options):
    """Make a fresh copy, start it, verify, warm up, sample, stop, delete the copy."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    record = _new_record(name, options)
    record["seconds"] = options.seconds
    try:
        with launched(plan, name, out, options, record) as (server, process):
            address = mem.find_frame_counter(process)
            events = []
            if options.save:
                events.append((options.seconds, "save", lambda: server.rest("save", post=True, timeout=60)))
                events.append((options.seconds + options.after_save, "end", lambda: None))
            ticks, slow, done = sampler.sample(process, address, options.seconds, server.rest, events=events)
            steady = [t for t in ticks if t[0] <= options.seconds]
            metrics = sampler.summarize(steady, [r for r in slow if r["t"] <= options.seconds + 0.5])
            metrics["startup_s"] = record["startup_s"]
            for event in done:
                if event["name"] == "save":
                    # Request to reply only: later ticks would pick up unrelated periodic work.
                    window = [t[1] / t[3] for t in ticks
                              if event["start"] - 0.05 <= t[0] <= event["start"] + event["seconds"] + 0.05]
                    metrics["save_stall_ms"] = max(window) if window else None
                    metrics["save_reply_s"] = event["seconds"]
                    record["save_ok"] = event["ok"]
            record["metrics"] = metrics
            record["spikes"] = sampler.spikes(steady)[:200]
            record["ok"] = True
            write_csv(out / "ticks.csv", ["t_s", "interval_ms", "game_cpu_ms", "frames", "purge"],
                      [[round(v, 4) for v in t] for t in ticks])
            keys = ["t", "cpu_s", "rss_kb", "fps", "frame_ms", "uptime"]
            write_csv(out / "samples.csv", keys, [[row.get(k, "") for k in keys] for row in slow])
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {error}"
    finally:
        (out / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


SOAK_KEYS = ["minute", "tick_hz", "interval_p50_ms", "interval_p99_ms", "interval_max_ms", "cpu_ms_per_tick",
             "cpu_pct_of_core", "rss_mb", "gc_per_min", "gc_tick_ms", "over_50ms_per_min", "object_slots",
             "objects", "pal_characters"]


def soak(plan, name, out, options):
    """One long run, summarised in one-minute rows that are written as they happen."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    record = _new_record(name, options)
    rows = record["rows"] = []
    try:
        with launched(plan, name, out, options, record) as (server, process):
            address = mem.find_frame_counter(process)
            objects = mem.Objects(process)
            began = time.monotonic()
            with open(out / "soak.csv", "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, SOAK_KEYS, lineterminator="\n")
                writer.writeheader()
                while time.monotonic() - began < options.minutes * 60:
                    ticks, slow, _ = sampler.sample(process, address, 60, server.rest)
                    row = sampler.summarize(ticks, slow)
                    row["minute"] = round((time.monotonic() - began) / 60, 2)
                    row["object_slots"] = objects.count()
                    if len(rows) % 5 == 0:
                        try:  # the server frees objects while they are being counted
                            count = mem.census(process)
                            row.update(objects=count["objects"], pal_characters=count["pal_characters"])
                        except (OSError, struct.error, mem.MemoryError_) as error:
                            record.setdefault("census_errors", []).append(f"{type(error).__name__}: {error}")
                    rows.append({k: round(row[k], 3) for k in SOAK_KEYS if k in row})
                    writer.writerow(rows[-1])
                    handle.flush()
        record["ok"] = True
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {error}"
    finally:
        (out / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def compare(runs, baseline, metrics=METRICS):
    """runs: list of run.json records. Returns one row per (arm, metric) against `baseline`."""
    arms = {}
    for record in runs:
        if record.get("ok"):
            arms.setdefault(record["arm"], []).append(record["metrics"])
    if baseline not in arms:
        raise ValueError(f"no successful runs of the baseline arm {baseline!r}")
    rows = []
    for arm, found in sorted(arms.items()):
        if arm == baseline:
            continue
        for metric, higher_is_better in metrics.items():
            a = [m[metric] for m in arms[baseline] if m.get(metric) is not None]
            b = [m[metric] for m in found if m.get(metric) is not None]
            if not a or not b:
                continue
            base, cand = statistics.fmean(a), statistics.fmean(b)
            row = {"arm": arm, "metric": metric, "runs": [len(a), len(b)], "baseline": base, "candidate": cand,
                   "change": (cand - base) / base if base else None, "p": None}
            if min(len(a), len(b)) < MIN_RUNS:
                row["verdict"] = "not enough runs"
            else:
                row["p"] = permutation_p(a[:10], b[:10])
                small = row["change"] is not None and abs(row["change"]) < MIN_EFFECT
                if row["p"] >= ALPHA or small or cand == base:
                    row["verdict"] = "no clear difference"
                else:
                    row["verdict"] = "better" if (cand > base) == higher_is_better else "worse"
            rows.append(row)
    return rows


def format_table(rows, metrics=None):
    lines = ["| Arm | Metric | Runs | Baseline | Candidate | Change | p | Verdict |",
             "|---|---|---|---|---|---|---|---|"]
    for row in rows:
        if metrics and row["metric"] not in metrics:
            continue
        change = "n/a" if row["change"] is None else f"{100 * row['change']:+.1f}%"
        p = "n/a" if row["p"] is None else f"{row['p']:.3f}"
        lines.append(f"| {row['arm']} | {row['metric']} | {row['runs'][0]}/{row['runs'][1]} | {row['baseline']:.3f} | "
                     f"{row['candidate']:.3f} | {change} | {p} | {row['verdict']} |")
    return "\n".join(lines)


def load_runs(folder):
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*/run.json"))]


def report(folder, baseline):
    runs = load_runs(folder)
    rows = compare(runs, baseline)
    failed = [r for r in runs if not r.get("ok")]
    text = format_table(rows) + "\n"
    if failed:
        text += "\nFailed runs (not counted):\n" + "".join(f"- {r['arm']}: {r.get('error')}\n" for r in failed)
    (Path(folder) / "report.md").write_text(text, encoding="utf-8")
    (Path(folder) / "comparison.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return text


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "compare", "soak"):
        sub = commands.add_parser(command)
        sub.add_argument("--plan", required=True)
        sub.add_argument("--out", required=True)
        sub.add_argument("--warmup", type=float, default=30)
        sub.add_argument("--seconds", type=float, default=60)
        sub.add_argument("--save", action="store_true", help="time one save after the sample window")
        sub.add_argument("--after-save", type=float, default=8)
        sub.add_argument("--no-census", action="store_true", help="skip counting live objects before sampling")
        if command == "soak":
            sub.add_argument("--arm", required=True)
            sub.add_argument("--minutes", type=float, default=45)
        elif command == "run":
            sub.add_argument("--arm", required=True)
        else:
            sub.add_argument("--arms", help="comma separated; default: all arms in the plan")
            sub.add_argument("--baseline", default="baseline")
            sub.add_argument("--runs", type=int, default=5)
            sub.add_argument("--seed", type=int, default=1)
    sub = commands.add_parser("report")
    sub.add_argument("out")
    sub.add_argument("--baseline", default="baseline")
    return parser.parse_args(argv)


def _stop(signum, frame):
    """Turn a kill into an exception, so the running server is still stopped and its copy removed."""
    raise KeyboardInterrupt(f"signal {signum}")


def main(argv=None):
    args = parse(argv)
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop)
    if args.command == "report":
        print(report(args.out, args.baseline))
        return 0
    plan = load_plan(args.plan)
    if args.command == "soak":
        record = soak(plan, args.arm, args.out, args)
        print(json.dumps({"ok": record["ok"], "error": record.get("error"), "rows": len(record["rows"])}))
        return 0 if record["ok"] else 1
    if args.command == "run":
        record = one_run(plan, args.arm, args.out, args)
        print(json.dumps(record.get("metrics", record.get("error")), indent=2))
        return 0 if record["ok"] else 1
    arms = args.arms.split(",") if args.arms else list(plan["arms"])
    if args.baseline not in arms:
        raise ValueError(f"--arms must include the baseline arm {args.baseline!r}")
    for arm in arms:
        merged(plan, arm)
    order = session_order(arms, args.runs, args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "order.json").write_text(json.dumps(order) + "\n", encoding="utf-8")
    for number, (round_number, arm) in enumerate(order):
        folder = out / f"{number:03d}-{arm}"
        if (folder / "run.json").is_file():
            continue
        record = one_run(plan, arm, folder, args)
        note = record.get("error") or " ".join(
            f"{k}={record['metrics'][k]:.3f}" for k in ("cpu_ms_per_tick", "interval_p99_ms", "tick_hz"))
        print(f"{number + 1}/{len(order)} round {round_number} {arm}: {note}", flush=True)
    print(report(out, args.baseline))
    return 0


if __name__ == "__main__":
    sys.exit(main())
