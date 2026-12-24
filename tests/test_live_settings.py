"""The live-settings module: under plain Lua with a stand-in for the game, and against config/settings.json."""

import json
import re
import unittest

import test_runtime_mod as runtime  # Not its class by name: unittest would run those tests twice.
from palkit import live, modules, profiles

SOURCE = (runtime.MOD / "Scripts" / "modules" / "live-settings.lua").read_text(encoding="utf-8")
ROWS = re.findall(r'\{ "([a-z-]+)", "([\w.]+)", (-?[\d.]+), (-?[\d.]+) \}', SOURCE)


class AgreeTest(unittest.TestCase):
    def test_names_and_limits_come_from_the_settings_file(self):
        known = {item["id"]: item for item in profiles.load_config(custom=False)["settings"]}
        self.assertGreater(len(ROWS), 15)
        for name, cvar, low, high in ROWS:
            item = known[name]
            self.assertEqual((cvar, float(low), float(high), item["when"]), (item["cvar"], item["min"], item["max"], "live"))
            self.assertIn("preset", item)  # The game's own menu changes it while playing.

    def test_every_step_of_the_tuner_is_an_option_of_the_module(self):
        module = next(m for m in modules.catalog()["modules"] if m["id"] == live.MODULE)
        self.assertEqual(set(module["options"]) - {"set-at"}, {name for name, *_ in ROWS})
        config = profiles.load_config(custom=False)
        epic = {item["preset"]["key"]: "3" for item in config["settings"] if "preset" in item}
        candidates = profiles.resolve(config, "potato")
        for step in live.live_steps(candidates, epic):
            for value in step.values:
                modules.check_option(module, step.id, str(value))


@unittest.skipUnless(runtime.LUA, "Lua 5.4 is not installed")
class ModuleTest(unittest.TestCase):
    play, states, of = runtime.Runtime.play, staticmethod(runtime.Runtime.states), staticmethod(runtime.Runtime.of)

    def test_sets_changes_and_gives_back(self):
        scenario = 'game.cvars["r.BloomQuality"] = 5.0 game.cvars["r.VolumetricFog"] = 1.0\n' + runtime.settings("live-settings=on") + r"""
local function now() return game.cvars["r.BloomQuality"] .. " " .. game.cvars["r.VolumetricFog"] end
game.start()
game.run(60) game.result("before", now())
game.settings("format=1\nlive-settings=on\nlive-settings.bloom=4\nlive-settings.volumetric-fog=0\n")
game.run(20) game.result("both", now())
game.settings("format=1\nlive-settings=on\nlive-settings.volumetric-fog=0\n")
game.run(20) game.result("one", now())
game.settings("format=1\nlive-settings=on\n")
game.run(20) game.result("none", now())
game.settings("format=1\nlive-settings=on\nlive-settings.bloom=0\n")
game.run(20) game.result("again", now())
game.settings("format=1\n")
game.run(20) game.result("off", now())
"""
        events, results, _ = self.play(scenario)
        self.assertEqual(results, {"before": "5.0 1.0", "both": "4.0 0.0", "one": "5.0 0.0", "none": "5.0 1.0",
                                   "again": "0.0 1.0", "off": "5.0 1.0"})
        self.assertEqual(self.states(events, "live-settings"), ["on", "off"])  # Never restarted in between.
        self.assertEqual(len(self.of(events, "action", "live-settings")), 5)

    def test_old_values_of_palkit_are_given_back_and_ones_by_hand_stay(self):
        scenario = 'game.cvars["r.BloomQuality"] = 5.0 local function at(s) return string.format("%d", os.time() + s) end\n' + r"""
local function try(name, line)
    game.settings("format=1\nlive-settings=on\nlive-settings.bloom=0\n" .. line) game.run(20)
    game.result(name, tostring(game.cvars["r.BloomQuality"]))
end
game.settings("format=1\nlive-settings=on\n") game.start() game.run(60)
try("fresh", "live-settings.set-at=" .. at(-5) .. "\n")
try("old", "live-settings.set-at=" .. at(-600) .. "\n")
try("again", "live-settings.set-at=" .. at(0) .. "\n")
try("clock-jumped", "live-settings.set-at=" .. at(9999) .. "\n")
try("hand", "")
"""
        _, results, _ = self.play(scenario)
        self.assertEqual(results, {"fresh": "0.0", "old": "5.0", "again": "0.0", "clock-jumped": "5.0", "hand": "0.0"})

    def test_a_value_out_of_range_never_reaches_the_game(self):
        scenario = 'game.cvars["r.BloomQuality"] = 5.0\n' + runtime.settings("live-settings=on", "live-settings.bloom=99") + r"""
game.start() game.run(60) game.result("bloom", tostring(game.cvars["r.BloomQuality"]))"""
        events, results, _ = self.play(scenario)
        self.assertEqual(results["bloom"], "5.0")
        self.assertTrue(json.dumps(self.of(events, "setting")).count("bloom"))


if __name__ == "__main__":
    unittest.main()
