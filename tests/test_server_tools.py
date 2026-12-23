"""Server harness tests. Synthetic data and fake folders only; no game files are needed."""

import json
import os
import subprocess
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "server"))
sys.path.insert(0, str(ROOT))

LINUX = sys.platform.startswith("linux")
if LINUX:
    import bench
    import mem
    import palsrv
    import sampler
    import synthetic
    import gcprobe

SETTINGS = ("[/Script/Pal.PalGameWorldSettings]\nOptionSettings=(ExpRate=1.000000,ServerName=\"A, b\","
            "AdminPassword=\"\",RESTAPIEnabled=False,RESTAPIPort=8212,CrossplayPlatforms=(Steam,Xbox),BaseCampWorkerMaxNum=15)\n")


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class Temp(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()

    def install(self):
        """A fake clean install: one big game file, small files, and a Saved folder."""
        pristine = self.dir / "clean"
        binary = pristine / palsrv.BINARY
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"x" * (palsrv.LINK_ABOVE + 1))
        (binary.parent / "steam_appid.txt").write_text("1")
        config = pristine / palsrv.CONFIG
        config.mkdir(parents=True)
        (config / "Engine.ini").write_text("[Core.System]\nPaths=a\n")
        (config / "GameUserSettings.ini").write_text("[/Script/Pal.PalGameLocalSettings]\nDedicatedServerName=OLD\n")
        (config / "PalWorldSettings.ini").write_text("")
        (pristine / "DefaultPalWorldSettings.ini").write_text(SETTINGS)
        big = pristine / "Pal/Saved/Cache/big.bin"
        big.parent.mkdir()
        big.write_bytes(b"y" * (palsrv.LINK_ABOVE + 1))
        old = pristine / "Pal/Saved/SaveGames/0/OLD"
        old.mkdir(parents=True)
        (old / "Level.sav").write_bytes(b"someone else's world")
        level = self.dir / "Level.sav"
        level.write_bytes(b"synthetic world")
        return pristine, level


