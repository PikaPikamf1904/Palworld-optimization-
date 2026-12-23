"""Runs Check-PalAmmo.ps1 against fake installations. Skipped when PowerShell is missing."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "diagnostics" / "ammo" / "Check-PalAmmo.ps1"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
STEAM_ID = "76561190000000001"


@unittest.skipUnless(SHELL, "PowerShell is not installed")
class AmmoCheckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.game = self.dir / "steamapps/common/Palworld"
        self.saved = self.dir / "Saved"
        self.put("steamapps/appmanifest_1623730.acf", '"AppState"\n{\n"buildid" "123"\n"LastOwner" "%s"\n}' % STEAM_ID)
        self.put("steamapps/common/Palworld/Pal/Binaries/Win64/Palworld-Win64-Shipping.exe", "exe")
        self.put("steamapps/common/Palworld/Pal/Content/Paks/Pal-Windows.pak", "pak")
        self.put(f"Saved/SaveGames/{STEAM_ID}/AAAA/Level.sav", "x" * 4096)
        self.put(f"Saved/SaveGames/{STEAM_ID}/AAAA/Players/0001.sav", "x")
        self.put(f"Saved/SaveGames/{STEAM_ID}/AAAA/backup/world/1/Level.sav", "x")
        self.put("Saved/Config/Windows/Engine.ini", "[Core.System]\nPaths=../x\n[ConsoleVariables]\nr.Test=1\n"
                 "Host=203.0.113.9:8211\nDir=C:\\Users\\Someone\\x\nSteamID=76561190000000001\nPlayerName=Someone\n"
                 "r.On=True\nActionMappings=(ActionName=\"Fire\",bShift=False)\nSomeone\n")

    def put(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def shell(self, *arguments):
        return subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *arguments],
                              capture_output=True, text=True, check=False)

    def collect(self, label):
        done = self.shell("-Label", label, "-GamePath", str(self.game), "-SavedPath", str(self.saved),
                          "-OutputFolder", str(self.dir))
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout, (self.dir / f"PalAmmo-{label}.txt").read_text(encoding="utf-8-sig")

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.dir.rglob("*") if p.is_file()}

    def test_clean_install(self):
        before = self.snapshot()
        output, text = self.collect("a")
        self.assertIn("No known mod files", output)
        for line in ("steam.buildid=123", "mods.loader_files=none", "worlds.count=1", "config.Game.ini=empty or missing",
                     ("config.Engine.ini=[Core.System] | [ConsoleVariables] | r.Test=1 | Host=(hidden) | Dir=(hidden) | "
                      "SteamID=(hidden) | PlayerName=(hidden) | r.On=True | ActionMappings=(hidden) | (hidden)")):
            self.assertIn(line, text)
        self.assertRegex(text, r"world1=level 4 KB, players 1, custom world settings no")
        after = self.snapshot()
        after.pop(self.dir / "PalAmmo-a.txt")
        self.assertEqual(before, after, "the check must not change any file")

    def test_no_private_data(self):
        _, text = self.collect("a")
        for secret in ("203.0.113.9", "Someone"):
            self.assertNotIn(secret, text)
        self.assertNotIn(STEAM_ID, text)
        self.assertNotIn(str(self.dir), text)
        self.assertIsNone(re.search(r"\b7656119\d{10}\b", text))

    def test_mod_files_found_and_compared(self):
        self.collect("clean")
        self.put("steamapps/common/Palworld/Pal/Binaries/Win64/dwmapi.dll", "x")
        self.put("steamapps/workshop/content/1623730/999/Info.json", "{}")
        self.put("Saved/SaveGames/x/AAAA/WorldOption.sav", "x")
        output, _ = self.collect("modded")
        self.assertIn("possible mod files", output)
        done = self.shell("-Compare", str(self.dir / "PalAmmo-clean.txt"), "-With", str(self.dir / "PalAmmo-modded.txt"))
        self.assertIn("modded: Win64/dwmapi.dll", done.stdout)
        self.assertIn("2 difference(s).", done.stdout)

    def test_report_goes_beside_the_script_by_default(self):
        copy = self.dir / "kit" / SCRIPT.name
        copy.parent.mkdir()
        shutil.copyfile(SCRIPT, copy)
        done = subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(copy), "-Label", "x",
                               "-GamePath", str(self.game), "-SavedPath", str(self.saved)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((copy.parent / "PalAmmo-x.txt").is_file())

    def test_missing_game(self):
        self.assertNotEqual(self.shell("-GamePath", str(self.dir / "nope")).returncode, 0)


if __name__ == "__main__":
    unittest.main()
