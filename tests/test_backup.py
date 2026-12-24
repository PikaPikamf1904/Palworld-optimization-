"""Labels, tidying up and restoring of save backups. All saves here are made up."""

import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

from palkit import backup, system
from test_palkit import Temp

A, B, C = "20260101-120000", "20260102-120000", "20260103-120000"


class Saves(Temp):
    def setUp(self):
        super().setUp()
        self.home, self.copies = self.dir / "Saved" / "SaveGames", self.dir / "copies"
        self.running = mock.patch.object(system, "game_running", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.world(b"one")

    def world(self, data, account="7656"):
        for name in ("Level.sav", "Players/p.sav"):
            path = self.home / account / "W" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def copy(self, name, label=""):
        folder, new = backup.backup(self.home, self.copies, label)
        self.assertTrue(new)
        return folder.rename(folder.with_name(name))

    def tree(self, folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in Path(folder).rglob("*") if p.is_file()}

    def restore(self, name=A, confirmed=True):
        return backup.restore(name, confirmed, self.copies, self.home)


class ListTest(Saves):
    def test_list_shows_dates_labels_and_cut_off_copies(self):
        self.copy(A, "before  the raid\n")
        self.world(b"two", "8888")
        self.copy(B)
        (self.copies / C / "7656").mkdir(parents=True)
        (self.copies / "notes").mkdir()
        found = backup.everything(self.copies)
        self.assertEqual([e["name"] for e in found], [C, B, A])
        self.assertEqual([e["complete"] for e in found], [False, True, True])
        self.assertEqual((found[2]["label"], found[2]["when"]), ("before the raid", "2026-01-01 12:00"))
        self.assertEqual((found[1]["accounts"], found[1]["worlds"], found[1]["files"]), (2, 2, 4))
        self.assertNotIn("7656", str({k: v for e in found for k, v in e.items()}))
        self.assertEqual(backup.everything(self.dir / "none"), [])

    def test_a_backup_of_an_older_palkit_is_listed_and_restorable(self):
        folder = self.copy(A)
        backup.profiles._replace(folder / backup.MANIFEST, backup.json.dumps({"files": backup._manifest(folder)["files"]}).encode())
        self.assertEqual(backup.everything(self.copies)[0]["mb"], None)
        self.world(b"two")
        self.assertEqual(self.restore()["restored"], A)

    def test_label_reaches_an_unchanged_copy(self):
        self.copy(A)
        folder, new = backup.backup(self.home, self.copies, "keep me")
        self.assertEqual((folder.name, new, backup.everything(self.copies)[0]["label"]), (A, False, "keep me"))
        self.assertEqual(backup.verify(folder), [])

    def test_tidying_up_spares_labels_the_newest_and_foreign_files(self):
        names = [f"2026010{n}-120000" for n in range(1, 7)]
        for n, name in enumerate(names):
            self.world(bytes([n]))
            self.copy(name, "label" if n == 1 else "")
        self.assertEqual(backup.old(3, self.copies), [names[2], names[0]])
        self.assertEqual(backup.old(0, self.copies), [names[4], names[3], names[2], names[0]])  # Never the newest.
        (self.copies / names[0] / "mine.txt").write_text("x")
        left = backup.delete([names[0], names[2], names[5]], self.copies)
        self.assertEqual(set(left), {names[0], names[5]})
        self.assertFalse((self.copies / names[2]).exists())
        self.assertTrue((self.copies / names[0] / "mine.txt").exists())
        for bad in ("..", "../x", "notes", "20990101-000000", "", "."):
            with self.assertRaises(backup.BackupError):
                backup.delete([bad], self.copies)

    @unittest.skipIf(os.name == "nt", "needs POSIX links")
    def test_a_link_is_never_followed_when_deleting(self):
        self.copy(A)
        self.world(b"two")
        self.copy(B)
        outside = self.write("outside/f.txt", "x")
        (self.copies / A / "link").symlink_to(outside.parent)
        self.assertIn("link", backup.delete([A], self.copies)[A])
        (self.copies / C).symlink_to(outside.parent)
        with self.assertRaises(backup.BackupError):
            backup.delete([C], self.copies)
        self.assertTrue(outside.exists())


class RestoreTest(Saves):
    def test_restore_brings_back_the_bytes_and_keeps_the_newer_saves(self):
        old = self.tree(self.home)
        folder = self.copy(A)
        listing = self.tree(folder)
        self.world(b"two")
        self.world(b"new", "8888")
        newer = self.tree(self.home)
        result = self.restore()
        self.assertEqual(self.tree(self.home), old)
        self.assertEqual(self.tree(self.home.parent / result["set_aside"]), newer)
        self.assertEqual(self.tree(folder), listing)
        self.assertEqual(backup.leftovers(self.home), {"missing": False, "unfinished": [], "set_aside": [result["set_aside"]]})

    def test_restore_works_when_the_saves_are_gone(self):
        old = self.tree(self.home)
        self.copy(A)
        shutil.rmtree(self.home)
        self.assertEqual(self.restore()["set_aside"], "")
        self.assertEqual(self.tree(self.home), old)

    def refused(self, part, **more):
        before = self.tree(self.dir)
        with self.assertRaisesRegex(backup.BackupError, part):
            self.restore(**more)
        self.assertEqual(self.tree(self.dir), before)

    def test_refusals_change_nothing(self):
        folder = self.copy(A)
        self.world(b"two")
        self.refused("confirmation", confirmed=False)
        self.refused("confirmation", confirmed="yes")
        self.refused("no backup", name="../SaveGames")
        self.running.return_value = True
        self.refused("close Palworld")
        self.running.side_effect = [False, True]  # Started while the copy was being made.
        self.refused("started meanwhile")
        self.running.side_effect, self.running.return_value = None, False
        with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=10)):
            self.refused("disk space")
        with mock.patch.object(shutil, "copy2", side_effect=OSError(28, "full")):
            self.refused("nothing was changed")
        (folder / "7656" / "W" / "Level.sav").write_bytes(b"damaged")
        self.refused("missing or changed")

    def test_a_failed_rename_puts_the_saves_back(self):
        self.copy(A)
        self.world(b"two")
        newer, real = self.tree(self.home), Path.rename

        def rename(path, to):
            if fail(path):
                raise PermissionError(13, "in use")
            return real(path, to)

        for fail in (lambda path: path == self.home, lambda path: "restoring" in path.name):
            with mock.patch.object(Path, "rename", rename), self.assertRaises(backup.BackupError):
                self.restore()
            self.assertEqual(self.tree(self.home), newer)

    def test_a_power_cut_between_the_renames_is_visible_and_can_be_repaired(self):
        old = self.tree(self.home)
        self.copy(A)
        self.home.rename(self.home.with_name("SaveGames.before-restore-20260104-120000"))
        self.assertTrue(backup.leftovers(self.home)["missing"])
        self.restore()
        self.assertEqual(self.tree(self.home), old)

    @unittest.skipIf(os.name == "nt", "needs POSIX links")
    def test_saves_behind_a_link_are_not_written(self):
        self.copy(A)
        moved = self.dir / "other-drive"
        (self.home / "7656").rename(moved)
        (self.home / "7656").symlink_to(moved)
        before = self.tree(moved)
        with self.assertRaisesRegex(backup.BackupError, "link"):
            self.restore()
        self.assertEqual(self.tree(moved), before)


del Saves, Temp
