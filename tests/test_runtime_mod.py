"""The PalkitRuntime UE4SS mod, run under plain Lua with a stand-in for UE4SS and the game.

Simulated: nothing here shows what the real game does. See docs/runtime-mod.md for that.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "PalkitRuntime"
FAKE = ROOT / "tests" / "lua" / "fake_ue4ss.lua"
SERVER_EXE = "PalServer-Win64-Shipping-Cmd.exe"
SERVER_SIZE = 148882944
GC = "gc.TimeBetweenPurgingPendingKillObjects"
ACTORS = "s.LevelStreamingActorsUpdateTimeLimit"
PRIORITY = "s.PriorityAsyncLoadingExtraTime"


def find_lua():
    for name in ("lua5.4", "lua"):
        path = shutil.which(name)
        if path and "Lua 5.4" in subprocess.run([path, "-v"], capture_output=True, text=True).stdout:
            return path
    return None


LUA = find_lua()

# A module that only exists in tests: it changes a variable and then fails where it is told to.
BOOM = """
return {
    id = "zz-boom", kind = "optimization", sides = { server = true }, budget = 1,
    options = { where = { type = "choice", default = "step", choices = { "start", "step", "stop", "interval" } } },
    interval = function(ctx) if ctx.opts.where == "interval" then error("boom at interval") end return 1 end,
    start = function(ctx)
        ctx.set_cvar("s.AsyncLoadingTimeLimit", 9)
        if ctx.opts.where == "start" then error("boom at start") end
    end,
    step = function(ctx) if ctx.opts.where == "step" then ctx.at("testing"); error(function() end) end end,
    stop = function(ctx) if ctx.opts.where == "stop" then error("boom at stop") end end,
}
"""

ON = "format=1\n"


def lua_text(text):
    return "".join("\\%d" % byte for byte in text.encode("utf-8", "surrogateescape"))


def settings(*lines):
    return 'game.settings("%s")\n' % lua_text("\n".join(("format=1",) + lines) + "\n")


@unittest.skipUnless(LUA, "Lua 5.4 is not installed")
class Runtime(unittest.TestCase):
    def play(self, scenario, size=SERVER_SIZE, exe=SERVER_EXE, extra=None, budget=60, patch=None):
        """Runs `scenario` in a fake game folder. Returns (events, results, printed text)."""
        with tempfile.TemporaryDirectory() as temp:
            game = Path(temp)
            folder = game / "Mods" / "PalkitRuntime"
            shutil.copytree(MOD, folder)
            if size is not None:
                with open(game / exe, "wb") as program:
                    program.truncate(size)
            for name, source in (extra or {}).items():
                (folder / "Scripts" / "modules" / (name + ".lua")).write_text(source, encoding="utf-8")
                core = folder / "Scripts" / "core.lua"
                code = core.read_text(encoding="utf-8")
                marker = 'core.MODULES = { "profiler",'
                self.assertIn(marker, code)
                core.write_text(code.replace(marker, 'core.MODULES = { "%s", "profiler",' % name), encoding="utf-8")
            for path, (old, new) in (patch or {}).items():
                file = folder / "Scripts" / path
                code = file.read_text(encoding="utf-8")
                self.assertIn(old, code)
                file.write_text(code.replace(old, new), encoding="utf-8")
            script = game / "scenario.lua"
            script.write_text(scenario, encoding="utf-8")
            done = subprocess.run([LUA, str(FAKE), str(folder / "Scripts"), str(script)],
                                  capture_output=True, text=True, timeout=budget)
            self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr)
            events = []
            for part in ("events.old.jsonl", "events.jsonl"):
                if (folder / part).exists():
                    self.assertLessEqual((folder / part).stat().st_size, 1024 * 1024, part)
                    events += [json.loads(line) for line in (folder / part).read_text("ascii").splitlines()]
        results = {}
        for line in done.stdout.splitlines():
            if line.startswith("RESULT "):
                _, label, value = (line.split(" ", 2) + [""])[:3]
                results[label] = value
        return events, results, done.stdout

    @staticmethod
    def states(events, module):
        return [e["state"] for e in events if e["ev"] == "module" and e["mod"] == module]

    @staticmethod
    def of(events, name, module=None):
        return [e for e in events if e["ev"] == name and (module is None or e.get("mod") == module)]

    # -- the two sides agree ---------------------------------------------------------

    def test_modules_json_agrees_with_the_lua_code(self):
        program = r"""
