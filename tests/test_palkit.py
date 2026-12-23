"""Tests use synthetic data only. Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from palkit import __main__ as cli
from palkit import captures, profiles, recorder, report, stats, system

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

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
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
        config = profiles.load_config()
        self.assertTrue(set(config["profiles"]["vanilla-plus"]["settings"])
                        <= set(config["profiles"]["low-end"]["settings"]))
        for item in config["settings"]:
            self.assertIn(item["evidence"], ("hypothesis", "measured"))
            self.assertTrue(item["visual_cost"].strip() and item["risk"].strip())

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
        self.assertIn("World load", text)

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

    def test_no_baseline(self):
        self.run_files("low-end", 1, 30)
        with self.assertRaises(ValueError):
            report.compare(self.dir / "route")


class SessionTest(Temp):
    def test_failed_run_can_be_retried(self):
        def fail_once(count):
            if count == 2:
                raise recorder.RecordError("boom")
        _, code, seen = self.play(lambda: False, fail_once)
        self.assertEqual((code, len(seen)), (0, 6))
        self.assertEqual(seen[1], seen[2])

    def play(self, running, record, stop_on_retry=False):
        """Run a session with a fake game; returns the ini path and exit code."""
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        seen = []

        def fake(scenario, arm, seconds, delay, warmup, load_seconds=None):
            seen.append((arm, warmup, sorted(profiles.status(ini))))
            return record(len(seen))
        def answer(prompt):
            if stop_on_retry and "retry" in prompt:
                raise KeyboardInterrupt
            return ""
        with mock.patch.object(system, "IS_WINDOWS", True), mock.patch.object(recorder, "find_presentmon"), mock.patch.object(system, "game_running", running), \
                mock.patch.object(recorder, "record_windows", fake), mock.patch("builtins.input", answer), \
                mock.patch.object(cli, "write_report"), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["session", "route", "--arms", "vanilla,low-end", "--runs", "2", "--ini", str(ini)])
        return ini, code, seen

    def test_each_run_has_the_right_settings(self):
        ini, code, seen = self.play(lambda: False, lambda n: None)
        self.assertEqual((code, len(seen), seen[0][:2]), (0, 5, ("vanilla", True)))
        for arm, _, applied in seen:
            self.assertEqual(bool(applied), arm == "low-end")
        self.assertEqual(ini.read_text().strip(), "[A]\nx=1")

    def test_failure_with_game_open_keeps_undo_information(self):
        state = {"open": False}

        def fail_on_low_end(_):
            if profiles.status(self.dir / "Engine.ini"):
                state["open"] = True
                raise recorder.RecordError("boom")
        ini, code, _ = self.play(lambda: state["open"], fail_on_low_end, stop_on_retry=True)
        self.assertEqual(code, 130)
        self.assertTrue(profiles.status(ini))
        profiles.remove(ini)
        self.assertEqual(ini.read_text().strip(), "[A]\nx=1")

    def test_order_is_balanced(self):
        order = cli.session_order(["a", "b", "c"], 4, 1)
        for start in range(0, 12, 3):
            self.assertEqual(sorted(order[start:start + 3]), ["a", "b", "c"])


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
        self.assertGreaterEqual(recorder.sample_server(self.url, "pw", 0.3, out, interval=0.1), 2)
        got = captures.read_server(out)
        self.assertEqual((got["fps_mean"], got["bases_max"], got["actors_max"]), (50, 3, 2))
        self.assertNotIn("SECRET", out.read_text())
        self.assertNotIn("203.0.113", out.read_text())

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

    def test_short_mangohud_log_refused(self):
        log = self.write("log.csv", MANGO + "\n" + "50,20,40,0,90,60,70,2000,1000,5.5,80,10,0,8,4000,1\n" * 200)
        args = mock.Mock(seconds=120, scenario="route")
        with mock.patch.object(system, "IS_WINDOWS", False), mock.patch("builtins.input"), \
                mock.patch.object(recorder, "newest_mangohud_log", return_value=log), \
                self.assertRaisesRegex(recorder.RecordError, "only 4 of 120"):
            cli.record_once(args, "vanilla", False, None)


class SystemTest(Temp):
    def test_windows_process_name_is_not_truncated(self):
        listing = '"Palworld-Win64-Shipping.exe","4321","Console","1","9,000,000 K"\n'
        with mock.patch.object(system, "IS_WINDOWS", True), mock.patch.object(system, "_run", return_value=listing) as run:
            self.assertTrue(system.game_running())
            self.assertIn("CSV", run.call_args[0][0])
        with mock.patch.object(system, "_run", return_value="INFO: No tasks are running.\n"):
            self.assertIsNone(system.windows_game_pid())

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