class DisposableCopy(Temp):
    def test_copy_links_only_large_game_files_and_drops_old_worlds(self):
        pristine, level = self.install()
        root = palsrv.make_server(pristine, self.dir / "copy", level=level)
        self.assertEqual((root / palsrv.BINARY).stat().st_nlink, 2)
        self.assertEqual((root / "Pal/Binaries/Linux/steam_appid.txt").stat().st_nlink, 1)
        self.assertEqual((root / "Pal/Saved/Cache/big.bin").stat().st_nlink, 1)
        worlds = list((root / "Pal/Saved/SaveGames/0").iterdir())
        self.assertEqual(len(worlds), 1)
        self.assertEqual((worlds[0] / "Level.sav").read_bytes(), b"synthetic world")
        name = (root / palsrv.CONFIG / "GameUserSettings.ini").read_text()
        self.assertIn(f"DedicatedServerName={worlds[0].name}", name)
        self.assertEqual((pristine / palsrv.CONFIG / "GameUserSettings.ini").read_text().count("OLD"), 1)
        palsrv.check_disposable(root)
        palsrv.destroy(root)
        self.assertFalse(root.exists())
        self.assertTrue((pristine / palsrv.BINARY).exists())
        self.assertEqual(level.read_bytes(), b"synthetic world")

    def test_existing_or_nested_destination_is_refused(self):
        pristine, _ = self.install()
        (self.dir / "taken").mkdir()
        for dest in (self.dir / "taken", pristine / "inside"):
            with self.assertRaises(palsrv.ServerError):
                palsrv.make_server(pristine, dest)

    def test_clean_install_and_unmarked_folders_are_refused(self):
        pristine, _ = self.install()
        (self.dir / "plain").mkdir()
        for folder in (pristine, self.dir / "plain"):
            for action in (palsrv.check_disposable, palsrv.destroy, lambda f: palsrv.configure(f, 1)):
                with self.assertRaises(palsrv.ServerError):
                    action(folder)
        with self.assertRaises(palsrv.ServerError):
            palsrv.Server(pristine)
        self.assertTrue((pristine / palsrv.BINARY).exists())

    def test_moved_linked_or_tampered_copy_is_refused(self):
        pristine, _ = self.install()
        root = palsrv.make_server(pristine, self.dir / "copy")
        link = self.dir / "link"
        link.symlink_to(root)
        with self.assertRaises(palsrv.ServerError):
            palsrv.check_disposable(link)
        shared = root / "Pal/Saved/shared.sav"
        os.link(self.dir / "Level.sav", shared)
        with self.assertRaisesRegex(palsrv.ServerError, "shared"):
            palsrv.check_disposable(root)
        shared.unlink()
        root.rename(self.dir / "moved")
        with self.assertRaisesRegex(palsrv.ServerError, "marker belongs"):
            palsrv.check_disposable(self.dir / "moved")

    def test_configure_writes_overrides_without_touching_the_clean_install(self):
        pristine, _ = self.install()
        root = palsrv.make_server(pristine, self.dir / "copy")
        password = palsrv.configure(root, 9999, cvars={"gc.X": "1"}, world={"BaseCampWorkerMaxNum": 20})
        engine = (root / palsrv.CONFIG / "Engine.ini").read_text()
        self.assertIn("[ConsoleVariables]\ngc.X=1", engine)
        self.assertIn("InitAutomatically=False", engine)
        settings = (root / palsrv.CONFIG / "PalWorldSettings.ini").read_text()
        for part in (f'AdminPassword="{password}"', "RESTAPIPort=9999", "RESTAPIEnabled=True",
                     "BaseCampWorkerMaxNum=20", 'ServerName="A, b"', "CrossplayPlatforms=(Steam,Xbox)"):
            self.assertIn(part, settings)
        self.assertEqual((pristine / palsrv.CONFIG / "Engine.ini").read_text(), "[Core.System]\nPaths=a\n")


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class IniEditing(unittest.TestCase):
    def test_section_keys_are_replaced_and_others_kept(self):
        text = "[A]\nk=1\nj=2\n[B]\nk=3\n"
        self.assertEqual(palsrv.set_ini_section(text, "A", {"k": 9}), "[A]\nj=2\nk=9\n[B]\nk=3\n")

    def test_bad_world_setting_is_refused(self):
        for changes in ({"a=b": 1}, {"ExpRate": "1\nX=2"}):
            with self.assertRaises(palsrv.ServerError):
                palsrv.set_world_options(SETTINGS, changes)


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class Plans(unittest.TestCase):
    PLAN = {"pristine": "/x", "work": "/y", "cvars": {"a": "1"}, "args": ["-a"],
            "arms": {"baseline": {}, "other": {"cvars": {"b": "2"}, "args": ["-b"]}}}

    def load(self, plan):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            path.write_text(json.dumps(plan))
            return bench.load_plan(path)

    def test_arm_settings_add_to_plan_defaults(self):
        spec = bench.merged(self.load(self.PLAN), "other")
        self.assertEqual(spec["cvars"], {"a": "1", "b": "2"})
        self.assertEqual(spec["args"], ["-a", "-b"])

    def test_world_paths_come_from_the_environment_so_plans_hold_no_local_paths(self):
        plan = self.load({**self.PLAN, "world": {"level": "${PALWORLDS_TEST}/Level.sav"}})
        with mock.patch.dict(os.environ, {"PALWORLDS_TEST": "/data"}):
            self.assertEqual(bench.merged(plan, "baseline")["world"]["level"], "/data/Level.sav")
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            bench.merged(plan, "baseline")

    def test_typos_and_unsafe_names_are_errors(self):
        for arms in ({"baseline": {"cvar": {}}}, {"../x": {}}, {}):
            with self.assertRaises(ValueError):
                self.load({**self.PLAN, "arms": arms})
        with self.assertRaises(ValueError):
            bench.merged(self.load(self.PLAN), "missing")

    def test_every_arm_runs_once_per_round_in_a_repeatable_order(self):
        order = bench.session_order(["a", "b", "c"], 4, seed=7)
        self.assertEqual(order, bench.session_order(["a", "b", "c"], 4, seed=7))
        for number in range(4):
            self.assertEqual(sorted(arm for r, arm in order if r == number), ["a", "b", "c"])

    def test_overrides_that_did_not_apply_are_reported(self):
        self.assertEqual(bench.verify_cvars({"a": "1", "b": "True", "c": "2.5"}, {"a": 1, "b": 1, "c": 2.5}), {})
        self.assertEqual(set(bench.verify_cvars({"a": "1", "d": "1"}, {"a": 0})), {"a", "d"})
        live = {"BaseCampWorkerMaxNum": 20, "bIsPvP": False}
        self.assertEqual(bench.verify_world({"BaseCampWorkerMaxNum": "20", "bIsPvP": "False"}, live), {})
        self.assertEqual(set(bench.verify_world({"BaseCampWorkerMaxNum": "15", "Nope": "1"}, live)),
                         {"BaseCampWorkerMaxNum", "Nope"})


