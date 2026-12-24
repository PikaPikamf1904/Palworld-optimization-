"""The analysis of one recording: timeline, findings, how sure they are, damaged input. All data is made up."""

import json
import random
import tempfile
import unittest
from pathlib import Path

from palkit import analysis, captures, modules, webreport

HEADER = "Application,ProcessID,SwapChainAddress,TimeInMs,MsBetweenPresents,MsGPUBusy"


class Part:
    """A stretch of a made-up recording."""

    def __init__(self, seconds, ms=33.3, gpu=0.6, memory=0.0, free=4.0, moving=True, extra=None, jitter=0.1):
        self.seconds, self.ms, self.gpu, self.memory, self.free = seconds, ms, gpu, memory, free
        self.moving, self.extra, self.jitter = moving, extra or {}, jitter


def record(folder, parts, facts=None, status=None, events=None, watch=True):
    """Write frames.csv and watch.csv. `memory` is GB gained per second; `extra` adds watch columns or one long frame."""
    folder.mkdir(parents=True, exist_ok=True)
    random.seed(1)
    frames, samples, at, memory, second = [HEADER], [], 0.0, 3.0, 0
    for part in parts:
        for _ in range(part.seconds):
            end = (second + 1) * 1000
            hitch = part.extra.get("hitch_ms")
            while at < end:
                ms = part.ms * (1 + random.uniform(-part.jitter, part.jitter))
                if hitch and at >= second * 1000 + 100:
                    ms, hitch = hitch, None
                gpu = "" if part.gpu is None else f"{ms * part.gpu:.3f}"
                frames.append(f"Palworld-Win64-Shipping.exe,10,0x1,{at:.3f},{ms:.3f},{gpu}")
                at += ms
            memory += part.memory
            row = {"t": second, "game_ram_gb": round(memory + (0.02 if part.moving and second % 2 else 0), 4),
                   "ram_available_gb": part.free, **{k: v for k, v in part.extra.items() if k != "hitch_ms"}}
            samples.append(row)
            second += 1
    (folder / "frames.csv").write_text("\n".join(frames) + "\n", encoding="utf-8")
    if watch:
        names = sorted({key for row in samples for key in row} | {"t"})
        lines = [",".join(names)] + [",".join(str(row.get(n, "")) for n in names) for row in samples]
        (folder / "watch.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name, data in (("facts.json", facts), ("status.json", status)):
        if data is not None:
            (folder / name).write_text(json.dumps(data), encoding="utf-8")
    if events is not None:
        (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return folder


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.count = 0

    def run_on(self, parts, **named):
        self.count += 1
        return analysis.diagnose(analysis.load(record(self.dir / str(self.count), parts, **named)))

    def found(self, result):
        return {f["id"]: f["confidence"] for f in result["findings"]}


class Timeline(Temp):
    def test_menu_play_teleport_and_freeze_are_told_apart(self):
        result = self.run_on([Part(30, ms=33.3, gpu=0.3, moving=False),          # title screen at a 30 limit
                              Part(40, ms=40, gpu=0.95),                          # play
                              Part(8, ms=120, gpu=0.4, memory=0.2),               # teleport
                              Part(20, ms=40, gpu=0.95),
                              Part(1, ms=40, gpu=0.95, extra={"hitch_ms": 600}),  # one freeze
                              Part(20, ms=40, gpu=0.95)])
        parts = [(p["label"], p["from"], p["to"]) for p in result["segments"]]
        self.assertEqual([p[0] for p in parts], ["menu", "steady", "loading", "steady", "stall", "steady"], parts)
        self.assertTrue(23 <= parts[0][2] <= 31, parts)
        self.assertTrue(68 <= parts[2][1] <= 71 and 77 <= parts[2][2] <= 80, parts)
        self.assertEqual(self.found(result)["loading"], "high")
        # Loading does not water down the judgement of steady play.
        self.assertGreater(result["gpu_busy_steady_pct"], 90)
        self.assertLess(result["gpu_busy_all_pct"], 85)
        self.assertEqual(self.found(result)["graphics"], "high")

    def test_a_title_screen_is_not_gameplay(self):
        result = self.run_on([Part(60, ms=33.3, gpu=0.3, moving=False, jitter=0.01)])
        self.assertEqual(result["findings"][0]["id"], "not-gameplay")
        self.assertNotIn("frame-limit", self.found(result))
        self.assertIn("30 FPS", " ".join(result["findings"][0]["evidence"]))

    def test_a_still_memory_alone_does_not_make_a_menu(self):
        # A saturated graphics chip is play, even if the game's memory happens to stand still.
        result = self.run_on([Part(60, ms=40, gpu=0.97, moving=False)])
        self.assertEqual(result["gameplay_seconds"], 60)
        self.assertEqual(self.found(result)["graphics"], "high")

    def test_time_before_the_recorder_saw_play_is_left_out(self):
        result = self.run_on([Part(40, ms=16, gpu=0.4), Part(40, ms=40, gpu=0.95)], status={"gameplay_at": 45})
        self.assertEqual((result["segments"][0]["label"], result["segments"][0]["to"]), ("menu", 35))

    def test_very_little_play_is_said(self):
        result = self.run_on([Part(12, gpu=0.95)])
        self.assertEqual(self.found(result), {"not-gameplay": "high"})
        self.assertIn("Too little", result["summary"]["headline"])


class Limits(Temp):
    def test_confidence_of_a_busy_graphics_chip(self):
        self.assertEqual(self.found(self.run_on([Part(60, ms=40, gpu=0.93)]))["graphics"], "high")
        self.assertEqual(self.found(self.run_on([Part(25, ms=40, gpu=0.93)]))["graphics"], "medium")
        self.assertEqual(self.found(self.run_on([Part(60, ms=40, gpu=0.87)]))["graphics"], "medium")
        self.assertEqual(self.found(self.run_on([Part(25, ms=40, gpu=0.87)]))["graphics"], "low")
        self.assertEqual(self.found(self.run_on([Part(60, ms=40, gpu=0.80)])), {"no-single-limit": "low"})

    def test_a_saturated_chip_at_a_round_frame_rate_is_not_a_frame_limit(self):
        found = self.found(self.run_on([Part(60, ms=33.3, gpu=0.95, jitter=0.01)]))
        self.assertEqual(found.get("graphics"), "high")
        self.assertNotIn("frame-limit", found)

    def test_frame_limit(self):
        settings = {"system": {"game_settings": {"bUseVSync": "True", "FrameRateLimit": "30.000000"}}}
        result = self.run_on([Part(60, ms=33.3, gpu=0.5, jitter=0.01)], facts=settings)
        self.assertEqual(self.found(result), {"frame-limit": "high"})
        result = self.run_on([Part(60, ms=33.3, gpu=0.5, jitter=0.01)])
        self.assertEqual(self.found(result), {"frame-limit": "medium"})

    def test_processor_is_never_more_than_medium(self):
        self.assertEqual(self.found(self.run_on([Part(90, ms=25, gpu=0.4)])), {"processor": "medium"})
        self.assertEqual(self.found(self.run_on([Part(90, ms=25, gpu=0.7)])), {"processor": "low"})
        self.assertEqual(self.found(self.run_on([Part(25, ms=25, gpu=0.4)])), {"processor": "low"})

    def test_frame_generation_is_only_warned_about_at_low_frame_rates(self):
        slow = self.run_on([Part(60, ms=40, gpu=0.95)])["findings"][0]["action"]
        fast = self.run_on([Part(60, ms=11, gpu=0.95)])["findings"][0]["action"]
        self.assertIn("frame generation off", slow)
        self.assertNotIn("frame generation", fast)


class OtherFindings(Temp):
    def test_memory_needs_paging_to_be_sure(self):
        def memory(free, pages=0, stall=True):
            parts = [Part(40, gpu=0.8, free=free)]
            if stall:
                parts.append(Part(1, gpu=0.8, free=free, extra={"hitch_ms": 900, "pages_in_per_s": pages}))
            return self.found(self.run_on(parts + [Part(10, gpu=0.8, free=free)])).get("memory")

        self.assertEqual(memory(0.8, pages=2000), "high")
        self.assertEqual(memory(0.8), "medium")
        self.assertEqual(memory(1.3), "medium")
        self.assertEqual(memory(1.3, stall=False), "low")
        self.assertIsNone(memory(1.6, pages=2000))

    def test_memory_advice_never_names_windows_or_security_programs(self):
        facts = {"pc_check": {"facts": {"top_memory_programs": ["MsMpEng", "SearchIndexer", "explorer", "chrome"]}}}
        result = self.run_on([Part(60, gpu=0.8, free=0.7)], facts=facts)
        action = next(f["action"] for f in result["findings"] if f["id"] == "memory")
        self.assertIn("chrome", action)
        for name in ("MsMpEng", "SearchIndexer", "explorer"):
            self.assertNotIn(name, action)

    def test_background_advice(self):
        def action(rows):
            result = self.run_on([Part(60, gpu=0.8)], facts={"system": {"background": rows}})
            return next((f["action"] for f in result["findings"] if f["id"] == "background"), None)

        housekeeping = action([["SearchProtocolHost", 8], ["CompatTelRunner", 6], ["taskhostw", 5]])
        self.assertIn("Let it finish", housekeeping)
        self.assertNotIn("Close", housekeeping)
        self.assertIn("Do not turn it off", action([["bdservicehost", 20]]))
        self.assertTrue(action([["SearchIndexer", 20], ["obs64", 9]]).startswith("Close obs64"))
        self.assertIsNone(action([["chrome", 4], ["System", 50]]))

    def test_heat_and_storage(self):
        found = self.found(self.run_on([Part(30, gpu=0.8, extra={"heat_limit_pct": 80}), Part(30, gpu=0.8)]))
        self.assertEqual(found["heat"], "high")
        found = self.found(self.run_on([Part(5, gpu=0.8, extra={"heat_limit_pct": 95}), Part(55, gpu=0.8)]))
        self.assertEqual(found["heat"], "medium")
        busy = Part(6, ms=150, gpu=0.3, memory=0.2, extra={"disk_idle_pct": 5})
        self.assertEqual(self.found(self.run_on([Part(30, gpu=0.8), busy, Part(30, gpu=0.8)]))["storage"], "medium")
        quiet = Part(6, ms=150, gpu=0.3, memory=0.2, extra={"disk_idle_pct": 90})
        self.assertNotIn("storage", self.found(self.run_on([Part(30, gpu=0.8), quiet, Part(30, gpu=0.8)])))

    def test_freezes_without_a_sign_of_loading(self):
        def freezes(count, extra=None):
            parts = []
            for _ in range(count):
                parts += [Part(12, gpu=0.8), Part(1, gpu=0.8, extra={"hitch_ms": 700, **(extra or {})})]
            return self.found(self.run_on(parts + [Part(30, gpu=0.8)])).get("shader-stalls")

        self.assertIsNone(freezes(1))
        self.assertEqual(freezes(2), "low")
        self.assertEqual(freezes(5), "medium")
        self.assertIsNone(freezes(5, {"disk_idle_pct": 3}))  # The drive explains those.
        # Several slow seconds in a row are one freeze, not several.
        self.assertIsNone(self.found(self.run_on([Part(30, gpu=0.8), Part(5, ms=150, gpu=0.8), Part(30, gpu=0.8)]))
                          .get("shader-stalls"))

    def test_a_mod_loader_is_never_proof(self):
        def mods(**facts):
            result = self.run_on([Part(60, gpu=0.8)], facts=facts)
            return next((f for f in result["findings"] if f["id"] == "mod-conflict"), None)

        self.assertIsNone(mods(inventory={"loader": "none"}))
        low = mods(inventory={"loader": "ue4ss", "loader_files": [{"name": "dwmapi.dll"}]})
        self.assertEqual(low["confidence"], "low")
        # The package is sent before anything is moved.
        self.assertLess(low["action"].index("send the zip"), low["action"].index("move dwmapi.dll"))
        crashed = mods(inventory={"loader": "ue4ss"}, crashes={"total": 3, "read": 3, "mod_loader_in_stack": 3,
                                                              "by_day": {"2026-12-01": 3}, "by_kind": {"x": 3}})
        self.assertEqual(crashed["confidence"], "medium")
        ours = {"loader": "ue4ss", "ue4ss_log": {"started": ["PalkitRuntime"]}}
        self.assertIsNone(mods(inventory=ours))

    def test_crashes_are_counted_not_explained(self):
        facts = {"crashes": {"total": 43, "by_day": {"2026-12-01": 40, "2026-12-20": 3},
                             "by_kind": {"graphics device lost": 2, "memory access error": 41}}}
        finding = next(f for f in self.run_on([Part(60, gpu=0.8)], facts=facts)["findings"] if f["id"] == "crashes")
        self.assertIn("43 crash reports, on 2 days", finding["evidence"][0])
        self.assertIn("graphics driver", finding["action"])

    def test_the_game_program_size_reaches_the_report(self):
        facts = {"game_program": {"name": "Palworld-Win64-Shipping.exe", "bytes": 148882944}}
        folder = record(self.dir / "r", [Part(60, gpu=0.8)], facts=facts)
        analysis.write(folder)
        for name in ("report.md", "report.html", "report.json"):
            self.assertIn("148882944", (folder / name).read_text(encoding="utf-8"), name)


class Runtime(Temp):
    def test_module_events_are_lined_up_with_freezes(self):
        parts = []
        for _ in range(3):
            parts += [Part(20, gpu=0.8), Part(1, gpu=0.8, extra={"hitch_ms": 500})]
        events = [{"t": 1000 + at, "ev": "action", "mod": "gc-pacing", "what": "gc"} for at in (20, 41, 62)]
        events += [{"t": 1001, "ev": "module", "mod": "profiler", "state": "on"},
                   {"t": 1001, "ev": "module", "mod": "stream-pacing", "state": "failed", "why": "no such setting"},
                   {"t": 1002, "ev": "cost", "mod": "profiler", "ms_total": 2.5},
                   {"t": 1030, "ev": "cost", "mod": "profiler", "ms_total": 1.0},
                   {"t": 5, "ev": "module", "mod": "old", "state": "failed"}]  # From long before.
        result = self.run_on(parts, events=events, status={"capture_epoch": 1000})
        runtime = result["runtime"]
        self.assertEqual(runtime["failed"], ["stream-pacing"])
        self.assertEqual(runtime["cost_ms"], {"profiler": 3.5})
        self.assertEqual(runtime["freezes_near_action"], {"gc-pacing": 3})
        self.assertTrue(any("gc-pacing" in note for note in result["summary"]["notes"]))
        self.assertEqual(self.found(result)["mod-conflict"], "medium")

    def test_damaged_and_huge_event_files(self):
        good = b'{"t":1,"up":0,"ev":"start"}\n'
        junk = [b"not json\n", b"\xff\xfe\x00\n", b"[1,2]\n", b'{"t":"now","ev":"x"}\n', b'{"t":true,"ev":"x"}\n',
                b'{"t":1e999,"ev":"x"}\n', b'{"ev":"x"}\n', b"[" * 100_000 + b"\n", b"\n"]
        (self.dir / "events.old.jsonl").write_bytes(good + b"".join(junk))
        (self.dir / "events.jsonl").write_bytes(good * 3 + b'{"t":2,"ev":"cut sho')
        events, damaged = modules.read_events(self.dir)
        self.assertEqual(len(events), 4)
        self.assertEqual(damaged, len(junk) - 1)
        (self.dir / "events.jsonl").write_bytes(good * 200_000)  # Far over the 1 MB the mod rotates at.
        self.assertLessEqual(len(modules.read_events(self.dir)[0]), 20_000)
        self.assertEqual(modules.read_events(self.dir / "missing"), ([], 0))


class Damaged(Temp):
    def test_cut_and_garbled_files_give_a_result_or_a_plain_error(self):
        folder = record(self.dir / "a", [Part(40, gpu=0.9)], status={"gameplay_at": "soon", "capture_epoch": []},
                        facts={"system": 5, "inventory": [], "crashes": "many", "pc_check": {"facts": 3}})
        raw = (folder / "frames.csv").read_bytes()
        rng = random.Random(7)
        for attempt in range(60):
            data = bytearray(raw[:rng.randrange(len(raw))] if attempt % 2 else raw)
            for _ in range(rng.randrange(1, 30)):
                data[rng.randrange(len(data) or 1):][:1] = bytes([rng.randrange(256)])
            (folder / "frames.csv").write_bytes(data)
            (folder / "watch.csv").write_bytes(bytes(rng.randrange(256) for _ in range(200)))
            (folder / "counters.csv").write_bytes(b'"(PDH-CSV 4.0)","\\Memory\\Available MBytes"\n' + data[:300])
            try:
                result = analysis.diagnose(analysis.load(folder))
                analysis.to_markdown(result)
                webreport.render(result)
            except captures.CaptureError:
                pass

    def test_no_recording(self):
        with self.assertRaisesRegex(captures.CaptureError, "no recording"):
            analysis.load(self.dir)
        (self.dir / "frames.csv").write_text(HEADER + "\n", encoding="utf-8")
        with self.assertRaises(captures.CaptureError):
            analysis.load(self.dir)


class Html(Temp):
    def test_everything_from_outside_is_escaped_and_nothing_is_loaded(self):
        nasty = '<script src="http://x"></script><img src=x onerror=alert(1)>'
        facts = {"system": {"background": [[nasty, 30]]}, "not_read": [nasty],
                 "inventory": {"loader": "unclear", "loader_files": [{"name": nasty}]}}
        folder = record(self.dir / nasty.replace("/", "_")[:20], [Part(60, gpu=0.9)], facts=facts,
                        status={"started": nasty})
        analysis.write(folder)
        page = (folder / "report.html").read_text(encoding="utf-8")
        self.assertNotIn("<script", page)
        self.assertNotIn("<img", page)
        self.assertNotIn("http://", page.replace("&quot;http://", ""))
        self.assertIn("&lt;img", page)
        self.assertIn("default-src 'none'", page)

    def test_a_long_recording_keeps_the_page_small(self):
        timeline = [{"t": t, "label": "steady", "median": 30, "max": 40 + t % 9, "ram_available_gb": 2.0}
                    for t in range(3600)]
        self.assertLess(len(webreport.frame_chart(timeline) + webreport.memory_chart(timeline)), 400_000)


if __name__ == "__main__":
    unittest.main()
