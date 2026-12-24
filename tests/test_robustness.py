"""Robustness checks: damaged files, missing folders, refused writes, and a seeded fuzz of the parsers.

Synthetic data only. Run: python3 -m unittest discover -s tests
"""

import errno
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from palkit import backup, bundle, captures, profiles, recorder, report, session, system  # noqa: E402

SETTING = [{"id": "x", "cvar": "r.Foo", "value": 2}]
ORIGINALS = {  # table: (name, bytes of Engine.ini before palkit, or None for no file)
    "missing": None,
    "empty": b"",
    "plain": b"[SystemSettings]\nr.Bar=1\n\n[/Script/Engine.Engine]\nbFoo=True\n",
    "crlf_no_newline_end": b"[ConsoleVariables]\r\nr.Bar=1",
    "bom": b"\xef\xbb\xbf[ConsoleVariables]\nr.Bar=1\n",
    "utf16": "[ConsoleVariables]\r\nr.Bar=1\r\n".encode("utf-16"),
    "binary_junk": bytes(range(256)),
}
FUZZ_SEED = 20261223
FUZZ_ROUNDS = 150


def reshape(rng, value):
    """Valid JSON of the wrong shape: one random part replaced by something else, or missing."""
    if isinstance(value, (dict, list)) and value and rng.random() < 0.8:
        value = value.copy()
        key = rng.choice(list(value)) if isinstance(value, dict) else rng.randrange(len(value))
        if rng.random() < 0.2:
            del value[key]
        else:
            value[key] = reshape(rng, value[key])
        return value
    return rng.choice([None, True, -1, 10 ** 30, 1.5, "", "x", [], [1], ["x"], [None], {}, {"x": 1}])


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)


class ApplyRemoveRoundTrip(Folder):
    def test_remove_restores_the_exact_bytes(self):
        for name, original in ORIGINALS.items():
            with self.subTest(original=name):
                ini = self.dir / name / "Engine.ini"
                ini.parent.mkdir()
                if original is not None:
                    ini.write_bytes(original)
                profiles.apply(ini, SETTING)
                self.assertIn("r.Foo", profiles.status(ini))
                profiles.remove(ini)
                if original is None:
                    self.assertFalse(ini.exists())
                else:
                    self.assertEqual(ini.read_bytes(), original)
                self.assertFalse((ini.parent / profiles.STATE_NAME).exists())

    def test_apply_twice_then_remove_restores(self):
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        profiles.apply(ini, SETTING)
        profiles.apply(ini, SETTING)
        profiles.remove(ini)
        self.assertEqual(ini.read_bytes(), ORIGINALS["plain"])

    def test_value_changed_by_hand_is_kept(self):
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        profiles.apply(ini, SETTING)
        ini.write_text(ini.read_text().replace("r.Foo=2", "r.Foo=7"), encoding="utf-8")
        self.assertEqual(profiles.remove(ini), ["r.Foo"])
        self.assertIn("r.Foo=7", ini.read_text())


class DamagedRecords(Folder):
    """Each damaged palkit-state.json gives a short, plain message, never a traceback."""

    DAMAGE = [
        ("not json", b"{not json"),
        ("not utf-8", b"\xff\xfe\x00{"),
        ("list instead of object", b"[1, 2]"),
        ("applied is a list", b'{"applied": [1]}'),
        ("null", b"null"),
        ("no value", b'{"applied": {"r.Foo": {"previous": []}}}'),
        ("written is text", b'{"applied": {"r.Foo": {"previous": [], "value": "1"}}, "written": "x"}'),
    ]

    def test_bad_state_file_gives_profile_error(self):
        for name, junk in self.DAMAGE:
            with self.subTest(damage=name):
                ini = self.dir / name / "Engine.ini"
                ini.parent.mkdir()
                ini.write_bytes(ORIGINALS["plain"])
                (ini.parent / profiles.STATE_NAME).write_bytes(junk)
                with self.assertRaises(profiles.ProfileError):
                    profiles.status(ini)