def steady_ticks(count=600, interval=16.0, cpu=3.0, spike_every=None):
    ticks, at = [], 0.0
    for number in range(count):
        length = 60.0 if spike_every and number and number % spike_every == 0 else interval
        at += length / 1000
        ticks.append((at, length, cpu, 1, 0))
    return ticks


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class TickMetrics(unittest.TestCase):
    def test_summary_of_known_ticks(self):
        ticks = steady_ticks(interval=20.0)
        slow = [{"t": float(t), "cpu_s": 0.25 * t, "rss_kb": 1024 * (100 + t)} for t in range(13)]
        got = sampler.summarize(ticks, slow)
        self.assertAlmostEqual(got["tick_hz"], 50.0, places=6)
        self.assertAlmostEqual(got["interval_p99_ms"], 20.0)
        self.assertAlmostEqual(got["game_cpu_ms"], 3.0)
        self.assertAlmostEqual(got["cpu_pct_of_core"], 25.0)
        self.assertAlmostEqual(got["cpu_ms_per_tick"], 5.0, delta=0.05)
        self.assertAlmostEqual(got["rss_mb_per_min"], 60.0)
        self.assertEqual(got["over_25ms_per_min"], 0)

    def test_a_late_poll_shares_its_time_between_the_frames_it_saw(self):
        ticks = steady_ticks(200) + [(10.0, 48.0, 9.0, 3, 0)]
        got = sampler.summarize(ticks, [])
        self.assertEqual(got["ticks"], 203)
        self.assertAlmostEqual(got["interval_max_ms"], 16.0)

    def test_collection_pause_is_the_longest_tick_around_each_purge(self):
        ticks = [(t / 100, 10.0, 1.0, 1, 0) for t in range(1, 2001)]
        for at, length in ((300, 90.0), (1500, 70.0)):
            ticks[at] = (ticks[at][0], length, 1.0, 1, 0)
            ticks[at + 3] = (ticks[at + 3][0], 10.0, 1.0, 1, 1)
            ticks[at + 4] = (ticks[at + 4][0], 10.0, 1.0, 1, 1)
        self.assertEqual(sampler.gc_pauses(ticks), [90.0, 70.0])
        self.assertEqual(sampler.gc_pauses(steady_ticks()), [])

    def test_too_few_ticks_is_an_error(self):
        with self.assertRaises(ValueError):
            sampler.summarize(steady_ticks(50), [])

    def test_periodic_spikes_and_their_spacing(self):
        found = sampler.spikes(steady_ticks(1000, spike_every=300))
        self.assertEqual(len(found), 3)
        self.assertIsNone(found[0]["gap_s"])
        self.assertAlmostEqual(found[1]["gap_s"], (299 * 16 + 60) / 1000, places=2)


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class Comparison(unittest.TestCase):
    @staticmethod
    def runs(arm, values, ok=True):
        return [{"arm": arm, "ok": ok, "metrics": {"cpu_ms_per_tick": v, "tick_hz": 60.0}} for v in values]

    def verdict(self, candidate, metric="cpu_ms_per_tick"):
        runs = self.runs("baseline", [10.0, 10.1, 9.9, 10.0, 10.2]) + self.runs("x", candidate)
        return next(r for r in bench.compare(runs, "baseline") if r["metric"] == metric)["verdict"]

    def test_verdicts(self):
        self.assertEqual(self.verdict([8.0, 8.1, 7.9, 8.0, 8.2]), "better")
        self.assertEqual(self.verdict([12.0, 12.1, 11.9, 12.0, 12.2]), "worse")
        self.assertEqual(self.verdict([10.1, 10.0, 9.9, 10.2, 10.0]), "no clear difference")
        self.assertEqual(self.verdict([8.0, 8.1, 7.9]), "not enough runs")
        self.assertEqual(self.verdict([8.0] * 5, "tick_hz"), "no clear difference")

    def test_failed_runs_are_not_counted_and_a_missing_baseline_is_an_error(self):
        runs = self.runs("baseline", [1] * 4) + self.runs("x", [2] * 4, ok=False)
        self.assertEqual(bench.compare(runs, "baseline"), [])
        with self.assertRaises(ValueError):
            bench.compare(self.runs("x", [1] * 4), "baseline")


