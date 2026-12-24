"""AutoTune from recording to undo, on a made-up game folder. Nothing here was measured in the game."""

import json
from pathlib import Path
from unittest import mock

from palkit import autotune, history, profiles, recorder, system, tuner
from test_palkit import Temp

LOW = {"ResolutionSizeX": "1920", "ResolutionSizeY": "1200", "FrameRateLimit": "0.000000", "bUseVSync": "False",
       "FSRMode": "Off", "DLSSMode": "Off", "sg.ShadowQuality": "0", "sg.EffectsQuality": "0", "sg.PostProcessQuality": "0",
       "sg.TextureQuality": "0", "sg.FoliageQuality": "0", "sg.ViewDistanceQuality": "0", "sg.AntiAliasingQuality": "0",
       "sg.GlobalIlluminationQuality": "0", "sg.ReflectionQuality": "0"}
EPIC = {k: "3" if k.startswith("sg.") else v for k, v in LOW.items()}
OWN = "[Core.System]\nPaths=../a\n\n[ConsoleVariables]\nr.BloomQuality=2\n"


class Kit(Temp):
    """A game folder with its settings, and recordings that carry the fingerprint of those settings."""

    def setUp(self):
        super().setUp()
        self.config = self.dir / "config"
        self.config.mkdir()
        self.clock, self.count = 0, 0
        for target, name, value in ((profiles, "USER", self.dir / "my-settings"), (recorder, "RESULTS", self.dir / "results")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.running = False
        for name, value in (("config_dir", lambda *_: self.config), ("game_running", lambda: self.running)):
            patch = mock.patch.object(system, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(system, "_hardware", {"gpu": ["Intel(R) Iris(R) Xe Graphics"], "ram_gb": 15.7})
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(autotune, "_time", self.time)
        patch.start()
        self.addCleanup(patch.stop)
        self.engine(OWN)
        self.game(LOW)

    def time(self):
        self.clock += 1
        return f"2026-12-24T{self.clock // 60:02}:{self.clock % 60:02}:00"

    def engine(self, text):
        self.write("config/Engine.ini", text)

    def game(self, values):
        self.write("config/GameUserSettings.ini", "[/Script/Pal.PalGameLocalSettings]\n" +
                   "".join(f"{k}={v}\n" for k, v in values.items()))

    def record(self, fps, limit="graphics", steady=500, **metrics):
        """A finished recording made with the settings as they are now."""
        self.count += 1
        facts = {"system": {"hardware": {"cpu": "c", "gpu": ["Intel(R) Iris(R) Xe Graphics"], "ram_gb": 15.7}, "game_build_id": "1",
                            "engine_ini_sha": system.ini_fingerprint(self.config / "Engine.ini"),
                            "game_settings": system.game_settings(self.config / "GameUserSettings.ini")}}
        when = self.time()
        folder = f"diagnose-20261224-{self.count:06}"
        numbers = {"avg_fps": fps, "median_fps": fps, "low_1pct_fps": fps * 0.7, "p95_ms": 1150 / fps, "p99_ms": 1400 / fps,
                   "hitches_per_min": 4.0, "launch_s": None, "gpu_busy_pct": 97, "game_ram_max_gb": 9.0, **metrics}
        made = {"format": history.FORMAT, "id": folder, "when": when, "scenario": "", "limit": limit, "confidence": "high",
                "play_s": steady + 20, "steady_s": steady, "metrics": numbers, "blocks_ms": [1000 / fps] * 20, "ended": "time",
                "context": history.context(facts, {"palkit": "0.5.0"})}
        self.write(f"results/{folder}/status.json", json.dumps({"state": "finished", "started": when}))
        self.write(f"results/{folder}/report.json", json.dumps({"record": made, "summary": {"headline": "x"}}))

    def ini(self):
        return (self.config / "Engine.ini").read_text()


class FlowTest(Kit):
    def test_no_recording_asks_for_one(self):
        plan = autotune.propose(30)
        self.assertEqual((plan["state"], plan["steps"]), ("needs-baseline", []))
        self.assertIn("Diagnose my game", plan["next"])
        with self.assertRaises(autotune.TuneError):
            autotune.apply_plan(plan["id"])

    def test_whole_way_on_a_pc_at_low(self):
        """The laptop's case: everything at Low, upscaling off. The menu step comes first and little else is left."""
        for fps in (25, 25.4, 24.8, 25.2):
            self.record(fps)
        plan = autotune.propose(30)
        self.assertEqual((plan["state"], plan["limit"], plan["baseline_runs"]), ("proposed", "graphics", 4))
        self.assertEqual(plan["steps"][0]["id"], "upscaling")
        self.assertNotIn("foliage-density", [s["id"] for s in plan["steps"]])  # Low already has fewer plants.
        self.assertEqual(self.ini(), OWN)  # A plan changes nothing.
        plan = autotune.apply_plan(plan["id"])
        self.assertIn("r.ContactShadows=0", self.ini())
        self.assertIn("Turn on FSR", plan["next"])
        self.game({**LOW, "FSRMode": "Quality"})
        self.assertTrue(autotune.overview()["tuning"]["steps"][0]["done"])
        self.assertEqual(autotune.evaluate()["verdict"], "cannot-tell")  # Nothing recorded since.
        for fps in (31, 31.3, 30.8, 31.4):
            self.record(fps)
        found = autotune.evaluate()
        self.assertEqual((found["verdict"], found["sure"], found["advice"]), ("better", "tested", "keep"))
        self.assertTrue(found["target_met"])
        kept = autotune.keep()
        self.assertIn(kept["profile"], profiles.load_config()["profiles"])
        self.assertIn("r.ContactShadows=0", self.ini())
        autotune.restore()
        self.assertEqual(self.ini(), OWN)

    def test_worse_is_undone_byte_for_byte_and_the_menu_is_named(self):
        for fps in (30, 30.2, 29.8, 30.1):
            self.record(fps)
        plan = autotune.apply_plan(autotune.propose(40)["id"])
        self.game({**LOW, "FSRMode": "Balanced"})
        for fps in (24, 24.2, 23.8, 24.1):
            self.record(fps)
        found = autotune.evaluate()
        self.assertEqual((found["verdict"], found["advice"]), ("worse", "undo"))
        self.assertTrue(found["suspects"])
        done = autotune.undo()
        self.assertEqual(self.ini(), OWN)
        self.assertEqual(done["kept"], [])
        self.assertIn("FSRMode Off", done["menu"][0])
        self.assertIsNotNone(plan)
        self.assertEqual(autotune.overview()["tuning"]["state"], "undone")

    def test_undo_returns_to_the_profile_that_was_there_before(self):
        self.game(EPIC)
        autotune.apply_profile("balanced")
        before = self.ini()
        self.record(40)
        autotune.apply_plan(autotune.propose(60, "maximum")["id"])
        self.assertNotEqual(self.ini(), before)
        self.assertIn("r.Shadow.MaxResolution=512", self.ini())
        autotune.undo()
        self.assertEqual(sorted(self.ini().splitlines()), sorted(before.splitlines()))
        autotune.restore()
        self.assertEqual(self.ini(), OWN)

    def test_values_the_user_set_are_never_proposed_or_touched(self):
        self.game(EPIC)
        self.record(40)
        plan = autotune.propose(60, "maximum")
        self.assertNotIn("bloom", [s["id"] for s in plan["steps"]])
        self.assertTrue(any("yourself" in text for text in plan["explain"]))
        result = autotune.apply_profile("potato")
        self.assertIn("bloom", [s["id"] for s in result["skipped"]])
        self.assertIn("r.BloomQuality=2", self.ini())

    def test_a_line_changed_by_hand_stays(self):
        self.game(EPIC)
        self.record(40)
        autotune.apply_plan(autotune.propose(60)["id"])
        self.engine(self.ini().replace("r.MotionBlurQuality=0", "r.MotionBlurQuality=1"))
        self.assertEqual(autotune.undo()["kept"], ["r.MotionBlurQuality"])
        self.assertIn("r.MotionBlurQuality=1", self.ini())
        self.assertIn("r.BloomQuality=2", self.ini())

    def test_game_running_or_changed_settings_stop_it(self):
        self.record(25)
        plan = autotune.propose(30)
        self.running = True
        for call in (lambda: autotune.apply_plan(plan["id"]), lambda: autotune.apply_profile("balanced"), autotune.restore):
            with self.assertRaisesRegex(autotune.TuneError, "Close Palworld"):
                call()
        self.running = False
        self.game({**LOW, "sg.ShadowQuality": "2"})
        with self.assertRaisesRegex(autotune.TuneError, "changed"):
            autotune.apply_plan(plan["id"])
        self.assertEqual(self.ini(), OWN)
        self.assertEqual(autotune.propose(30)["state"], "needs-baseline")

    def test_the_games_own_number_format_is_no_change(self):
        self.record(25)
        plan = autotune.apply_plan(autotune.propose(30)["id"])
        self.engine(self.ini().replace("ExtraTime=5.0", "ExtraTime=5.000000"))
        self.record(26)
        self.engine(self.ini().replace("ExtraTime=5.000000", "ExtraTime=5"))
        self.assertEqual(autotune.evaluate()["runs"], [1, 1])
        self.assertTrue(plan)

    def test_only_one_tuning_at_a_time(self):
        self.record(25)
        first = autotune.propose(30)
        second = autotune.propose(40)
        with self.assertRaises(autotune.TuneError):
            autotune.apply_plan(first["id"])
        autotune.apply_plan(second["id"])
        for call in (lambda: autotune.propose(30), lambda: autotune.apply_profile("potato"), lambda: autotune.apply_plan(second["id"])):
            with self.assertRaises(autotune.TuneError):
                call()

    def test_a_failed_write_leaves_the_plan_open_and_the_file_alone(self):
        self.record(25)
        plan = autotune.propose(30)
        with mock.patch.object(profiles, "apply", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            autotune.apply_plan(plan["id"])
        self.assertEqual(autotune.overview()["tuning"]["state"], "proposed")
        self.assertEqual(self.ini(), OWN)
        self.assertEqual(autotune.apply_plan(plan["id"])["state"], "applied")

    def test_processor_limit_and_reached_target_do_not_cost_picture(self):
        self.game(EPIC)
        self.record(25, "processor")
        config = {item["id"]: item for item in profiles.load_config()["settings"]}
        steps = [s for s in autotune.propose(30, "maximum")["steps"] if s["kind"] == "setting"]
        self.assertTrue(steps)
        self.assertTrue(all("processor" in config[s["id"]]["helps"] for s in steps))
        self.engine(OWN + "r.X=1\n")
        self.record(65)
        plan = autotune.propose(60)
        self.assertEqual(plan["steps"], [])
        self.assertIn("already meets", plan["headline"])

    def test_every_target_priority_and_limit_gives_a_plan(self):
        for index, limit in enumerate(("graphics", "processor", "memory", "heat", "storage", "frame-limit", "background", "loading",
                                       "mod-conflict", "mixed", "unknown")):
            self.engine(OWN + f"r.X={index}\n")
            self.record(33, limit)
            for target in (*tuner.TARGETS, 57.5):
                for priority in tuner.PRIORITIES:
                    for floor in (None, 0, 3):
                        plan = autotune.propose(target, priority, floor)
                        self.assertTrue(plan["headline"] and plan["next"])
                        json.dumps(plan)
                        cost = tuner.allowed_cost(priority, floor)
                        self.assertTrue(all(s["cost"] <= cost for s in plan["steps"]), (limit, target, priority, floor))

    def test_every_way_a_plan_can_be_damaged_is_explained(self):
        for fps in (25, 25.4, 24.8, 25.2):
            self.record(fps)
        autotune.apply_plan(autotune.propose(30)["id"])
        path = profiles.USER / "tuning.json"
        good = json.loads(path.read_text())
        steps, records = good["plan"]["steps"], good["plan"]["baseline"]
        broken = [{**good["plan"], key: value} for key, value in (
            ("priority", None), ("target_fps", None), ("target_fps", True), ("target_fps", 1e9), ("applied_at", 5),
            ("evaluation", "x"), ("limit", 1.5), ("steps", [None]), ("steps", [{**steps[0], "cost": "1"}]),
            ("steps", [{**steps[-1], "value": "0; quit"}]), ("baseline", [{**records[0], "metrics": {"p95_ms": "9"}}]))]
        broken += [{k: v for k, v in good["plan"].items() if k != gone} for gone in autotune.PLAN]
        for plan in broken:
            path.write_text(json.dumps({**good, "plan": plan}))
            for call in (autotune.overview, autotune.evaluate, autotune.keep, autotune.undo):
                try:
                    call()
                except autotune.TuneError as error:
                    self.assertIn("is damaged", str(error))
                else:
                    self.assertIs(call, autotune.overview)  # It shows the rest and names the problem.

    def test_a_value_outside_the_limits_is_never_written(self):
        self.record(25)
        plan = autotune.propose(30)
        path = profiles.USER / "tuning.json"
        data = json.loads(path.read_text())
        next(s for s in data["plan"]["steps"] if s["kind"] == "setting")["value"] = 999999
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(profiles.ProfileError, "between"):
            autotune.apply_plan(plan["id"])
        self.assertEqual(self.ini(), OWN)

    def test_damaged_state_is_explained_and_does_not_block_restore(self):
        autotune.apply_profile("vanilla-plus")
        for text in ("", "[]", "{}", '{"format": 1, "choice": null, "past": [], "plan": {"state": 5}}'):
            self.write("my-settings/tuning.json", text)
            self.assertIn("damaged", autotune.overview()["problem"])
            with self.assertRaisesRegex(autotune.TuneError, "damaged"):
                autotune.propose(30)
        autotune.restore()
        self.assertEqual(self.ini(), OWN)

    def test_missing_game(self):
        with mock.patch.object(system, "config_dir", lambda *_: None):
            self.assertEqual(autotune.overview()["applied"], {"profile": "", "settings": {}})
            for call in (lambda: autotune.propose(30), autotune.restore, lambda: autotune.apply_profile("potato")):
                with self.assertRaisesRegex(autotune.TuneError, "not found"):
                    call()


class ProfilesTest(Kit):
    def test_overview_is_plain_data_and_names_what_is_applied(self):
        self.game(EPIC)
        for name in ("vanilla-plus", "balanced", "performance", "potato"):
            autotune.apply_profile(name)
            shown = autotune.overview()
            json.dumps(shown)
            self.assertEqual(shown["applied"]["profile"], name)
        self.assertEqual(shown["hardware"]["kind"], "integrated")
        self.assertEqual(shown["recommended"]["profile"], "potato")

    def test_no_profile_ever_makes_a_menu_level_more_expensive(self):
        config = profiles.load_config()
        for level in range(5):
            game = {**LOW, **{k: str(level) for k in LOW if k.startswith("sg.")}}
            for name in config["profiles"]:
                use, skipped = profiles.fitting(profiles.resolve(config, name), game)
                self.assertEqual(len(use) + len(skipped), len(config["profiles"][name]["settings"]))
                for item in use:
                    now = profiles.preset_value(item, game)
                    if now is not None:
                        values = item["preset"]["values"]
                        self.assertTrue(item["value"] < now if values[-1] >= values[0] else item["value"] > now, (level, item["id"]))

    def test_old_names_still_work(self):
        config = profiles.load_config()
        self.assertEqual(profiles.resolve(config, "low-end"), profiles.resolve(config, "potato"))
        self.assertEqual(profiles.resolve(config, "experiment-textures"), profiles.resolve(config, "experimental"))
        self.assertEqual(autotune.apply_profile("low-end")["profile"], "potato")

    def test_own_profiles_round_trip(self):
        self.game(EPIC)
        name = autotune.save_custom(None, "Evening play!", {"motion-blur": 0, "shadow-distance": 0.8})
        self.assertEqual(name, "my-evening-play")
        text = autotune.export_custom(name)
        autotune.delete_custom(name)
        self.assertNotIn(name, profiles.load_config()["profiles"])
        self.assertEqual(autotune.import_custom(text), name)
        autotune.apply_profile(name)
        self.assertEqual(autotune.overview()["applied"]["profile"], name)

    def test_import_checks_everything(self):
        good = {"palkit-profile": 1, "title": "x", "values": {"motion-blur": 0}}
        for bad in ("", "[]", "{", "null", "[" * 100000, json.dumps({**good, "values": {}}), json.dumps({**good, "title": 5}),
                    json.dumps({**good, "values": {"motion-blur": 99}}), json.dumps({**good, "values": {"r.Evil": 1}}),
                    json.dumps({**good, "values": {"motion-blur": True}}), json.dumps({**good, "values": {"motion-blur": "0\nx=1"}}),
                    json.dumps({**good, "palkit-profile": 2}), '{"palkit-profile":1,"title":"x","values":{"motion-blur":NaN}}'):
            with self.assertRaises(profiles.ProfileError, msg=bad[:60]):
                autotune.import_custom(bad)
        self.assertFalse(Path(self.dir / "my-settings" / "profiles.json").exists())

    def test_damaged_own_profiles_do_not_block_the_shipped_ones(self):
        self.write("my-settings/profiles.json", "{")
        self.assertIn("potato", profiles.load_config()["profiles"])
        with self.assertRaisesRegex(profiles.ProfileError, "damaged"):
            autotune.save_custom(None, "x", {"motion-blur": 0})
        self.assertEqual((self.dir / "my-settings" / "profiles.json").read_text(), "{")


del Kit, Temp
