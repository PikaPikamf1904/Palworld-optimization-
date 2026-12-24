"""The live watcher, fed with a log that grows as PresentMon's does. All frames are made up."""

import json
import random
import time
from unittest import mock

from palkit import live, profiles, tuner
from palkit.tuner import Step
from test_palkit import Temp

HEADER = "Application,ProcessID,SwapChainAddress,TimeInSeconds,MsBetweenPresents,MsGPUActive\n"
EPIC = {k: "3" for k in ("sg.ShadowQuality", "sg.EffectsQuality", "sg.PostProcessQuality", "sg.FoliageQuality")}


class Game:
    """Writes frames and memory samples second by second and shows both to the watcher."""

    def __init__(self, test, watcher, chain="0x1"):
        self.watcher, self.now, self.noise = watcher, 0.0, random.Random(3)
        self.log = test.write("run/frames.csv", HEADER)
        self.status = {"state": "recording"}
        watcher.begin(self.log.parent, self.status)
        self.chain, self.memory = chain, 8.0

    def play(self, seconds, ms, busy=0.97, moving=0.01, extra=""):
        end = self.now + seconds
        while self.now < end:
            text, start = extra, self.now
            while self.now < start + 2:
                frame = max(1.0, (ms() if callable(ms) else ms) * self.noise.gauss(1, 0.02))
                self.now += frame / 1000
                text += f"Palworld.exe,7,{self.chain},{self.now:.4f},{frame:.4f},{frame * busy:.4f}\n"
            with open(self.log, "a", encoding="utf-8", newline="") as handle:
                handle.write(text)
            self.memory += moving * self.noise.choice((-1, 1))
            self.watcher.look(self.now, {"t": self.now, "game_ram_gb": self.memory})

    def result(self, reason="time limit"):
        self.watcher.close(reason)
        return json.loads((self.log.parent / live.FILE).read_text())


class Applier:
    why_not = ""

    def __init__(self):
        self.calls, self.closed = [], False

    def set(self, values):
        self.calls.append(values)

    def refresh(self):
        pass

    def close(self):
        self.closed = True