class FakeProcess:
    """A process whose memory is a few byte strings at chosen addresses."""

    def __init__(self, data_at, blocks):
        self.data_at, self.blocks = data_at, blocks

    def words(self):
        yield self.data_at, self.blocks[self.data_at]

    def read(self, address, size):
        for start, block in self.blocks.items():
            if start <= address < start + len(block):
                return block[address - start:address - start + size]
        raise OSError("unmapped")

    def value(self, address, fmt):
        return struct.unpack("<" + fmt, self.read(address, struct.calcsize("<" + fmt)))[0]


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class MemoryReading(unittest.TestCase):
    def test_a_wild_pointer_is_an_ordinary_read_error(self):
        process = mem.Process(os.getpid())
        try:
            for address in (-8, 1 << 64):
                with self.assertRaises(OSError):
                    process.read(address, 8)
        finally:
            process.close()

    def test_cvars_are_read_directly_or_through_a_pointer(self):
        process = FakeProcess(0x1000, {0x1000: struct.pack("<ifQ", 7, 0.5, 0x2000), 0x2000: struct.pack("<i", 3)})
        index = {"a": {"kind": "ref", "type": "i", "addr": 0x1000}, "b": {"kind": "ref", "type": "f", "addr": 0x1004},
                 "c": {"kind": "ptr", "type": "i", "addr": 0x1008}, "gone": {"kind": "ref", "type": "i", "addr": 0x9999},
                 "unknown": None}
        self.assertEqual(mem.read_cvars(process, index), {"a": 7, "b": 0.5, "c": 3, "gone": None})

    def test_object_array_is_found_by_its_counter_arithmetic(self):
        decoy = struct.pack("<QQiiii", 0x20000, 0, 100000, 20000, 9, 9)
        real = struct.pack("<QQiiii", 0x30000, 0, 33554432, 70000, 512, 2)
        process = FakeProcess(0x1000, {0x1000: decoy + real})
        self.assertEqual(mem.find_object_array(process), 0x1000 + len(decoy))

    def test_name_table_is_found_by_its_first_two_names(self):
        block = struct.pack("<H", 4 << 6) + b"None" + struct.pack("<H", 12 << 6) + b"ByteProperty"
        process = FakeProcess(0x1000, {0x1000: struct.pack("<QQ", 5, 0x40000), 0x40000: block})
        self.assertEqual(mem.find_name_pool(process), 0x1008)

    def test_an_object_freed_while_being_read_is_left_out(self):
        items = struct.pack("<Q16x", 0x4000) + struct.pack("<Q16x", 0x5000)
        process = FakeProcess(0x1000, {0x1000: struct.pack("<Q12xi", 0x2000, 2), 0x2000: struct.pack("<Q", 0x3000),
                                       0x3000: items, 0x4000: bytes(32),  # freed: its class pointer reads as zero
                                       0x5000: struct.pack("<16xQ8x", 0x6000)})
        objects = mem.Objects.__new__(mem.Objects)
        objects.p, objects.array, objects._class_cache = process, 0x1000, {0x6000: ("Actor",)}
        self.assertEqual(list(objects), [(0x5000, ("Actor",))])

    def test_frame_counter_is_the_value_most_candidates_agree_on(self):
        found = [(0x30, 709, 60.0), (0x20, 709, 60.0), (0x10, 1136, 60.0)]
        with mock.patch.object(mem, "frame_counter_candidates", return_value=found):
            self.assertEqual(mem.find_frame_counter(None), 0x20)


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class SyntheticChanges(unittest.TestCase):
    """Refusals happen before the process is opened: pid -1 would fail differently."""

    def refused(self, build, names):
        with mock.patch.object(synthetic, "build_id", return_value=build):
            with self.assertRaises(RuntimeError):
                synthetic.apply(-1, "unused", names)

    def test_unknown_server_build_is_left_alone(self):
        self.refused("0000", ["spawn-base-workers"])
        self.refused("0000", ["no-far-mountain-sources"])

    def test_unknown_change_is_refused(self):
        self.refused(next(iter(synthetic.PATCHES)), ["no-such-change"])


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class LongRun(unittest.TestCase):
    def test_one_row_per_window_is_written_even_without_any_collection(self):
        import argparse
        import contextlib
        import csv as csv_module

        ticks = [(i / 60, 1000 / 60, 3.0, 1, 0) for i in range(1, 601)]
        slow = [{"t": float(t), "cpu_s": 0.2 * t, "rss_kb": 1_000_000 + 10 * t} for t in range(11)]

        @contextlib.contextmanager
        def fake_launch(plan, name, out, options, record):
            yield mock.Mock(), mock.Mock()

        clock = iter([0.0, 0.0, 30.0, 70.0, 80.0, 130.0])  # start, then check and stamp per row
        objects = mock.Mock()
        objects.count.return_value = 5
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(bench, "launched", fake_launch), \
                mock.patch.object(bench.mem, "find_frame_counter", return_value=0), \
                mock.patch.object(bench.mem, "Objects", return_value=objects), \
                mock.patch.object(bench.mem, "census", return_value={"objects": 4, "pal_characters": 2}), \
                mock.patch.object(bench.sampler, "sample", return_value=(ticks, slow, [])), \
                mock.patch.object(bench.time, "monotonic", lambda: next(clock)):
            options = argparse.Namespace(minutes=2, warmup=0.0)
            record = bench.soak({}, "baseline", Path(folder) / "out", options)
            self.assertTrue(record["ok"], record.get("error"))
            with open(Path(folder) / "out" / "soak.csv", newline="") as handle:
                rows = list(csv_module.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["pal_characters"], rows[1]["pal_characters"]), ("2", ""))
        self.assertEqual(rows[0]["gc_tick_ms"], "")


