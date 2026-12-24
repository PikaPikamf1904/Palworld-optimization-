"""Defects that a review of 0.5 found, one test each. Made-up data and temporary folders only."""

import contextlib
import io
import json
import os
import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import test_autotune
import test_runtime_mod as runtime
import test_webui
from palkit import (analysis, autotune, backup, bundle, crashes, facts, hardware, history, live, modules, profiles, regress,
                    session, system, ui, webui)
from palkit import __main__ as cli

A, B = {"cvar": "r.BloomQuality", "value": 2}, {"cvar": "r.MotionBlurQuality", "value": 0}
Kit = test_autotune.FlowTest.__mro__[1]


class HandEditsTest(unittest.TestCase):
    """What the user wrote into Engine.ini between two of palkit's changes was lost at the next Restore."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ini = Path(temp.name) / "Engine.ini"
        self.first = "[ConsoleVariables]\nr.Own=1\n"
        self.ini.write_text(self.first)
        profiles.apply(self.ini, [A])

    def check(self, *between):
        self.ini.write_text(self.ini.read_text() + "r.AddedByMe=1\n")
        for step in between:
            step()
        profiles.remove(self.ini)
        self.assertEqual(self.ini.read_text(), self.first + "r.AddedByMe=1\n")

    def test_apply_edit_apply_remove(self):
        self.check(lambda: profiles.apply(self.ini, [B]))

    def test_apply_edit_remove_one_remove_all(self):
        profiles.apply(self.ini, [B])
        self.check(lambda: profiles.remove(self.ini, [A["cvar"]]))

    def test_apply_edit_remove_nothing_remove_all(self):
        self.check(lambda: profiles.remove(self.ini, ["r.NotApplied"]))

    def test_a_line_the_user_took_out_stays_out(self):
        self.ini.write_text(self.ini.read_text().replace("r.Own=1\n", ""))
        profiles.apply(self.ini, [B])
        profiles.remove(self.ini)
        self.assertNotIn("r.Own", self.ini.read_text())

    def test_a_line_the_user_moved_to_another_section_stays_there(self):
        profiles.remove(self.ini)
        self.ini.write_text("[SystemSettings]\nr.Mine=1\n[Core.System]\nPaths=a\n")
        profiles.apply(self.ini, [A])
        text = self.ini.read_text()
        self.ini.write_text(text.replace("r.Mine=1\n", "").replace("Paths=a\n", "Paths=a\nr.Mine=1\n"))
        profiles.apply(self.ini, [B])
        profiles.remove(self.ini)
        self.assertEqual(self.ini.read_text(), "[SystemSettings]\n[Core.System]\nPaths=a\nr.Mine=1\n")

    def test_without_an_edit_the_bytes_come_back(self):
        profiles.apply(self.ini, [B])
        profiles.remove(self.ini, [A["cvar"]])
        profiles.remove(self.ini)
        self.assertEqual(self.ini.read_text(), self.first)
        self.assertEqual([p.name for p in self.ini.parent.iterdir()], ["Engine.ini"])


class TuningTest(Kit):
    def test_an_edit_between_a_profile_and_a_tuning_survives_restore(self):
        self.game(test_autotune.EPIC)
        autotune.apply_profile("vanilla-plus")
        self.engine(self.ini() + "\nr.AddedByMe=1\n")
        self.record(25)
        autotune.apply_plan(autotune.propose(60, "maximum")["id"])
        autotune.restore()
        self.assertIn("r.AddedByMe=1", self.ini())

    def test_a_write_protected_file_leaves_the_plan_proposed(self):
        self.record(25)
        plan = autotune.propose(30)
        os.chmod(self.config / "Engine.ini", 0o444)
        self.addCleanup(os.chmod, self.config / "Engine.ini", 0o644)
        with self.assertRaises(profiles.ProfileError):
            autotune.apply_plan(plan["id"])
        self.assertEqual(autotune.overview()["tuning"]["state"], "proposed")

    def test_a_goal_missed_by_a_hair_is_met(self):
        self.record(29.9)
        plan = autotune.propose(30)
        self.assertIn("already meets", plan["headline"])

    def test_a_recording_with_changes_during_play_is_no_starting_point(self):
        self.record(25)
        folder = next((self.dir / "results").iterdir())
        text = (folder / "report.json").read_text()
        (folder / "report.json").write_text(text.replace('"live_changes": false', '"live_changes": true'))
        self.assertEqual(autotune.propose(30)["state"], "needs-baseline")

    def test_only_recordings_of_the_same_situation_are_compared(self):
        self.record(25)
        autotune.apply_plan(autotune.propose(30)["id"])
        self.record(60)
        folder = max((self.dir / "results").iterdir())
        text = (folder / "report.json").read_text()
        (folder / "report.json").write_text(text.replace('"scenario": ""', '"scenario": "field"'))
        found = autotune.evaluate()
        self.assertEqual((found["verdict"], found["advice"]), ("cannot-tell", "repeat"))
        self.assertIn("different situations", found["doubts"][0] + found["doubts"][1])
        self.record(26)
        self.assertEqual(autotune.evaluate()["runs"], [1, 1])

    def test_a_recording_that_was_left_out_is_not_called_missing(self):
        self.record(25)
        autotune.apply_plan(autotune.propose(30)["id"])
        self.assertIn("no recording yet", " ".join(autotune.evaluate()["doubts"]))
        self.record(28)
        folder = max((self.dir / "results").iterdir())
        text = (folder / "report.json").read_text()
        (folder / "report.json").write_text(text.replace('"live_changes": false', '"live_changes": true'))
        self.assertIn("without 'Change settings while playing'", " ".join(autotune.evaluate()["doubts"]))

    def test_no_verdict_on_a_plan_that_is_no_longer_applied(self):
        for fps in (30, 30.2, 29.8, 30.1):
            self.record(fps)
        plan = autotune.apply_plan(autotune.propose(40)["id"])
        ours = [s["cvar"] for s in plan["steps"] if s["kind"] == "setting"]
        for take, wanted in ((ours[:0], "better"), (ours[:1], "cannot-tell"), (ours, "cannot-tell")):
            profiles.remove(self.config / "Engine.ini", take)
            for fps in (37, 37.3, 36.8, 37.4):
                self.record(fps)
            found = autotune.evaluate()
            self.assertEqual(found["verdict"], wanted, take)
            self.assertEqual(any("No longer in Engine.ini" in text for text in found["doubts"]), bool(take))
        self.assertEqual(autotune.undo()["state"], "undone")  # The way out that it names.

    def test_own_profiles_never_replace_each_other(self):
        config = profiles.load_config(custom=False)
        names = [profiles.save_custom(title, {"bloom": value}) for title, value in
                 (("\u591c", 2), ("\u663c", 1), ("Night", 2), ("night!", 0), ("Night", 1), ("x" * 60, 1), ("x" * 60, 2))]
        found = profiles.custom_profiles(config)
        self.assertEqual(set(names), set(found))
        self.assertEqual(len(set(names)), 7)
        self.assertEqual(len({p["title"] for p in found.values()}), 7)
        self.assertEqual(profiles.save_custom("Night", {"bloom": 2}), names[2])  # The very same one is not kept twice.
        profiles.save_custom("Night", {"bloom": 0}, names[2])  # Editing one by its name still changes that one.
        self.assertEqual(profiles.custom_profiles(config)[names[2]]["values"], {"bloom": 0})
        self.assertEqual(len(profiles.custom_profiles(config)), 7)


def made(fps, build="1", scenario="", **metrics):
    return {"metrics": {"avg_fps": fps, "low_1pct_fps": fps * .7, "p99_ms": 1400 / fps, "hitches_per_min": 4.0, **metrics},
            "scenario": scenario, "context": {"game_build": build}, "limit": "graphics", "ended": "time"}


class VerdictTest(unittest.TestCase):
    def test_another_update_situation_or_pc_gives_no_verdict(self):
        for before, after in (((30, "1"), (45, "2")), ((30, "1", "base"), (45, "1", "field"))):
            found = regress.compare([made(*before)] * 4, [made(*after)] * 4, ["bloom"])
            self.assertEqual((found["verdict"], found["sure"], found["advice"]), ("cannot-tell", "none", "repeat"))
            self.assertIn("no verdict", found["doubts"][0])
        self.assertEqual(regress.compare([made(30)] * 4, [made(45)] * 4, ["bloom"])["verdict"], "better")

    def test_a_crash_in_another_situation_is_no_reason_to_undo(self):
        crash = {**made(30, scenario="field"), "ended": "crash"}
        self.assertEqual(regress.compare([made(30)], [crash])["advice"], "repeat")
        self.assertEqual(regress.compare([made(30)], [{**crash, "scenario": ""}])["advice"], "undo")

    def test_battery_against_mains_gives_no_verdict(self):
        def on(fps, battery):
            return {**made(fps), "context": {"on_battery": battery}}
        found = regress.compare([on(45, False)] * 4, [on(30, True)] * 4, ["bloom"])
        self.assertEqual((found["verdict"], found["advice"]), ("cannot-tell", "repeat"))
        self.assertEqual(regress.compare([on(45, False)] * 4, [on(30, None)] * 4, ["bloom"])["verdict"], "worse")

    def test_the_answer_is_only_as_sure_as_its_numbers(self):
        before = [made(30, low_1pct_fps=None) for _ in range(4)] + [made(30) for _ in range(2)]
        after = [made(30, low_1pct_fps=None) for _ in range(4)] + [made(30, low_1pct_fps=30) for _ in range(2)]
        self.assertEqual(regress.compare(before, after)["sure"], "suggested")

    def test_nothing_measured_is_not_no_difference(self):
        self.assertEqual(regress.compare([{}] * 4, [{}] * 4)["verdict"], "cannot-tell")

    def test_a_menu_step_that_palkit_asked_for_is_no_doubt(self):
        a, b = made(30), made(40)
        a["context"]["quality"], b["context"]["quality"] = {"TextureQuality": 3}, {"TextureQuality": 2}
        doubt = "The game's quality levels differ."
        self.assertNotIn(doubt, regress.compare([a], [b], ["textures"])["doubts"])
        self.assertIn(doubt, regress.compare([a], [b], ["bloom"])["doubts"])

    def test_a_typical_frame_at_the_goal_is_not_out_of_reach(self):
        for median, wanted in ((31, False), (22, True)):
            record = {"metrics": {"median_fps": median, "p95_ms": 60}, "limit": "graphics", "context": {}}
            self.assertEqual("out of reach" in hardware.target("integrated", record)["why"], wanted)


class LiveChangesTest(unittest.TestCase):
    def test_a_recording_says_that_palkit_changed_settings_in_it(self):
        change = {"kind": "lower", "step": "bloom", "value": 0}
        for watcher, wanted in (({"mode": "adapt", "events": [change]}, True), ({"mode": "adapt", "events": []}, False),
                                ({"mode": "recommend", "events": [change]}, True), ({}, False),  # The mode can end while playing.
                                ({"mode": "adapt", "events": "x"}, False), ({"mode": "adapt", "events": [None]}, False)):
            self.assertIs(analysis._changed_live(watcher), wanted, watcher)
        record = history.record({"status": {"live_changes": True}, "metrics": {}})
        self.assertIs(record["context"]["live_changes"], True)
        self.assertTrue(any("changed settings while" in text for text in history.differences(record, record)))


def server(folder):
    game, name = Path(folder) / "PalServer", runtime.SERVER_EXE
    (game / "Pal/Binaries/Win64/ue4ss").mkdir(parents=True)
    runtime.write_program(game / "Pal/Binaries/Win64" / name, runtime.SERVER_SIZE, runtime.HEADERS[name])
    (game / "Pal/Binaries/Win64/dwmapi.dll").write_bytes(b"proxy")
    (game / "Pal/Binaries/Win64/ue4ss/UE4SS.dll").write_bytes(b"ue4ss")
    return game


class KilledTest(unittest.TestCase):
    """Values sent while watching came back at every later start if palkit had been closed by force."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name in ("game_running", "server_running"):
            patch = mock.patch.object(system, name, return_value=False)
            patch.start()
            self.addCleanup(patch.stop)
        game = server(temp.name)
        modules.install(modules.target(game))
        self.where = modules.target(game)
        modules.turn_on(self.where, "live-settings", accept_experimental=True)

    def lines(self):
        return {k: v for k, v in modules.read_settings(self.where["folder"]).items() if k.startswith("live-settings.")}

    def test_off_and_on_start_clean(self):
        for step in (lambda: modules.turn_off(self.where), lambda: modules.turn_on(self.where, "live-settings", accept_experimental=True)):
            modules.turn_on(self.where, "live-settings", accept_experimental=True)
            live.ModApplier(self.where).set({"shadow-distance": 0.6})
            self.assertEqual(set(self.lines()), {"live-settings.shadow-distance", "live-settings.set-at"})
            step()
            self.assertEqual(self.lines(), {})

    def test_values_written_by_hand_stay(self):
        modules.turn_on(self.where, "live-settings", {"bloom": 2}, accept_experimental=True)
        modules.turn_off(self.where)
        self.assertEqual(self.lines(), {"live-settings.bloom": "2"})

    def test_the_time_is_repeated_and_all_goes_at_the_end(self):
        applier, clock = live.ModApplier(self.where), [100_000.0]
        with mock.patch.object(live.time, "time", lambda: clock[0]):
            applier.refresh()
            self.assertEqual(self.lines(), {})  # Nothing was sent, so there is nothing to keep fresh.
            applier.set({"shadow-distance": 0.6})
            for clock[0], wanted in ((100_030.0, "100000"), (100_046.0, "100046")):
                applier.refresh()
                self.assertEqual(self.lines()["live-settings.set-at"], wanted)
            clock[0] -= 3600  # The PC's clock is set back while playing.
            applier.refresh()
            self.assertEqual(int(self.lines()["live-settings.set-at"]), round(clock[0]))
        applier.close()
        self.assertEqual(self.lines(), {})

    def test_turning_off_while_playing_ends_the_changes_quietly(self):
        class Rules(live.tuner.Rules):
            pass
        applier = live.ModApplier(self.where)
        watcher = live.Live("adapt", 60, applier=applier, rules=Rules)
        self.assertEqual(watcher.mode, "adapt")
        applier.set({"shadow-distance": 0.6})
        modules.turn_off(self.where)
        with mock.patch.object(live.time, "time", return_value=applier.sent + 46):
            applier.refresh()
        self.assertTrue(watcher._still_allowed())
        self.assertEqual((watcher.mode, watcher.controller.steps), ("recommend", []))
        self.assertIn("stopped changing settings", watcher.note)
        applier.set({"bloom": 0})
        applier.close()
        self.assertEqual(self.lines(), {})
        modules.turn_on(self.where, "gc-pacing", accept_experimental=True)
        news = live.MemoryNews(self.where)
        news.tell(0.0, "normal")
        modules.turn_off(self.where)
        news.close()

    def test_values_by_hand_and_from_palkit_are_never_mixed(self):
        modules.turn_on(self.where, "live-settings", {"bloom": 2}, accept_experimental=True)
        self.assertIn("written by hand", live.ModApplier(self.where).why_not)

    def test_the_next_session_does_not_wake_what_a_killed_one_left(self):
        live.ModApplier(self.where).set({"shadow-distance": 0.6})  # Killed: close() never runs.
        applier = live.ModApplier(self.where)
        self.assertEqual(applier.why_not, "")
        applier.set({"bloom": 0})
        self.assertEqual(set(self.lines()), {"live-settings.bloom", "live-settings.set-at"})
        live.ModApplier(self.where).close()  # A session that changed nothing tidies up as well.
        self.assertEqual(self.lines(), {})

    @unittest.skipIf(os.name == "nt", "a Linux way of giving a program another name")
    def test_a_running_server_blocks_changes_to_the_mod(self):
        mock.patch.stopall()
        name = "PalServer-Win64-Shipping-Cmd.exe"
        fake = subprocess.Popen(["bash", "-c", f"exec -a 'Z:\\game\\{name}' sleep 20"])
        try:
            time.sleep(0.3)
            self.assertEqual(system._program(str(fake.pid)), name.lower())
            self.assertFalse(system._is_game(str(fake.pid)))  # A diagnosis must not take the server for the game.
        finally:
            fake.kill()
            fake.wait()
        self.assertEqual(facts.SERVER_PROGRAMS[0], name)
        with mock.patch.object(system, "game_running", return_value=False), \
                mock.patch.object(system, "server_running", return_value=True), self.assertRaisesRegex(modules.ModuleError, "server"):
            modules.uninstall(self.where)