class RefusedWrites(Folder):
    def test_read_only_engine_ini_is_refused_with_advice(self):
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        os.chmod(ini, 0o444)
        self.addCleanup(os.chmod, ini, 0o644)
        with self.assertRaisesRegex(profiles.ProfileError, "read-only"):
            profiles.apply(ini, SETTING)
        self.assertEqual(ini.read_bytes(), ORIGINALS["plain"])

    def test_a_full_disk_leaves_no_false_record(self):
        ini, write = self.dir / "Engine.ini", profiles._replace
        ini.write_bytes(ORIGINALS["plain"])

        def full(path, data):
            if path == ini:
                raise OSError(errno.ENOSPC, "No space left on device")
            write(path, data)
        with mock.patch.object(profiles, "_replace", full), self.assertRaises(OSError):
            profiles.apply(ini, SETTING)
        self.assertEqual([path.name for path in self.dir.iterdir()], ["Engine.ini"])
        profiles.apply(ini, SETTING)
        with mock.patch.object(profiles, "_replace", full), self.assertRaises(OSError):
            profiles.apply(ini, [{"id": "y", "cvar": "r.New", "value": 1}])
        self.assertEqual(list(profiles.status(ini)), ["r.Foo"])
        profiles.remove(ini)
        self.assertEqual(ini.read_bytes(), ORIGINALS["plain"])

    def test_a_failed_bundle_leaves_no_file(self):
        with mock.patch.object(bundle, "_texts", side_effect=OSError(errno.ENOSPC, "full")), self.assertRaises(OSError):
            bundle.create(self.dir / "out.zip")
        self.assertEqual(list(self.dir.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "making a link needs extra rights on Windows")
    def test_a_link_that_loops_stops_the_backup_before_it_copies(self):
        world = self.dir / "SaveGames" / "0" / "world"
        world.mkdir(parents=True)
        (world / "Level.sav").write_bytes(b"x")
        (world / "loop").symlink_to(world.parent)
        with mock.patch.object(system, "game_running", return_value=False), \
                self.assertRaisesRegex(backup.BackupError, "loop leads back"):
            backup.backup(self.dir / "SaveGames", self.dir / "copies")
        self.assertFalse((self.dir / "copies").exists())

    @unittest.skipIf(os.name == "nt", "making a link needs extra rights on Windows")
    def test_two_folders_that_link_to_each_other_stop_the_backup_too(self):
        for name, other in (("one", "two"), ("two", "one")):
            (self.dir / name).mkdir()
            (self.dir / name / "other").symlink_to(self.dir / other)
        with self.assertRaisesRegex(backup.BackupError, "leads back"):
            backup._files(self.dir / "one")

    @unittest.skipIf(os.name == "nt", "making a link needs extra rights on Windows")
    def test_a_world_kept_on_another_drive_is_still_copied(self):
        (self.dir / "saves").mkdir()
        (self.dir / "drive" / "world").mkdir(parents=True)
        (self.dir / "drive" / "world" / "Level.sav").write_bytes(b"x")
        (self.dir / "saves" / "world").symlink_to(self.dir / "drive" / "world")
        self.assertEqual([p.name for p in backup._files(self.dir / "saves")], ["Level.sav"])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "needs POSIX permissions and a non-root user")
    def test_unwritable_folder_leaves_engine_ini_alone(self):
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        os.chmod(self.dir, 0o555)
        self.addCleanup(os.chmod, self.dir, 0o755)
        with self.assertRaises(OSError):
            profiles.apply(ini, SETTING)
        os.chmod(self.dir, 0o755)
        self.assertEqual(ini.read_bytes(), ORIGINALS["plain"])


