"""palkit.pressure: the measurements (from made-up system files) and the states (from synthetic series).

Synthetic: the series of measurements are made up. The limits behind the states have not been checked
against stutters or crashes on a real PC.
"""

import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from palkit import pressure

GB = pressure.GB


def mem(free, total=16.0, **more):
    return {"ram_total_gb": total, "ram_available_gb": free, **more}


def run(monitor, seconds, values, start, step=2):
    """Feeds `values` (a dict, or a function of the time) every `step` seconds. Returns every state."""
    states, t = [], start
    while t < start + seconds:
        states.append(monitor.add(t, values(t) if callable(values) else values)["state"])
        t += step
    return states


class States(unittest.TestCase):
    def test_nothing_is_said_before_enough_was_watched(self):
        monitor = pressure.Monitor()
        self.assertEqual(monitor.add(0, mem(8))["state"], "unknown")
        self.assertEqual(run(monitor, 20, mem(8), 2)[-1], "normal")

    def test_a_short_dip_changes_nothing(self):
        monitor = pressure.Monitor()
        run(monitor, 60, mem(8), 0)
        self.assertEqual(set(run(monitor, 4, mem(0.2), 60)), {"normal"})  # Under 5 s, even if critical.
        self.assertEqual(set(run(monitor, 20, mem(8), 64)), {"normal"})
        self.assertEqual(set(run(monitor, 8, mem(1.2), 84)), {"normal"})  # High for under 10 s.
        self.assertEqual(set(run(monitor, 60, mem(8), 92)), {"normal"})

    def test_a_lasting_shortage_raises_and_returns_slowly(self):
        monitor = pressure.Monitor()
        run(monitor, 60, mem(8), 0)
        states = run(monitor, 40, mem(2.5), 60)  # Below 2.88 GB (18% of 16): elevated after 30 s.
        self.assertEqual((states[10], states[-1]), ("normal", "elevated"))
        states = run(monitor, 20, mem(1.2), 100)
        self.assertEqual(states[-1], "high")
        answer = monitor.add(122, mem(0.3))
        self.assertEqual(answer["state"], "high", "one bad reading is not enough")
        states = run(monitor, 10, mem(0.3), 124)
        self.assertEqual(states[-1], "critical")
        states = run(monitor, 50, mem(8), 134)
        self.assertEqual(set(states), {"critical"}, "a recovery must last 60 s")
        states = run(monitor, 30, mem(8), 184)
        self.assertEqual(states[-1], "normal")

    def test_values_around_a_limit_do_not_make_the_state_jump(self):
        monitor, rng = pressure.Monitor(), random.Random(4)
        run(monitor, 60, mem(2.5), 0)
        changes, last = 0, "elevated"
        for state in run(monitor, 1200, lambda t: mem(2.88 + rng.uniform(-0.2, 0.2)), 60):
            changes, last = changes + (state != last), state
        self.assertEqual(changes, 0)

    def test_limits_follow_the_size_of_the_memory(self):
        self.assertEqual(pressure.level(mem(1.2, total=8))[0], 1)
        self.assertEqual(pressure.level(mem(1.2, total=16))[0], 2)
        self.assertEqual(pressure.level(mem(3.5, total=64))[0], 1)  # Capped: 18% of 64 GB would be 11.5 GB.
        self.assertEqual(pressure.level(mem(5, total=64))[0], 0)
        self.assertEqual(pressure.level(mem(0.3, total=8))[0], 3)

    def test_reserved_memory_and_paging(self):
        self.assertEqual(pressure.level(mem(8, commit_used_gb=23, commit_limit_gb=24))[0], 2)
        self.assertEqual(pressure.level(mem(8, commit_used_gb=12, commit_limit_gb=24))[0], 0)
        self.assertEqual(pressure.level(mem(2.5, pages_in_per_s=5000))[0], 2)
        self.assertEqual(pressure.level(mem(8, pages_in_per_s=5000))[0], 0, "loading reads pages too")

    def test_free_memory_falling_minute_after_minute(self):
        monitor = pressure.Monitor()
        states = run(monitor, 400, lambda t: mem(6.0 - t / 60 * 0.4), 0)  # 6 GB, down 0.4 GB a minute.
        self.assertEqual(states[60], "normal")
        self.assertEqual(monitor.state, "elevated")
        self.assertIn("fallen", monitor.why)
        steady = pressure.Monitor()
        rng = random.Random(9)
        self.assertNotIn("elevated", run(steady, 900, lambda t: mem(5.0 + rng.uniform(-0.5, 0.5)), 0))
        slow = pressure.Monitor()  # Falling, but an hour from the limit: nothing to say yet.
        self.assertNotIn("elevated", run(slow, 600, lambda t: mem(12.0 - t / 60 * 0.15), 0))

    def test_missing_readings_gaps_and_nonsense(self):
        monitor = pressure.Monitor()
        run(monitor, 60, mem(1.2), 0)
        self.assertEqual(monitor.state, "high")
        self.assertEqual(monitor.add(62, {})["state"], "high", "one missing reading is not news")
        self.assertEqual(run(monitor, 40, {}, 64)[-1], "unknown")
        monitor = pressure.Monitor()
        run(monitor, 60, mem(1.2), 0)
        self.assertEqual(monitor.add(600, mem(8))["state"], "unknown", "after a gap the series starts over")
        self.assertEqual(monitor.add(5, mem(8))["state"], "unknown", "the clock went back")
        for bad in (mem(None), mem(-1), mem("2"), mem(True), {"ram_total_gb": 0, "ram_available_gb": 1}):
            self.assertIsNone(pressure.level(bad)[0])
        since = pressure.Monitor()
        run(since, 30, mem(8), 100)
        self.assertEqual(since.add(130, mem(8))["since"], 110)


