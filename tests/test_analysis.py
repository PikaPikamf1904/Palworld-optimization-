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
        self.assertLess(low["action"].index("send the zip"), low["action"].index("set the loader aside"))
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
        analysis.write(folder, html=True)
        for name in ("report.md", "report.html", "report.json"):
            self.assertIn("148882944", (folder / name).read_text(encoding="utf-8"), name)


LOW = {f"sg.{name}Quality": "0" for name in ("ViewDistance", "Shadow", "Texture", "Effects", "Foliage")}


def settings(**values):
    return {"system": {"game_settings": {key.replace("_", "."): value for key, value in values.items()}}}


class Misleading(Temp):
    """Recordings that could easily be read wrongly."""

    def limit(self, parts, **named):
        result = self.run_on(parts, **named)
        return result["limit"], self.found(result)

    def test_a_saturated_chip_is_never_a_frame_limit_whatever_is_set(self):
        for ms in (33.3, 25.0, 16.7):
            for gpu in (0.9, 0.99):
                with self.subTest(ms=ms, gpu=gpu):
                    facts = {"system": {"game_settings": {"bUseVSync": "True", "FrameRateLimit": f"{1000 / ms:.0f}"}}}
                    limit, found = self.limit([Part(60, ms=ms, gpu=gpu, jitter=0.01)], facts=facts)
                    self.assertEqual(limit, "graphics")
                    self.assertFalse({"frame-limit", "v-sync"} & set(found), found)

    def test_vsync_alone_is_named_as_vsync(self):
        facts = {"system": {"game_settings": {"bUseVSync": "True", "FrameRateLimit": "0"}}}
        self.assertEqual(self.limit([Part(60, ms=16.7, gpu=0.4, jitter=0.01)], facts=facts),
                         ("frame-limit", {"v-sync": "high"}))

    def test_a_cap_on_an_idle_pc_comes_before_full_memory(self):
        limit, found = self.limit([Part(60, ms=33.3, gpu=0.2, free=0.8, jitter=0.01)],
                                  facts=settings(FrameRateLimit="30"))
        self.assertEqual(limit, "frame-limit")
        self.assertIn("memory", found)

    def test_one_full_core_with_the_processor_mostly_idle(self):
        core = {"cpu_core_max_pct": 98, "cpu_pct": 25}
        limit, found = self.limit([Part(60, ms=25, gpu=0.7, extra=core)])
        self.assertEqual((limit, found), ("processor", {"processor": "medium"}))
        limit, found = self.limit([Part(60, ms=25, gpu=0.8, extra=core)])
        self.assertEqual(limit, "processor")
        result = self.run_on([Part(60, ms=25, gpu=0.8, extra=core)])
        self.assertIn("One processor core", " ".join(result["findings"][0]["evidence"]))
        # A full core does not outweigh a saturated graphics chip.
        self.assertEqual(self.limit([Part(60, ms=25, gpu=0.97, extra=core)])[0], "graphics")

    def test_no_graphics_data_names_no_limit(self):
        self.assertEqual(self.limit([Part(60, ms=25, gpu=None)]), ("unknown", {"not-enough-evidence": "low"}))
        limit, found = self.limit([Part(60, ms=33.3, gpu=None, jitter=0.01)])
        self.assertEqual(limit, "unknown")  # An even 30 FPS alone could be a busy chip.
        limit, found = self.limit([Part(60, ms=33.3, gpu=None, jitter=0.01)], facts=settings(FrameRateLimit="30"))
        self.assertEqual((limit, found), ("frame-limit", {"frame-limit": "medium"}))
        missing = [m["what"] for m in self.run_on([Part(60, ms=25, gpu=None)])["missing"]]
        self.assertIn("Graphics chip times", missing)

    def test_frames_jumping_between_60_and_30_with_vsync(self):
        parts = [Part(5, ms=16.7, gpu=0.6, jitter=0.01), Part(5, ms=33.3, gpu=0.6, jitter=0.01)] * 4
        limit, found = self.limit(parts, facts=settings(bUseVSync="True"))
        self.assertEqual((limit, found.get("v-sync")), ("frame-limit", "medium"))

    def test_a_limit_that_changes_from_place_to_place_is_mixed(self):
        parts = [Part(20, ms=40, gpu=0.97), Part(20, ms=25, gpu=0.4)] * 2
        limit, found = self.limit(parts)
        self.assertEqual((limit, found), ("mixed", {"mixed": "medium"}))

    def test_memory_that_dips_for_a_moment_is_only_low(self):
        parts = [Part(40, gpu=0.95, free=4), Part(2, gpu=0.95, free=0.8), Part(40, gpu=0.95, free=4)]
        _, found = self.limit(parts)
        self.assertEqual((found["memory"], found["graphics"]), ("low", "high"))

    def test_loading_most_of_the_time(self):
        parts = [Part(10, gpu=0.6), Part(30, ms=120, gpu=0.4, memory=0.2), Part(5, gpu=0.6)]
        self.assertEqual(self.limit(parts)[0], "loading")

    def test_title_screen_and_very_short_recordings_name_nothing(self):
        self.assertEqual(self.limit([Part(90, ms=33.3, gpu=0.3, moving=False)])[0], "not-gameplay")
        self.assertEqual(self.limit([Part(5, gpu=0.99)])[0], "not-gameplay")

    def test_counters_that_stop_half_way_are_said(self):
        folder = record(self.dir / "half", [Part(100, gpu=0.95)])
        header = '"(PDH-CSV 4.0)","\\Processor Information(_Total)\\% Processor Utility","\\PhysicalDisk(_Total)\\% Idle Time"'
        (folder / "counters.csv").write_text("\n".join([header] + ['"t","50","90"'] * 40) + "\n", encoding="utf-8")
        result = analysis.diagnose(analysis.load(folder))
        missing = {m["what"]: m["means"] for m in result["missing"]}
        self.assertIn("Processor use for part of the time", missing)
        self.assertIn("Heat limits", missing)
        self.assertEqual(result["limit"], "graphics")

    def test_no_heat_data_and_no_settings_are_said(self):
        missing = [m["what"] for m in self.run_on([Part(60, gpu=0.9)])["missing"]]
        self.assertIn("Heat limits", missing)
        self.assertIn("The game's own settings", missing)

    def test_at_low_quality_the_advice_is_fsr_or_resolution_never_a_profile(self):
        def action(**values):
            facts = {"system": {"game_settings": {**values}}}
            return self.run_on([Part(60, ms=40, gpu=0.97)], facts=facts)["findings"][0]["action"]

        low = action(**LOW, FSRMode="Off", ResolutionSizeX="1920", ResolutionSizeY="1200")
        self.assertIn("already at Low", low)
        self.assertIn("turn on FSR", low)
        self.assertNotIn("apply a profile", low)
        self.assertIn("FSR is already on", action(**LOW, FSRMode="Quality"))
        # The game's own Low preset leaves one group at 1, and it writes a DLSS mode on PCs that cannot use it.
        other = {f"sg.{n}Quality": "0" for n in ("AntiAliasing", "PostProcess", "Reflection", "GlobalIllumination")}
        preset = action(**LOW, **other, **{"sg.ShadingQuality": "1"}, FSRMode="Off", DLSSMode="Performance")
        self.assertIn("already at Low", preset)
        self.assertIn("turn on FSR", preset)
        high = action(**{**LOW, "sg.ShadowQuality": "3"})
        self.assertIn("lower the quality preset", high)
        self.assertNotIn("already at Low", action())

    def test_every_finding_says_what_its_next_step_costs_and_its_rule(self):
        result = self.run_on([Part(60, gpu=0.97, free=0.8)], facts={"system": {"background": [["obs64", 20]]}})
        for finding in result["findings"]:
            self.assertTrue(finding["cost"] and finding["rule"] and finding["alternatives"], finding["id"])
            self.assertNotRegex(" ".join([finding["rule"], *finding["evidence"]]), r"\d+ ?% confiden")


