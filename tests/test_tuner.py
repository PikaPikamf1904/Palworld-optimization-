"""The tuning decisions. Every trace here is synthetic: a made-up PC, not a measurement of the game."""

import random
import unittest

from palkit import hardware, regress, tuner
from palkit.tuner import Controller, Step, Window

STEPS = [Step("clouds", "Clouds", [1, 0], 3, ["graphics"]), Step("fog", "Fog", [1, 0], 2, ["graphics"]),
         Step("blur", "Blur", [4, 0], 0, ["graphics"]), Step("shadows", "Shadows", [1.0, 0.8, 0.6], 1, ["graphics", "processor"]),
         Step("textures", "Textures", [2, 1], 1, ["memory"])]
# How much of a frame each step saves on the made-up PC. Blur saves nothing.
SAVES = {"clouds": 0.10, "fog": 0.12, "blur": 0.0, "shadows": 0.08}


def window(ms, p95=None, busy=97, cap=None, state="play", **more):
    return Window(20, int(20000 / ms), ms, p95 or ms * 1.15, p95 or ms * 1.3, busy, cap, state, more.pop("memory", "normal"),
                  **more)


class FakePC:
    """Frame time follows the settings, plus noise and what the scene costs at each moment."""

    def __init__(self, controller, scene, seed=1, busy=97, saves=SAVES, **more):
        self.controller, self.scene, self.noise, self.busy, self.more = controller, scene, random.Random(seed), busy, more
        self.saves, self.log = saves, []

    def frame_ms(self, now):
        ms = self.scene(now)
        for step in self.controller.steps:
            ms *= (1 - self.saves.get(step.id, 0)) ** self.controller.level[step.id]
        return ms

    def run(self, seconds, every=5):
        history = []
        for now in range(0, seconds, every):
            history.append(self.frame_ms(now) * self.noise.gauss(1, 0.01))
            recent = history[-4:]  # The window covers 20 s, so it lags behind a change as the real one does.
            decision = self.controller.consider(now, window(sum(recent) / len(recent), busy=self.busy, **self.more))
            if decision.kind not in ("hold", "report", "off"):
                self.log.append((now, decision.kind, decision.step, decision.value))
        return self.log


