"""The 'tune' and 'saves' commands, on made-up data."""

import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import palkit
import test_autotune
import test_backup
from palkit import __main__ as cli
from palkit import backup, profiles

ROOT = Path(__file__).resolve().parent.parent
Kit, Saves = test_autotune.FlowTest.__mro__[1], test_backup.RestoreTest.__mro__[1]


def run(*args, answer=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch("builtins.input", side_effect=EOFError if answer is None else [answer]):
        code = cli.main(list(args))
    return code, out.getvalue() + err.getvalue()


class StartTest(unittest.TestCase):
    def test_other_commands_do_not_load_the_web_server(self):
        code = "import sys; import palkit.__main__; print('http.server' in sys.modules, 'palkit.webui' in sys.modules)"
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, check=True)
        self.assertEqual(done.stdout.split(), ["False", "False"])

    def test_a_window_that_cannot_load_leaves_the_menu(self):
        out, loaded = io.StringIO(), vars(palkit).pop("webui", None)
        if loaded:
            self.addCleanup(setattr, palkit, "webui", loaded)
        with mock.patch.dict(sys.modules, {"palkit.webui": None}), mock.patch.object(cli, "menu", return_value=7) as menu, \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.start(), 7)
        menu.assert_called_once()
        self.assertIn("simple menu instead", out.getvalue())


class TuneTest(Kit):
    def test_the_whole_way(self):
        self.assertIn("palkit tune plan --fps 30", run("tune")[1])
        self.assertIn("needs a recording", run("tune", "plan", "--fps", "30")[1])
        for fps in (25, 25.2, 24.9, 25.1):
            self.record(fps)
        code, text = run("tune", "plan", "--fps", "30")
        self.assertEqual(code, 0)
        self.assertIn("Turn on FSR", text)
        self.assertIn("Nothing has been changed yet", text)
        self.assertEqual(run("tune", "apply")[0], 0)
        self.assertEqual(run("tune", "apply")[0], 1)
        for fps in (31, 31.2, 30.9, 31.1):
            self.record(fps)
        self.assertIn("Better (tested)", run("tune", "compare")[1])
        self.assertIn("my-tuned-for-30-fps", run("tune", "keep")[1])
        self.assertIn("applied now: my-tuned", run("tune")[1].lower())

    def test_undo_and_restore_end_a_tuning(self):
        for action in (("tune", "undo"), ("restore",), ("remove",)):
            self.engine(test_autotune.OWN)
            self.record(25)
            run("tune", "plan", "--fps", "30")
            self.assertEqual(run("tune", "apply")[0], 0)
            with mock.patch.object(cli.modules, "target", side_effect=cli.modules.ModuleError("none")):
                self.assertIn("Undone", run(*action)[1])
            self.assertEqual(self.ini(), test_autotune.OWN)
            self.assertIn("(undone)", run("tune")[1])

    def test_own_profiles_as_files(self):
        file = self.dir / "p.json"
        self.assertEqual(run("tune", "export", "potato", "--to", str(file))[0], 0)
        self.assertEqual(run("tune", "export", "potato", "--to", str(file))[0], 1)  # Never over an existing file.
        self.assertIn("my-potato", run("tune", "import", str(file))[1])
        self.assertIn("my-potato", profiles.load_config()["profiles"])
        self.assertEqual(run("tune", "delete", "my-potato")[0], 0)
        for bad in (("tune", "export"), ("tune", "import", str(self.dir / "none")), ("tune", "delete", "potato"),
                    ("tune", "plan", "--fps", "3")):
            code, text = run(*bad)
            self.assertEqual(code, 1)
            self.assertTrue(text.startswith("Error: "), text)


class SavesTest(Saves):
    def setUp(self):
        super().setUp()
        for name, value in (("BACKUPS", self.copies), ("_home", lambda: self.home)):
            mock.patch.object(backup, name, value).start()
        mock.patch.object(cli.system, "save_dir", lambda: self.home).start()

    def test_list_label_restore_and_tidy(self):
        self.assertIn("no backup yet", run("saves")[1])
        self.assertIn("Copied and verified", run("saves", "backup", "--label", "first")[1])
        name = backup.everything()[0]["name"]
        self.assertIn("[first]", run("saves")[1])
        old = self.tree(self.home)
        self.world(b"two")
        for answer in (None, "no", "y"):
            self.assertIn("Nothing was changed", run("saves", "restore", name, answer=answer)[1])
        self.assertNotEqual(self.tree(self.home), old)
        self.assertIn("Restored", run("saves", "restore", name, answer="yes")[1])
        self.assertEqual(self.tree(self.home), old)
        self.assertIn("complete", run("saves", "check")[1])
        self.assertIn("nothing to remove", run("saves", "tidy", "--yes")[1])
        self.assertIn("newest", run("saves", "delete", name, "--yes")[1])


del Kit, Saves