class WindowTest(test_webui.Served):
    def resume(self, name, windows):
        folder = self.results / name
        folder.mkdir()
        plan = {"scenario": name, "arms": ["vanilla"], "seconds": 60, "laps": 1, "ini": "x", "done": 0,
                "steps": [{"arm": "vanilla", "warmup": False}], "incidents": []}
        (folder / session.STATE).write_text(json.dumps(plan), encoding="utf-8")
        sent = []
        api = webui.Api(parts={}, admin=lambda path, words: sent.append(words) or True)
        with mock.patch.object(system, "IS_WINDOWS", windows):
            return api.call("session_start", {"kind": "resume", "scenario": name}), sent

    def test_a_folder_name_never_becomes_a_command(self):
        with self.assertRaisesRegex(ValueError, "Rename"):
            self.resume("x&echo,INJECTED", True)
        self.assertEqual(self.resume("my test (2)", True)[1], ['session --resume -- "my test (2)"'])
        name = "my test; echo INJECTED"
        self.assertEqual(shlex.split(self.resume(name, False)[0]["command"]), ["./palkit.sh", "session", "--resume", "--", name])

    def test_words_for_the_command_window(self):
        self.assertEqual(ui.batch_words(["diagnose", "--collect", "a,b", "--fps", "59.9", ""]), 'diagnose --collect a,b --fps 59.9 ""')
        for bad in ("a&b", "%PATH%", 'a"b', "a|b", "a>b", "a^b", "a!b", "a\nb"):
            with self.assertRaises(ValueError, msg=bad):
                ui.batch_words([bad])

    def test_modules_can_be_turned_off_while_a_recording_holds_the_lock(self):
        with system.only_one(), mock.patch.object(modules, "target", return_value={"folder": None}), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertTrue(self.post("module_off", {"id": "profiler"})[1]["ok"])
            self.assertEqual(cli.main(["modules", "off"]), 0)
        self.assertIn("Nothing was on", said.getvalue())

    def test_a_recording_that_died_can_be_removed_and_a_running_one_not(self):
        for age, wanted in ((5 * 86400, 1), (60, 0)):
            folder = self.results / f"diagnose-20261201-{age:06}"
            folder.mkdir()
            (folder / "status.json").write_text(json.dumps(
                {"state": "recording", "started": "2026-12-01T12:00:00", "heartbeat": time.time() - age}), encoding="utf-8")
            self.assertEqual(len(history.delete([folder.name])["deleted"]), wanted)


