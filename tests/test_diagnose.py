"""The one-button workflow and the menu. The game, the clock and the capture tools are stand-ins."""

import contextlib
import errno
import io
import json
import os
import shutil
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from palkit import analysis, captures, diagnose, dialogs, facts, menu, recorder, session, system, ui
from palkit import __main__ as cli

MB = 1024 ** 2


class Clock:
    """Time that moves only when something sleeps."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    time = monotonic

    def process_time(self):
        return 0.0

    def sleep(self, seconds):
        self.now += seconds


class Capture:
    def __init__(self):
        self.stopped = False

    def drawing(self):
        return True

    def alive(self):
        return True

    def helper_pids(self):
        return []

    def stop(self):
        self.stopped = True

    def offset(self, started):
        return 0.0

    def problem(self):
        return "problem"


class Key:
    label = "F9"

    def __init__(self, clock, at=()):
        self.clock, self.at = clock, list(at)

    def pressed(self):
        if self.at and self.clock.now - 1000 >= self.at[0]:
            self.at.pop(0)
            return True
        return False


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        for target, name, value in ((recorder, "ROOT", self.dir), (recorder, "RESULTS", self.dir / "results"),
                                    (ui, "sound", mock.Mock()), (ui, "title", mock.Mock())):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class Monitor(Temp):
    def watch(self, memory, key_at=(), minutes=2, attached=False):
        """Run the monitor. `memory(t)` is the game's memory in bytes, or None once the game is gone."""
        clock, status = Clock(), {}
        watch = diagnose.Watch(self.dir / "watch.csv")
        sample = lambda: None if memory(clock.now - 1000) is None else (1, memory(clock.now - 1000))
        with mock.patch.object(diagnose, "time", clock), mock.patch.object(system, "game_sample", sample), \
                mock.patch.object(system, "memory_available", return_value=2 * 1024 ** 3), \
                contextlib.redirect_stdout(io.StringIO()):
            reason = diagnose.monitor(Capture(), watch, Key(clock, key_at), minutes, attached, status, self.dir)
        watch.close()
        return reason, status, clock.now - 1000

    @staticmethod
    def play(start):
        return lambda t: 2000 * MB + (int(t) * 3 * MB if t >= start else 0)

    def test_recording_counts_from_play_not_from_the_title_screen(self):
        reason, status, elapsed = self.watch(self.play(100))
        self.assertEqual(reason, "time limit")
        self.assertTrue(100 <= status["gameplay_at"] <= 114, status)
        self.assertAlmostEqual(elapsed, status["gameplay_at"] + 120, delta=3)

    def test_it_starts_anyway_if_play_is_never_recognised(self):
        reason, status, _ = self.watch(self.play(10 ** 6))
        self.assertAlmostEqual(status["gameplay_at"], diagnose.MENU_LIMIT, delta=3)
        self.assertEqual(reason, "time limit")

    def test_a_running_game_needs_no_title_screen_first(self):
        _, status, _ = self.watch(self.play(0), attached=True)
        self.assertLess(status["gameplay_at"], 15)

    def test_ways_to_stop(self):
        self.assertEqual(self.watch(self.play(20), key_at=[80])[0], "stopped with the key")
        self.assertEqual(self.watch(lambda t: self.play(20)(t) if t < 90 else None)[0], "the game was closed")
        # One missed look at the process list does not end the recording.
        self.assertEqual(self.watch(lambda t: None if 80 <= t < 81.5 else self.play(20)(t))[0], "time limit")

    def test_the_key_before_play_starts_the_clock_and_never_stops_at_once(self):
        reason, status, elapsed = self.watch(self.play(10 ** 6), key_at=[30, 32, 33])
        self.assertAlmostEqual(status["gameplay_at"], 30, delta=3)
        self.assertEqual(reason, "time limit")