@unittest.skipUnless(LINUX, "the server harness is Linux only")
class CollectionProbe(unittest.TestCase):
    LINE = " GameThread-42 [002] ..... %s: %s: (0x1)\n"

    def test_pauses_are_built_from_complete_collections_of_one_thread(self):
        text = "# tracer: nop\n" + "".join(self.LINE % (at, name) for at, name in [
            ("5.000", "marked"), ("5.001", "leave"),  # began before tracing
            ("10.000", "enter"), ("10.010", "mark"), ("10.080", "marked"), ("10.100", "leave")])
        text += " Other-43 [001] ..... 10.050: enter: (0x1)\n"
        found = gcprobe.pauses(gcprobe.parse_trace(text, 42))
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0]["ms"], 100.0, places=3)
        self.assertAlmostEqual(found[0]["mark_ms"], 70.0, places=3)

    def test_every_interval_is_measured_equally_often_in_a_repeatable_order(self):
        order = gcprobe.schedule([30.0, 120.0], 4, seed=1)
        self.assertEqual(sorted(order), [30.0] * 4 + [120.0] * 4)
        self.assertEqual(order, gcprobe.schedule([30.0, 120.0], 4, seed=1))

    def test_probes_are_refused_when_the_bytes_are_not_the_expected_instruction(self):
        header = bytearray(64 + 56 + 16)
        header[:5] = b"\x7fELF\x02"
        struct.pack_into("<Q", header, 32, 64)
        struct.pack_into("<HH", header, 54, 56, 1)
        struct.pack_into("<IIQQQQ", header, 64, 1, 5, 120, 0x1000, 0x1000, 16)
        header[120] = 0x55
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "server"
            binary.write_bytes(header)
            self.assertEqual(gcprobe.probe_offsets(binary, {"enter": (0x1000, 0x55)}), {"enter": 120})
            with self.assertRaises(RuntimeError):
                gcprobe.probe_offsets(binary, {"leave": (0x1001, 0xC3)})
            with self.assertRaises(RuntimeError):
                gcprobe.probe_offsets(binary, {"enter": (0x9000, 0x55)})


LUA = shutil.which("lua5.4") or shutil.which("lua")

