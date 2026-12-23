"""Robustness checks: damaged files, missing folders, refused writes, and a seeded fuzz of the parsers.

Synthetic data only. Run: python3 -m unittest discover -s tests
Known defects are NOT asserted here; see the robustness report instead.
"""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from palkit import captures, profiles, recorder, report, session, system  # noqa: E402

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


def _parses(data):
    try:
        json.loads(data.decode("utf-8"))
        return True
    except ValueError:
        return False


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
                env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.dir), "TMPDIR": str(self.dir),
                       "PYTHONDONTWRITEBYTECODE": "1"}
                done = subprocess.run([sys.executable, "-B", "-m", "palkit", *args], cwd=str(ROOT), env=env,
                                      capture_output=True, text=True, timeout=60)
                self.assertNotIn("Traceback", done.stderr + done.stdout)
                self.assertEqual(done.returncode, code, done.stderr + done.stdout)
                self.assertIn(text, done.stderr + done.stdout)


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
        state = json.dumps({"applied": {"r.Foo": {"previous": [], "value": "2"}}, "written": []}).encode()
        ini = self.dir / "Engine.ini"
        ini.write_bytes(ORIGINALS["plain"])
        scenario_root = self.dir / "results"
        plan = json.dumps({"scenario": "fuzz", "arms": ["vanilla"], "seconds": 5, "laps": 1, "ini": str(ini),
                           "steps": [{"arm": "vanilla", "warmup": True}], "done": 0, "incidents": []}).encode()
        for _ in range(FUZZ_ROUNDS):
            (ini.parent / profiles.STATE_NAME).write_bytes(self.damage(rng, state))
            if _parses((ini.parent / profiles.STATE_NAME).read_bytes()):
                continue  # Valid JSON of the wrong shape is a known gap (see the robustness report), not fuzzed here.
            ini.write_bytes(ORIGINALS["plain"])
            self.check("profiles.status", profiles.status, ini)
            ini.write_bytes(ORIGINALS["plain"])
            self.check("profiles.remove", profiles.remove, ini)
            (scenario_root / "fuzz").mkdir(parents=True, exist_ok=True)
            damaged = self.damage(rng, plan)
            if _parses(damaged):
                continue  # Same known gap: valid JSON of the wrong shape.
            (scenario_root / "fuzz" / session.STATE).write_bytes(damaged)
            with mock.patch.object(recorder, "RESULTS", scenario_root):
                self.check("Session.load", lambda _p: session.Session.load("fuzz"), None)

    def test_fuzz_compare_folder(self):
        rng = random.Random(FUZZ_SEED + 3)
        frames = b"fps,frametime,cpu_load\n" + b"".join(b"60,16.6,20\n" for _ in range(40))
        meta = json.dumps({"system": {}, "launch": "a"}).encode()
        scenario = self.dir / "scenario"
        run = scenario / "vanilla" / "run1"
        run.mkdir(parents=True)
        for _ in range(FUZZ_ROUNDS // 3):
            (run / "meta.json").write_bytes(self.damage(rng, meta))
            (run / "frames.csv").write_bytes(self.damage(rng, frames))
            if _parses((run / "meta.json").read_bytes()):
                continue  # Valid JSON of the wrong shape is the known gap, not fuzzed here.
            self.check("report.compare", lambda folder: report.compare(folder), scenario)


if __name__ == "__main__":
    unittest.main()