class Run(Temp):
    """diagnose.run with the Linux capture replaced."""

    def run_it(self, sample, minutes=1, observer=None, during=None, **options):
        clock, made = Clock(), []

        class Fake(Capture):
            def __init__(fake, folder, pid, total):
                super().__init__()
                fake.folder, fake.options = folder, "MANGOHUD_CONFIGFILE=x mangohud %command%"
                made.append(fake)

            def stop(fake):
                super().stop()
                rows = ["elapsed,frametime,gpu_load"]
                for n in range(int((clock.now - 1000) * 25)):
                    rows.append(f"{n * 40_000_000},40,97")
                (fake.folder / "frames.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

        with mock.patch.object(diagnose, "time", clock), mock.patch.object(diagnose, "MangoCapture", Fake), \
                mock.patch.object(system, "IS_WINDOWS", False), mock.patch.object(system, "game_running", return_value=True), \
                mock.patch.object(system, "game_sample", lambda: sample(clock.now - 1000)), \
                mock.patch.object(system, "memory_available", return_value=None), \
                mock.patch.object(facts, "collect", return_value={"collected": "now"}), \
                mock.patch.object(facts, "game_dir", return_value=None), contextlib.redirect_stdout(io.StringIO()) as out:
            folder, result = diagnose.run(minutes=minutes, observer=observer, **options)
        return folder, result, made[0], out.getvalue()

    def test_from_start_to_zip(self):
        folder, result, capture, out = self.run_it(lambda t: (1, 2000 * MB + int(t) * 3 * MB))
        status = json.loads((folder / "status.json").read_text())
        self.assertEqual((status["state"], status["stop_reason"]), ("analysed", "time limit"))
        self.assertTrue(capture.stopped)
        self.assertEqual(result["findings"][0]["id"], "graphics")
        with zipfile.ZipFile(next(self.dir.glob("palkit-bundle-diagnose-*.zip"))) as archive:
            names = [n.rsplit("/", 1)[-1] for n in archive.namelist()]
        for name in ("facts.json", "frames.csv", "watch.csv", "report.txt", "report.md", "status.json"):
            self.assertIn(name, names)
        self.assertIn("The one thing to do next", out)
        self.assertEqual(diagnose.history()[0][0], folder)

    class Watcher:
        def __init__(self, fail=None):
            self.fail, self.calls, self.folder, self.status = fail, [], None, None

        def begin(self, folder, status):
            self.folder, self.status = folder, status
            self._did("begin")

        def look(self, now, sample):
            self.states = self.status["state"], now, sample
            self._did("look")

        def close(self, reason):
            self.reason = reason
            self._did("close")

        def _did(self, name):
            self.calls.append(name)
            if self.fail == name:
                raise KeyError("observer broke")

    def test_an_observer_watches_from_capture_to_the_end(self):
        watcher = self.Watcher()
        folder, _, _, _ = self.run_it(lambda t: (1, 2000 * MB + int(t) * 3 * MB), observer=watcher)
        self.assertEqual((watcher.calls[0], watcher.calls[-1], watcher.calls.count("begin"), watcher.calls.count("close")),
                         ("begin", "close", 1, 1))
        state, now, sample = watcher.states
        self.assertEqual((watcher.folder, state, watcher.reason), (folder, "recording", "time limit"))
        self.assertGreater(now, 60)
        self.assertIn("game_ram_gb", sample)
        with self.assertRaises(TypeError):
            watcher.status["state"] = "changed"  # It may read the status, never write it.
        self.assertNotIn("observer_error", json.loads((folder / "status.json").read_text()))

    def test_a_failing_observer_never_spoils_the_recording(self):
        for fail, calls in (("begin", ["begin", "close"]), ("look", ["begin", "look", "close"]), ("close", None)):
            with self.subTest(fail=fail):
                watcher = self.Watcher(fail)
                folder, result, capture, out = self.run_it(lambda t: (1, 2000 * MB + int(t) * 3 * MB), observer=watcher)
                status = json.loads((folder / "status.json").read_text())
                self.assertEqual((status["state"], status["stop_reason"]), ("analysed", "time limit"))
                self.assertTrue(status["observer_error"].startswith(fail), status["observer_error"])
                self.assertEqual(out.count("live watcher"), 1)
                self.assertGreater(result["seconds"], 60)
                if calls:
                    self.assertEqual(watcher.calls, calls)
                self.assertEqual(watcher.calls.count("close"), 1)

    def test_the_window_can_stop_a_recording(self):
        def sample(t):
            if t > 40:
                diagnose.request_stop(analysis.recordings()[0])
            return 1, 2000 * MB + int(t) * 3 * MB

        folder, result, capture, _ = self.run_it(sample, minutes=5, ticket="abc123", mode="quick")
        status = json.loads((folder / "status.json").read_text())
        self.assertEqual((status["stop_reason"], status["ticket"], status["mode"]),
                         ("stopped from the palkit window", "abc123", "custom"))
        self.assertEqual(result["record"]["ended"], "key")
        self.assertFalse((folder / diagnose.STOP_FILE).exists())
        self.assertTrue(status["heartbeat"])

    def test_stopping_before_play_makes_no_report(self):
        def sample(t):
            if t > 4:
                diagnose.request_stop(analysis.recordings()[0])
            return 1, 2000 * MB

        with self.assertRaisesRegex(diagnose.DiagnoseError, "before play"):
            self.run_it(sample)
        folder = analysis.recordings()[0]
        self.assertEqual(json.loads((folder / "status.json").read_text())["state"], "cancelled")
        self.assertFalse((folder / "report.json").exists())

    def test_a_crash_report_written_while_recording_is_a_crash(self):
        with mock.patch.object(system, "crash_reports", return_value=["Unhandled Exception: ACCESS_VIOLATION"]):
            folder, result, _, _ = self.run_it(lambda t: (1, 2000 * MB + int(t) * 3 * MB) if t < 50 else None,
                                               minutes=5)
        self.assertEqual(result["record"]["ended"], "crash")

    def test_a_nearly_full_disk_stops_the_recording_and_keeps_it(self):
        real = shutil.disk_usage
        calls = []

        def usage(path):
            calls.append(path)
            return real(path) if len(calls) < 2 else types.SimpleNamespace(total=1, used=1, free=MB)

        with mock.patch.object(shutil, "disk_usage", usage):
            folder, result, _, _ = self.run_it(lambda t: (1, 2000 * MB + int(t) * 3 * MB), minutes=5)
        self.assertEqual(json.loads((folder / "status.json").read_text())["stop_reason"], "the disk is nearly full")
        self.assertEqual(result["record"]["ended"], "cut-short")

    def test_windows_refusing_to_list_programs_for_a_moment_changes_nothing(self):
        def sample(t):
            if 30 < t < 36:
                raise RuntimeError("Windows could not say")
            return 1, 2000 * MB + int(t) * 3 * MB

        folder, _, _, _ = self.run_it(sample)
        self.assertEqual(json.loads((folder / "status.json").read_text())["stop_reason"], "time limit")

    def test_ctrl_c_still_stops_the_capture_and_reads_what_there_is(self):
        def sample(t):
            if t > 40:
                raise KeyboardInterrupt
            return 1, 2000 * MB + int(t) * 3 * MB

        folder, result, capture, _ = self.run_it(sample)
        self.assertTrue(capture.stopped)
        self.assertEqual(json.loads((folder / "status.json").read_text())["stop_reason"], "stopped with Ctrl+C")
        self.assertGreater(result["seconds"], 30)

    def test_a_crash_of_palkit_itself_leaves_a_record(self):
        def sample(t):
            if t > 20:
                raise ValueError("boom")
            return 1, 2000 * MB

        with self.assertRaises(ValueError):
            self.run_it(sample)
        folder = analysis.recordings()[0]
        self.assertEqual(json.loads((folder / "status.json").read_text())["state"], "recorded")
        self.assertIn("palkit analyze can still read it", diagnose.history()[0][1])

    def test_compact_keeps_what_is_read(self):
        path = self.dir / "frames.csv"
        path.write_text("Application,ProcessID,SwapChainAddress,PresentMode,TimeInMs,MsBetweenPresents,MsGPUBusy,Extra\n"
                        "g,1,0x1,Flip,0,20,10,abcdefgh\ng,1,0x1,Flip,20,20,10,abcdefgh\ncut,off", encoding="utf-8")
        before = captures.frame_series(path)
        diagnose.compact(path)
        self.assertNotIn("abcdefgh", path.read_text())
        self.assertEqual(captures.frame_series(path), before)


class Modes(Temp):
    def test_the_three_modes_and_your_own(self):
        self.assertEqual(diagnose.plan()[:2], ("standard", 5))
        self.assertEqual(diagnose.plan("quick")[:2], ("quick", 3))
        mode, minutes, collectors = diagnose.plan("detailed")
        self.assertEqual((mode, minutes, "extra-counters" in collectors), ("detailed", 20, True))
        self.assertEqual(diagnose.plan("standard", minutes=7)[:2], ("custom", 7))
        self.assertEqual(diagnose.plan("custom", 3, ["counters", "counters"]), ("custom", 3, ("counters",)))
        for bad in (("long",), ("standard", 0), ("standard", 121), ("custom", 5, ["everything"])):
            with self.assertRaises(diagnose.DiagnoseError):
                diagnose.plan(*bad)


class Watching(Temp):
    def test_a_full_disk_stops_the_samples_and_says_so(self):
        watch = diagnose.Watch(self.dir / "watch.csv")
        watch.writer = mock.Mock()
        watch.writer.writerow.side_effect = OSError(errno.ENOSPC, "full")
        self.assertEqual(watch.add(2.0, MB, MB)["t"], 2.0)
        watch.add(4.0, MB, MB)
        self.assertEqual(len(watch.problems), 1)
        self.assertIn("the disk is full", watch.problems[0])

    def test_memory_details_from_another_module_go_into_the_file(self):
        pressure = types.SimpleNamespace(sample=lambda pid: {"commit_used_gb": 9.5, "game_ram_gb": 99, "junk": 1,
                                                             "vram_shared_gb": None})
        with mock.patch.object(diagnose, "_pressure", return_value=pressure):
            watch = diagnose.Watch(self.dir / "watch.csv", detail=True)
        watch.add(2.0, 2 * 1024 ** 3, None, pid=5)
        watch.close()
        series = analysis.read_watch(self.dir / "watch.csv")
        self.assertEqual((series["commit_used_gb"], series["game_ram_gb"]), ({2: 9.5}, {2: 2.0}))
        self.assertNotIn("vram_shared_gb", series)

    def test_memory_details_that_fail_are_given_up_on_and_said(self):
        pressure = types.SimpleNamespace(sample=mock.Mock(side_effect=ValueError("no")))
        with mock.patch.object(diagnose, "_pressure", return_value=pressure):
            watch = diagnose.Watch(self.dir / "watch.csv", detail=True)
        for at in range(6):
            watch.add(at, MB, MB, pid=5)
        watch.close()
        self.assertEqual((pressure.sample.call_count, len(watch.problems)), (3, 1))

    def test_a_missing_module_is_said(self):
        with mock.patch.object(diagnose, "_pressure", return_value=None):
            watch = diagnose.Watch(self.dir / "watch.csv", detail=True)
        watch.close()
        self.assertIn("memory details", watch.problems[0])


class Inventory(Temp):
    def setUp(self):
        super().setUp()
        self.game = self.dir / "steamapps/common/Palworld"
        self.win = self.game / "Pal/Binaries/Win64"
        self.put("Pal/Binaries/Win64/Palworld-Win64-Shipping.exe", age=10)
        for target, value in (("game_running", False),):
            patcher = mock.patch.object(system, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def put(self, relative, text="x", age=1):
        path = self.game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        stamp = 1_700_000_000 - age * 86400
        os.utime(path, (stamp, stamp))
        return path

    def loader(self, age=1):
        self.put("Pal/Binaries/Win64/dwmapi.dll", age=age)
        self.put("Pal/Binaries/Win64/ue4ss/UE4SS.dll", age=age)
        self.put("Pal/Binaries/Win64/ue4ss/Mods/mods.txt", "Cheat : 1\nOff : 0\n")
        self.put("Pal/Binaries/Win64/ue4ss/Mods/Cheat/Scripts/main.lua")
        self.put("Pal/Binaries/Win64/ue4ss/Mods/Off/Scripts/main.lua")

    def named(self):
        return {item["name"]: item for item in facts.states(self.game)["items"]}

    def test_a_clean_game_has_nothing(self):
        self.assertEqual(facts.states(self.game), {"items": [], "problems": []})
        self.assertEqual(facts.can_set_aside(self.game), [])

    def test_installed_enabled_loaded_and_active_are_told_apart(self):
        self.loader()
        items = self.named()
        self.assertEqual([items["Cheat"][s] for s in facts.STAGES], [True, True, True, None, None])
        self.assertEqual(items["Off"]["enabled"], False)
        self.assertIsNone(items["UE4SS (mod loader)"]["active"])
        log = self.put("Pal/Binaries/Win64/ue4ss/UE4SS.log", "UE4SS - v3.0.1\nStarting Lua mod 'Cheat'\n", age=0)
        items = self.named()
        self.assertEqual((items["Cheat"]["loaded"], items["Off"]["loaded"], items["UE4SS (mod loader)"]["active"]),
                         (True, False, True))
        os.utime(log, (1_600_000_000,) * 2)  # Before the game's last update: it was loaded once, not seen since.
        self.assertEqual(self.named()["UE4SS (mod loader)"]["active"], None)

    def test_leftovers_duplicates_and_files_from_before_an_update(self):
        self.put("Pal/Binaries/Win64/Mods/Old/Scripts/main.lua")
        found = facts.states(self.game)
        self.assertIn("leftovers", " ".join(found["problems"]))
        self.assertEqual(found["items"][0]["loaded"], False)
        self.loader(age=30)
        self.put("Pal/Binaries/Win64/xinput1_3.dll", age=30)
        self.put("Pal/Binaries/Win64/Mods/Cheat/Scripts/main.lua")
        text = facts.states_text(facts.states(self.game))
        for word in ("two places", "Both dwmapi.dll", "before the last game update"):
            self.assertIn(word, text)

    def test_set_aside_moves_and_put_back_restores_exactly(self):
        self.loader()
        before = sorted(p.relative_to(self.game).as_posix() for p in self.game.rglob("*") if p.is_file())
        offered = {item["id"] for item in facts.can_set_aside(self.game)}
        self.assertEqual(offered, {"loader", "mod:ue4ss/Mods/Cheat", "mod:ue4ss/Mods/Off"})
        record = facts.set_aside(self.game, "loader")
        self.assertFalse((self.win / "dwmapi.dll").exists())
        self.assertTrue((self.game / facts.ASIDE / record["record"] / "files/Pal/Binaries/Win64/dwmapi.dll").is_file())
        mod = facts.set_aside(self.game, "mod:ue4ss/Mods/Cheat")
        self.assertEqual(len(facts.set_aside_list(self.game)), 2)
        for one in (record, mod):
            self.assertEqual(facts.put_back(self.game, one["record"]), [])
        after = sorted(p.relative_to(self.game).as_posix() for p in self.game.rglob("*")
                       if p.is_file() and facts.ASIDE not in p.parts)
        self.assertEqual(after, before)
        self.assertEqual(facts.set_aside_list(self.game), [])

    def test_set_aside_refuses_a_running_game_game_files_and_unknown_names(self):
        self.loader()
        for key in ("proxy:Palworld-Win64-Shipping.exe", "../..", "mod:ue4ss/Mods/Nope", "pak:Pal-Windows.pak"):
            with self.assertRaises(ValueError):
                facts.set_aside(self.game, key)
        with mock.patch.object(system, "game_running", return_value=True), self.assertRaisesRegex(RuntimeError, "close"):
            facts.set_aside(self.game, "loader")
        self.assertTrue((self.win / "dwmapi.dll").is_file())

    def test_put_back_never_overwrites(self):
        self.loader()
        record = facts.set_aside(self.game, "loader")
        self.put("Pal/Binaries/Win64/dwmapi.dll", "new one")
        left = facts.put_back(self.game, record["record"])
        self.assertIn("something is there again", left[0])
        self.assertEqual((self.win / "dwmapi.dll").read_text(), "new one")
        self.assertEqual(len(facts.set_aside_list(self.game)), 1)  # The old copy is still recorded.

    def test_a_record_cannot_send_a_file_outside_the_game(self):
        self.loader()
        record = facts.set_aside(self.game, "loader")
        store = self.game / facts.ASIDE / record["record"]
        data = json.loads((store / "record.json").read_text())
        data["moved"] = ["../../../escape.dll"]
        (store / "record.json").write_text(json.dumps(data))
        self.assertIn("not a place inside", facts.put_back(self.game, record["record"])[0])
        self.assertFalse((self.dir / "escape.dll").exists())

    def test_a_stop_in_the_middle_can_still_be_undone(self):
        self.loader()
        self.put("Pal/Binaries/Win64/xinput1_3.dll")
        before = sorted(p.name for p in self.win.iterdir())
        real = os.rename

        def rename(source, target):
            real(source, target)
            raise KeyboardInterrupt  # As if the PC went off right after the first file.

        with mock.patch.object(os, "rename", rename), self.assertRaises(KeyboardInterrupt):
            facts.set_aside(self.game, "loader")
        record, = facts.set_aside_list(self.game)
        self.assertEqual(facts.put_back(self.game, record["record"]), [])
        self.assertEqual(sorted(p.name for p in self.win.iterdir()), before)

    def test_a_move_that_fails_leaves_nothing_half_moved(self):
        self.loader()
        self.put("Pal/Binaries/Win64/xinput1_3.dll")
        real = os.rename

        def rename(source, target):
            if str(source).endswith("xinput1_3.dll"):
                raise PermissionError("in use")
            real(source, target)

        with mock.patch.object(os, "rename", rename), mock.patch.object(os, "replace", real), \
                self.assertRaisesRegex(RuntimeError, "could not move"):
            facts.set_aside(self.game, "loader")
        self.assertTrue((self.win / "dwmapi.dll").is_file())
        self.assertEqual(facts.set_aside_list(self.game), [])


class Menu(Temp):
    class Front:
        """Answers from a list, and remembers the screens."""

        windows = False

        def __init__(self, answers, yes=False):
            self.answers, self.yes, self.seen, self.messages = list(answers), yes, [], []

        def choose(self, screen, back="Back"):
            self.seen.append(screen)
            return self.answers.pop(0) if self.answers else None

        def confirm(self, title, text, yes):
            return self.yes

        def message(self, title, text):
            self.messages.append(text)

    def test_the_first_screen_keeps_its_numbers(self):
        with mock.patch.object(session, "unfinished", return_value=[]):
            plain = [item.label for item in menu.top().items]
        with mock.patch.object(session, "unfinished", return_value=["route"]):
            more = [item.label for item in menu.top().items]
        self.assertEqual(more[:len(plain)], plain)
        self.assertEqual(plain, ["Diagnose my game", "Optimize my game", "Check PC", "Check mod conflicts",
                                 "Manage optimization modules", "View results", "Export diagnostics", "Restore original settings"])
        self.assertEqual(more, plain)
        with mock.patch.object(session, "unfinished", return_value=["route"]):
            self.assertTrue(any("route" in item.label for item in menu.results(None).items))

    def test_walking_the_menu(self):
        ran = []
        front = self.Front([0, 2, 6, 7, 0], yes=True)  # Diagnose; Check PC; Export; Restore > Restore.
        menu.Menu(ran.append, lambda: True, front).show()
        self.assertEqual(ran, [["diagnose", "--from-menu"], ["check"], ["bundle"], ["restore"]])

    def test_nothing_is_done_without_a_yes(self):
        ran = []
        menu.Menu(ran.append, lambda: True, self.Front([7, 0, 3], yes=False)).show()
        self.assertEqual(ran, [])

    def test_a_screen_that_cannot_be_built_says_why(self):
        front = self.Front([4, 3])
        with mock.patch.object(facts, "game_dir", return_value=None):
            menu.Menu(lambda command: None, lambda: True, front).show()
        self.assertEqual(len(front.messages), 2)

    def test_every_plan_state_has_its_choices(self):
        plan = {"target_fps": 30, "next": "Do this.", "steps": [1]}
        for state, first in ((None, "Make a plan for a steady 30 FPS"), ("needs-baseline", "Make a plan for a steady 30 FPS"),
                             ("proposed", "Apply the plan"), ("applied", "Compare"), ("kept", "Make a plan for a steady 30 FPS")):
            with mock.patch.object(menu.autotune, "standing", return_value=state and {**plan, "state": state}):
                screen = menu.optimize(None)
            self.assertEqual(screen.items[0].label, first)
            for item in screen.items:
                if isinstance(item.action, list):
                    cli.build_parser().parse_args(item.action)

    def test_mods_are_only_moved_after_a_yes(self):
        item = {"id": "loader", "title": "UE4SS", "what": "A mod loader", "paths": ["Pal/Binaries/Win64/dwmapi.dll"]}
        for yes, ran in ((False, []), (True, [["set-aside", "loader", "--yes"]])):
            done = []
            with mock.patch.object(facts, "game_dir", return_value=self.dir), \
                    mock.patch.object(facts, "can_set_aside", return_value=[item]):
                menu.Menu(done.append, lambda: True, self.Front([3, 0], yes=yes)).show()
            self.assertEqual(done, ran)

    def test_output_is_shown_again_in_a_window(self):
        front = self.Front([0])
        front.windows = True
        with contextlib.redirect_stdout(io.StringIO()):
            menu.Menu(lambda command: print("all good"), lambda: True, front).show()
        self.assertEqual(front.messages, ["all good"])


class Dialogs(unittest.TestCase):
    SCREEN = menu.Screen("Title <x>", "A & B", [menu.Item("One", "note", None), menu.Item("Two", "", None)])

    def test_the_terminal_explains_a_wrong_number(self):
        with mock.patch("builtins.input", side_effect=["9", "x", "2"]), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(dialogs.Terminal().choose(self.SCREEN), 1)
        self.assertEqual(out.getvalue().count("There is no choice"), 2)

    def test_the_first_screen_ends_with_its_last_number_only(self):
        for typed, wanted in ((["", "3"], None), (["2"], 1), (["0"], None)):
            with mock.patch("builtins.input", side_effect=typed), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(dialogs.Terminal().choose(self.SCREEN, "Exit"), wanted)
            self.assertIn("  3. Exit", out.getvalue())

    def test_a_failing_dialog_gives_way_to_the_terminal_for_good(self):
        broken = mock.Mock()
        broken.choose.side_effect = OSError("no display")
        with mock.patch.object(dialogs, "native", return_value=broken):
            front = dialogs.Front("dialog")
        with mock.patch("builtins.input", return_value="1"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(front.choose(self.SCREEN), 0)
            self.assertEqual(front.choose(self.SCREEN), 0)
        self.assertEqual(broken.choose.call_count, 1)
        self.assertFalse(front.windows)

    def test_the_terminal_is_used_unless_dialogs_were_asked_for(self):
        with mock.patch.dict("os.environ", {"PALKIT_UI": ""}), \
                mock.patch.object(dialogs, "native", side_effect=AssertionError("not asked")):
            self.assertFalse(dialogs.Front().windows)
        with mock.patch.dict("os.environ", {"DISPLAY": ":0"}), mock.patch("shutil.which", return_value=None), \
                mock.patch("sys.platform", "linux"):
            self.assertIsNone(dialogs.native())

    def test_what_zenity_is_told(self):
        done = mock.Mock(returncode=0, stdout="2\n", stderr="")
        with mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual(dialogs.Zenity("zenity").choose(self.SCREEN), 1)
        self.assertIn("--text=Title &lt;x&gt;\nA &amp; B", run.call_args[0][0])
        for code, stderr in ((5, ""), (-9, ""), (1, "Gtk-WARNING: cannot open display: :0")):
            done.returncode, done.stderr = code, stderr
            with mock.patch("subprocess.run", return_value=done), self.assertRaises(OSError):
                dialogs.Zenity("zenity").choose(self.SCREEN)


class Sound(unittest.TestCase):
    def test_the_sound_is_a_real_wave_file(self):
        data = ui.tones((660, 990))
        self.assertEqual((data[:4], data[8:12]), (b"RIFF", b"WAVE"))


if __name__ == "__main__":
    unittest.main()