class Words(unittest.TestCase):
    def test_advice_and_the_value_for_the_mod(self):
        for state in (*pressure.STATES, "unknown"):
            found = pressure.advice(state, mem(2.0))
            self.assertEqual(found["gc_pressure"], state)
            self.assertTrue(found["sentences"])
            text = " ".join(found["sentences"]).lower()
            for word in ("page file", "pagefile", "virtual memory", "clean", "kill", "task manager", "end the"):
                self.assertNotIn(word, text)
        self.assertEqual(pressure.advice("nonsense")["gc_pressure"], "unknown")
        self.assertIn("2.0 of 16.0 GB", pressure.advice("high", mem(2.0))["sentences"][1])


class Linux(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.write("proc/meminfo", "MemTotal: 16777216 kB\nMemAvailable: 4194304 kB\nCommitLimit: 8388608 kB\n"
                                   "Committed_AS: 10485760 kB\n")
        self.write("proc/vmstat", "pgmajfault 100\n")
        self.write("proc/77/status", "Name:\tx\nVmRSS:\t 2097152 kB\nRssAnon:\t 1048576 kB\nVmSwap:\t 524288 kB\n")
        self.write("drm/card0/device/mem_info_vram_used", str(GB // 2))
        self.write("drm/card0/device/mem_info_gtt_used", str(GB * 3))
        self.write("drm/card0-DP-1/status", "connected")
        pressure._rates.clear()

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, pid=77):
        return pressure._linux(pid, self.dir / "proc", self.dir / "drm")

    def test_the_figures(self):
        self.assertEqual(self.read(), {"ram_total_gb": 16.0, "ram_available_gb": 4.0, "game_ram_gb": 2.0,
                                       "game_private_gb": 1.5, "vram_dedicated_gb": 0.5, "vram_shared_gb": 3.0})
        self.assertNotIn("game_ram_gb", self.read(None))
        self.assertNotIn("game_ram_gb", self.read(12345))

    def test_the_commit_limit_only_when_linux_enforces_it(self):
        self.write("proc/sys/vm/overcommit_memory", "0\n")
        self.assertNotIn("commit_limit_gb", self.read())
        self.write("proc/sys/vm/overcommit_memory", "2\n")
        found = self.read()
        self.assertEqual((found["commit_used_gb"], found["commit_limit_gb"]), (10.0, 8.0))

    def test_a_rate_needs_two_readings(self):
        with mock.patch.object(pressure.time, "monotonic", return_value=100.0):
            self.assertNotIn("pages_in_per_s", self.read())
        self.write("proc/vmstat", "pgmajfault 700\n")
        with mock.patch.object(pressure.time, "monotonic", return_value=103.0):
            self.assertEqual(self.read()["pages_in_per_s"], 200.0)

    def test_nothing_readable(self):
        self.assertEqual(pressure._linux(1, self.dir / "no", self.dir / "none"), {})

    @unittest.skipUnless(os.name == "posix" and Path("/proc/meminfo").is_file(), "needs Linux")
    def test_this_machine(self):
        found = pressure.sample(os.getpid())
        self.assertGreater(found["ram_total_gb"], found["ram_available_gb"])
        self.assertGreater(found["game_ram_gb"], 0)
        self.assertTrue(all(isinstance(value, float) for value in found.values()))


class Windows(unittest.TestCase):
    """With a stand-in for kernel32. Records which rights the game is opened with."""

    class Kernel:
        def __init__(self, handle=1234):
            self.handle, self.opened, self.closed = handle, [], []

        def GlobalMemoryStatusEx(self, status):
            status._obj.total, status._obj.available = 8 * GB, 2 * GB
            return 1

        def K32GetPerformanceInfo(self, info, size):
            info._obj.commit_total, info._obj.commit_limit, info._obj.page_size = 3 * 2 ** 18, 5 * 2 ** 18, 4096
            return 1

        def OpenProcess(self, rights, inherit, pid):
            self.opened.append((rights, inherit, pid))
            return self.handle

        def K32GetProcessMemoryInfo(self, handle, counters, size):
            counters._obj.working_set, counters._obj.private = 3 * GB, 4 * GB
            return 1

        def CloseHandle(self, handle):
            self.closed.append(handle)

    def test_the_game_is_opened_with_the_least_right_only_and_closed_again(self):
        kernel = self.Kernel()
        found = pressure._windows(4321, kernel)
        self.assertEqual(found, {"ram_total_gb": 8.0, "ram_available_gb": 2.0, "commit_used_gb": 3.0,
                                 "commit_limit_gb": 5.0, "game_ram_gb": 3.0, "game_private_gb": 4.0})
        self.assertEqual(kernel.opened, [(0x1000, False, 4321)])
        self.assertEqual(kernel.closed, [1234])

    def test_without_a_game_nothing_is_opened(self):
        kernel = self.Kernel()
        self.assertNotIn("game_ram_gb", pressure._windows(None, kernel))
        self.assertEqual(kernel.opened, [])
        kernel = self.Kernel(handle=0)  # Refused, for example by another account's process.
        self.assertNotIn("game_ram_gb", pressure._windows(4321, kernel))
        self.assertEqual(kernel.closed, [])

    def test_the_source_asks_for_no_other_right(self):
        source = Path(pressure.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("OpenProcess("), 1)
        for word in ("ReadProcessMemory", "WriteProcessMemory", "VM_READ", "EmptyWorkingSet", "TerminateProcess",
                     "SetProcessWorkingSetSize"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
