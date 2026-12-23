"""Save reader and ammo verdicts, on synthetic saves only."""

import contextlib
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import saves

from palkit import __main__ as cli
from palkit import ammo, savefile

SHELL = shutil.which("powershell") or shutil.which("pwsh")
GUN, SPARE, WEAPONS, BAG = 1, 2, 10, 11


def world(loaded=30, carried=100, gun_record=True, spare=7, wear=0):
    records = [saves.weapon(SPARE, "Handgun", spare), saves.armor(3, "ClothArmor")]
    if gun_record:
        records.append(saves.weapon(GUN, "AssaultRifle", loaded, ["Skill_A"], 500.0 - wear))
    return saves.level(records, {
        WEAPONS: [saves.slot(0, 1, "AssaultRifle", GUN), saves.slot(1, 1, "Handgun", SPARE)],
        BAG: [saves.slot(0, carried, "AssaultRifleBullet"), saves.slot(1, 5, "Wood"), saves.slot(2, 1, "ClothArmor", 3)],
        99: [saves.slot(0, 5000, "AssaultRifleBullet")]})


class SaveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def pair(self, before, after):
        for name, data in (("before", before), ("after", after)):
            (self.dir / name / "Players").mkdir(parents=True, exist_ok=True)
            (self.dir / name / "Level.sav").write_bytes(data)
            (self.dir / name / "Players" / "1.sav").write_bytes(saves.player(WEAPONS, BAG))
        return self.dir

    def verdict(self, *after, **kwargs):
        result = ammo.judge(self.pair(world(), world(*after, **kwargs)), 10)
        return result["verdict"].split(":")[0], result

    def test_verdicts(self):
        self.assertEqual(self.verdict(20, 100)[0], "NORMAL IN THE SAVE")
        self.assertEqual(self.verdict(30, 90)[0], "NORMAL IN THE SAVE")
        self.assertEqual(self.verdict(30, 100, wear=5)[0], "BUG CONFIRMED IN THE SAVE")
        self.assertEqual(self.verdict(30, 100)[0], "UNCLEAR")
        self.assertEqual(self.verdict(26, 100)[0], "PARTLY WRONG")
        self.assertEqual(self.verdict(30, 160)[0], "UNCLEAR")

    def test_chest_ammo_is_not_counted(self):
        _, result = self.verdict(20, 100)
        self.assertEqual((result["loaded"], result["carried"]), ([37, 27], [100, 100]))

    def test_missing_record_is_reported(self):
        _, result = self.verdict(gun_record=False)
        self.assertIn("record that does not exist", result["broken"][0]["text"])
        self.assertIn("DAMAGED RECORDS", ammo.to_text(result))

    def test_damage_elsewhere_is_not_blamed(self):
        broken = saves.level([saves.weapon(GUN, "AssaultRifle", 30)], {
            WEAPONS: [saves.slot(0, 1, "AssaultRifle", GUN)], BAG: [saves.slot(0, 100, "AssaultRifleBullet")],
            99: [saves.slot(0, 1, "Musket", 77)]})
        result = ammo.judge(self.pair(broken, broken), 10)
        self.assertEqual((len(result["broken"]), len(result["problems"])), (0, 1))
        self.assertIn("none on items he carries", ammo.to_text(result))

    def test_impossible_bullet_count(self):
        problems = savefile.find_problems(savefile.read_world(savefile.decompress(world(loaded=999999))))
        self.assertEqual([p["item"] for p in problems], ["AssaultRifle"])

    def test_wrong_and_shared_records(self):
        data = saves.level([saves.weapon(1, "Handgun", 5), saves.weapon(2, "Musket", 1), saves.weapon(2, "Musket", 1)],
                           {1: [saves.slot(0, 1, "Musket", 1), saves.slot(1, 1, "Handgun", 1), saves.slot(2, 1, "Musket"),
                                saves.slot(3, 0, "Wood")]})
        text = " ".join(p["text"] for p in savefile.find_problems(savefile.read_world(savefile.decompress(data))))
        for part in ("belongs to another item", "two items share", "two records share", "has no record", "holds 0"):
            self.assertIn(part, text)

    def test_healthy_world_has_no_problems(self):
        self.assertEqual(savefile.find_problems(savefile.read_world(savefile.decompress(world()))), [])

    def test_damaged_files_never_crash(self):
        """Random damage must give a result or a SaveError, never another exception or a hang."""
        good = savefile.decompress(world())
        rng = random.Random(1)
        for _ in range(400):
            bad = bytearray(good)
            for _ in range(rng.randint(1, 6)):
                bad[rng.randrange(len(bad))] = rng.randrange(256)
            with contextlib.suppress(savefile.SaveError):
                savefile.find_problems(savefile.read_world(bytes(bad[:rng.randint(50, len(bad))])))
        for junk in (b"", b"x" * 11, b"x" * 200, saves.pack(b"nope")):
            with self.assertRaises(savefile.SaveError):
                savefile.decompress(junk)

    def test_oodle_reader_missing_is_explained(self):
        blob = b"\0" * 8 + b"PlM1" + b"x" * 40
        with mock.patch.dict(sys.modules, {"ooz": None}), self.assertRaisesRegex(savefile.SaveError, "pyooz"):
            savefile.decompress(blob)

    def test_command_reads_a_zip_with_windows_separators(self):
        self.pair(world(), world(30, 100, wear=5))
        target = self.dir / "t.zip"
        with zipfile.ZipFile(target, "w") as archive:
            for file in [p for p in self.dir.rglob("*") if p.is_file() and p != target]:
                archive.writestr(str(file.relative_to(self.dir)).replace("/", "\\"), file.read_bytes())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["ammo-check", str(target)]), 0)
        self.assertIn("BUG CONFIRMED", out.getvalue())
        self.assertIn("show wear: AssaultRifle", out.getvalue())

    @unittest.skipUnless(SHELL, "PowerShell is not installed")
    def test_guided_tool_stops_with_a_reason(self):
        """No saves, no world, and a different world loaded. The saves stay as they were each time."""
        for name, wanted in (("nothing", "No Palworld saves"), ("empty", "run this on the host's PC"),
                             ("other", "Was another world loaded?")):
            saved, out = self.dir / name, self.dir / f"{name}-out"
            out.mkdir()
            if name != "nothing":
                (saved / "SaveGames/1/W/backup/world").mkdir(parents=True)
                (saved / "SaveGames/1/W/backup/world/Level.sav").write_bytes(b"old copy")
            if name == "other":
                (saved / "SaveGames/1/W/Level.sav").write_bytes(b"world")
            before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in saved.rglob("*")}
            done = subprocess.run(
                [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "diagnostics/ammo/Test-PalAmmo.ps1"),
                 "-SavedPath", str(saved), "-OutputFolder", str(out)],
                input="\n" * 9, capture_output=True, text=True, check=False)
            with self.subTest(name):
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(wanted, done.stdout)
                self.assertIn("Nothing in your saves was changed", done.stdout)
                self.assertEqual({p: (p.stat().st_mtime_ns, p.stat().st_size) for p in saved.rglob("*")}, before)
                self.assertEqual(list(out.glob("*.zip")), [])

    @unittest.skipUnless(SHELL, "PowerShell is not installed")
    def test_guided_tool_end_to_end(self):
        """Plays the brother's part: the world changes while the tool waits for the game."""
        saved = self.dir / "Saved"
        live = saved / "SaveGames" / "76561190000000001" / "WORLD"
        (live / "Players").mkdir(parents=True)
        (live / "backup" / "x").mkdir(parents=True)
        (live / "Level.sav").write_bytes(world())
        (live / "backup" / "x" / "Level.sav").write_bytes(b"old")
        (live / "Players" / "1.sav").write_bytes(saves.player(WEAPONS, BAG))
        os.utime(live / "Level.sav", (time.time() - 60,) * 2)
        out = self.dir / "out"
        out.mkdir()
        process = subprocess.Popen(
            [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "diagnostics/ammo/Test-PalAmmo.ps1"),
             "-SavedPath", str(saved), "-OutputFolder", str(out)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        watchdog = threading.Timer(60, process.kill)
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        process.stdin.write("\n")
        process.stdin.flush()
        for _ in range(300):
            if list(out.glob("*/before/Players/1.sav")):
                break
            time.sleep(0.1)
        time.sleep(0.5)
        (live / "Level.sav").write_bytes(world(20, 100))
        kept = {p: p.read_bytes() for p in saved.rglob("*") if p.is_file()}
        text, _ = process.communicate("\n10\nAssault Rifle\n2\n2\n1\n")
        self.assertEqual(process.returncode, 0, text)
        self.assertEqual(kept, {p: p.read_bytes() for p in saved.rglob("*") if p.is_file()}, "saves must not change")
        result = ammo.judge(next(out.glob("*.zip")), 10)
        self.assertTrue(result["verdict"].startswith("NORMAL"), result)
        self.assertIn("gun: Assault Rifle", result["notes"])


if __name__ == "__main__":
    unittest.main()
