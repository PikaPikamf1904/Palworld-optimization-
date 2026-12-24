"""How fast palkit itself is: start-up, reading a recording, packing, applying and undoing. Synthetic data only.

    python3 tools/measure_palkit.py [--root CHECKOUT] [--runs 7]

Every number is the median of several runs, with the fastest and slowest. It says nothing about the game's speed.
"""

import argparse
import csv
import json
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def recording(folder, minutes, fps=30):
    """A made-up recording in palkit's own format: frames, counters every second, palkit's samples."""
    folder.mkdir(parents=True)
    pick, now, end = random.Random(1), 0.0, minutes * 60
    with open(folder / "frames.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ProcessID", "SwapChainAddress", "TimeInSeconds", "MsBetweenPresents", "MsGPUActive"])
        while now < end:
            frame = 1000 / fps * pick.gauss(1, 0.08) * (8 if pick.random() < 0.0005 else 1)
            frame = max(2.0, frame)
            now += frame / 1000
            writer.writerow([7, "0x1", f"{now:.5f}", f"{frame:.4f}", f"{frame * 0.95:.4f}"])
    with open(folder / "watch.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["t", "game_ram_gb", "ram_available_gb"])
        for second in range(0, int(end), 2):
            writer.writerow([second, round(8 + pick.random() / 5, 4), round(3 + pick.random() / 5, 3)])
    (folder / "facts.json").write_text(json.dumps({"system": {"hardware": {"cpu": "made up", "gpu": ["made up"], "ram_gb": 16}}}))
    (folder / "status.json").write_text(json.dumps({"state": "recorded", "started": "2026-01-01T00:00:00", "minutes": minutes,
                                                    "gameplay_at": 0, "capture_epoch": 1, "stop_reason": "time limit"}))


PEAK = """
import resource, sys, pathlib
sys.path.insert(0, sys.argv[1])
from palkit import analysis
analysis.write(pathlib.Path(sys.argv[2]))
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""


LOOK = """
import json, os, pathlib, resource, statistics, sys, tempfile, time
sys.path.insert(0, sys.argv[1])
from palkit import diagnose, live, system
folder = pathlib.Path(tempfile.mkdtemp(dir=sys.argv[2]))
watch, watcher = diagnose.Watch(folder / "watch.csv", True), live.observer("recommend", 30)
watcher.begin(folder, {"state": "recording"})
frames, times = open(folder / "frames.csv", "w"), []
frames.write("ProcessID,SwapChainAddress,TimeInSeconds,MsBetweenPresents,MsGPUActive\\n")
for turn in range(150):
    frames.write("7,0x1,1,16.6,15.9\\n" * 120)  # Two seconds at 60 FPS.
    frames.flush()
    begun = time.process_time()
    system.game_sample()
    row = watch.add(turn * 2, 9e9, system.memory_available(), os.getpid())
    watcher.look(turn * 2, row)
    times.append(1000 * (time.process_time() - begun))
print(json.dumps([round(statistics.median(times), 2), round(max(times), 2),
                  round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)]))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()
    root, results = Path(args.root).resolve(), {}
    temp = Path(tempfile.mkdtemp(prefix="palkit-measure-"))

    def measure(name, command, runs=args.runs, before=None):
        times, output = [], ""
        for _ in range(runs):
            if before:
                before()
            begun = time.perf_counter()
            done = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
            times.append(time.perf_counter() - begun)
            if done.returncode:
                sys.exit(f"{name} failed: {done.stderr[-500:]}")
            output = done.stdout
        results[name] = [round(v, 3) for v in (statistics.median(times), min(times), max(times))]
        return output

    try:
        palkit = [sys.executable, "-m", "palkit"]
        measure("start, show version (s)", [*palkit, "--version"])
        measure("list profiles (s)", [*palkit, "list"])
        ini = temp / "Engine.ini"
        ini.write_text("[Core.System]\nPaths=../a\n")
        original = ini.read_bytes()
        name = "potato" if '"potato"' in (root / "config" / "settings.json").read_text() else "low-end"
        measure("apply a profile (s)", [*palkit, "apply", name, "--ini", str(ini)], before=lambda: subprocess.run(
            [*palkit, "remove", "--ini", str(ini)], cwd=root, capture_output=True, check=False))
        measure("undo a profile (s)", [*palkit, "remove", "--ini", str(ini)], before=lambda: subprocess.run(
            [*palkit, "apply", name, "--ini", str(ini)], cwd=root, capture_output=True, check=False))
        if ini.read_bytes() != original:
            sys.exit("undo did not bring the file back")
        for minutes, runs in ((10, args.runs), (60, 3)):
            folder = temp / f"diagnose-20260101-0000{minutes}"
            recording(folder, minutes)
            peak = measure(f"analyse {minutes} min (s)", [sys.executable, "-c", PEAK, str(root), str(folder)], runs)
            results[f"analyse {minutes} min, peak memory (MB)"] = int(peak)
            results[f"report of {minutes} min (KB)"] = round((folder / "report.html").stat().st_size / 1024)
        if (root / "palkit" / "live.py").exists():
            look = measure("150 looks while recording, start included (s)", [sys.executable, "-c", LOOK, str(root), str(temp)], 3)
            median, longest, memory = json.loads(look)
            results["one look while recording, processor time (ms)"] = {"median": median, "longest": longest}
            results["the same as a share of one core (%)"] = round(median / 20, 3)  # A look every 2,000 ms.
            results["memory while recording (MB)"] = memory
        folder = temp / "diagnose-20260101-000010"
        pack = "import sys,pathlib;sys.path.insert(0,sys.argv[1]);from palkit import bundle,recorder;recorder.RESULTS=pathlib.Path(sys.argv[2]).parent;" \
               "bundle.create(pathlib.Path(sys.argv[3]),only=pathlib.Path(sys.argv[2]))"
        measure("pack for sending (s)", [sys.executable, "-c", pack, str(root), str(folder), str(temp / "out.zip")],
                before=lambda: (temp / "out.zip").unlink(missing_ok=True))
        results["packed size (KB)"] = round((temp / "out.zip").stat().st_size / 1024)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