local folder = arg[1]
local function load(name) return dofile(folder .. "/Scripts/" .. name .. ".lua") end
local function q(v) if type(v) == "string" then return '"' .. v .. '"' end return tostring(v) end
local out = {}
for _, id in ipairs(load("core").MODULES) do
    local def = load("modules/" .. id)
    local sides, options = {}, {}
    for side in pairs(def.sides) do sides[#sides + 1] = q(side) end
    for name, rule in pairs(def.options) do
        local parts = { '"type":' .. q(rule.type), '"default":' .. (rule.default == nil and "null" or q(rule.default)) }
        if rule.min then parts[#parts + 1] = '"min":' .. q(rule.min) end
        if rule.max then parts[#parts + 1] = '"max":' .. q(rule.max) end
        if rule.choices then
            local list = {}
            for _, c in ipairs(rule.choices) do list[#list + 1] = q(c) end
            parts[#parts + 1] = '"choices":[' .. table.concat(list, ",") .. ']'
        end
        options[#options + 1] = q(name) .. ":{" .. table.concat(parts, ",") .. "}"
    end
    out[#out + 1] = '{"id":' .. q(def.id) .. ',"kind":' .. q(def.kind) .. ',"sides":[' .. table.concat(sides, ",") ..
        '],"options":{' .. table.concat(options, ",") .. '}}'
end
local files = {}
for name, size in pairs(load("engine").GAME_FILES) do files[#files + 1] = q(name) .. ":" .. size end
print('{"runtime":' .. q(load("core").RUNTIME) .. ',"format":' .. load("settings").FORMAT ..
      ',"game_files":{' .. table.concat(files, ",") .. '},"modules":[' .. table.concat(out, ",") .. ']}')
"""
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "dump.lua"
            script.write_text(program, encoding="utf-8")
            done = subprocess.run([LUA, str(script), str(MOD)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        lua = json.loads(done.stdout)
        stated = json.loads((MOD / "modules.json").read_text(encoding="utf-8"))
        for key in ("runtime", "format", "game_files"):
            self.assertEqual(lua[key], stated[key], key)
        self.assertEqual([m["id"] for m in lua["modules"]], [m["id"] for m in stated["modules"]])
        for code, entry in zip(lua["modules"], stated["modules"]):
            with self.subTest(module=code["id"]):
                self.assertTrue((MOD / "Scripts" / "modules" / (code["id"] + ".lua")).is_file())
                self.assertEqual(code["kind"], entry["kind"])
                self.assertEqual(sorted(code["sides"]), sorted(entry["sides"]))
                self.assertIs(entry["experimental"], True)
                for key in ("title", "description", "risk", "evidence"):
                    self.assertTrue(entry[key])
                described = {name: {k: v for k, v in rule.items() if k not in ("help", "stamp_of")}
                             for name, rule in entry["options"].items()}
                self.assertEqual(code["options"], described)

    def test_nothing_ships_switched_on(self):
        self.assertFalse((MOD / "enabled.txt").exists())
        self.assertFalse((MOD / "settings.txt").exists())
        events, results, _ = self.play(
            'game.settings(io.open("%s", "rb"):read("a"))\n' % (MOD / "settings.example.txt").as_posix()
            + 'game.start() game.run(200) game.result("commands", #game.commands) '
            + 'game.result("turns", game.turns) game.result("walks", game.walks)')
        self.assertEqual([e["ev"] for e in events if e["ev"] != "cost"], ["start", "stop"])
        self.assertEqual(events[0]["side"], "server")
        self.assertTrue(events[0]["known_game"])
        self.assertEqual((events[0]["game_file"], events[0]["game_size"]), (SERVER_EXE, SERVER_SIZE))
        self.assertEqual(results["commands"], "0")
        self.assertLessEqual(int(results["turns"]), 2, "the game thread is left alone when everything is off")
        self.assertEqual(results["walks"], "1", "only the one search for the game instance")

    def test_no_settings_file_means_everything_off(self):
        events, results, _ = self.play('game.start() game.run(100) game.result("commands", #game.commands)')
        self.assertEqual([e["ev"] for e in events if e["ev"] != "cost"], ["start", "stop"])
        self.assertEqual(results["commands"], "0")

    # -- lifecycle and live switching ------------------------------------------------

    def test_a_module_starts_after_the_world_has_settled_and_can_be_switched_live(self):
        scenario = settings("profiler=on", "profiler.level=normal") + """
game.start()
game.run(20)
game.result("early", game.turns > 0)
game.run(60)
game.settings("format=1\\nprofiler=off\\n")
game.run(20)
local turns = game.turns
game.run(60)
game.result("quiet", game.turns == turns)
game.settings("format=1\\nprofiler=on\\nprofiler.level=low\\n")
game.run(45)
"""
        events, results, _ = self.play(scenario)
        self.assertEqual(self.states(events, "profiler"), ["on", "off", "on"])
        on = self.of(events, "module", "profiler")[0]
        self.assertGreaterEqual(on["up"], 29, "not before the world is 30 seconds old")
        self.assertEqual(results["quiet"], "true", "no game-thread turns once it is off")
        samples = self.of(events, "sample", "profiler")
        normal = [s for s in samples if s["level"] == "normal"]
        self.assertGreaterEqual(len(normal), 4)
        later = normal[-1]
        self.assertAlmostEqual(later["fps_avg"], 60, delta=1)
        self.assertAlmostEqual(later["tick_ms_avg"], 16.67, delta=0.3)
        self.assertEqual((later["players"], later["levels_loaded"], later["streaming_levels"]), (0, 84, 83))
        self.assertEqual((later["gc_interval_s"], later["actor_budget_ms"]), (30, 5))
        self.assertIn("sched_delay_ms_max", later)
        self.assertIn("lua_kb", later)
        self.assertTrue(any(s["level"] == "low" for s in samples))
        self.assertNotIn("levels_loaded", [s for s in samples if s["level"] == "low"][0])
        costs = self.of(events, "cost", "profiler")
        self.assertTrue(costs and all(c["calls"] > 0 and c["ms_total"] >= 0 for c in costs))

    def test_high_level_counts_one_kind_at_a_time_and_reads_tick_intervals(self):
        scenario = settings("profiler=on", "profiler.level=high") + """
game.start()
for _ = 1, 3 do game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") end
game.objects.PalMonsterCharacter = { game.thing({ GetActorTickInterval = function() return 0.2 end }),
                                     game.thing({ GetActorTickInterval = function() return 0.4 end }) }
game.run(260)
"""
        events, _, _ = self.play(scenario)
        counts = [s for s in self.of(events, "sample", "profiler") if "scan_ms" in s]
        self.assertGreaterEqual(len(counts), 6)
        merged = {}
        for sample in counts:
            self.assertEqual(sum(k.startswith("objects_") for k in sample), 1, "one count per turn")
            merged.update(sample)
        self.assertEqual((merged["objects_streaming_sources"], merged["streaming_sources_on"]), (3, 3))
        self.assertAlmostEqual(merged["pal_tick_interval_s"], 0.3)
        self.assertEqual(merged["objects_map_objects"], 0)
        self.assertNotIn("pal_movement_tick_interval_s", merged)

    def test_the_two_threads_take_turns(self):
        scenario = settings("profiler=on") + """
game.start()
game.run(100)
game.stalled = true
game.pass(120)
game.run(60)
game.result("queued", game.queued())
local real_open, writes = io.open, 0
io.open = function(path, mode) writes = writes + 1 return real_open(path, mode) end
game.run(60)
game.result("opened", writes)
io.open = real_open
game.stalled = false
game.run(40)
"""
        events, results, _ = self.play(scenario)
        self.assertEqual(results["queued"], "1", "one turn is asked for and no more")
        self.assertEqual(results["opened"], "0", "no file is touched while the game thread's turn is pending")
        delays = [s.get("sched_delay_ms_max", 0) for s in self.of(events, "sample", "profiler")]
        self.assertGreater(max(delays), 100000, "a stalled game thread shows as waiting time")

    def test_a_turn_that_starts_early_waits_for_the_async_side(self):
        scenario = settings("profiler=on") + """
game.overlap = true
game.start()
game.run(100)
game.result("waited", game.started_after >= 0.02)
game.result("turns", game.turns > 5)
game.overlap = false
game.run(10)
game.result("normal", game.started_after < 0.02)
"""
        events, results, _ = self.play(scenario)
        self.assertEqual((results["waited"], results["turns"], results["normal"]), ("true", "true", "true"))
        self.assertEqual(self.states(events, "profiler"), ["on"])

    def test_script_memory_is_collected_only_by_the_mod_and_stays_small(self):
        scenario = settings("profiler=on", "profiler.level=high", "stream-pacing=on", "stream-pacing.when=always") + """
game.start()
game.player(0)
game.result("automatic", collectgarbage("isrunning"))
game.run(300)
local early = collectgarbage("count")
game.run(3000)
game.result("grew", collectgarbage("count") - early < 200)
"""
        _, results, _ = self.play(scenario, budget=120)
        self.assertEqual((results["automatic"], results["grew"]), ("false", "true"))

    def test_the_loop_is_started_again_even_when_a_turn_goes_wrong(self):
        # Both the turn and the error report that follows it raise.
        line = "function log.push(name, mod, fields)\n"
        broken = line + '        if mod == "core" and name == "module" then error("cannot report") end\n'
        events, results, _ = self.play(
            settings("profiler=on") + """
game.find_returns_nil = true
game.start()
game.run(60)
game.result("looping", game.looping())
local turns = game.turns
game.run(60)
game.result("turns", game.turns > turns)
""", patch={"events.lua": (line, broken)})
        self.assertEqual((results["looping"], results["turns"]), ("true", "true"))

    def test_a_shared_variable_never_changes_type(self):
        # The fake stops the run, as a crash would, if one does. Switch a module on and off often.
        scenario = """
game.start()
for round = 1, 4 do
    game.settings("format=1\\ngc-pacing=on\\ngc-pacing.when=always\\nstream-pacing=on\\nstream-pacing.when=always\\n")
    game.run(45)
    game.settings("format=1\\n")
    game.run(20)
end
game.result("gc", game.cvars["%s"])
""" % GC
        events, results, _ = self.play(scenario)
        self.assertEqual(results["gc"], "30.0")
        self.assertEqual(self.states(events, "gc-pacing"), ["on", "off"] * 4)

    # -- options changed while running -------------------------------------------------

    # A module that writes down what it sees, to show when it is restarted and what its options are.
    SEES = """
return {
    id = "zz-live", kind = "profiler", sides = { server = true }, budget = 1, interval = 2, live_options = true,
    options = { a = { type = "number", min = -5, max = 5 }, ["b-c"] = { type = "choice", choices = { "x", "y" } } },
    start = function(ctx) ctx.emit("sample", { what = "start" }); ctx.state.seen = "" end,
    step = function(ctx)
        local now = tostring(ctx.opts.a) .. " " .. tostring(ctx.opts["b-c"])
        if now ~= ctx.state.seen then ctx.state.seen = now; ctx.emit("sample", { what = now }) end
    end,
    stop = function(ctx) end,
}
"""

    def test_live_options_reach_a_running_module_without_a_restart(self):
        scenario = settings("zz-live=on") + """
game.start()
game.run(60)
game.settings("format=1\\nzz-live=on\\nzz-live.a=-2.5\\n")
game.run(20)
game.settings("format=1\\nzz-live=on\\nzz-live.a=-2.5\\nzz-live.b-c=y\\n")
game.run(20)
game.settings("format=1\\nzz-live=on\\nzz-live.b-c=y\\n")
game.run(20)
game.settings("format=1\\nzz-live=on\\nzz-live.a=99\\n")
game.run(20)
"""
        events, _, _ = self.play(scenario, extra={"zz-live": self.SEES})
        self.assertEqual([e["what"] for e in self.of(events, "sample", "zz-live")],
                         ["start", "nil nil", "-2.5 nil", "-2.5 y", "nil y"])
        # A value out of range still turns the module off, as for every module.
        self.assertEqual(self.states(events, "zz-live"), ["on", "off"])

    def test_a_refused_module_with_live_options_is_reported_once(self):
        refusing = self.SEES.replace('start = function(ctx) ctx.emit',
                                     'start = function(ctx) if ctx.opts.a == nil then return false, "no a" end ctx.emit')
        scenario = settings("zz-live=on") + """
game.start()
game.run(60)
game.settings("format=1\\nzz-live=on\\nzz-live.b-c=x\\n")
game.run(20)
game.settings("format=1\\nzz-live=on\\nzz-live.b-c=y\\n")
game.run(20)
game.settings("format=1\\nzz-live=on\\nzz-live.a=1\\n")
game.run(20)
"""
        events, _, _ = self.play(scenario, extra={"zz-live": refusing})
        self.assertEqual(self.states(events, "zz-live"), ["refused", "on"])

    # -- bad input -------------------------------------------------------------------

    def test_bad_settings_are_reported_and_turn_off_only_their_module(self):
        scenario = settings("profiler=on", "profiler.level=maximum",
                            "gc-pacing=on", "gc-pacing.busy-interval=9999", "gc-pacing.when=always",
                            "far-sources=yes", "no-such-module=on", "what is this", "far-sources.speed=3",
                            "stream-pacing=on  # a comment", "stream-pacing.when=always", "stream-pacing=off") \
            + 'game.start() game.run(60) game.result("commands", table.concat(game.commands, ";"))'
        events, results, _ = self.play(scenario)
        problems = {(e["name"], e["why"]) for e in self.of(events, "setting")}
        names = {name for name, _ in problems}
        for name in ("profiler.level", "gc-pacing.busy-interval", "far-sources", "no-such-module",
                     "what is this", "far-sources.speed", "stream-pacing"):
            self.assertIn(name, names)
        self.assertEqual(self.states(events, "profiler"), [])
        self.assertEqual(self.states(events, "gc-pacing"), [])
        self.assertEqual(self.states(events, "far-sources"), [])
        self.assertEqual(self.states(events, "stream-pacing"), ["on"], "the first line counts")
        self.assertIn(ACTORS + " 3", results["commands"])
        self.assertNotIn(GC, results["commands"])

    def test_a_wrong_format_turns_everything_off_and_back(self):
        scenario = """
game.settings("profiler=on\\n")
game.start()
game.run(60)
game.settings("\\239\\187\\191format=1\\r\\nprofiler=on\\r\\n")
game.run(30)
game.settings("format=2\\nprofiler=on\\n")
game.run(30)
"""
        events, _, _ = self.play(scenario)
        self.assertEqual(self.states(events, "profiler"), ["on", "off"])
        self.assertIn("format", {e["name"] for e in self.of(events, "setting")})

    def test_random_settings_never_raise_and_never_switch_on_by_accident(self):
        program = r"""
local folder = arg[1]
local function load(name) return dofile(folder .. "/Scripts/" .. name .. ".lua") end
local settings = load("settings")
local modules = {}
for _, id in ipairs(load("core").MODULES) do modules[id] = load("modules/" .. id).options end
math.randomseed(20261224)
local words = { "format", "=", "1", "on", "off", "profiler", "level", ".", "#", " ", "\n", "\r", "gc-pacing",
                "busy-interval", "60", "-1", "1e9", "nan", "far-sources", "\0", "\255", "==", "high", "when" }
for case = 1, 4000 do
    local parts = {}
    for i = 1, math.random(0, 40) do
        if math.random() < 0.85 then parts[i] = words[math.random(#words)]
        else parts[i] = string.char(math.random(0, 255)) end
    end
    local text = table.concat(parts)
    if case % 2 == 0 then text = "format=1\n" .. text end
    local ok, result = pcall(settings.parse, text, modules)
    assert(ok, "raised on " .. string.format("%q", text) .. ": " .. tostring(result))
    assert(#result.problems <= 32)
    for id in pairs(result.on) do
        assert(modules[id], "unknown module switched on")
        assert(("\n" .. text:gsub("#[^\n]*", "")):find("\n%s*" .. id:gsub("%-", "%%-") .. "%s*=%s*on"), "on by accident: " .. string.format("%q", text))
    end
    for id, options in pairs(result.options) do
        for name, value in pairs(options) do
            local rule = modules[id][name]
            if rule.type == "number" then assert(value >= rule.min and value <= rule.max)
            else
                local found = false
                for _, c in ipairs(rule.choices) do found = found or c == value end
                assert(found)
            end
        end
    end
end
assert(next(settings.parse(("x"):rep(20000), modules).on) == nil)
print("RESULT ok")
"""
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "fuzz.lua"
            script.write_text(program, encoding="utf-8")
            done = subprocess.run([LUA, str(script), str(MOD)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)

    # -- wrong game, wrong side ------------------------------------------------------

    def test_an_untested_game_size_refuses_optimizations_but_still_profiles(self):
        scenario = settings("profiler=on", "profiler.level=high", "far-sources=on",
                            "gc-pacing=on", "gc-pacing.when=always", "stream-pacing=on", "stream-pacing.when=always") \
            + 'game.start() game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") game.run(120) ' \
            + 'game.result("commands", #game.commands) game.result("sources", game.on_states()) ' \
            + 'game.result("walks", game.walks)'
        for size in (SERVER_SIZE + 512, None):
            with self.subTest(size=size):
                events, results, _ = self.play(scenario, size=size)
                self.assertFalse(events[[e["ev"] for e in events].index("start")]["known_game"])
                for module in ("far-sources", "gc-pacing", "stream-pacing"):
                    self.assertEqual(self.states(events, module), ["refused"])
                    self.assertIn("untested game version", self.of(events, "module", module)[0]["why"])
                self.assertEqual(self.states(events, "profiler"), ["on"])
                self.assertEqual((results["commands"], results["sources"], results["walks"]), ("0", "1", "1"))
                levels = {s["level"] for s in self.of(events, "sample", "profiler")}
                self.assertEqual(levels, {"normal"}, "high is not used on an untested version")

    def test_a_client_program_size_is_reported_but_not_trusted(self):
        events, _, _ = self.play(settings("gc-pacing=on") + 'game.side = "listen" game.start() game.run(60)',
                                 size=123456, exe="Palworld-Win64-Shipping.exe")
        start = self.of(events, "start")[0]
        self.assertEqual((start["game_file"], start["game_size"], start["known_game"]),
                         ("Palworld-Win64-Shipping.exe", 123456, False))
        self.assertEqual(self.states(events, "gc-pacing"), ["refused"])

    def test_a_client_refuses_server_modules(self):
        scenario = settings("far-sources=on", "gc-pacing=on", "gc-pacing.when=always", "profiler=on") \
            + 'game.side = "client" game.start() game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") ' \
            + 'game.run(60) game.result("sources", game.on_states()) game.result("commands", #game.commands)'
        events, results, _ = self.play(scenario)
        self.assertEqual(self.states(events, "far-sources"), ["refused"])
        self.assertEqual(self.states(events, "gc-pacing"), ["refused"])
        self.assertEqual(self.states(events, "profiler"), ["on"])
        self.assertEqual((results["sources"], results["commands"]), ("1", "0"))

    def test_missing_engine_objects_leave_the_game_alone_and_give_up(self):
        for broken in ("game.find_returns_nil = true", "game.find_returns_invalid = true"):
            with self.subTest(broken=broken):
                events, results, _ = self.play(
                    settings("profiler=on", "stream-pacing=on", "stream-pacing.when=always")
                    + broken + ' game.start() game.run(300) local t = game.turns game.run(100) '
                    + 'game.result("still", game.turns - t) game.result("commands", #game.commands)')
                core = self.of(events, "module", "core")
                self.assertEqual([e["state"] for e in core], ["failed"] * 5 + ["off"])
                self.assertEqual((results["still"], results["commands"]), ("0", "0"))

    # -- errors and undo -------------------------------------------------------------

    def test_a_failing_module_is_undone_and_does_not_disturb_the_others(self):
        for where in ("start", "step", "stop", "interval"):
            with self.subTest(where=where):
                scenario = settings("zz-boom=on", "zz-boom.where=" + where, "profiler=on",
                                    "stream-pacing=on", "stream-pacing.when=always") + """
game.start()
game.run(60)
game.result("cvar_on", game.cvars["s.AsyncLoadingTimeLimit"])
game.settings("format=1\\nprofiler=on\\nstream-pacing=on\\nstream-pacing.when=always\\n")
game.run(60)
game.result("cvar", game.cvars["s.AsyncLoadingTimeLimit"])
game.result("actors", game.cvars["s.LevelStreamingActorsUpdateTimeLimit"])
"""
                events, results, _ = self.play(scenario, extra={"zz-boom": BOOM})
                self.assertEqual(results["cvar"], "5.0", "the failed module's variable is put back")
                self.assertEqual(results["actors"], "3.0", "the other module keeps running")
                self.assertEqual(self.states(events, "profiler"), ["on"])
                self.assertGreater(len(self.of(events, "sample", "profiler")), 1)
                self.assertEqual(self.of(events, "module", "core"), [], "the error stays in its module")
                expected = ["failed"] if where == "start" else ["on", "failed"]
                self.assertEqual(self.states(events, "zz-boom"), expected)
                why = self.of(events, "module", "zz-boom")[-1]["why"]
                if where == "step":
                    self.assertEqual(results["cvar_on"], "5.0", "undone at once")
                    self.assertEqual(why, "while testing: a call into the game failed (UE4SS gave no message)")
                else:
                    self.assertIn("boom at " + where, why)

    def test_a_console_variable_that_does_not_take_fails_the_module_and_restores(self):
        scenario = settings("stream-pacing=on", "stream-pacing.when=always") \
            + 'game.ignored["%s"] = true game.start() game.run(60) ' % PRIORITY \
            + 'game.result("actors", game.cvars["%s"]) game.result("priority", game.cvars["%s"])' % (ACTORS, PRIORITY)
        events, results, _ = self.play(scenario)
        self.assertEqual(self.states(events, "stream-pacing"), ["on", "failed"])
        self.assertIn("did not accept", self.of(events, "module", "stream-pacing")[-1]["why"])
        self.assertEqual((results["actors"], results["priority"]), ("5.0", "15.0"))

    def test_switching_off_puts_the_variables_back(self):
        scenario = settings("stream-pacing=on", "stream-pacing.when=always", "gc-pacing=on", "gc-pacing.when=always") + """
game.start()
game.run(60)
game.result("on", game.cvars["%s"] .. " " .. game.cvars["%s"] .. " " .. game.cvars["%s"])
game.settings("format=1\\n")
game.run(20)
game.result("off", game.cvars["%s"] .. " " .. game.cvars["%s"] .. " " .. game.cvars["%s"])
game.settings("format=1\\ngc-pacing=on\\ngc-pacing.when=always\\ngc-pacing.busy-interval=90\\n")
game.run(20)
game.settings("format=1\\ngc-pacing=on\\ngc-pacing.when=always\\ngc-pacing.busy-interval=45\\n")
game.run(20)
game.result("changed", game.cvars["%s"])
game.no_settings()
game.run(20)
game.result("removed", game.cvars["%s"])
""" % (GC, ACTORS, PRIORITY, GC, ACTORS, PRIORITY, GC, GC)
        events, results, _ = self.play(scenario)
        self.assertEqual(results["on"], "60.0 3.0 5.0")
        self.assertEqual(results["off"], "30.0 5.0 15.0")
        self.assertEqual((results["changed"], results["removed"]), ("45.0", "30.0"))
        self.assertEqual(self.states(events, "gc-pacing"), ["on", "off", "on", "off", "on", "off"])

    # -- worlds ------------------------------------------------------------------------

    def test_a_new_world_drops_old_objects_and_starts_over(self):
        scenario = settings("far-sources=on", "profiler=on", "stream-pacing=on", "stream-pacing.when=always") + """
game.start()
for _ = 1, 3 do game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") end
game.run(60)
game.result("first", game.on_states())
game.travel(20)
for _ = 1, 2 do game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") end
game.run(20)
game.result("early", game.on_states())
game.result("loading_actors", game.cvars["%s"])
game.run(30)
game.result("second", game.on_states())
game.result("actors", game.cvars["%s"])
""" % (ACTORS, ACTORS)
        events, results, _ = self.play(scenario)
        self.assertEqual((results["first"], results["early"], results["second"]), ("000", "11", "00"))
        self.assertEqual([e["state"] for e in self.of(events, "world")], ["changed"])
        self.assertEqual(self.states(events, "far-sources"), ["on", "off", "on"])
        self.assertEqual(self.states(events, "profiler"), ["on", "off", "on"])
        self.assertEqual((results["loading_actors"], results["actors"]), ("5.0", "3.0"),
                         "the game's own budget while loading")
        self.assertNotIn("sources-restored", [e["what"] for e in self.of(events, "action")])
        self.assertNotIn("failed", [e.get("state") for e in events])

    # -- far-sources -----------------------------------------------------------------

    MIXED = """
for _ = 1, 5 do game.source("FarMountain", "BP_BuildObject_PalBoxV2_C") end
game.source("Default", "BP_BuildObject_PalBoxV2_C")
game.source("FarMountain", "BP_SomethingElse_C")
"""

    def test_only_far_sources_on_pal_boxes_change_and_switching_off_restores_them(self):
        scenario = settings("far-sources=on") + "game.start()" + self.MIXED + """
game.run(45)
game.result("on", game.on_states())
game.run(300)
game.result("walks", game.walks)
game.settings("format=1\\nfar-sources=off\\n")
game.run(20)
game.result("off", game.on_states())
game.settings("format=1\\nfar-sources=on\\n")
game.run(20)
game.result("again", game.on_states())
game.result("commands", #game.commands)
"""
        events, results, _ = self.play(scenario)
        self.assertEqual(results["on"], "0000011")
        self.assertEqual(results["off"], "1111111")
        self.assertEqual(results["again"], "0000011")
        self.assertEqual(results["walks"], "5", "the instance, then scans at 30, 60, 120 and 300 s")
        self.assertEqual(results["commands"], "0")
        actions = [(e["what"], e["count"]) for e in self.of(events, "action", "far-sources")]
        self.assertEqual(actions, [("sources-disabled", 5), ("sources-disabled", 0), ("sources-disabled", 0),
                                   ("sources-disabled", 0), ("sources-restored", 5), ("sources-disabled", 5)])

    def test_an_error_half_way_restores_what_was_changed_and_stops(self):
        scenario = settings("far-sources=on") + """
game.start()
game.source("FarMountain", "BP_BuildObject_PalBoxV2_C", { cannot_enable = true })
game.source("FarMountain", "BP_BuildObject_PalBoxV2_C")
game.source("FarMountain", "BP_BuildObject_PalBoxV2_C", { cannot_disable = true })
game.source("FarMountain", "BP_BuildObject_PalBoxV2_C")
game.run(100)
game.result("sources", game.on_states())
"""
        events, results, _ = self.play(scenario)
        # The first one refuses to switch back, which must not stop the second.
        self.assertEqual(results["sources"], "0111")
        whys = [e["why"] for e in self.of(events, "module", "far-sources")]
        self.assertEqual(self.states(events, "far-sources"), ["failed", "failed"])
        self.assertIn("switching off distant-scenery sources", whys[0])
        self.assertIn("could not be switched back on", whys[1])

    def test_after_the_last_scan_no_more_turns_are_asked_for(self):
        scenario = settings("far-sources=on") + "game.start()" + self.MIXED + """
game.run(330)
local turns = game.turns
game.run(600)
game.result("more", game.turns - turns)
game.settings("format=1\\n")
game.run(20)
game.result("off", game.on_states())
"""
        events, results, _ = self.play(scenario)
        self.assertEqual((results["more"], results["off"]), ("0", "1111111"))
        self.assertTrue(self.of(events, "cost", "far-sources"), "its cost is still reported")

    def test_a_demolished_base_is_never_asked_again(self):
        scenario = settings("far-sources=on") + "game.start()" + self.MIXED + """
game.run(45)
local list = game.objects.WorldPartitionStreamingSourceComponent
list[1].fields.alive = false
game.settings("format=1\\n")
game.run(20)
game.result("off", game.on_states())
"""
        events, results, _ = self.play(scenario)
        self.assertEqual(results["off"], "x111111")
        self.assertEqual(self.states(events, "far-sources"), ["on", "off"])
        restored = [e["count"] for e in self.of(events, "action") if e["what"] == "sources-restored"]
        self.assertEqual(restored, [4])

    def test_switched_off_while_loading_means_nothing_is_touched(self):
        scenario = settings("far-sources=on") + "game.start()" + self.MIXED + """
game.run(10)
game.settings("format=1\\nfar-sources=off\\n")
game.run(120)
game.result("sources", game.on_states())
game.result("walks", game.walks)
"""
        events, results, _ = self.play(scenario)
        self.assertEqual((results["sources"], results["walks"]), ("1111111", "1"))
        self.assertEqual(self.states(events, "far-sources"), [])

    # -- gc-pacing -------------------------------------------------------------------

    def test_gc_pacing_follows_players_and_bursts_of_loading(self):
        scenario = settings("gc-pacing=on") + """
game.start()
local function gc(label) game.result(label, game.cvars["%s"]) end
game.run(60) gc("empty")
game.player(0) game.run(10) gc("playing")
game.world().fields.levels = 140 game.run(10) gc("burst")
game.run(130) gc("after")
table.remove(game.players) game.run(10) gc("left")
""" % GC
        events, results, _ = self.play(scenario)
        self.assertEqual([results[k] for k in ("empty", "playing", "burst", "after", "left")],
                         ["30.0", "60.0", "30.0", "60.0", "30.0"])
        actions = [(e["count"], e["why"]) for e in self.of(events, "action", "gc-pacing")]
        self.assertEqual(actions, [(60, "players connected"), (30, "many map areas just loaded"),
                                   (60, "players connected"), (30, "no players connected")])

    def test_gc_pacing_never_shortens_a_longer_interval(self):
        scenario = settings("gc-pacing=on") + """
game.cvars["%s"] = 120.0
game.start() game.player(0) game.run(60)
game.result("commands", #game.commands)
""" % GC
        _, results, _ = self.play(scenario)
        self.assertEqual(results["commands"], "0")

    # -- stream-pacing ---------------------------------------------------------------

    def test_stream_pacing_opens_up_after_a_teleport_only(self):
        scenario = settings("stream-pacing=on", "stream-pacing.burst-priority-ms=20") + """
game.start()
local function now(label)
    game.result(label, game.cvars["%s"] .. " " .. game.cvars["%s"])
end
game.run(60) now("nobody")
local player = game.player(0)
game.run(5) now("normal")
for _ = 1, 20 do player.at[1] = player.at[1] + 1500 game.beat() end now("flying")
game.stalled = true player.at[1] = player.at[1] + 100000 game.pass(40) game.stalled = false
game.run(5) now("late")
player.at[1] = player.at[1] + 500000 game.run(3) now("teleport")
game.run(30) now("settled")
table.remove(game.players) game.run(5) now("gone")
""" % (ACTORS, PRIORITY)
        events, results, _ = self.play(scenario)
        self.assertEqual(results["nobody"], "5.0 15.0")
        self.assertEqual(results["normal"], "3.0 5.0")
        self.assertEqual(results["flying"], "3.0 5.0")
        self.assertEqual(results["late"], "3.0 5.0", "a long wait between looks is not a teleport")
        self.assertEqual(results["teleport"], "5.0 20.0")
        self.assertEqual(results["settled"], "3.0 5.0")
        self.assertEqual(results["gone"], "5.0 15.0")
        seen = [e for e in self.of(events, "action", "stream-pacing") if e["what"] == "teleport-seen"]
        self.assertEqual([e["count"] for e in seen], [5000])

    # -- the event file ----------------------------------------------------------------

    def test_the_event_file_is_bounded_and_stays_readable(self):
        program = r"""
local folder = arg[1]
local events = dofile(arg[2] .. "/Scripts/events.lua")
local log = events.new(folder)
for round = 1, 60 do
    for i = 1, 600 do
        log.push("sample", "profiler", { level = "high", note = ("v"):rep(150), n = round * 1000 + i })
    end
    log.flush()
    assert(#log.queue == 0)
end
log.push("module", "x", { state = "failed", why = 'quote " slash \\ newline \n bad \255 caf\195\169' })
log.push("sample", "x", { inf = math.huge, nan = 0 / 0, whole = 3, half = 2.5, yes = true })
log.flush()
"""
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "fill.lua"
            script.write_text(program, encoding="utf-8")
            done = subprocess.run([LUA, str(script), temp, str(MOD)], capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            files = sorted(p.name for p in Path(temp).glob("events*"))
            self.assertEqual(files, ["events.jsonl", "events.old.jsonl"])
            lines = []
            for name in ("events.old.jsonl", "events.jsonl"):
                data = (Path(temp) / name).read_bytes()
                self.assertLessEqual(len(data), 1024 * 1024)
                self.assertTrue(data.endswith(b"\n") and b"\r" not in data)
                lines += [json.loads(line) for line in data.decode("ascii").splitlines()]
        self.assertTrue(any(e["ev"] == "setting" and "dropped" in e["why"] for e in lines), "overflow is reported")
        module = lines[-2]
        self.assertEqual(module["why"], 'quote " slash \\ newline \n bad ? caf??')
        self.assertEqual({k: lines[-1][k] for k in ("inf", "nan", "whole", "half", "yes")},
                         {"inf": None, "nan": None, "whole": 3, "half": 2.5, "yes": True})
        for event in lines:
            self.assertTrue({"t", "up", "ev"} <= set(event))


if __name__ == "__main__":
    unittest.main()
