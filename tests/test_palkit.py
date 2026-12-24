"""Tests use synthetic data only. Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import itertools
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from palkit import __main__ as cli
from palkit import backup, bundle, captures, checks, profiles, recorder, report, session, stats, system, ui

PRESENTMON_NOW = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,"
                  "PresentMode,TimeInSeconds,MsBetweenSimulationStart,MsBetweenPresents,MsBetweenDisplayChange,"
                  "MsInPresentAPI,MsRenderPresentLatency,MsUntilDisplayed,CPUStartTimeInSeconds,MsBetweenAppStart,"
                  "MsCPUBusy,MsCPUWait,MsGPULatency,MsGPUTime,MsGPUBusy,MsGPUWait")
MANGO = ("fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,gpu_mem_clock,gpu_vram_used,"
         "gpu_power,ram_used,swap_used,process_rss,cpu_mhz,elapsed")


def presentmon_csv(frames, chain="0x1", gpu=10.0):
    rows = [f"Palworld-Win64-Shipping.exe,42,{chain},DXGI,0,0,1,Hardware: Independent Flip,0,NA,{f},{f},0.1,1,2,0,"
            f"{f},5,1,1,{gpu},{gpu},1" for f in frames]
    return "\n".join([PRESENTMON_NOW] + rows) + "\n"


class Temp(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        lock = mock.patch.object(system, "LOCK", self.dir / "palkit.lock")
        lock.start()
        self.addCleanup(lock.stop)

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:  # write_text has no newline before Python 3.10
            handle.write(text)
        return path


class StatsTest(unittest.TestCase):
    def test_known_values(self):
        result = stats.summarize([10.0] * 990 + [100.0] * 10)
        self.assertAlmostEqual(result["avg_fps"], 1000 * 1000 / 10900)
        self.assertAlmostEqual(result["median_fps"], 100)
        self.assertAlmostEqual(result["low_1pct_fps"], 10)
        self.assertAlmostEqual(result["low_01pct_fps"], 10)
        self.assertAlmostEqual(result["p95_ms"], 10)
        self.assertAlmostEqual(result["hitches_per_min"], 10 / (10900 / 60000))

    def test_average_is_time_weighted(self):
        # Half the frames at 10 ms and half at 30 ms is 50 FPS, not the 66.7 mean of rates.
        self.assertAlmostEqual(stats.summarize([10.0, 30.0] * 100)["avg_fps"], 50)

    def test_stutter_needs_a_jump_not_a_slow_scene(self):
        self.assertEqual(stats.count_stutters([40.0] * 300), 0)
        self.assertEqual(stats.count_stutters([10.0] * 100 + [30.0] + [10.0] * 100), 1)

    def test_too_few_frames(self):
        with self.assertRaises(ValueError):
            stats.summarize([16.0] * 20)

    def test_cap(self):
        self.assertEqual(stats.detect_cap([16.67] * 200), 60)
        generator = random.Random(1)
        self.assertIsNone(stats.detect_cap([generator.uniform(10, 40) for _ in range(500)]))

    def test_permutation_exact(self):
        self.assertAlmostEqual(stats.permutation_p([1, 2, 3, 4, 5], [11, 12, 13, 14, 15]), 2 / 252)
        self.assertAlmostEqual(stats.permutation_p([1, 2], [1, 2]), 1.0)

    def test_verdicts(self):
        base = [50, 51, 49, 50, 50.5]
        self.assertEqual(stats.judge("avg_fps", base, [60, 61, 59, 60, 60.5])["verdict"], "better")
        self.assertEqual(stats.judge("p99_ms", base, [60, 61, 59, 60, 60.5])["verdict"], "worse")
        self.assertEqual(stats.judge("avg_fps", base, [50.1, 49.5, 51, 50, 50.2])["verdict"], "no clear difference")
        self.assertEqual(stats.judge("avg_fps", base[:3], [90, 91, 92])["verdict"], "not enough runs")
        # Consistent, but too small to matter.
        self.assertEqual(stats.judge("avg_fps", [100.0, 100.1, 100.2, 100.3], [101.0, 101.1, 101.2, 101.3])["verdict"],
                         "no clear difference")

    def test_change_and_test_use_the_same_runs(self):
        # The first ten runs say better; six bad ones at the end must not turn that into "worse".
        base, other = [50.0 + i / 10 for i in range(10)], [53.0 + i / 10 for i in range(10)]
        result = stats.judge("avg_fps", base + [50.0] * 6, other + [10.0] * 6)
        self.assertEqual((result["verdict"], result["change"] > 0), ("better", True))

    def test_zero_baseline(self):
        result = stats.judge("hitches_per_min", [0, 0, 0, 0], [5, 6, 7, 8])
        self.assertIsNone(result["change"])
        self.assertEqual(result["verdict"], "worse")

    def test_false_positive_rate(self):
        generator = random.Random(7)
        wrong = 0
        for _ in range(300):
            a = [generator.gauss(60, 3) for _ in range(5)]
            b = [generator.gauss(60, 3) for _ in range(5)]
            wrong += stats.judge("avg_fps", a, b)["verdict"] != "no clear difference"
        self.assertLess(wrong / 300, 0.08)


class CaptureTest(Temp):
    def test_presentmon_current(self):
        got = captures.read_frames(self.write("a.csv", presentmon_csv([20.0] * 100)))
        self.assertEqual((got["kind"], len(got["frames"])), ("presentmon", 100))
        self.assertAlmostEqual(got["extra"]["gpu_busy_pct"], 50)

    def test_presentmon_v1_and_v2(self):
        v1 = "Application,ProcessID,SwapChainAddress,Runtime,TimeInSeconds,msInPresentAPI,msBetweenPresents\n"
        v2 = "Application,ProcessID,SwapChainAddress,PresentRuntime,CPUStartTime,FrameTime,CPUBusy,GPUBusy\n"
        one = captures.read_frames(self.write("1.csv", v1 + "p.exe,1,0x1,DXGI,0,0.1,16.5\n" * 3))
        two = captures.read_frames(self.write("2.csv", v2 + "p.exe,1,0x1,DXGI,0,17.5,5,NA\n" * 3))
        self.assertEqual((one["frames"], two["frames"]), ([16.5] * 3, [17.5] * 3))

    def test_other_swap_chain_ignored(self):
        text = presentmon_csv([20.0] * 100) + presentmon_csv([500.0] * 5, chain="0x2").split("\n", 1)[1]
        self.assertEqual(captures.read_frames(self.write("a.csv", text))["frames"], [20.0] * 100)

    def test_bad_rows_skipped(self):
        text = presentmon_csv([20.0, "NA", 0, -1, 20.0]) + "truncated,row\n"
        self.assertEqual(captures.read_frames(self.write("a.csv", text))["frames"], [20.0, 20.0])

    def test_mangohud(self):
        row = "50,20,40,0,90,60,70,2000,1000,5.5,80,10,0,8,4000,1\n"
        head = "os,cpu,gpu,ram,kernel,driver,cpuscheduler\nSteamOS,x,y,16,6,m,p\n"
        got = captures.read_frames(self.write("m.csv", head + MANGO + "\n" + row * 100))
        self.assertEqual((got["kind"], got["frames"][0], got["extra"]["vram_gb"]), ("mangohud", 20.0, 5.5))

    def test_mangohud_microseconds(self):
        row = "50,20000,40,0,90,60,70,2000,1000,5.5,80,10,0,8,4000,1\n"
        self.assertAlmostEqual(captures.read_frames(self.write("m.csv", MANGO + "\n" + row * 9))["frames"][0], 20.0)

    def test_not_a_capture(self):
        with self.assertRaises(captures.CaptureError):
            captures.read_frames(self.write("x.csv", "a,b\n1,2\n"))

    def test_broken_csv_is_explained(self):
        """An unclosed quote before a long tail, and zero bytes (refused by Python 3.9 and 3.10 only)."""
        good = presentmon_csv([20.0] * 5)
        with self.assertRaisesRegex(captures.CaptureError, "is damaged"):
            captures.read_frames(self.write("q.csv", good + '"' + "x" * 200_000))
        try:
            self.assertEqual(len(captures.read_frames(self.write("z.csv", good + "\0" * 4096))["frames"]), 5)
        except captures.CaptureError as error:
            self.assertIn("is damaged", str(error))

    def test_counters_sum_instances(self):
        text = ('"(PDH-CSV 4.0)","\\\\PC\\Processor Information(_Total)\\% Processor Utility",'
                '"\\\\PC\\GPU Process Memory(pid_1_a)\\Shared Usage","\\\\PC\\GPU Process Memory(pid_1_b)\\Shared Usage"\n'
                '"t"," ","1073741824","1073741824"\n"t","50","1073741824","3221225472"\n')
        got = captures.read_counters(self.write("c.csv", text))
        self.assertEqual((got["cpu_pct"], got["gpu_shared_gb"], got["gpu_shared_gb_max"]), (50, 3, 4))

    def test_empty_counters(self):
        self.assertEqual(captures.read_counters(self.write("c.csv", "")), {})


class ProfileTest(Temp):
    ONE = {"cvar": "r.One", "value": 1}
    TWO = {"cvar": "pal.Two", "value": 0.5}

    def ini(self, text):
        return self.write("Engine.ini", text)

    def test_shipped_config_is_valid(self):
        config = profiles.load_config(custom=False)
        order = ["vanilla-plus", "balanced", "performance", "potato"]
        for less, more in zip(order, order[1:]):
            self.assertLess(set(config["profiles"][less]["settings"]), set(config["profiles"][more]["settings"]))
        self.assertEqual(set(config["profiles"]), {*order, "steam-machine", "experimental"})
        for name, profile in config["profiles"].items():
            for key in ("title", "description", "hardware", "limitations", "visual", "validation"):
                self.assertTrue(profile[key].strip(), (name, key))
        for item in config["settings"]:
            self.assertIn(item["evidence"], ("hypothesis", "measured"))
            self.assertTrue(item["visual_cost"].strip() and item["risk"].strip() and item["title"].strip())
            self.assertLessEqual(item["min"], item["value"])
            self.assertLessEqual(item["value"], item["max"])
            self.assertIn(item["when"], ("live", "launch"))
            self.assertIn(item["cost"], (0, 1, 2, 3))
            self.assertTrue(set(item["helps"]) <= {"graphics", "processor", "memory", "hitches"} and item["helps"])
            if "preset" in item:
                self.assertTrue(item["preset"]["key"].startswith("sg."))
                self.assertEqual(len(item["preset"]["values"]), 4)

    def test_round_trip_is_byte_identical(self):
        for text in ("[Core.System]\r\nPaths=../a\r\nPaths=../b\r\n", "[A]\nx=1\n\n\n[B]\n+y=2\n", "; note\n"):
            ini = self.ini(text)
            profiles.apply(ini, [self.ONE, self.TWO])
            self.assertIn("pal.Two=0.5", ini.read_text())
            self.assertEqual(profiles.remove(ini), [])
            self.assertEqual(ini.read_bytes().rstrip(), text.encode().rstrip())
            self.assertFalse((self.dir / profiles.STATE_NAME).exists())

    def test_previous_value_restored(self):
        ini = self.ini("[ConsoleVariables]\nr.One=7\nkeep=1\n")
        profiles.apply(ini, [self.ONE])
        profiles.apply(ini, [self.ONE])
        self.assertEqual(ini.read_text().count("r.One"), 1)
        profiles.remove(ini)
        self.assertIn("r.One=7", ini.read_text())
        self.assertIn("keep=1", ini.read_text())

    def test_survives_game_rewrite(self):
        ini = self.ini("[A]\nx=1\n")
        profiles.apply(ini, [self.TWO])
        # The game changes key case and number format, and moves sections.
        ini.write_text("[ConsoleVariables]\nPal.Two=0.500000\n\n[A]\nx=1\n")
        self.assertEqual(profiles.remove(ini), [])
        self.assertNotIn("Two", ini.read_text())

    def test_hand_edit_is_kept(self):
        ini = self.ini("")
        profiles.apply(ini, [self.ONE])
        ini.write_text(ini.read_text().replace("r.One=1", "r.One=3"))
        self.assertEqual(profiles.remove(ini), ["r.One"])
        self.assertIn("r.One=3", ini.read_text())

    def test_same_key_elsewhere_untouched(self):
        ini = self.ini("[SystemSettings]\nr.One=9\n")
        profiles.apply(ini, [self.ONE])
        profiles.remove(ini)
        self.assertEqual(ini.read_text().strip(), "[SystemSettings]\nr.One=9")

    def test_remove_one_setting(self):
        ini = self.ini("")
        profiles.apply(ini, [self.ONE, self.TWO])
        profiles.remove(ini, ["r.One"])
        self.assertEqual(profiles.status(ini), {"pal.Two": ("0.5", "0.5")})

    def test_utf16_kept(self):
        ini = self.dir / "Engine.ini"
        ini.write_bytes("[A]\r\nx=1\r\n".encode("utf-16"))
        profiles.apply(ini, [self.ONE])
        self.assertIn("r.One=1", ini.read_bytes().decode("utf-16"))

    def test_missing_folder(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.apply(self.dir / "none" / "Engine.ini", [self.ONE])

    def test_read_only_file_is_refused_untouched(self):
        ini = self.ini("[A]\nx=1\n")
        ini.chmod(0o444)
        with self.assertRaisesRegex(profiles.ProfileError, "read-only"):
            profiles.apply(ini, [self.ONE])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["Engine.ini"])
        ini.chmod(0o644)

    def test_damaged_state_is_explained(self):
        ini = self.ini("[A]\nx=1\n")
        for text in ("", "[]", "{}"):
            self.write(profiles.STATE_NAME, text)
            with self.assertRaisesRegex(profiles.ProfileError, "damaged"):
                profiles.remove(ini)

    def test_overlapping_profiles(self):
        ini = self.ini("[ConsoleVariables]\nr.One=7\n")
        profiles.apply(ini, [self.ONE])
        profiles.apply(ini, [self.ONE, self.TWO])
        profiles.remove(ini, ["pal.Two"])
        profiles.remove(ini)
        self.assertEqual(ini.read_text().strip(), "[ConsoleVariables]\nr.One=7")

    def test_unknown_name(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.resolve(profiles.load_config(), "nope")

    def test_cli_refuses_while_game_runs(self):
        ini = self.ini("[A]\n")
        with mock.patch.object(system, "game_running", return_value=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["apply", "low-end", "--ini", str(ini)]), 1)
        self.assertEqual(ini.read_text(), "[A]\n")


LUA = shutil.which("lua5.4") or shutil.which("lua")
PROBE = Path(__file__).resolve().parent.parent / "mod" / "PalkitProbe" / "Scripts" / "main.lua"


class VerifyTest(Temp):
    def test_last_report_wins(self):
        ini = self.write("Engine.ini", "")
        profiles.apply(ini, [{"cvar": "pal.Two", "value": 0.5}, {"cvar": "r.One", "value": 1}])
        log = ("x [palkit] pal.Two=9.0000\n[palkit] r.One=1.0000\n[palkit] done\n"
               "[palkit] Pal.Two=0.5000\n[palkit] r.One=unreadable\n[palkit] done\n[palkit] pal.Two=7.0000\n")
        got = profiles.verify(ini, log)
        self.assertEqual({k: v[2] for k, v in got.items()}, {"pal.Two": True, "r.One": False})
        with self.assertRaises(profiles.ProfileError):
            profiles.verify(ini, "nothing here")

    @unittest.skipUnless(LUA, "Lua is not installed")
    def test_probe_against_a_fake_game(self):
        """Mocked UE4SS API: checks the script's logic, not that it works in the game."""
        config = profiles.load_config()
        ini = self.write("Engine.ini", "")
        profiles.apply(ini, config["settings"])
        values = ",".join(f'["{s["cvar"]}"]={s["value"]}' for s in config["settings"])
        harness = self.write("harness.lua", "local V={" + values + "}\n" + """
            print = io.write
            Key = {F10 = 1}
            StaticFindObject = function() return {IsValid = function() return true end,
                GetConsoleVariableFloatValue = function(_, n) return V[n] + 0.0 end} end
            ExecuteInGameThread = function(f) f() end
            ExecuteWithDelay = function(_, f) f() end
            RegisterKeyBind = function(_, f) assert(type(f) == "function") end
            dofile(arg[1])""")
        done = subprocess.run([LUA, str(harness), str(PROBE)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = profiles.verify(ini, done.stdout)
        self.assertEqual(len(got), len(config["settings"]))
        self.assertTrue(all(matches for _, _, matches in got.values()), got)


class ReportTest(Temp):
    def run_files(self, arm, number, frame_ms, warmup=False, build="1", sha="x"):
        folder = self.dir / "route" / arm / f"r{number}"
        generator = random.Random(f"{arm}{number}")
        frames = [round(generator.gauss(frame_ms, 1.5), 3) for _ in range(round(18000 / frame_ms))]
        self.write(f"route/{arm}/r{number}/frames.csv", presentmon_csv(frames))
        meta = {"arm": arm, "scenario": "route", "warmup": warmup, "load_seconds": 30.0,
                "system": {"game_build_id": build, "hardware": {"cpu": "test"}, "engine_ini_sha": sha}}
        (folder / "meta.json").write_text(json.dumps(meta))

    def test_comparison(self):
        for i in range(5):
            self.run_files("vanilla", i, 30)
            self.run_files("low-end", i, 20, sha="low")
        self.run_files("vanilla", 9, 200, warmup=True)
        result = report.compare(self.dir / "route")
        self.assertEqual(result["arms"]["vanilla"]["runs"], 5)
        self.assertEqual(result["arms"]["low-end"]["verdicts"]["avg_fps"]["verdict"], "better")
        self.assertEqual(result["warnings"], [])
        text = report.to_markdown(result)
        self.assertIn("| Average FPS (fps) |", text)
        self.assertNotIn("None", text)

    def test_mixed_builds_and_bad_files_are_reported(self):
        self.run_files("vanilla", 1, 30)
        self.run_files("vanilla", 2, 30, build="2", sha="y")
        self.run_files("vanilla", 3, 30)
        self.write("route/vanilla/r3/frames.csv", "junk\n")
        warnings = " ".join(report.compare(self.dir / "route")["warnings"])
        for expected in ("Game build differs", "Engine.ini changed", "r3 skipped", "are needed"):
            self.assertIn(expected, warnings)

    def test_settings_not_applied_is_reported(self):
        self.run_files("vanilla", 1, 30)
        self.run_files("low-end", 1, 30)
        self.assertIn("probably not applied", " ".join(report.compare(self.dir / "route")["warnings"]))

    def change_meta(self, arm, number, **changes):
        path = self.dir / "route" / arm / f"r{number}" / "meta.json"
        meta = json.loads(path.read_text())
        meta["system"].update(changes.pop("system", {}))
        path.write_text(json.dumps(meta | changes))

    def test_laps_of_one_launch_count_once(self):
        for i in range(8):
            self.run_files("vanilla", i, 30)
            self.change_meta("vanilla", i, launch=f"{i // 2:03d}-1")
        self.assertEqual(report.compare(self.dir / "route")["arms"]["vanilla"]["runs"], 4)

    def test_changes_in_a_later_lap_are_reported(self):
        for i in range(8):
            self.run_files("vanilla", i, 30)
            self.run_files("low-end", i, 30, sha="low")
            for arm in ("vanilla", "low-end"):
                self.change_meta(arm, i, launch=f"{i // 2:03d}-1")
        self.assertEqual(report.compare(self.dir / "route")["warnings"], [])
        self.change_meta("low-end", 7, system={"on_battery": True, "background": [["OneDrive", 22.0]], "game_build_id": "2",
                                               "game_settings": {"sg.ShadowQuality": "3"}, "engine_ini_sha": "other"})
        warnings = " ".join(report.compare(self.dir / "route")["warnings"])
        for expected in ("ran on battery", "OneDrive 22%", "Game build differs", "graphics settings differs", "Engine.ini changed"):
            self.assertIn(expected, warnings)

    def test_discarded_laps_are_left_out(self):
        for i in range(3):
            self.run_files("vanilla", i, 30)
        self.change_meta("vanilla", 2, discarded=True)
        self.assertEqual(report.compare(self.dir / "route")["arms"]["vanilla"]["runs"], 2)

    def test_heat_and_busy_programs_are_reported(self):
        self.run_files("vanilla", 1, 30)
        self.change_meta("vanilla", 1, system={"background": [["OneDrive", 22.0], ["quiet", 1.0]]})
        header = ("(PDH-CSV 4.0),\\\\PC\\Processor Information(_Total)\\% Processor Performance,"
                  "\\\\PC\\Thermal Zone Information(\\_TZ.THRM)\\% Passive Limit")
        rows = [header] + [f"t,{150 if i < 10 else 90},{100 if i < 25 else 80}" for i in range(30)]
        self.write("route/vanilla/r1/counters.csv", "\n".join(rows) + "\n")
        warnings = " ".join(report.compare(self.dir / "route")["warnings"])
        for expected in ("because of heat (down to 80%)", "CPU speed fell 40%", "OneDrive 22%"):
            self.assertIn(expected, warnings)
        self.assertNotIn("quiet", warnings)

    def test_getting_slower_over_the_session_is_reported(self):
        for i in range(8):
            self.run_files("vanilla", i, 30 + i)
        self.assertIn("got slower", " ".join(report.compare(self.dir / "route")["warnings"]))

    def test_menu_changes_are_allowed_only_between_hand_switched_arms(self):
        for arm, mode in (("vanilla", "Off"), ("manual-fsr", "Quality"), ("manual-dx12", "Off")):
            for i in range(2):
                self.run_files(arm, i, 30)
                self.change_meta(arm, i, system={"game_settings": {"FSRMode": mode}})
        warnings = " ".join(report.compare(self.dir / "route")["warnings"])
        self.assertNotIn("In-game", warnings)
        self.assertIn("same for 'manual-dx12'", warnings)
        self.assertNotIn("same for 'manual-fsr'", warnings)
        self.change_meta("vanilla", 1, system={"game_settings": {"FSRMode": "Balanced"}})
        self.assertIn("In-game", " ".join(report.compare(self.dir / "route")["warnings"]))

    def test_what_holds_the_pc_back(self):
        for resources, cap, expected in (
                ({"gpu_busy_pct": 97.0, "gpu_pct": 50.0}, None, ["graphics chip: it is busy 97%"]),
                ({"gpu_pct": 60.0}, None, ["Probably the processor"]), ({"gpu_pct": 82.0}, None, ["No single part"]),
                ({"gpu_pct": 60.0}, 60, ["frame limit of 60"]), ({}, None, []),
                ({"gpu_busy_pct": 99.0}, 30, ["graphics chip: it is busy 99%", "even 30 FPS"]),
                ({"ram_available_gb_min": 0.8, "heat_limit_pct": 70.0}, None, ["only 0.8 GB", "Heat"]),
                ({"gpu_pct": 95.0, "cpu_speed_fade": 0.8, "ram_available_gb_min": 4.0}, None, ["95%", "Heat"])):
            with self.subTest(resources=resources, cap=cap):
                found = report.limits([{"resources": resources, "cap": cap}])
                self.assertEqual(len(found), len(expected), found)
                for text, part in zip(found, expected):
                    self.assertIn(part, text)

    def test_no_baseline(self):
        self.run_files("low-end", 1, 30)
        with self.assertRaises(ValueError):
            report.compare(self.dir / "route")


class CounterTest(unittest.TestCase):
    def test_missing_typeperf_does_not_stop_recording(self):
        with mock.patch.object(recorder, "_checked_counters", {}), \
                mock.patch.object(recorder.subprocess, "Popen", side_effect=FileNotFoundError):
            self.assertEqual(recorder.usable_counters(1), [])

    def test_only_working_counters_are_kept(self):
        def start(command, **_):
            return mock.Mock(wait=lambda timeout: int("Thermal" in command[1]))
        with mock.patch.object(recorder, "_checked_counters", {}), \
                mock.patch.object(recorder.subprocess, "Popen", side_effect=start):
            good = recorder.usable_counters(1)
        self.assertEqual(len(good), len(recorder.counter_paths(1)) - 1)
        self.assertFalse([path for path in good if "Thermal" in path])

    def test_the_next_launch_checks_only_what_can_have_changed(self):
        with mock.patch.object(recorder, "_checked_counters", {}), mock.patch.object(recorder.subprocess, "Popen") as start:
            start.return_value.wait.return_value = 0
            recorder.usable_counters(1)
            start.reset_mock()
            self.assertEqual(recorder.usable_counters(2), recorder.counter_paths(2))
        self.assertTrue(start.call_args_list)
        self.assertTrue(all("pid_2_" in call.args[0][1] for call in start.call_args_list))


class ExactRestoreTest(Temp):
    def test_bytes_are_identical_after_undo(self):
        settings = profiles.resolve(profiles.load_config(), "low-end")
        for raw in (b"[A]\nx=1\n", b"[A]\r\nx=1", b"", b"[A]\n\n\n", "\ufeff[A]\r\nx=1\r\n".encode("utf-16-le"),
                    b"\xef\xbb\xbf[A]\r\nx=1\r\n", b"[ConsoleVariables]\nr.X=1\n\n[B]\ny=2\n"):
            ini = self.dir / "Engine.ini"
            ini.write_bytes(raw)
            for _ in range(3):
                profiles.apply(ini, settings)
                self.assertNotEqual(ini.read_bytes(), raw)
                profiles.remove(ini)
            self.assertEqual(ini.read_bytes(), raw)


    def test_random_files_come_back(self):
        """Exact bytes if nobody touched the file, the user's own lines if the game rewrote it."""
        pick = random.Random(5)
        keys, names = ("r.A", "r.B", "pal.C"), ("[ConsoleVariables]", "[consolevariables]", "[Core.System]", "[SystemSettings]")
        for case in range(400):
            lines = []
            for _ in range(pick.randrange(9)):
                key = pick.choice(keys)
                lines.append(pick.choice((pick.choice(names), f"{key}={pick.randrange(3)}", f" {key.upper()} = {pick.randrange(3)}",
                                          "", "; caf\u00e9", "+Paths=x")))
            newline = pick.choice(("\n", "\r\n"))
            raw = newline.join(lines).encode(pick.choice(("utf-8", "cp1252", "utf-16", "utf-8-sig")))
            raw += pick.choice((b"", newline.encode())) if not raw.startswith(b"\xff") else b""
            ini = self.dir / f"case{case}" / "Engine.ini"
            ini.parent.mkdir()
            existed = pick.random() > 0.05
            if existed:
                ini.write_bytes(raw)
            before = profiles._decode(raw if existed else None)[0]
            rewritten = pick.random() < 0.4
            cut_off = pick.randrange(1, 6) if pick.random() < 0.4 else 0
            fate = itertools.chain([mock.DEFAULT] * (cut_off - 1), [KeyboardInterrupt] if cut_off else [], itertools.repeat(mock.DEFAULT))
            with mock.patch.object(profiles, "_replace", wraps=profiles._replace, side_effect=fate), \
                    contextlib.suppress(KeyboardInterrupt):
                for _ in range(pick.randrange(1, 3)):
                    chosen = pick.sample(keys, pick.randrange(1, 4))
                    profiles.apply(ini, [{"cvar": key, "value": pick.randrange(3)} for key in chosen])
                if pick.random() < 0.3:
                    profiles.remove(ini, pick.sample(keys, 1))
            if rewritten and ini.exists():
                text, bom, encoding = profiles._decode(ini.read_bytes())
                ini.write_bytes(profiles._encode([line for line in text if line.strip()], bom, encoding))
            with self.subTest(case=case, raw=raw, rewritten=rewritten, cut_off=cut_off):
                self.assertEqual(profiles.remove(ini), [])
                if not rewritten:
                    self.assertEqual(ini.read_bytes() if ini.exists() else None, raw if existed else None)
                after = profiles._decode(profiles._read(ini))[0]
                self.assertEqual(sorted(profiles._content(after)), sorted(profiles._content(before)))
                self.assertFalse((ini.parent / profiles.STATE_NAME).exists())

    def test_own_duplicate_lines_survive_a_game_rewrite(self):
        ini = self.write("Engine.ini", "[ConsoleVariables]\nr.One=7\nr.One = 8\nkeep=1\n")
        profiles.apply(ini, [ProfileTest.ONE])
        ini.write_text("[New]\ny=1\n" + ini.read_text())
        profiles.remove(ini)
        self.assertEqual(ini.read_text(), "[New]\ny=1\n[ConsoleVariables]\nr.One=7\nr.One = 8\nkeep=1\n")

    def test_cut_off_while_undoing_one_setting(self):
        raw = "[ConsoleVariables]\nr.One=5\n; mine\nr.One=6\n"
        for writes in range(1, 4):
            ini = self.write(f"{writes}/Engine.ini", raw)
            profiles.apply(ini, [ProfileTest.ONE, ProfileTest.TWO])
            fate = itertools.chain([mock.DEFAULT] * (writes - 1), [KeyboardInterrupt], itertools.repeat(mock.DEFAULT))
            with mock.patch.object(profiles, "_replace", wraps=profiles._replace, side_effect=fate), \
                    self.assertRaises(KeyboardInterrupt):
                profiles.remove(ini, ["r.One"])
            profiles.remove(ini)
            self.assertEqual(ini.read_text(), raw)

    def test_backup_goes_after_an_exact_undo_only(self):
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        copy = self.dir / profiles.BACKUP_NAME
        profiles.apply(ini, [ProfileTest.ONE])
        profiles.remove(ini)
        self.assertFalse(copy.exists())
        profiles.apply(ini, [ProfileTest.ONE])
        ini.write_text(ini.read_text() + "z=1\n")
        profiles.remove(ini)
        self.assertEqual(copy.read_text(), "[A]\nx=1\n")

    def test_lost_record_is_said_and_keeps_the_good_copy(self):
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        with mock.patch.object(system, "game_running", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            cli.main(["apply", "low-end", "--ini", str(ini)])
            (self.dir / profiles.STATE_NAME).unlink()
            cli.main(["remove", "--ini", str(ini)])
            self.assertIn("Nothing to undo", output.getvalue())
            self.assertIn("no record that palkit wrote them", output.getvalue())
            cli.main(["apply", "low-end", "--ini", str(ini)])
        self.assertEqual((self.dir / profiles.BACKUP_NAME).read_text(), "[A]\nx=1\n")

    def test_record_of_an_older_build_still_works(self):
        ini = self.write("Engine.ini", "[ConsoleVariables]\npal.Two=0.5\nr.One=1\n")
        self.write(profiles.STATE_NAME, json.dumps({"applied": {"r.One": {"value": "1", "previous": "7"},
                                                                "pal.Two": {"value": "0.5", "previous": None}}}))
        self.assertEqual(profiles.remove(ini), [])
        self.assertEqual(ini.read_text(), "[ConsoleVariables]\nr.One=7\n")

    def test_an_older_copy_is_never_overwritten(self):
        ini = self.write("Engine.ini", "[ConsoleVariables]\nr.One=7\n")
        profiles.apply(ini, [ProfileTest.ONE])
        (self.dir / profiles.STATE_NAME).unlink()  # The record is lost, and another profile is applied next.
        profiles.apply(ini, [ProfileTest.TWO])
        self.assertIn("r.One=7", (self.dir / f"{profiles.BACKUP_NAME}-1").read_text())
        profiles.remove(ini)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            cli.say_leftovers(ini)
        self.assertIn(f"{profiles.BACKUP_NAME}-1", output.getvalue())

    def test_another_file_in_the_folder_is_refused(self):
        ini, copy = self.write("Engine.ini", "[A]\nx=1\n"), self.write("Engine - copy.ini", "[A]\nx=1\n")
        profiles.apply(ini, [ProfileTest.ONE])
        for act in (lambda: profiles.remove(copy), lambda: profiles.apply(copy, [ProfileTest.ONE])):
            with self.assertRaisesRegex(profiles.ProfileError, "are in Engine.ini"):
                act()
        self.assertEqual(profiles.remove(ini), [])
        self.assertEqual(ini.read_text(), "[A]\nx=1\n")

    @unittest.skipIf(os.name == "nt", "needs POSIX links and permissions")
    def test_links_and_permissions_stay(self):
        real, link = self.write("real/Engine.ini", "[A]\nx=1\n"), self.dir / "Engine.ini"
        real.chmod(0o600)
        link.symlink_to(real)
        if os.geteuid() == 0:
            os.chown(real, 12345, 12345)
        before = real.stat()
        profiles.apply(link, [ProfileTest.ONE])
        self.assertIn("r.One", real.read_text())
        for _ in range(2):
            after = real.stat()
            self.assertEqual((after.st_mode, after.st_uid, after.st_gid), (before.st_mode, before.st_uid, before.st_gid))
            self.assertTrue(link.is_symlink())
            profiles.remove(link)
        self.assertEqual(real.read_text(), "[A]\nx=1\n")

    def test_file_held_for_a_moment(self):
        target = self.write("a.json", "old")
        for held, wanted in ((3, "new"), (99, "old")):
            target.write_text("old")
            fate = itertools.chain([PermissionError("held")] * held, itertools.repeat(mock.DEFAULT))
            with mock.patch.object(profiles.os, "replace", wraps=os.replace, side_effect=fate), \
                    mock.patch.object(profiles.time, "sleep"), \
                    contextlib.nullcontext() if held < 10 else self.assertRaises(PermissionError):
                profiles._replace(target, b"new")
            self.assertEqual(target.read_text(), wanted)
            self.assertEqual([p.name for p in self.dir.iterdir()], ["a.json"])

    def test_two_palkits_at_once_are_refused(self):
        with system.only_one(), self.assertRaisesRegex(RuntimeError, "another window"), system.only_one():
            pass
        with system.only_one():
            pass


class FakePC:
    """A pretend Windows PC: Steam starts the game, the player presses the key, the game is quit."""

    def __init__(self, ini, script=()):
        self.ini, self.script = ini, list(script)
        self.open, self.launches, self.recorded, self.warned = False, 0, [], []

    def running(self):
        return self.open

    def launch(self):
        self.open, self.launches = True, self.launches + 1
        return True

    def wait_for_game(self, wanted, *_, **__):
        self.open = wanted
        return True

    def record(self, scenario, arm, seconds, delay, warmup, info=None, launch=None):
        event = self.script.pop(0) if self.script else None
        if event == "crash":
            self.open = False
        if event:
            raise recorder.RecordError("boom")
        self.recorded.append((arm, warmup, launch, len(profiles.status(self.ini))))
        folder = recorder.run_folder(scenario, f"{arm}")
        (folder / "frames.csv").write_text(presentmon_csv([20.0] * 200))
        recorder.save_meta(folder, arm, scenario, warmup, info, launch)


class SessionTest(Temp):
    def play(self, *extra, script=(), arms="vanilla,low-end", key=None, scenario="route"):
        ini = self.dir / "Engine.ini"
        if not ini.exists():
            ini.write_text("[A]\nx=1\n")
        pc = FakePC(ini, script)
        key = key or mock.Mock(wait=lambda *_: True, label="F9")
        manager = mock.MagicMock()
        manager.__enter__.return_value = key
        with contextlib.ExitStack() as patches:
            for target, name, value in (
                    (system, "IS_WINDOWS", True), (system, "game_running", pc.running), (system, "launch_game", pc.launch),
                    (system, "windows_game_pid", lambda: None), (system, "describe", lambda: {"engine_ini_sha": None}),
                    (system, "crash_reports", lambda since: ["Fatal error"]), (recorder, "find_presentmon", lambda: "x"),
                    (recorder, "record_windows", pc.record), (recorder, "RESULTS", self.dir / "results"),
                    (session, "wait_for_game", pc.wait_for_game), (session.ui, "StartKey", lambda name: manager),
                    (session.ui, "beep", lambda count=1: None)):
                patches.enter_context(mock.patch.object(target, name, value))
            patches.enter_context(contextlib.redirect_stdout(io.StringIO()))
            error = patches.enter_context(contextlib.redirect_stderr(io.StringIO()))
            chosen = ["--arms", arms, "--runs", "2"] if arms else []
            code = cli.main(["session", scenario, *chosen, "--ini", str(ini), "--no-backup", "--no-check", *extra])
        pc.error = error.getvalue()
        return pc, code

    def report(self, scenario="route"):
        return json.loads((self.dir / "results" / scenario / "report.json").read_text())

    def test_each_launch_has_the_right_settings(self):
        pc, code = self.play()
        self.assertEqual((code, pc.launches, len(pc.recorded)), (0, 5, 9), pc.error)
        self.assertEqual(pc.recorded[0][:2], ("vanilla", True))
        for arm, _, _, applied in pc.recorded:
            self.assertEqual(applied > 0, arm == "low-end")
        self.assertEqual(pc.ini.read_text().strip(), "[A]\nx=1")
        self.assertEqual({a: e["runs"] for a, e in self.report()["arms"].items()}, {"vanilla": 2, "low-end": 2})

    def test_quick_look_is_one_launch_without_changes(self):
        pc, code = self.play("--quick", arms=None)
        self.assertEqual((code, pc.launches, [run[0] for run in pc.recorded]), (0, 1, ["vanilla"]), pc.error)
        self.assertEqual(pc.recorded[0][3], 0)
        text = (self.dir / "results" / "route" / "report.md").read_text()
        self.assertIn("cannot show whether a change helps", text)
        self.assertNotIn("Verdict", text)
        pc, code = self.play("--quick", scenario="other")
        self.assertIn("Leave out --arms", pc.error)
        self.assertEqual((code, pc.launches), (1, 0))

    def test_linux_session_from_start_to_report(self):
        """Only the game, Steam and MangoHud are pretend. Everything else is what runs on SteamOS."""
        ini, numbers = self.write("Engine.ini", "[A]\nx=1\n"), itertools.count(1)
        pc = FakePC(ini)

        def finished_log(_since):
            generator = random.Random(next(numbers))
            rows = [f"50,{generator.gauss(20, 1):.3f},1" for _ in range(210)]
            log = self.write("log.csv", "os,cpu\nx,y\nfps,frametime,elapsed\n" + "\n".join(rows) + "\n")
            os.utime(log, (time.time() - 10,) * 2)
            return log
        with contextlib.ExitStack() as patches:
            for target, name, value in (
                    (system, "IS_WINDOWS", False), (system, "game_running", pc.running), (system, "launch_game", pc.launch),
                    (system, "describe", lambda: {"engine_ini_sha": system.ini_fingerprint(ini)}),
                    (session, "wait_for_game", pc.wait_for_game), (recorder, "finished_mangohud_log", finished_log),
                    (recorder, "RESULTS", self.dir / "results"), (recorder, "MANGOHUD_LOGS", self.dir / "logs"),
                    (recorder, "MANGOHUD_CONF", self.dir / "mangohud.conf"), (ui, "StartKey", mock.MagicMock()),
                    (ui, "beep", lambda count=1: None)):
                patches.enter_context(mock.patch.object(target, name, value))
            output = patches.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = cli.main(["session", "route", "--arms", "vanilla,low-end", "--runs", "2", "--seconds", "4", "--ini", str(ini),
                             "--no-backup", "--no-check"])
        self.assertEqual((code, pc.launches, next(numbers)), (0, 5, 10), output.getvalue())
        self.assertIn("log_duration=4\n", (self.dir / "mangohud.conf").read_text())
        self.assertEqual({a: e["runs"] for a, e in self.report()["arms"].items()}, {"vanilla": 2, "low-end": 2})
        self.assertNotIn("not applied", " ".join(self.report()["warnings"]))
        self.assertEqual(ini.read_text(), "[A]\nx=1\n")

    @unittest.skipIf(os.name == "nt", "needs POSIX signals")
    def test_closing_the_terminal_removes_the_settings(self):
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        child = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from palkit import recorder, session, system, ui
here = Path({str(self.dir)!r})
recorder.RESULTS, recorder.MANGOHUD_LOGS, recorder.MANGOHUD_CONF = here / sys.argv[1], here / "logs", here / "m.conf"
system.game_running = lambda: False
ui.stop_like_ctrl_c()
test = session.Session.create("route", ["vanilla", "low-end"], 1, 5, 1, 1, here / "Engine.ini")
test.plan["done"] = [step["arm"] for step in test.plan["steps"]].index("low-end")
session.run(test, launch_game=False, save_backup=False)
"""
        for name in ("SIGTERM", "SIGHUP"):
            process = subprocess.Popen([sys.executable, "-B", "-c", child, name], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, start_new_session=True)
            self.addCleanup(process.kill)
            deadline = time.monotonic() + 20
            while "ConsoleVariables" not in ini.read_text() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn("ConsoleVariables", ini.read_text())
            process.send_signal(getattr(signal, name))
            process.wait(20)
            self.assertEqual(ini.read_text(), "[A]\nx=1\n", name)

    @unittest.skipIf(os.name == "nt", "needs POSIX signals")
    def test_nohup_is_respected(self):
        for number in (signal.SIGHUP, signal.SIGTERM):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        ui.stop_like_ctrl_c()
        self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertTrue(callable(signal.getsignal(signal.SIGTERM)))

    def test_hand_switched_arms_say_what_to_set(self):
        with mock.patch("builtins.input", return_value="") as ask:
            pc, code = self.play(arms="vanilla,manual-fsr")
        self.assertEqual(code, 0, pc.error)
        self.assertTrue(all(applied == 0 for *_, applied in pc.recorded))
        asked = [call.args[0] for call in ask.call_args_list]
        self.assertEqual(len(asked), 5)
        self.assertEqual(sum("WITH 'fsr'" in text for text in asked), 2)
        self.assertNotIn("not applied", " ".join(self.report()["warnings"]))

    def test_bad_lap_is_repeated(self):
        pc, code = self.play(script=[None, "bad", None])
        self.assertEqual((code, pc.launches, len(pc.recorded)), (0, 5, 9), pc.error)
        self.assertIn("lap not saved", self.report()["incidents"][0]["text"])

    def test_crash_repeats_the_launch_and_drops_its_laps(self):
        pc, code = self.play(script=[None, None, "crash"])
        self.assertEqual((code, pc.launches, len(pc.recorded)), (0, 6, 10), pc.error)
        result = self.report()
        self.assertEqual([e["runs"] for e in result["arms"].values()], [2, 2])
        self.assertIn("Fatal error", result["incidents"][0]["text"])

    def test_repeated_crashes_stop_and_clean_up(self):
        pc, code = self.play(script=["crash"] * 9)
        self.assertEqual((code, pc.launches), (1, 3))
        self.assertIn("closed early 3 times", pc.error)
        self.assertEqual(pc.ini.read_text().strip(), "[A]\nx=1")

    def test_interrupt_then_resume(self):
        waits = iter([True, True, True, True, KeyboardInterrupt])

        def wait(*_):
            value = next(waits, True)
            if value is KeyboardInterrupt:
                raise value
            return value
        pc, code = self.play(key=mock.Mock(wait=wait, label="F9"))
        self.assertEqual(code, 130)
        # The game was open, so the settings and the undo information must both still be there.
        profiles.remove(pc.ini)
        # A power cut can leave a half-written file. It must not block the session.
        damaged = self.dir / "results" / "route" / "vanilla" / "cut-off"
        damaged.mkdir()
        (damaged / "meta.json").write_text('{"arm": "van')
        self.assertEqual(self.play()[1], 1)
        pc, code = self.play("--resume")
        self.assertEqual(code, 0, pc.error)
        self.assertEqual([e["runs"] for e in self.report()["arms"].values()], [2, 2])

        self.assertIn("cut-off skipped", " ".join(self.report()["warnings"]))
        (damaged / "meta.json").unlink()
        laps = [json.loads(p.read_text()) for p in (self.dir / "results").rglob("meta.json")]
        self.assertEqual(len([lap for lap in laps if not lap.get("discarded")]), 9)

    def test_failure_with_game_open_keeps_undo_information(self):
        pc, code = self.play(script=["bad"] * 3)
        self.assertEqual(code, 1)
        self.assertIn("three laps failed", pc.error)

    def test_odd_names_are_refused(self):
        for name in ("..", "a/b", ""):
            for act in (session.Session.load, session.Session.set_aside):
                with self.assertRaises(recorder.RecordError):
                    act(name)

    def test_restart_keeps_old_results(self):
        self.play()
        self.assertEqual(self.play()[1], 1)
        self.assertEqual(self.play("--restart")[1], 0)
        self.assertEqual(len(list((self.dir / "results").glob("route-old-*/report.json"))), 1)

    def test_menu_offers_unfinished_sessions(self):
        self.play(script=["bad"] * 3)
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"):
            self.assertEqual(session.unfinished(), ["route"])
            self.play("--restart")
            self.assertEqual(session.unfinished(), [])
            old = next((self.dir / "results").glob("route-old-*")).name
            with self.assertRaisesRegex(session.SessionError, "set aside"):
                session.Session.load(old)

    def test_failed_check_stops_before_anything_changes(self):
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        error = io.StringIO()
        with mock.patch.object(checks, "run", return_value=[("Power", checks.FAIL, "on battery")]), \
                mock.patch.object(recorder, "RESULTS", self.dir / "results"), contextlib.redirect_stderr(error):
            self.assertEqual(cli.main(["session", "r", "--arms", "vanilla", "--ini", str(ini)]), 1)
        self.assertIn("on battery", error.getvalue())
        self.assertFalse((self.dir / "results").exists())

    def test_uninstall_undoes_everything(self):
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        with mock.patch.object(system, "game_running", return_value=False), \
                mock.patch.object(recorder, "MANGOHUD_CONF", self.dir / "m.conf"), \
                mock.patch.object(backup, "newest", return_value=None), contextlib.redirect_stdout(io.StringIO()):
            cli.main(["apply", "low-end", "--ini", str(ini)])
            self.assertIn("ConsoleVariables", ini.read_text())
            self.assertEqual(cli.main(["uninstall", "--ini", str(ini)]), 0)
        self.assertEqual(ini.read_text(), "[A]\nx=1\n")

    def test_own_change_between_two_evenings_is_said(self):
        waits = iter([True] * 5 + [KeyboardInterrupt])

        def wait(*_):
            if next(waits, True) is KeyboardInterrupt:
                raise KeyboardInterrupt
            return True
        pc, code = self.play(key=mock.Mock(wait=wait, label="F9"))
        self.assertEqual(code, 130)
        self.assertEqual((self.dir / "results/route/Engine.ini.before").read_text(), "[A]\nx=1\n")
        pc.ini.write_text(pc.ini.read_text() + "[ConsoleVariables]\nr.Mine=3\n")
        self.assertEqual(self.play("--resume")[1], 0)
        said = [e for e in self.report()["incidents"] if "was changed since" in e["text"]]
        self.assertEqual(len(said), 1)

    def test_order_is_balanced(self):
        order = session.make_order(["a", "b", "c"], 4, 1)
        for start in range(0, 12, 3):
            self.assertEqual(sorted(order[start:start + 3]), ["a", "b", "c"])


class BackupTest(Temp):
    def setUp(self):
        super().setUp()
        self.saves = self.dir / "SaveGames"
        (self.saves / "1" / "W" / "Players").mkdir(parents=True)
        (self.saves / "1" / "W" / "Level.sav").write_bytes(b"level")
        (self.saves / "1" / "W" / "Players" / "p.sav").write_bytes(b"player")
        patch = mock.patch.object(system, "game_running", return_value=False)
        self.running = patch.start()
        self.addCleanup(patch.stop)

    def test_copy_is_verified_and_reused(self):
        folder, new = backup.backup(self.saves, self.dir / "copies")
        self.assertTrue(new)
        self.assertEqual(backup.verify(folder), [])
        self.assertEqual(backup.backup(self.saves, self.dir / "copies"), (folder, False))
        (folder / "1" / "W" / "Level.sav").write_bytes(b"damaged")
        self.assertEqual(backup.verify(folder), ["1/W/Level.sav"])

    def test_damaged_copy_is_not_trusted(self):
        folder, _ = backup.backup(self.saves, self.dir / "copies")
        (folder / "1" / "W" / "Level.sav").unlink()
        folder.rename(folder.with_name("20000101-000000"))
        self.assertTrue(backup.backup(self.saves, self.dir / "copies")[1])

    def test_cut_off_list_does_not_block_later_copies(self):
        folder, _ = backup.backup(self.saves, self.dir / "copies")
        listing = folder / backup.MANIFEST
        listing.write_text(listing.read_text()[:40])
        folder.rename(folder.with_name("20000101-000000"))
        fresh, new = backup.backup(self.saves, self.dir / "copies")
        self.assertTrue(new)
        self.assertEqual(backup.verify(fresh), [])

    @unittest.skipIf(os.name == "nt", "needs POSIX links")
    def test_world_moved_to_another_drive_is_copied(self):
        (self.saves / "1" / "W").rename(self.dir / "moved")
        (self.saves / "1" / "W").symlink_to(self.dir / "moved")
        folder, new = backup.backup(self.saves, self.dir / "copies")
        self.assertTrue(new)
        self.assertEqual((folder / "1" / "W" / "Level.sav").read_bytes(), b"level")
        self.assertEqual(backup.verify(folder), [])

    def test_refusals(self):
        with self.assertRaisesRegex(backup.BackupError, "inside"):
            backup.backup(self.saves, self.saves / "copies")
        with mock.patch.object(system, "save_dir", return_value=None), self.assertRaisesRegex(backup.BackupError, "no Pal"):
            backup.backup()
        self.running.return_value = True
        with self.assertRaisesRegex(backup.BackupError, "close Palworld"):
            backup.backup(self.saves, self.dir / "copies")

    def test_no_command_writes_to_saves(self):
        """Static guard: only backup.py mentions the save folder, and there only restore() changes anything in it."""
        for path in (ROOT / "palkit").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if path.name not in ("backup.py", "system.py"):
                self.assertNotIn("SaveGames", text, path.name)
                self.assertNotIn("save_dir", text, path.name)


class CheckTest(Temp):
    def test_finds_what_would_spoil_a_test(self):
        steamapps = self.dir / "steamapps"
        binaries = steamapps / "common" / "Palworld" / "Pal" / "Binaries" / "Win64"
        binaries.mkdir(parents=True)
        (binaries / "dwmapi.dll").write_bytes(b"")
        config = self.dir / "Config"
        config.mkdir()
        (config / "Engine.ini").write_text("")
        (config / "GameUserSettings.ini").write_text("[A]\nFrameRateLimit=60.000000\nMaxFPS=60fps\nbUseVSync=False\n")
        with contextlib.ExitStack() as patches:
            for name, value in (("find_library", steamapps), ("config_dir", config), ("build_id", "1"),
                                ("game_running", True), ("on_battery", True), ("background_load", [("indexer", 30.0)]),
                                ("proton_version", None)):
                patches.enter_context(mock.patch.object(system, name, return_value=value))
            got = {name: (state, text) for name, state, text in checks.run()}
        self.assertEqual(got["Power"][0], checks.FAIL)
        for name, part in (("Game", "build 1"), ("Game closed", "running"), ("Mod loader", "dwmapi.dll"),
                           ("FPS limit", "60 FPS"), ("Other programs", "indexer 30%")):
            self.assertEqual(got[name][0], checks.WARN, name)
            self.assertIn(part, got[name][1])
        self.assertEqual(got["Settings file"][0], checks.OK)

    def test_frame_generation_is_noticed(self):
        defaults = {"DLSSFrameGenerationMode": "Auto", "FSRFrameGenerationMode": "Off"}
        self.assertIsNone(checks.frame_generation(defaults, "Intel Iris Xe"))
        self.assertIsNone(checks.frame_generation({}, "NVIDIA RTX 4070"))
        self.assertIn("DLSS", checks.frame_generation(defaults, "NVIDIA RTX 4070"))
        self.assertIn("FSR", checks.frame_generation({"FSRFrameGenerationMode": "On"}, "Intel Iris Xe"))

    def test_crash_report_has_no_paths(self):
        config = self.dir / "Saved" / "Config" / "Windows"
        config.mkdir(parents=True)
        self.write("Saved/Crashes/x/CrashContext.runtime-xml",
                   "<A><UserName>me</UserName><ErrorMessage>Bad C:\\Users\\me\\a.cpp here</ErrorMessage></A>")
        with mock.patch.object(system, "config_dir", return_value=config):
            self.assertEqual(system.crash_reports(), ["Bad (path) here"])

    def test_paths_with_spaces_are_hidden(self):
        for text, wanted in ((r"C:\Users\John Smith\App Data\x.cpp here", "(path) here"), (r"in C:\Users\John Smith", "in (path)"),
                             (r"[File:D:\UE 5\a.cpp] [Line: 12]", "[File:(path)] [Line: 12]"),
                             (r"C:\a.cpp failed at D:\b c\d.txt too", "(path) failed at (path) too")):
            self.assertEqual(system.WINDOWS_PATH.sub("(path)", text), wanted)

    def test_another_windows_account_stops_the_benchmark(self):
        with mock.patch.object(system, "other_account", return_value=True), \
                mock.patch.object(system, "find_library", return_value=None):
            self.assertIn(("Account", checks.FAIL), [row[:2] for row in checks.run()])


class BundleTest(Temp):
    def test_private_details_are_removed(self):
        home = str(Path.home())
        text = f"{home}/x 76561190000000001 203.0.113.9:8211 on MYPC by Someone; someoneelse"
        with mock.patch.object(bundle.platform, "node", return_value="MYPC"), \
                mock.patch.object(bundle.getpass, "getuser", return_value="someone"):
            got = bundle.scrub(text)
        self.assertEqual(got, "(home)/x (steam id) (address) on (name) by (name); someoneelse")
        # Results from another PC: its account name is not this PC's.
        for text, wanted in (('{"ini": "C:\\\\Users\\\\Alice Smith\\\\AppData"}', '{"ini": "C:\\\\Users\\\\(name)\\\\AppData"}'),
                             ("D:\\users\\alice\\x,12", "D:\\users\\(name)\\x,12"), ("at /home/alice/kit", "at /home/(name)/kit"),
                             ("alice@example.com, 10.0.0.5.", "(mail), (address)."), ("C:\\Users\\Public\\x", "C:\\Users\\Public\\x"),
                             ("driver 32.0.101.7095, build 1.1.1.106792", "driver 32.0.101.7095, build 1.1.1.106792")):
            self.assertEqual(bundle.scrub(text), wanted)

    def test_the_zip_lists_what_is_in_it_and_holds_nothing_private(self):
        results = self.dir / "results" / "diagnose-20260101-000000"
        results.mkdir(parents=True)
        private = ("Zelda Person", "ZELDAPC", "76561198012345678", "203.0.113.7", "zelda@example.com",
                   "0123456789ABCDEF0123456789ABCDEF", "Secret Games")
        (results / "facts.json").write_text(json.dumps({
            "a": "D:\\Secret Games\\steamapps\\Palworld.exe", "b": private[2] + " " + private[3] + " " + private[4],
            "c": "C:\\Users\\Zelda Person\\AppData", "d": f"SaveGames/{private[5]}/Level.sav",
            "e": "ZELDAPC", "f": "/mnt/Secret Games/SteamLibrary/x.pak"}))
        (results / "Level.sav").write_bytes(b"private")
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"), \
                mock.patch.object(bundle.platform, "node", return_value="ZELDAPC"), \
                mock.patch.object(bundle.getpass, "getuser", return_value="Zelda Person"):
            listed = bundle.manifest(results)
            target = bundle.create(self.dir / "b.zip", only=results)
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            text = "\n".join(archive.read(name).decode("utf-8") for name in names)
        for secret in private:
            self.assertNotIn(secret, text)
        self.assertFalse([name for name in names if name.endswith(".sav")])
        self.assertEqual([f["name"] for f in listed["files"]], [name for name in names if name != "manifest.txt"])
        self.assertTrue(listed["files"][0]["replaced"])
        for f in listed["files"]:
            self.assertIn(f["name"], text)

    def test_names_in_any_alphabet_are_removed(self):
        results = self.dir / "results" / "r"
        results.mkdir(parents=True)
        for name in ("王小明", "王明", "Björn Andersson"):
            (results / "session.json").write_text(json.dumps({"ini": f"C:\\Users\\{name}\\x", "note": f"PC of {name}"}))
            (results / "notes.txt").write_text(f"{name}的电脑" if name.startswith("王") else f"by {name}.", encoding="utf-8")
            (results / "cut.json").write_text(json.dumps({"who": name})[:-1])
            with contextlib.ExitStack() as patches:
                for target, attribute, value in (
                        (recorder, "RESULTS", self.dir / "results"), (checks, "run", list), (checks, "to_text", str),
                        (system, "describe", lambda name=name: {"odd": "\ud800", "who": name}),
                        (bundle.getpass, "getuser", lambda name=name: name)):
                    patches.enter_context(mock.patch.object(target, attribute, value))
                target = bundle.create(self.dir / "b.zip")
            with zipfile.ZipFile(target) as archive:
                text = "\n".join(archive.read(entry).decode("utf-8") for entry in archive.namelist())
            for part in name.split() + [json.dumps(name)[1:-1]]:
                self.assertNotIn(part, text)
            self.assertIn("(name)", text)
            self.assertIn("was damaged", text)

    @unittest.skipIf(system.IS_WINDOWS, "links need extra rights on Windows")
    def test_bundle_does_not_follow_links(self):
        folder = self.dir / "results" / "diagnose-1"
        folder.mkdir(parents=True)
        (self.dir / "private.txt").write_text("not for others")
        (folder / "notes.txt").symlink_to(self.dir / "private.txt")
        (folder / "report.md").write_text("a report")
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"):
            with zipfile.ZipFile(bundle.create(self.dir / "b.zip", only=folder)) as archive:
                self.assertEqual(archive.namelist(), ["results/diagnose-1/report.md", "manifest.txt"])

    def test_bundle_never_holds_saves(self):
        results = self.dir / "results" / "r"
        results.mkdir(parents=True)
        (results / "Level.sav").write_bytes(b"x")
        (results / "report.md").write_text("hello")
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"), mock.patch.object(checks, "run", return_value=[]), \
                mock.patch.object(checks, "to_text", return_value="ok"), mock.patch.object(system, "describe", return_value={}):
            target = bundle.create(self.dir / "b.zip")
        with zipfile.ZipFile(target) as archive:
            self.assertEqual([n for n in archive.namelist() if n.startswith("results")], ["results/r/report.md"])


class ServerTest(Temp):
    def setUp(self):
        super().setUp()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                good = self.headers["Authorization"] == "Basic YWRtaW46cHc="
                body = {"serverfps": 50, "serverframetime": 20.0, "currentplayernum": 2, "basecampnum": 3, "uptime": 9}
                if self.path.endswith("game-data"):
                    body = {"ActorData": [{"UnitType": "BaseCampPal"}, {"UnitType": "Player", "NickName": "SECRET",
                                                                       "ip": "203.0.113.9"}]}
                self.send_response(200 if good else 401)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode() if good else b"")

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        outer.addCleanup(server.server_close)
        outer.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def test_sampling_stores_counts_only(self):
        out = self.dir / "s.csv"
        self.assertGreaterEqual(recorder.sample_server(self.url, "pw", 1, out, interval=0.1), 2)
        got = captures.read_server(out)
        self.assertEqual((got["fps_mean"], got["bases_max"], got["actors_max"]), (50, 3, 2))
        self.assertNotIn("SECRET", out.read_text())
        self.assertNotIn("203.0.113", out.read_text())

    def test_no_server_leaves_an_older_file_alone(self):
        old = self.write("s.csv", "old results")
        with self.assertRaisesRegex(recorder.RecordError, "no samples"):
            recorder.sample_server("http://127.0.0.1:9", "pw", 0.2, old, interval=0.1)
        self.assertEqual(old.read_text(), "old results")

    def test_wrong_password(self):
        with self.assertRaisesRegex(recorder.RecordError, "password"):
            recorder.sample_server(self.url, "bad", 0.3, self.dir / "s.csv")


class RecorderTest(Temp):
    def test_same_log_cannot_count_twice(self):
        log = self.write("log.csv", presentmon_csv([20.0] * 200))
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"):
            recorder.import_log(log, "route", "vanilla")
            with self.assertRaisesRegex(recorder.RecordError, "already saved"):
                recorder.import_log(log, "route", "low-end")

    def test_computer_name_removed(self):
        path = self.write("c.csv", '"(PDH-CSV 4.0)","\\\\SECRET-PC\\Memory\\Available MBytes"\r\n"t","2048"\r\n')
        recorder.strip_computer_name(path)
        self.assertNotIn("SECRET", path.read_text())
        self.assertEqual(captures.read_counters(path)["ram_available_gb"], 2)

    def test_record_refuses_unfinished_and_short_logs(self):
        log = self.write("a.csv", "os,cpu\nx,y\nfps,frametime,elapsed\n" + "50,20,1\n" * 200)
        with self.assertRaisesRegex(recorder.RecordError, "still recording"):
            recorder.check_mangohud_log(log, 4)
        os.utime(log, (time.time() - 10,) * 2)
        with self.assertRaisesRegex(recorder.RecordError, "only 4.0 of 60 seconds"):
            recorder.check_mangohud_log(log, 60)
        for covered, seconds, fine in ((3.1, 4, True), (2.9, 4, False), (54.1, 60, True), (53.9, 60, False)):
            with contextlib.nullcontext() if fine else self.assertRaises(recorder.RecordError):
                recorder.require_length(covered, seconds)
        recorder.check_mangohud_log(log, 4)
        os.utime(log, (time.time() - 90000,) * 2)
        with self.assertRaisesRegex(recorder.RecordError, "over a day old"):
            recorder.check_mangohud_log(log, 4)

    def test_growing_mangohud_log_is_left_alone(self):
        log = self.write("a.csv", "x")
        with mock.patch.object(recorder, "MANGOHUD_LOGS", self.dir):
            self.assertIsNone(recorder.finished_mangohud_log(0))
            os.utime(log, (time.time() - 10,) * 2)
            self.assertEqual(recorder.finished_mangohud_log(0), log)


class SystemTest(Temp):
    def test_output_in_another_code_page_does_not_crash(self):
        # "É" in code page 850, as powercfg prints it on a French PC.
        with mock.patch.dict("os.environ", {"PYTHONUTF8": "1"}):
            text = system._run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\x90quilibr\\x82')"])
        self.assertIn("quilibr", text)

    def test_the_windows_game_is_found_by_its_whole_name(self):
        running = [(4, "System", 0.0), (8, "Palworld.exe", 1.0), (4321, "palworld-win64-shipping.exe", 9.0)]
        with mock.patch.object(system, "IS_WINDOWS", True):
            with mock.patch.object(system, "_windows_processes", return_value=running):
                self.assertEqual(system.windows_game_pid(), 4321)
            with mock.patch.object(system, "_windows_processes", return_value=running[:2]):
                self.assertFalse(system.game_running())

    @unittest.skipUnless(sys.platform == "win32", "needs Windows")
    def test_the_windows_process_list_is_right(self):
        with subprocess.Popen([sys.executable, "-c", "while True: pass"]) as busy:
            time.sleep(1)
            found = {pid: (name.lower(), used) for pid, name, used in system._windows_processes()}
            busy.kill()
        self.assertEqual(found[os.getpid()][0], Path(sys.executable).name.lower())
        self.assertTrue(0.3 < found[busy.pid][1] < 3, found[busy.pid])
        with mock.patch.object(system.os, "getpid", return_value=3), self.assertRaisesRegex(RuntimeError, "could not say"):
            system._windows_processes()

    def test_busy_programs_are_measured_over_the_same_time(self):
        first = {1: ("game", 5.0), 2: ("indexer", 1.0), 3: ("python", 0.0)}
        later = {1: ("game", 5.0), 2: ("indexer", 1.5), 3: ("python", 1.0), 4: ("new", 1.0)}
        with mock.patch.object(system, "_cpu_seconds", side_effect=[first, later]), \
                mock.patch.object(system.time, "monotonic", side_effect=[10.0, 12.0]), \
                mock.patch.object(system.time, "sleep"), mock.patch.object(system.os, "cpu_count", return_value=5):
            self.assertEqual(system.background_load(), [("indexer", 5.0)])

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs Linux")
    def test_linux_game_is_found_by_its_own_command(self):
        if system.game_running():
            self.skipTest("Palworld is running on this PC")
        for command, expected in ((["sleep", "9"], False), (["S:\\common\\Palworld-Win64-Shipping.exe", "9"], True)):
            with subprocess.Popen(command, executable=shutil.which("sleep")) as process:
                time.sleep(0.1)
                self.assertEqual(system.game_running(), expected)
                with mock.patch.object(system.os, "listdir", side_effect=AssertionError("scanned every program")):
                    if expected:
                        self.assertTrue(system.game_running())  # The one from last time is still there.
                process.kill()
        self.assertFalse(system.game_running())

    def test_fingerprint_ignores_order_case_and_comments(self):
        a = self.write("a.ini", "; hi\n[S]\nA=1\nb=2\n")
        b = self.write("b.ini", "[s]\nB=2\n\na=1\n")
        c = self.write("c.ini", "[s]\nB=2\na=9\n")
        self.assertEqual(system.ini_fingerprint(a), system.ini_fingerprint(b))
        self.assertNotEqual(system.ini_fingerprint(a), system.ini_fingerprint(c))

    def test_library_and_build(self):
        apps = self.dir / "lib" / "steamapps"
        self.write("lib/steamapps/appmanifest_1623730.acf", '"AppState"\n{\n "buildid"  "777"\n}\n')
        self.write("steam/steamapps/libraryfolders.vdf", f'"0" {{ "path"  "{self.dir / "lib"}" }}')
        with mock.patch.object(system, "steam_roots", return_value=[self.dir / "steam"]):
            self.assertEqual(system.find_library(), apps)
            self.assertEqual(system.build_id(apps), "777")

    def test_bad_run_names(self):
        for name in ("../x", "a:b", ""):
            with self.assertRaises(recorder.RecordError):
                recorder.run_folder(name, "vanilla")


if __name__ == "__main__":
    unittest.main()