# A stand-in for UE4SS and the game. Arguments: mod script, scenario, path of off.txt.
FAKE_GAME = r"""
local script, scenario, off_file = ...
local loop, calls, scans = nil, 0, 0
local function named(text) return { ToString = function() return text end } end
local function source(number, kind, owner)
    local c = { on = true }
    function c:IsValid() return true end
    function c:GetFName() return named("WorldPartitionStreamingSource_" .. kind) end
    function c:GetOuter()
        return { IsValid = function() return true end,
                 GetClass = function() return { GetFName = function() return named(owner) end } end }
    end
    function c:IsStreamingSourceEnabled() return self.on end
    function c:DisableStreamingSource()
        calls = calls + 1
        self.on = false
        if scenario == "error-half-way" and number == 3 then error("boom") end
    end
    function c:EnableStreamingSource()
        calls = calls + 1
        if scenario == "error-half-way" and number == 1 then error("stuck") end
        self.on = true
    end
    return c
end
local all = {}
for n = 1, 5 do all[n] = source(n, "FarMountain", "BP_BuildObject_PalBoxV2_C") end
all[6] = source(6, "Default", "BP_BuildObject_PalBoxV2_C")
all[7] = source(7, "FarMountain", "BP_SomethingElse_C")
local world = { IsValid = function() return true end }
function StaticFindObject(path)
    if path:find("KismetSystemLibrary") then
        return { IsValid = function() return true end,
                 IsDedicatedServer = function() return scenario ~= "client" end }
    end
    return nil
end
function FindFirstOf() return world end
function FindAllOf() scans = scans + 1; return all end
function LoopAsync(_, fn) loop = fn end
function ExecuteInGameThread(fn) fn() end
dofile(script)

local function off(present)
    if present then io.open(off_file, "w"):close() else os.remove(off_file) end
end
local function state()
    local text = ""
    for n = 1, 7 do text = text .. (all[n].on and "1" or "0") end
    return text
end
local stopped = false
local function run(ticks) for _ = 1, ticks do if not stopped then stopped = loop() end end end
local function report(label) print(string.format("RESULT %s %s calls=%d scans=%d stopped=%s",
    label, state(), calls, scans, tostring(stopped))) end

if scenario == "off-while-waiting" then
    off(true); run(40); report("off")
    off(false); run(1); report("on")
else
    run(3); report("scanned")
    off(true); run(1); report("off")
    off(false); run(1); report("on")
end
"""


@unittest.skipUnless(LUA, "Lua is not installed")
class FarSourcesMod(Temp):
    MOD = Path(__file__).resolve().parents[1] / "mod" / "PalkitFarSources" / "Scripts" / "main.lua"

    def play(self, scenario):
        with tempfile.TemporaryDirectory() as game:
            folder = Path(game) / "Mods" / "PalkitFarSources"
            scripts = folder / "scripts"  # UE4SS 3.0.1 reports it in lower case.
            scripts.mkdir(parents=True)
            shutil.copy(self.MOD, scripts / "main.lua")
            with open(Path(game) / "PalServer-Win64-Shipping-Cmd.exe", "wb") as server:
                server.truncate(148882944 + 512 * (scenario == "new-version"))
            (Path(folder) / "harness.lua").write_text(FAKE_GAME, encoding="utf-8")
            done = subprocess.run([LUA, str(Path(folder) / "harness.lua"), str(scripts / "main.lua"), scenario,
                                   str(Path(folder) / "off.txt")], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        results = {line.split()[1]: line.split()[2:] for line in done.stdout.splitlines() if line.startswith("RESULT")}
        return results, done.stdout

    def test_only_far_sources_on_pal_boxes_change_and_off_txt_restores_them(self):
        results, _ = self.play("normal")
        self.assertEqual(results["scanned"][0], "0000011")
        self.assertEqual(results["off"][0], "1111111")
        self.assertEqual(results["on"][0], "0000011")

    def test_an_error_half_way_restores_what_was_changed_and_stops(self):
        results, out = self.play("error-half-way")
        # Sources 1-3 were touched. Source 1 also refuses to switch back, which must not stop 2 and 3.
        self.assertEqual(results["scanned"][0], "0111111")
        self.assertIn("could not be restored", out)
        self.assertIn("giving up", out)
        self.assertEqual(results["on"][0], "0111111")
        self.assertEqual(results["on"][-1], "stopped=true")

    def test_off_txt_while_waiting_means_nothing_is_touched(self):
        results, out = self.play("off-while-waiting")
        self.assertEqual(results["off"], ["1111111", "calls=0", "scans=0", "stopped=false"])
        self.assertIn("nothing changed", out)
        self.assertEqual(results["on"][0], "0000011")

    def test_a_client_or_an_untested_version_is_left_alone(self):
        for scenario in ("client", "new-version"):
            results, out = self.play(scenario)
            self.assertIn("not active", out)
            self.assertEqual(results["on"][:3], ["1111111", "calls=0", "scans=0"], scenario)


if __name__ == "__main__":
    unittest.main()