class LiveTest(Temp):
    def test_observe_names_the_limit_and_changes_nothing(self):
        game = Game(self, live.Live("observe"))
        game.play(120, 40)
        found = game.result()
        self.assertEqual((found["state"], found["mode"], found["events"]), ("ended", "observe", []))
        self.assertGreater(found["summary"]["limits_pct"]["graphics"], 80)
        self.assertIsNone(found["summary"]["over_budget_pct"])

    def test_recommend_says_once_what_would_help_next_time(self):
        config = profiles.load_config()
        game = Game(self, live.Live("recommend", 30, settings=profiles.resolve(config, "performance"), game=EPIC))
        game.play(240, 40)
        found = game.result()
        self.assertEqual([e["kind"] for e in found["events"]], ["report"])
        self.assertIn("volumetric-fog", [s["id"] for s in found["summary"]["next_start"]])
        self.assertGreater(found["summary"]["over_budget_pct"], 80)
        self.assertEqual(found["summary"]["in_use"], {})

    def test_met_target_recommends_nothing(self):
        config = profiles.load_config()
        game = Game(self, live.Live("recommend", 30, settings=profiles.resolve(config, "performance"), game=EPIC))
        game.play(240, 25)
        found = game.result()
        self.assertEqual((found["events"], found["summary"]["next_start"]), ([], []))

    def test_adapt_without_the_module_falls_back_and_says_so(self):
        watcher = live.Live("adapt", 30, game=EPIC, applier=live.ModApplier(None))
        self.assertEqual((watcher.asked, watcher.mode), ("adapt", "recommend"))
        self.assertIn("not possible here", watcher.note)
        self.assertEqual(watcher.controller.steps, [])

    def test_adapt_changes_keeps_and_gives_back(self):
        settings = [{"id": "fog", "cvar": "r.F", "value": 0, "when": "live", "helps": ["graphics"], "cost": 1,
                     "preset": {"key": "sg.ShadowQuality", "values": [0, 0, 1, 1]}}]
        applier = Applier()
        watcher = live.Live("adapt", 30, settings=settings, game=EPIC, applier=applier)
        game = Game(self, watcher)
        game.play(400, lambda: 30 if applier.calls and applier.calls[-1]["fog"] == 0 else 40)
        found = game.result()
        self.assertEqual(applier.calls, [{"fog": 0}])
        self.assertTrue(applier.closed)
        self.assertEqual([e["kind"] for e in found["events"]], ["lower", "keep"])

    def test_useless_change_is_given_back(self):
        settings = [{"id": "fog", "cvar": "r.F", "value": 0, "when": "live", "helps": ["graphics"], "cost": 1,
                     "preset": {"key": "sg.ShadowQuality", "values": [0, 0, 1, 1]}}]
        applier = Applier()
        Game(self, live.Live("adapt", 30, settings=settings, game=EPIC, applier=applier)).play(400, 40)
        self.assertEqual(applier.calls, [{"fog": 0}, {"fog": None}])

    def test_menu_and_waiting_count_as_neither_play_nor_slow(self):
        game = Game(self, live.Live("recommend", 60))
        game.status["state"] = "waiting for play"
        game.play(120, 40)
        game.status["state"] = "recording"
        game.play(120, 33.3, busy=0.3, moving=0)  # A title screen: memory does not move.
        found = game.result()
        self.assertLess(found["summary"]["play_s"], 45)
        self.assertEqual(found["events"], [])

    def test_other_picture_chains_and_broken_lines_are_ignored(self):
        game = Game(self, live.Live("observe"))
        game.play(60, 40, extra="Palworld.exe,7,0x9,1,5000.0,1\n\0\0,,\nnonsense\nPalworld.exe,7,0x1,1,NaN,1\n")
        window = game.watcher.windows.window(game.now)
        self.assertAlmostEqual(window.median_ms, 40, delta=1.5)
        self.assertEqual(window.state, "play")

    def test_half_lines_are_joined_and_a_new_file_is_noticed(self):
        path = self.write("a.csv", HEADER + "Palworld.exe,7,0x1,0.1,16.6")
        tail = live.Tail()
        self.assertEqual(tail.read(path), [])
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("67,8.0\n")
        self.assertEqual(tail.read(path), [(16.667, 8.0)])
        self.assertEqual(tail.read(path), [])
        self.write("a.csv", HEADER + "P,7,0x1,1,20,5\n")
        self.assertEqual(tail.read(path), [(20.0, 5.0)])
        self.assertEqual(live.Tail().read(self.dir / "none.csv"), [])

    def test_mangohud_log(self):
        path = self.write("m.csv", "os,cpu\nx,y\nfps,frametime,cpu_load,gpu_load,elapsed\n25,40.0,30,96,1000\n")
        self.assertEqual(live.Tail().read(path), [(40.0, 40.0 * 0.96)])

    def test_live_steps_need_a_known_starting_value(self):
        config = profiles.load_config()
        steps = {s.id: s for s in live.live_steps(config["settings"], EPIC)}
        self.assertEqual(steps["shadow-resolution"].values, [1536, 1024, 512])
        self.assertEqual(steps["foliage-density"].values, [1.0, 0.7, 0.6])
        self.assertNotIn("volumetric-clouds", steps)
        self.assertNotIn("gc-interval", steps)
        self.assertEqual(live.live_steps(config["settings"], {}), [])
        for step in steps.values():
            self.assertIsInstance(step, Step)
            self.assertEqual(sorted(step.values), sorted(set(step.values)))

    def test_bad_input_is_refused(self):
        for bad in (("nope", 30), ("recommend", 3)):
            with self.assertRaises(ValueError):
                live.Live(*bad)

    def test_memory_news_reaches_the_module_and_stays_fresh(self):
        sent = []
        with mock.patch.object(live.ModApplier, "_blocked", lambda where, name: ""), \
                mock.patch.object(live.modules, "set_options", lambda where, name, options: sent.append((name, options))):
            news = live.MemoryNews({"folder": self.dir})
            for now, state in ((0, "normal"), (10, "normal"), (44, "normal"), (45, "normal"), (50, "high"), (52, "high")):
                news.tell(now, state)
            news.close()
        self.assertEqual([options["pressure"] for name, options in sent if name == "gc-pacing"],
                         ["normal", "normal", "high", None])

    def test_memory_news_is_silent_without_the_module(self):
        with mock.patch.object(live.modules, "set_options", side_effect=AssertionError("must not be called")):
            news = live.MemoryNews(None)
            news.tell(0, "high")
            news.close()
        self.assertTrue(news.why_not)

    def test_the_ready_observer_without_a_game(self):
        for mode in live.MODES:
            with mock.patch.object(live.autotune.system, "config_dir", lambda *_: None), \
                    mock.patch.object(profiles, "USER", self.dir), \
                    mock.patch.object(live.modules, "target", side_effect=live.modules.ModuleError("none")):
                watcher = live.observer(mode)
            self.assertEqual(watcher.target, 0 if mode == "observe" else 30)
            self.assertEqual(bool(watcher.note), mode == "adapt")

    def test_a_look_is_cheap(self):
        """At 120 FPS the whole watcher must stay far below one percent of one core."""
        watcher = live.Live("recommend", 120)
        game = Game(self, watcher)
        begun = time.process_time()
        game.play(60, 8.3)
        self.assertLess(time.process_time() - begun, 6)
        self.assertLess(1000 * watcher.cost / watcher.looks, 60)

    def test_rules_are_not_changed_by_a_run(self):
        self.assertEqual((tuner.Rules.benefit, tuner.Rules.most), (0.03, 8))
        with mock.patch.object(live.recorder, "newest_mangohud_log", return_value=None):
            watcher = live.Live("observe")
            watcher.begin(self.dir, {"state": "recording"})
            watcher.look(5.0, {})
            watcher.close("cut short")


del Temp