class PrivateTest(unittest.TestCase):
    def test_addresses_and_shares_are_replaced(self):
        for secret, text in (("168.1.5", "RemoteAddr: ::ffff:192.168.1.5:8211"), ("168.1.5", "[::ffff:192.168.1.5]:8211"),
                             ("2001:db8:85a3::8a2e:370:7334", "RemoteAddr: [2001:db8:85a3::8a2e:370:7334]:8211"),
                             ("fe80::1c2b:3aff:fe4d:5e6f", "bound to fe80::1c2b:3aff:fe4d:5e6f%12"),
                             ("3C-22-FB-1A-2B-3C", "adapter 3C-22-FB-1A-2B-3C is down"), ("3c:22:fb:1a:2b:3c", "from 3c:22:fb:1a:2b:3c"),
                             ("ANNAS-NAS", r"cannot open \\ANNAS-NAS\Games\Palworld\Pal.pak"),
                             ("ANNAS-NAS", json.dumps({"path": r"\\ANNAS-NAS\Games\Pal.pak"}))):
            self.assertNotIn(secret, bundle.scrub(text))
            self.assertNotEqual(bundle.scrub(text), text)

    def test_other_text_stays(self):
        for text in ("at 12:34:56 it stopped", "[2026.12.24-19.16.02:123][ 45]LogInit: x", "UNetConnection::Tick", "std::dead::beef",
                     r"Pal\Binaries\Win64\x.dll", json.dumps({"a": r"Pal\Binaries\Win64\x.dll", "b": r"(home)\AppData\Local\x"}),
                     "2026-12-24T19:16:02", "a: b: c: d", "Module::"):
            self.assertEqual(bundle.scrub(text), text)

    def test_a_password_of_digits_is_hidden(self):
        said = facts.safe_launch_options("-serverpassword 1234 -port 8211 -token=99 PASSWORD=1234 -fps=60 %command%")
        self.assertEqual(said, "-serverpassword (hidden) -port 8211 -token=(hidden) PASSWORD=(hidden) -fps=60 %command%")


