"""Past sessions: records, what differs between them, and removing old ones. All data is made up."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from palkit import analysis, history, recorder
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_analysis import Part, record

FACTS = {"system": {"hardware": {"cpu": "Made-up CPU 3000", "gpu": ["Made-up Graphics | driver 1.2.3 of 2024-01-01"],
                                 "ram_gb": 15.7},
                    "game_build_id": "111", "engine_ini_sha": "abc", "on_battery": False,
                    "game_settings": {"ResolutionSizeX": "1920", "ResolutionSizeY": "1200", "FrameRateLimit": "60.000000",
                                      "sg.ShadowQuality": "0", "sg.ResolutionQuality": "66.7", "bUseVSync": "True",
                                      "FSRMode": "Off", "DLSSMode": "Off"}},
         "other_mods": [], "modules": {"profiler": {"level": "low"}}, "applied": {"profile": "low-end"}}
STATUS = {"started": "2026-12-24T12:00:00", "state": "analysed", "palkit": "0.5.0"}


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        for name, value in (("ROOT", self.dir), ("RESULTS", self.dir / "results")):
            patcher = mock.patch.object(recorder, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def session(self, name, parts=None, facts=FACTS, status=STATUS, write=True):
        folder = record(recorder.RESULTS / name, parts or [Part(90, ms=25, gpu=0.95)], facts=facts, status=status)
        if write:
            analysis.write(folder)
        return folder


class Record(Temp):
    def test_the_record_of_a_recording(self):
        folder = self.session("diagnose-20261224-120000")
        result = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        found = result["record"]
        self.assertEqual(found, history.record(result))
        self.assertEqual((found["format"], found["id"], found["when"], found["limit"], found["confidence"]),
                         (1, folder.name, STATUS["started"], "graphics", "high"))
        self.assertEqual((found["play_s"], found["steady_s"]), (90, 90))
        metrics = found["metrics"]
        self.assertEqual(set(metrics), set(history.METRICS))
        self.assertAlmostEqual(metrics["median_fps"], 40, delta=0.5)
        self.assertAlmostEqual(metrics["gpu_busy_pct"], 95, delta=0.5)
        self.assertEqual(metrics["ram_free_min_gb"], 4.0)
        self.assertIsNone(metrics["launch_s"])
        self.assertEqual(len(found["blocks_ms"]), 9)
        self.assertAlmostEqual(found["blocks_ms"][0], 25, delta=0.5)
        context = found["context"]
        self.assertEqual(context["hardware"], "Made-up CPU 3000 | Made-up Graphics | driver 1.2.3 | 15.7 GB")
        self.assertEqual((context["resolution"], context["frame_limit"], context["on_battery"], context["profile"]),
                         ("1920x1200", 60, False, "low-end"))
        self.assertEqual(context["modules"], {"profiler": {"level": "low"}})
        self.assertTrue(context["settings_sha"])

    def test_blocks_skip_what_is_not_ten_steady_seconds_in_a_row(self):
        line = [{"t": t, "label": "steady", "n": 10, "ms": 1000 if t < 25 else 500} for t in range(40)]
        line[5]["label"] = "loading"
        self.assertEqual(history.blocks(line), [100.0, 95.0, 50.0])  # Seconds 6-15, 16-25 and 26-35.
        self.assertEqual(history.blocks([{"t": "x"}, {}, 5]), [])

    def test_quality_upscaling_vsync_and_how_it_ended(self):
        found = history.record(analysis.diagnose(analysis.load(
            self.session("diagnose-20261224-120000", status={**STATUS, "stop_reason": "time limit"}))))
        context = found["context"]
        self.assertEqual(context["quality"], {"ShadowQuality": 0, "ResolutionQuality": 66.7})
        self.assertEqual((context["upscaling"], context["vsync"]), ("FSR Off, DLSS Off", True))
        self.assertEqual(found["ended"], "time")
        for status, word in (({"stop_reason": "stopped with the key"}, "key"),
                             ({"stop_reason": "stopped from the palkit window"}, "key"),
                             ({"stop_reason": "the game was closed"}, "closed"),
                             ({"stop_reason": "the game was closed", "crashed": "Fatal error"}, "crash"),
                             ({"stop_reason": "capture ended"}, "cut-short"),
                             ({"stop_reason": "stopped with Ctrl+C"}, "cut-short"),
                             ({"stop_reason": "the disk is nearly full"}, "cut-short"), ({}, "unknown")):
            self.assertEqual(history.ended(status), word, status)
        empty = history.record({})["context"]
        self.assertEqual((empty["quality"], empty["upscaling"], empty["vsync"]), ({}, "", None))

    def test_numbers_that_were_not_measured_are_none(self):
        found = history.record({"recording": "diagnose-20261224-120000"})
        self.assertEqual((found["limit"], found["play_s"], found["blocks_ms"]), ("unknown", None, []))
        self.assertTrue(all(v is None for v in found["metrics"].values()), found["metrics"])
        self.assertEqual(found["context"]["hardware"], "")
        self.assertIsNone(found["context"]["frame_limit"])

    def test_records_newest_first_and_damaged_ones_are_left_out_but_listed(self):
        for name in ("diagnose-20261224-120000", "diagnose-20261224-120000-2", "diagnose-20261224-120000-10",
                     "diagnose-20261225-090000"):
            self.session(name, [Part(40, gpu=0.9)])
        (recorder.RESULTS / "diagnose-20261225-090000" / "report.json").write_text('{"record": {"format', encoding="utf-8")
        (recorder.RESULTS / "diagnose-20261226-090000").mkdir()
        self.session("diagnose-20261227-090000", write=False)
        self.assertEqual([r["id"] for r in history.records()],
                         ["diagnose-20261224-120000-10", "diagnose-20261224-120000-2", "diagnose-20261224-120000"])
        states = {s["id"]: s["state"] for s in history.sessions()}
        self.assertEqual(states["diagnose-20261225-090000"], "damaged")
        self.assertEqual(states["diagnose-20261226-090000"], "empty")
        self.assertEqual(states["diagnose-20261227-090000"], "not-analysed")

    def test_a_report_of_an_older_palkit_still_gives_a_record(self):
        folder = self.session("diagnose-20261224-120000")
        data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        del data["record"], data["limit"]
        for point in data["timeline"]:
            for key in ("n", "ms", "gpu"):
                point.pop(key, None)
        (folder / "report.json").write_text(json.dumps(data), encoding="utf-8")
        found = history.records()[0]
        self.assertEqual((found["limit"], found["blocks_ms"]), ("unknown", []))
        self.assertGreater(found["metrics"]["gpu_busy_pct"], 90)


class Differences(Temp):
    def records(self, change_facts=None, change_status=None):
        first = history.record(analysis.diagnose(analysis.load(self.session("diagnose-20261224-120000"))))
        facts = json.loads(json.dumps(FACTS))
        for path, value in (change_facts or {}).items():
            *keys, last = path.split(".")
            target = facts
            for key in keys:
                target = target[key]
            target[last] = value
        second = history.record(analysis.diagnose(analysis.load(
            self.session("diagnose-20261225-120000", facts=facts, status={**STATUS, **(change_status or {})}))))
        return first, second

    def test_the_same_setup_has_nothing_against_it(self):
        self.assertEqual(history.differences(*self.records()), [])

    def test_each_change_is_said(self):
        for path, value, word in (("system.game_build_id", "222", "game was updated"),
                                  ("system.hardware.gpu", ["Made-up Graphics | driver 2.0"], "driver"),
                                  ("system.game_settings.ResolutionSizeX", "1280", "resolution"),
                                  ("system.engine_ini_sha", "other", "settings or Engine.ini"),
                                  ("system.on_battery", True, "battery"),
                                  ("applied.profile", "other", "profile"),
                                  ("modules", {}, "modules"),
                                  ("other_mods", ["Some Mod"], "mods"),
                                  ("system.game_settings.sg.ShadowQuality", None, ""),
                                  ("system.game_settings.FSRMode", "Quality", "upscaling"),
                                  ("system.game_settings.bUseVSync", "False", "V-Sync")):
            if value is None:
                continue
            with self.subTest(path=path):
                found = history.differences(*self.records({path: value}))
                self.assertTrue(any(word in text for text in found), found)

    def test_a_frame_limit_taken_off_is_said(self):
        found = history.differences(*self.records({"system.game_settings.FrameRateLimit": "0.000000"}))
        self.assertTrue(any("frame limit" in text for text in found), found)

    def test_a_very_short_recording_is_said(self):
        first, second = self.records()
        second["steady_s"] = 30
        self.assertIn("under a minute", " ".join(history.differences(first, second)))

    def test_junk_does_not_crash(self):
        for junk in (None, {}, {"context": 5}, {"context": {"mods": None}, "steady_s": "x"}):
            history.differences(junk, junk)


class Retention(Temp):
    def test_only_palkits_own_old_recordings_go_and_only_when_asked(self):
        for day in range(1, 8):
            self.session(f"diagnose-202612{day:02d}-120000", [Part(25, gpu=0.9)])
        (recorder.ROOT / "palkit-bundle-diagnose-20261201-120000.zip").write_bytes(b"zip")
        (recorder.RESULTS / "diagnose-20261202-120000" / "my notes.txt").write_text("keep me")
        (recorder.RESULTS / "travel").mkdir()
        outside = self.dir / "outside"
        outside.mkdir()
        (outside / "status.json").write_text(json.dumps(STATUS))
        (recorder.RESULTS / "diagnose-20260101-000000").symlink_to(outside, target_is_directory=True)
        preview = history.old_recordings(keep=3, protect=["diagnose-20261203-120000"])
        self.assertEqual([p["id"] for p in preview],
                         ["diagnose-20261204-120000", "diagnose-20261202-120000", "diagnose-20261201-120000"])
        self.assertEqual(len(history.sessions()), 8)  # A preview removes nothing.
        done = history.delete([p["id"] for p in preview] + ["travel", "..", "diagnose-20260101-000000",
                                                            "diagnose-20261203-120000"],
                              protect=["diagnose-20261203-120000"])
        self.assertEqual(sorted(done["deleted"]), ["diagnose-20261201-120000", "diagnose-20261204-120000"])
        self.assertEqual(sorted(done["left"]), ["..", "diagnose-20260101-000000", "diagnose-20261202-120000",
                                                "diagnose-20261203-120000", "travel"])
        self.assertEqual((recorder.RESULTS / "diagnose-20261202-120000" / "my notes.txt").read_text(), "keep me")
        self.assertTrue((outside / "status.json").is_file())
        self.assertFalse((recorder.ROOT / "palkit-bundle-diagnose-20261201-120000.zip").exists())

    def test_the_newest_one_and_a_recording_in_progress_always_stay(self):
        self.session("diagnose-20261201-120000", status={**STATUS, "state": "recording"}, write=False)
        self.session("diagnose-20261202-120000", [Part(25)])
        self.assertEqual(history.old_recordings(keep=0), [])
        self.assertEqual(history.delete(["diagnose-20261201-120000"])["deleted"], [])

    def test_analysing_alone_never_deletes(self):
        for day in range(1, 26):
            self.session(f"diagnose-202612{day:02d}-120000", [Part(20)], write=False)
        history.records()
        history.sessions()
        self.assertEqual(len(history.folders()), 25)


if __name__ == "__main__":
    unittest.main()