class CommandLine(Folder):
    """Each command with a missing requirement exits 1 with one 'Error:' line and no traceback."""

    CASES = [  # (arguments, exit code, text that must appear on stdout or stderr)
        (["apply", "low-end"], 1, "Palworld was not found"),
        (["remove"], 1, "Palworld was not found"),
        (["status"], 1, "Palworld was not found"),
        (["compare", "no-such-scenario"], 1, "Error: "),
    ]

    def test_no_palworld_gives_one_line_and_no_traceback(self):
        for args, code, text in self.CASES:
            with self.subTest(args=args):
                env = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "TEMP") if name in os.environ}
                env.update(HOME=str(self.dir), TMPDIR=str(self.dir), USERPROFILE=str(self.dir))
                done = subprocess.run([sys.executable, "-B", "-m", "palkit", *args], cwd=str(ROOT), env=env,
                                      capture_output=True, text=True, timeout=60)
                self.assertNotIn("Traceback", done.stderr + done.stdout)
                if os.name == "nt":  # The settings folder has a fixed place there, so the answers differ.
                    self.assertIn(done.returncode, (0, 1))
                    continue
                self.assertEqual(done.returncode, code, done.stderr + done.stdout)
                self.assertIn(text, done.stderr + done.stdout)

    def test_starts_when_no_temporary_file_can_be_made(self):
        """A full disk must not stop palkit from starting, or the changes could not be undone."""
        start = ("import tempfile, runpy, sys\n"
                 "def full(*args, **kwargs): raise FileNotFoundError(2, 'No usable temporary directory found')\n"
                 f"tempfile.gettempdir = full\nsys.path.insert(0, {str(ROOT)!r})\nsys.argv = ['palkit', 'list']\n"
                 "runpy.run_module('palkit', run_name='__main__')")
        done = subprocess.run([sys.executable, "-B", "-c", start], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("potato", done.stdout)

    def test_an_incomplete_package_says_so(self):
        for missing, command in (("palkit/stats.py", "list"), ("palkit/ui.py", "list"), ("config/settings.json", "list"),
                                 ("palkit/system.py", "info"), ("palkit/profiles.py", "status")):
            with self.subTest(missing=missing):
                kit = self.dir / missing.replace("/", "-")
                for name in ("palkit", "config"):
                    shutil.copytree(ROOT / name, kit / name, ignore=shutil.ignore_patterns("__pycache__"))
                if command == "list":
                    (kit / missing).unlink()
                else:  # A full disk leaves empty files, which are valid Python.
                    (kit / missing).write_text("")
                # The packaged Python always finds its own palkit, so name the copy to start.
                start = (f"import runpy, sys; sys.path.insert(0, {str(kit)!r}); sys.argv = ['palkit', {command!r}]; "
                         "runpy.run_module('palkit', run_name='__main__')")
                done = subprocess.run([sys.executable, "-B", "-c", start], cwd=kit, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, 1)
                self.assertNotIn("Traceback", done.stderr)
                self.assertRegex(done.stderr, "Extract the whole (palkit )?package again")


    def test_bundles_made_at_the_same_moment_are_all_whole(self):
        target = self.dir / "same.zip"
        made = [subprocess.Popen([sys.executable, "-B", "-m", "palkit", "bundle", "--output", str(target)], cwd=str(ROOT),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for _ in range(3)]
        for process in made:
            output = process.communicate(timeout=60)[0]
            self.assertEqual(process.returncode, 0, output)
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
        self.assertEqual([p.name for p in self.dir.iterdir()], ["same.zip"])


class Parsers(Folder):
    """Fuzz: random damage to valid files. Only the documented error types may escape."""

    ALLOWED = (ValueError, OSError, RuntimeError)

    def damage(self, rng, data):
        data = bytearray(data)
        for _ in range(rng.randint(1, 6)):
            action = rng.random()
            if action < 0.4 and data:
                data[rng.randrange(len(data))] = rng.randrange(256)
            elif action < 0.6 and data:
                del data[rng.randrange(len(data)):]
            elif action < 0.8:
                position = rng.randrange(len(data) + 1)
                data[position:position] = bytes([rng.randrange(256)])
            else:
                data += bytes(rng.randrange(256) for _ in range(rng.randint(0, 40)))
        return bytes(data)

    def damage_json(self, rng, value):
        return json.dumps(reshape(rng, value)).encode() if rng.random() < 0.6 else self.damage(rng, json.dumps(value).encode())

    def check(self, label, call, path):
        try:
            call(path)
        except self.ALLOWED:
            pass
        except Exception as error:  # Any other type is a parser bug.
            self.fail(f"{label}: {type(error).__name__}: {str(error)[:120]}")

    def test_fuzz_frame_and_counter_files(self):
        rng = random.Random(FUZZ_SEED)
        frames = b"fps,frametime,cpu_load\n" + b"".join(b"60,16.6,20\n" for _ in range(40))
        path = self.dir / "frames.csv"
        for _ in range(FUZZ_ROUNDS):
            path.write_bytes(self.damage(rng, frames))
            self.check("read_frames", captures.read_frames, path)
            self.check("read_counters", captures.read_counters, path)

    def test_fuzz_game_settings(self):
        rng = random.Random(FUZZ_SEED + 1)
        text = b"[/Script/Pal.PalGameUserSettings]\nResolutionSizeX=1920\nFullscreenMode=0\n"
        path = self.dir / "GameUserSettings.ini"
        for _ in range(FUZZ_ROUNDS):
            path.write_bytes(self.damage(rng, text))
            self.check("game_settings", system.game_settings, path)

    def test_fuzz_state_and_session_json(self):
        rng = random.Random(FUZZ_SEED + 2)
        state = {"applied": {"r.Foo": {"previous": ["r.Foo=1"], "value": "2", "ours": ["2"]}}, "written": ["ab"],
                 "file": "Engine.ini", "original": "ab", "own_section": True}
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        scenario_root = self.dir / "results"
        plan = {"scenario": "fuzz", "arms": ["vanilla"], "seconds": 5, "laps": 1, "ini": str(ini),
                           "steps": [{"arm": "vanilla", "warmup": True}], "done": 0, "incidents": []}
        for _ in range(FUZZ_ROUNDS):
            record = ini.parent / profiles.STATE_NAME
            record.write_bytes(self.damage_json(rng, state))
            ini.write_bytes(ORIGINALS["plain"])
            self.check("profiles.apply", lambda path: profiles.apply(path, SETTING), ini)
            record.write_bytes(self.damage_json(rng, state))
            ini.write_bytes(ORIGINALS["plain"])
            self.check("profiles.status", profiles.status, ini)
            ini.write_bytes(ORIGINALS["plain"])
            self.check("profiles.remove", profiles.remove, ini)
            (scenario_root / "fuzz").mkdir(parents=True, exist_ok=True)
            (scenario_root / "fuzz" / session.STATE).write_bytes(self.damage_json(rng, plan))
            with mock.patch.object(recorder, "RESULTS", scenario_root):
                self.check("Session.load", lambda _: session.Session.load("fuzz").minutes, None)

    def test_fuzz_compare_folder(self):
        rng = random.Random(FUZZ_SEED + 3)
        frames = b"fps,frametime,cpu_load\n" + b"".join(b"60,16.6,20\n" for _ in range(120))
        meta = {"system": {"hardware": {"cpu": "x", "gpu": ["y"]}, "background": [["z", 9.0]], "on_battery": False},
                "launch": "a", "warmup": False}
        plan = {"steps": [{"arm": "vanilla"}], "done": 0, "incidents": [{"arm": "vanilla", "time": "t", "text": "x"}]}
        scenario = self.dir / "scenario"
        run = scenario / "vanilla" / "run1"
        run.mkdir(parents=True)
        for _ in range(FUZZ_ROUNDS):
            (run / "meta.json").write_bytes(self.damage_json(rng, meta))
            (run / "frames.csv").write_bytes(self.damage(rng, frames) if rng.random() < 0.3 else frames)
            (scenario / session.STATE).write_bytes(self.damage_json(rng, plan))
            self.check("report", lambda folder: report.to_markdown(report.compare(folder)), scenario)

    def test_a_number_as_graphics_name_is_refused(self):
        """Found by the fuzz test above with another seed."""
        self.assertFalse(report._sound({"hardware": {"gpu": 7.5}}))
        self.assertTrue(report._sound({"hardware": {"gpu": ["a", "b"]}, "background": [["z", 9.0]]}))


class SwapIn(unittest.TestCase):
    def test_a_file_that_windows_holds_for_a_moment_is_tried_again(self):
        with tempfile.TemporaryDirectory() as temp:
            new, old = Path(temp) / "new", Path(temp) / "old"
            real = os.replace
            for windows, refusals, works in ((True, 3, True), (True, 99, False), (False, 1, False)):
                new.write_text("new")
                old.write_text("old")
                answers = iter([PermissionError(13, "held")] * refusals)

                def replace(a, b, answers=answers):
                    error = next(answers, None)
                    if error:
                        raise error
                    real(a, b)
                with mock.patch.object(system, "IS_WINDOWS", windows), mock.patch.object(system.os, "replace", replace), \
                        mock.patch.object(system.time, "sleep"):
                    if works:
                        system.swap_in(new, old)
                    else:
                        self.assertRaises(PermissionError, system.swap_in, new, old)
                self.assertEqual(old.read_text(), "new" if works else "old")


if __name__ == "__main__":
    unittest.main()