class LogTest(unittest.TestCase):
    def test_an_error_long_before_the_end_is_not_the_cause(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "Pal.log"
            error, normal = "LogRHI: Error: shader pipeline cache is out of date", [f"LogPal: autosave {n}" for n in range(350)]
            path.write_text("\n".join([error, *normal]), encoding="utf-8")
            self.assertIsNone(crashes.read_log(path)["kind"])
            path.write_text("\n".join([*normal, error, "LogPal: x"]), encoding="utf-8")
            self.assertEqual(crashes.read_log(path)["kind"], "rendering")
            calls = [f"LogWindows: Error: [Callstack] 0x{n:016x} Palworld!UnknownFunction []" for n in range(60)]
            path.write_text("\n".join([*normal, "LogWindows: Error: Fatal error!", "LogWindows: Error: Ran out of memory "
                                       "allocating 65536 bytes", *calls, "LogExit: x"]), encoding="utf-8")
            self.assertEqual(crashes.read_log(path)["kind"], "out-of-memory")


class JunctionTest(unittest.TestCase):
    def test_a_save_folder_that_is_a_junction_is_not_replaced(self):
        """Simulated: a Windows junction leads elsewhere, and is_symlink() says False."""
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(system, "game_running", return_value=False):
            root = Path(temp)
            (root / "other/1/W").mkdir(parents=True)
            (root / "other/1/W/Level.sav").write_bytes(b"made up")
            (root / "Saved").mkdir()
            home = root / "Saved/SaveGames"
            try:
                home.symlink_to(root / "other", target_is_directory=True)
            except OSError:
                self.skipTest("this account may not make links")
            folder, _ = backup.backup(source=home, target=root / "copies")
            with mock.patch.object(Path, "is_symlink", lambda self: False), self.assertRaisesRegex(backup.BackupError, "link"):
                backup.restore(folder.name, confirmed=True, target=root / "copies", home=home)
            self.assertFalse(backup._leads_away(root / "Saved"))


if __name__ == "__main__":
    unittest.main()