class TargetTest(unittest.TestCase):
    def test_budgets(self):
        for fps, ms in ((30, 33.33), (40, 25), (45, 22.22), (60, 16.67), (75, 13.33), (90, 11.11), (120, 8.33)):
            self.assertAlmostEqual(tuner.budget_ms(fps), ms, places=2)

    def test_targets_are_checked(self):
        self.assertEqual([tuner.check_target(v) for v in (0, 30, 57.5, 240)], [0, 30, 57.5, 240])
        for bad in (-1, 5, 241, True, "60", None, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                tuner.check_target(bad)

    def test_the_users_floor_beats_the_priority(self):
        self.assertEqual(tuner.allowed_cost("maximum", 0), 0)
        self.assertEqual(tuner.allowed_cost("maximum"), 3)
        for bad in (("nope", None), ("balanced", 7)):
            with self.assertRaises(ValueError):
                tuner.allowed_cost(*bad)


class LimitTest(unittest.TestCase):
    def limit(self, *args, **more):
        return tuner.limit_of(window(*args, **more))[0]

    def test_a_busy_graphics_chip_is_never_a_frame_limit(self):
        for busy in (85, 92, 99):
            self.assertEqual(self.limit(33.3, busy=busy, cap=30), "graphics")

    def test_each_limit(self):
        self.assertEqual(self.limit(33.3, busy=40, cap=30), "frame-limit")
        self.assertEqual(self.limit(40, busy=45), "processor")
        self.assertEqual(self.limit(40, busy=78), "mixed")
        self.assertEqual(self.limit(40, memory="high"), "memory")
        self.assertEqual(self.limit(40, heat=True), "heat")
        self.assertEqual(self.limit(40, busy=50, background_pct=30), "background")
        self.assertEqual(self.limit(40, busy=None), "unknown")

    def test_no_play_and_too_little_say_nothing(self):
        for state in ("menu", "loading", "unknown"):
            self.assertEqual(self.limit(40, state=state), "not-gameplay")
        self.assertEqual(tuner.limit_of(Window(2, 50, 40, 45, 50, 99, None, "play"))[0], "unknown")


class ControllerTest(unittest.TestCase):
    def test_steady_rates_that_meet_the_target_change_nothing(self):
        for fps in (20, 30, 60, 120):
            target = {20: 0}.get(fps, fps)
            controller = Controller(target, STEPS)
            log = FakePC(controller, lambda _, ms=1000 / fps * 0.99: ms).run(1800)
            self.assertEqual(log, [], fps)

    def test_too_slow_lowers_the_least_visible_first_and_drops_what_does_not_help(self):
        controller = Controller(30, STEPS)
        log = FakePC(controller, lambda _: 38).run(1800)
        self.assertEqual(log[0][1:], ("lower", "blur", 0))
        self.assertEqual(log[1][1:], ("undo", "blur", 4))  # It saved nothing, so the picture gets it back.
        self.assertEqual([k for _, k, s, _ in log if s == "blur"], ["lower", "undo"])  # Never tried again.
        self.assertIn("shadows", controller.values())
        self.assertNotIn("clouds", [s for _, _, s, _ in log])  # Too visible for "balanced".
        self.assertNotIn("textures", [s for _, _, s, _ in log])  # Does not help the graphics chip.

    def test_changes_are_rare_and_few(self):
        controller = Controller(120, STEPS, "maximum")
        log = FakePC(controller, lambda _: 60).run(4 * 3600)
        times = [t for t, kind, _, _ in log if kind in ("lower", "raise")]
        self.assertTrue(all(b - a >= tuner.Rules.pause for a, b in zip(times, times[1:])))
        self.assertLessEqual(len(times), tuner.Rules.most)

    def test_it_never_swings(self):
        """A scene right at the edge of the target, with noise, for three hours."""
        for seed in range(8):
            for edge in (33.0, 34.9, 36.0, 38.0):
                controller = Controller(30, STEPS, "maximum")
                log = FakePC(controller, lambda now, e=edge: e * (1.06 if (now // 400) % 2 else 0.97), seed).run(3 * 3600)
                for step in {s for _, _, s, _ in log}:
                    turns = [k for _, k, s, _ in log if s == step]
                    self.assertLessEqual(turns.count("raise"), len(STEPS), (seed, edge, log))
                self.assertLessEqual(len(log), 2 * tuner.Rules.most, (seed, edge, log))

    def test_quality_comes_back_after_a_heavy_place(self):
        controller = Controller(30, STEPS)
        log = FakePC(controller, lambda now: 38 if now < 900 else 20).run(3600)
        self.assertIn("raise", [kind for _, kind, _, _ in log])
        self.assertEqual(controller.values(), {})

    def test_raised_too_early_is_lowered_once_and_then_left(self):
        controller = Controller(30, STEPS[3:4])
        saves = {"shadows": 0.40}  # Without the setting the place is too slow, with it there is much room.
        log = FakePC(controller, lambda _: 36, saves=saves).run(4 * 3600)
        self.assertEqual([k for _, k, _, _ in log if k in ("raise", "undo")], ["raise", "undo"], log)

    def test_spikes_are_ignored(self):
        controller = Controller(60, STEPS)
        for now in range(0, 1200, 5):
            spike = Window(20, 1200, 16.6, 17.5, 180.0, 95, None, "play", "normal")
            self.assertEqual(controller.consider(now, spike).kind, "hold")

    def test_a_short_slow_stretch_is_ignored(self):
        controller = Controller(30, STEPS)
        log = FakePC(controller, lambda now: 60 if now % 300 < 30 else 28).run(3600)
        self.assertEqual(log, [])

    def test_a_processor_limit_never_costs_graphics_quality(self):
        controller = Controller(30, STEPS, "maximum")
        log = FakePC(controller, lambda _: 45, busy=45).run(1800)
        self.assertEqual({s for _, _, s, _ in log}, {"shadows"})

    def test_what_settings_cannot_solve_is_reported(self):
        for more, limit in (({"heat": True}, "heat"), ({"cap": 20, "busy": 40}, "frame-limit"),
                            ({"background_pct": 40, "busy": 50}, "background")):
            controller = Controller(30, STEPS)
            busy = more.pop("busy", 97)
            for now in range(0, 300, 5):
                last = controller.consider(now, window(50, busy=busy, **more))
            self.assertEqual((last.kind, last.limit), ("report", limit))
            self.assertEqual(controller.values(), {})

    def test_loading_menus_and_missing_data_never_change_anything(self):
        for made in (window(90, state="loading"), window(16, state="menu"), window(90, busy=None),
                     Window(20, 20, 900, 900, 900, 99, None, "play")):
            controller = Controller(60, STEPS)
            for now in range(0, 1200, 5):
                self.assertIn(controller.consider(now, made).kind, ("hold",))

    def test_clocks_start_again_after_a_pause_or_a_jump_back(self):
        controller = Controller(30, STEPS)
        for now in (0, 5, 10, 15, 20, 25, 30, 61, 66, 500, 505, 3, 8, 13):
            self.assertEqual(controller.consider(now, window(50)).kind, "hold")

    def test_memory_pressure_uses_memory_settings(self):
        controller = Controller(30, STEPS)
        log = FakePC(controller, lambda _: 40, memory="high").run(200)
        self.assertEqual(log[0][1:], ("lower", "textures", 1))

    def test_manual_choices_and_floor_are_kept(self):
        controller = Controller(30, STEPS, "maximum", floor=1, pinned=("shadows",))
        self.assertEqual([s.id for s in controller.steps], ["blur", "textures"])
        self.assertEqual(set(controller.left_out), {"clouds", "fog", "shadows"})

    def test_no_target_only_watches(self):
        controller = Controller(0, STEPS)
        self.assertEqual({controller.consider(t, window(90)).kind for t in range(0, 600, 5)}, {"off"})


class PlanTest(unittest.TestCase):
    LOW = {"FSRMode": "Off", "DLSSMode": "Performance", "FrameRateLimit": "30.000000", "ResolutionSizeX": "1920",
           "ResolutionSizeY": "1200", "sg.ShadowQuality": "0", "sg.EffectsQuality": "0", "sg.TextureQuality": "0"}
    SETTINGS = [{"id": "fog", "cvar": "r.F", "value": 0, "goal": "g", "visual_cost": "v", "helps": ["graphics"], "cost": 2},
                {"id": "clouds", "cvar": "r.C", "value": 0, "goal": "g", "visual_cost": "v", "helps": ["graphics"], "cost": 3},
                {"id": "load", "cvar": "s.L", "value": 3, "goal": "g", "visual_cost": "v", "helps": ["hitches"], "cost": 0},
                {"id": "plants", "cvar": "f.D", "value": 0.4, "goal": "g", "visual_cost": "v", "helps": ["processor"], "cost": 2}]

    def ids(self, limit, need, priority="balanced", floor=None, game=None, target=30):
        steps, _ = tuner.plan_steps(limit, need, target, priority, floor, self.SETTINGS, self.LOW if game is None else game)
        return [s["id"] for s in steps]

    def test_graphics_limit_at_low_begins_with_upscaling(self):
        self.assertEqual(self.ids("graphics", 1.2), ["upscaling", "fog"])
        self.assertIn("clouds", self.ids("graphics", 1.2, "maximum"))
        self.assertEqual(self.ids("graphics", 1.2, floor=0), [])

    def test_with_upscaling_on_the_resolution_is_next(self):
        game = {**self.LOW, "FSRMode": "Quality"}
        self.assertEqual(self.ids("graphics", 1.4, game=game)[0], "resolution")
        self.assertNotIn("resolution", self.ids("graphics", 1.05, game=game))

    def test_processor_limit_leaves_graphics_alone(self):
        self.assertEqual(self.ids("processor", 1.5), ["plants"])

    def test_target_met_changes_nothing(self):
        self.assertEqual(self.ids("graphics", 0.9), [])
        self.assertEqual(self.ids("graphics", 0.9, "power", target=60, game={**self.LOW, "FrameRateLimit": "0"}), ["set-limit"])

    def test_a_limit_is_raised_not_worked_around(self):
        self.assertEqual(self.ids("frame-limit", 2.0, target=60), ["raise-limit"])

    def test_nothing_is_proposed_without_a_reason(self):
        for limit in ("unknown", "not-gameplay", "heat", "background", "storage", "mod-conflict"):
            self.assertEqual(self.ids(limit, 2.0, "maximum"), [], limit)

    def test_unknown_menu_is_a_question_not_a_claim(self):
        steps, _ = tuner.plan_steps("graphics", 1.3, 30, "balanced", None, [], {})
        self.assertEqual([(s["id"], s["done"]) for s in steps], [("upscaling", None)])


class HardwareTest(unittest.TestCase):
    def test_kinds(self):
        for gpu, kind in (("Intel(R) Iris(R) Xe Graphics | driver 31.0 of 2024-01-01", "integrated"),
                          ("NVIDIA GeForce RTX 3060", "card"), ("Intel(R) Arc(TM) A770 Graphics", "card"),
                          ("Intel(R) Arc(TM) Graphics", "integrated"), ("AMD Radeon(TM) Graphics", "integrated"),
                          ("AMD Radeon RX 6700 XT", "card"), ("0x8086:0x46a6", "unknown"),
                          ("Microsoft Basic Display Adapter", "unknown"), ("0x1002:0x1435 1.0 GB VRAM", "integrated")):
            self.assertEqual(hardware.kind_of({"gpu": [gpu]})[0], kind, gpu)
        self.assertEqual(hardware.kind_of({"gpu": ["Intel(R) UHD Graphics", "NVIDIA GeForce GTX 1650"]})[0], "card")
        self.assertEqual(hardware.kind_of({"gpu": ["0x1002:0x1 8.0 GB VRAM"], "os": "SteamOS 3.8"})[0], "steam-machine")
        self.assertEqual(hardware.kind_of({"gpu": ["0x1002:0x1 1.0 GB VRAM"], "os": "SteamOS 3.8"})[0], "integrated")
        for empty in ({}, {"gpu": None}, {"gpu": []}, {"gpu": "Intel(R) Iris(R) Xe Graphics"}):
            self.assertIn(hardware.describe(empty)["kind"], hardware.KINDS)

    def test_a_recording_beats_the_kind_of_pc(self):
        def goal(median, p95, limit="graphics"):
            return hardware.target("integrated", {"limit": limit, "metrics": {"median_fps": median, "p95_ms": p95}, "context": {}})
        self.assertFalse(hardware.target("integrated")["measured"])
        self.assertEqual(goal(25.5, 48)["fps"], 30)
        self.assertEqual(goal(11, 120)["fps"], 30)
        self.assertEqual(goal(62, 16.5)["fps"], 75)
        self.assertEqual(goal(130, 8.0)["fps"], 120)
        self.assertIn("limit", goal(30, 33.5, "frame-limit")["why"])


def record(fps, limit="graphics", hitches=5.0, low=None, p99=None, ended="time", **context):
    base = {"hardware": "PC", "resolution": "1920x1200", "settings_sha": "a", "game_build": "1", "palkit": "0.5.0"}
    return {"limit": limit, "ended": ended, "steady_s": 500, "scenario": "", "context": {**base, **context},
            "metrics": {"avg_fps": fps, "low_1pct_fps": low or fps * 0.8, "p95_ms": 1100 / fps, "p99_ms": p99 or 1300 / fps,
                        "hitches_per_min": hitches, "game_ram_max_gb": 9.0, "launch_s": None}}


class RegressTest(unittest.TestCase):
    def verdict(self, before, after, **more):
        found = regress.compare([record(v) for v in before], [record(v) for v in after], **more)
        return found["verdict"], found["sure"], found["advice"]

    def test_enough_runs_can_be_tested(self):
        self.assertEqual(self.verdict([25, 25.5, 24.8, 25.2], [31, 30.5, 30.8, 31.2]), ("better", "tested", "keep"))
        self.assertEqual(self.verdict([31, 30.5, 30.8, 31.2], [25, 25.5, 24.8, 25.2]), ("worse", "tested", "undo"))
        self.assertEqual(self.verdict([25, 27, 24, 26], [25.5, 26.5, 24.2, 26.1])[:2], ("no-difference", "tested"))

    def test_one_noisy_pair_proves_nothing(self):
        self.assertEqual(self.verdict([19], [23]), ("cannot-tell", "none", "repeat"))  # 21% apart
        self.assertEqual(self.verdict([25.5], [19.0]), ("cannot-tell", "none", "repeat"))  # The laptop's own spread.
        self.assertEqual(self.verdict([20], [40])[:2], ("better", "suggested"))
        found = regress.compare([record(25, hitches=2)], [record(25, hitches=30)])  # One pair says nothing about hitches.
        self.assertEqual(found["verdict"], "cannot-tell")

    def test_two_pairs_must_not_overlap(self):
        self.assertEqual(self.verdict([25, 26], [31, 32])[:2], ("better", "suggested"))
        self.assertEqual(self.verdict([22, 31], [28, 33])[0], "cannot-tell")

    def test_mixed_results_are_not_called_better(self):
        found = regress.compare([record(25 + i / 10, hitches=2 + i / 10) for i in range(5)],
                                [record(30 + i / 10, hitches=20 + i / 10) for i in range(5)])
        self.assertEqual((found["verdict"], found["advice"]), ("cannot-tell", "repeat"))

    def test_crashes_since_the_change_advise_undo_without_blame(self):
        found = regress.compare([record(25)] * 4, [record(31), record(31.2, ended="crash"), record(31.1), record(30.9)])
        self.assertEqual(found["advice"], "undo")
        self.assertTrue(any("does not prove" in text for text in found["doubts"]))

    def test_other_differences_are_said_but_not_the_intended_ones(self):
        before, after = record(25), record(26, settings_sha="b", game_build="2")
        texts = " ".join(regress.compare([before], [after], changed=["fog"])["doubts"])
        self.assertIn("updated", texts)
        self.assertNotIn("Engine.ini changed", texts)
        before, after = record(25, upscaling="off"), record(26, upscaling="FSR Quality")
        for changed, said in ((["fog"], True), (["upscaling"], False)):
            texts = " ".join(regress.compare([before], [after], changed=changed)["doubts"])
            self.assertEqual("upscaling" in texts, said, changed)

    def test_nothing_and_holes(self):
        self.assertEqual(regress.compare([], [record(30)])["verdict"], "cannot-tell")
        self.assertEqual(regress.compare([{"metrics": {}}], [{}])["verdict"], "cannot-tell")


if __name__ == "__main__":
    unittest.main()