class Stutter(Temp):
    def test_single_hitches_are_counted_and_the_worst_listed(self):
        parts = [Part(20), Part(1, extra={"hitch_ms": 120}), Part(20), Part(1, extra={"hitch_ms": 600}), Part(20)]
        result = self.run_on(parts)
        self.assertEqual(result["stutter"]["count"], 2)
        self.assertEqual([m["ms"] >= 500 for m in result["worst"]], [True, False])
        self.assertEqual(result["stutter"]["kinds"], {"alone": 2})
        self.assertIsNone(result["stutter"]["period_s"])

    def test_the_threshold_can_be_set(self):
        parts = [Part(20), Part(1, extra={"hitch_ms": 120}), Part(20)]
        folder = record(self.dir / "t", parts)
        self.assertEqual(analysis.diagnose(analysis.load(folder), stutter_ms=200)["stutter"]["count"], 0)
        self.assertEqual(analysis.diagnose(analysis.load(folder), stutter_ms=100)["stutter"]["threshold_ms"], 100)

    def test_hitches_on_a_timer_get_their_period(self):
        parts = [Part(29, gpu=0.8), Part(1, gpu=0.8, extra={"hitch_ms": 150})] * 7 + [Part(10, gpu=0.8)]
        result = self.run_on(parts)
        self.assertAlmostEqual(result["stutter"]["period_s"], 30, delta=1)
        self.assertIn("every 30 s", " ".join(result["stutter_text"]))
        self.assertIn("not known", " ".join(result["stutter_text"]))

    def test_hitches_while_the_game_loads_are_streaming_and_no_cause_is_claimed(self):
        parts = []
        for _ in range(7):
            parts += [Part(8, gpu=0.8), Part(1, gpu=0.8, memory=0.07, extra={"hitch_ms": 120})]
        result = self.run_on(parts + [Part(10, gpu=0.8)])
        self.assertEqual(self.found(result).get("streaming"), "medium")
        finding = next(f for f in result["findings"] if f["id"] == "streaming")
        self.assertIn("does not show", " ".join(finding["evidence"]))

    def test_uneven_pacing_is_said(self):
        parts = []
        frames = record(self.dir / "p", [Part(40, gpu=0.8)])
        lines = [HEADER]
        at = 0.0
        for n in range(2000):
            ms = 12.0 if n % 2 else 30.0
            lines.append(f"g.exe,10,0x1,{at:.3f},{ms},{ms * .8}")
            at += ms
        (frames / "frames.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = analysis.diagnose(analysis.load(frames))
        self.assertGreater(result["stutter"]["pacing"], 0.25)
        self.assertIn("bad pacing", " ".join(result["stutter_text"]))

    def test_mod_actions_are_lined_up_with_the_clock_offset_and_chance(self):
        parts = []
        for _ in range(4):
            parts += [Part(20, gpu=0.8), Part(1, gpu=0.8, extra={"hitch_ms": 300})]
        events = [{"t": 1000 + at, "ev": "action", "mod": "gc-pacing", "what": "gc"} for at in (20, 41, 62, 83)]
        events.append({"t": 1010, "ev": "module", "mod": "stream-pacing", "state": "off"})
        result = self.run_on(parts, events=events, status={"capture_epoch": 1000})
        stutter = result["stutter"]
        self.assertEqual(stutter["near_mod"], {"gc-pacing": 4})
        self.assertLess(stutter["by_chance"]["gc-pacing"], 1.5)
        text = " ".join(result["stutter_text"])
        self.assertIn("Being close in time does not show a cause", text)
        self.assertIn({"t": 10, "module": "stream-pacing", "what": "switched off"}, result["events"])
        self.assertIn("runtime mod: gc-pacing gc", result["worst"][0]["nearby"])

    def test_frequent_mod_actions_are_not_blamed(self):
        parts = []
        for _ in range(3):
            parts += [Part(20, gpu=0.8), Part(1, gpu=0.8, extra={"hitch_ms": 300})]
        events = [{"t": 1000 + at, "ev": "action", "mod": "chatty", "what": "x"} for at in range(0, 70, 2)]
        result = self.run_on(parts, events=events, status={"capture_epoch": 1000})
        self.assertNotIn("chatty", " ".join(result["stutter_text"]))

    def test_a_menu_has_no_hitches(self):
        result = self.run_on([Part(30, moving=False, gpu=0.2, extra={"hitch_ms": 900})])
        self.assertEqual(result["stutter"]["count"], 0)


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
        folder = record(self.dir / "r", [Part(60, gpu=0.9)], facts=facts, status={"started": nasty})
        analysis.write(folder, html=True)
        page = (folder / "report.html").read_text(encoding="utf-8")
        # The page has its own script and a data block, and nothing from outside becomes either.
        self.assertEqual(page.count("<script"), 2)
        self.assertNotIn("<img", page)
        self.assertNotIn("http://", page.replace("&quot;http://", ""))
        self.assertIn("&lt;img", page)
        self.assertIn("default-src 'none'", page)
        self.assertNotIn("unsafe", page[:page.index("<style>")])

    def test_a_long_recording_keeps_the_page_small(self):
        timeline = [{"t": t, "label": "steady", "median": 30, "max": 40 + t % 9, "ram_available_gb": 2.0}
                    for t in range(3600)]
        self.assertLess(len(webreport.frame_chart(timeline) + webreport.memory_chart(timeline)), 400_000)


if __name__ == "__main__":
    unittest.main()
