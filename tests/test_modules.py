"""The module manager and the facts about mods: install, switch, undo, refuse, and keep private things out."""

import contextlib
import io
import json
import random
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from palkit import __main__ as cli
from palkit import bundle, facts, modules, profiles, recorder, system

CATALOG = {
    "format": 1, "runtime": "0.1.0", "game_files": {"Palworld-Win64-Shipping.exe": 1000, "PalServer-Win64-Shipping.exe": 77},
    "modules": [
        {"id": "profiler", "title": "Profiler", "description": "Measures.", "kind": "profiler",
         "sides": ["client", "listen", "server"], "experimental": False, "risk": "Little.", "evidence": "None.",
         "options": {"level": {"type": "choice", "default": "low", "choices": ["low", "high"]}}},
        {"id": "pacing", "title": "Pacing", "description": "Paces.", "kind": "optimization", "sides": ["client"],
         "experimental": True, "risk": "Unknown.", "evidence": "None.",
         "options": {"budget": {"type": "number", "default": 2, "min": 1, "max": 5}}},
        {"id": "far", "title": "Far", "description": "Server only.", "kind": "optimization", "sides": ["server"],
         "experimental": True, "risk": "Unknown.", "evidence": "None."},
    ],
}


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.source = self.dir / "kit/mod/PalkitRuntime"
        self.write("kit/mod/PalkitRuntime/modules.json", json.dumps(CATALOG))
        self.write("kit/mod/PalkitRuntime/Scripts/main.lua", "-- main")
        self.write("kit/mod/PalkitRuntime/Scripts/modules/pacing.lua", "-- pacing")
        self.write("kit/mod/PalkitRuntime/enabled.txt", "")  # Must never be copied.
        self.game = self.dir / "Palworld"
        self.write("Palworld/Pal/Binaries/Win64/Palworld-Win64-Shipping.exe", "x" * 1000)
        self.closed = mock.patch.object(system, "game_running", return_value=False)
        self.closed.start()
        self.addCleanup(self.closed.stop)

    def write(self, name, data):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def loader(self, newer=True):
        base = "Palworld/Pal/Binaries/Win64/"
        self.write(base + "dwmapi.dll", "proxy")
        self.write(base + ("ue4ss/UE4SS.dll" if newer else "UE4SS.dll"), "ue4ss")
        return self.game / "Pal/Binaries/Win64" / ("ue4ss/Mods" if newer else "Mods") / "PalkitRuntime"

    def where(self):
        return modules.target(self.game)

    def files(self, folder):
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


class Install(Temp):
    def test_both_layouts_install_switch_and_remove_without_a_trace(self):
        for newer in (True, False):
            folder = self.loader(newer)
            modules.install(self.where(), self.source)
            self.assertEqual(self.files(folder), ["Scripts/main.lua", "Scripts/modules/pacing.lua", "modules.json",
                                                  "palkit-install.json", "settings.txt"])
            state = modules.state(self.where(), modules.catalog(self.source))
            self.assertTrue(state["installed"])
            self.assertFalse(state["loaded"])
            self.assertFalse(any(m["on"] for m in state["modules"].values()))
            modules.turn_on(self.where(), "profiler", {"level": "high"}, source=self.source)
            self.assertEqual((folder / "settings.txt").read_text(), "# Written by palkit. A module not named here is off.\n"
                             "format=1\nprofiler=on\nprofiler.level=high\n")
            self.assertTrue((folder / "enabled.txt").is_file())
            self.assertEqual(modules.turn_off(self.where()), ["profiler"])
            self.assertFalse((folder / "enabled.txt").exists())
            self.assertEqual(modules.uninstall(self.where()), [])
            self.assertFalse(folder.exists())
            for path in sorted((self.game / "Pal/Binaries/Win64").rglob("*"), reverse=True):
                if path.name != "Palworld-Win64-Shipping.exe":
                    path.rmdir() if path.is_dir() else path.unlink()

    def test_refused_without_a_loader_with_a_half_loader_or_a_running_game(self):
        with self.assertRaisesRegex(modules.ModuleError, "never installs it"):
            modules.install(self.where(), self.source)
        self.write("Palworld/Pal/Binaries/Win64/dwmapi.dll", "proxy without the rest")
        with self.assertRaisesRegex(modules.ModuleError, "do not fit together"):
            modules.install(self.where(), self.source)
        self.loader()
        with mock.patch.object(system, "game_running", return_value=True), self.assertRaisesRegex(modules.ModuleError, "Close"):
            modules.install(self.where(), self.source)
        with mock.patch.object(system, "game_running", side_effect=RuntimeError), \
                self.assertRaisesRegex(modules.ModuleError, "Close"):  # Not known is treated as running.
            modules.install(self.where(), self.source)

    def test_an_interrupted_install_is_undone(self):
        folder = self.loader()
        real = profiles._replace

        def full_disk(path, data):
            if path.name == "modules.json":
                raise OSError(28, "No space left on device")
            real(path, data)

        for stop in (OSError, KeyboardInterrupt):
            with mock.patch.object(profiles, "_replace", full_disk if stop is OSError else mock.Mock(side_effect=stop)), \
                    self.assertRaises(stop):
                modules.install(self.where(), self.source)
            self.assertFalse(folder.exists())

    def test_a_failed_update_keeps_the_old_version(self):
        folder = self.loader()
        modules.install(self.where(), self.source)
        modules.turn_on(self.where(), "profiler", source=self.source)
        before = {name: (folder / name).read_bytes() for name in self.files(folder)}
        self.write("kit/mod/PalkitRuntime/Scripts/main.lua", "-- newer")
        real = profiles._replace

        def full_disk(path, data):
            if data == b"-- newer":
                raise OSError(28, "No space left on device")
            real(path, data)

        with mock.patch.object(profiles, "_replace", full_disk), self.assertRaises(OSError):
            modules.install(self.where(), self.source)
        self.assertEqual({name: (folder / name).read_bytes() for name in self.files(folder)}, before)
        modules.install(self.where(), self.source)
        self.assertEqual((folder / "Scripts/main.lua").read_text(), "-- newer")
        self.assertIn("profiler=on", (folder / "settings.txt").read_text())  # An update keeps what was chosen.

    def test_files_of_others_are_never_overwritten_or_deleted(self):
        folder = self.loader()
        other = self.write("Palworld/Pal/Binaries/Win64/ue4ss/Mods/OtherMod/Scripts/main.lua", "theirs")
        mine = self.write(str(folder.relative_to(self.dir)) + "/Scripts/main.lua", "my own script")
        with self.assertRaisesRegex(modules.ModuleError, "left alone"):
            modules.install(self.where(), self.source)
        self.assertEqual(mine.read_text(), "my own script")
        mine.unlink()
        modules.install(self.where(), self.source)
        (folder / "settings.txt").write_text("format=1\n# my note\nfar=off\n", encoding="utf-8")
        (folder / "Scripts/main.lua").write_text("edited", encoding="utf-8")
        (folder / "events.jsonl").write_text("{}\n", encoding="utf-8")
        modules.turn_on(self.where(), "profiler", source=self.source)
        self.assertIn("# my note", (folder / "settings.txt").read_text())
        kept = modules.uninstall(self.where())
        self.assertEqual(kept, ["Scripts/main.lua", "events.jsonl", "settings.txt"])
        self.assertEqual(other.read_text(), "theirs")

    def test_a_damaged_record_removes_nothing(self):
        folder = self.loader()
        modules.install(self.where(), self.source)
        before = self.files(folder)
        victim = self.write("victim.txt", "keep")
        for raw in (b"", b"{", b"[1]", b'{"files": 3, "state": "installed"}',
                    json.dumps({"state": "installed", "files": {str(victim): "x"}}).encode(),
                    json.dumps({"state": "installed", "files": {"../../victim.txt": "x"}}).encode()):
            (folder / "palkit-install.json").write_bytes(raw)
            for action in (lambda: modules.uninstall(self.where()), lambda: modules.install(self.where(), self.source)):
                with self.assertRaisesRegex(modules.ModuleError, "damaged"):
                    action()
            self.assertEqual(self.files(folder), before)
            self.assertTrue(victim.is_file())


class Switching(Temp):
    def test_what_a_module_needs(self):
        self.loader()
        modules.install(self.where(), self.source)
        with self.assertRaisesRegex(modules.ModuleError, "confirmation"):
            modules.turn_on(self.where(), "pacing", source=self.source)
        with self.assertRaisesRegex(modules.ModuleError, "does not fit"):
            modules.turn_on(self.where(), "far", accept_experimental=True, source=self.source)
        with self.assertRaisesRegex(modules.ModuleError, "from 1 to 5"):
            modules.turn_on(self.where(), "pacing", {"budget": "9"}, True, self.source)
        for bad in ("nan", "inf", "two", ""):
            with self.assertRaisesRegex(modules.ModuleError, "number"):
                modules.turn_on(self.where(), "pacing", {"budget": bad}, True, self.source)
        with self.assertRaisesRegex(modules.ModuleError, "no module"):
            modules.turn_on(self.where(), "nothing", source=self.source)
        modules.turn_on(self.where(), "pacing", {"budget": "3"}, True, self.source)

    def test_an_untested_game_size_refuses_optimizations_only(self):
        self.loader()
        self.write("Palworld/Pal/Binaries/Win64/Palworld-Win64-Shipping.exe", "x" * 1001)
        modules.install(self.where(), self.source)
        with self.assertRaisesRegex(modules.ModuleError, "1001 bytes"):
            modules.turn_on(self.where(), "pacing", accept_experimental=True, source=self.source)
        modules.turn_on(self.where(), "profiler", source=self.source)

    def test_off_works_while_the_game_runs(self):
        self.loader()
        modules.install(self.where(), self.source)
        modules.turn_on(self.where(), "profiler", source=self.source)
        with mock.patch.object(system, "game_running", return_value=True):
            self.assertEqual(modules.turn_off(self.where()), ["profiler"])

    def test_a_damaged_or_missing_list_of_modules_says_so(self):
        with self.assertRaisesRegex(modules.ModuleError, "missing"):
            modules.catalog(self.dir / "nowhere")
        rng = random.Random(3)
        raw = (self.source / "modules.json").read_bytes()
        for _ in range(200):
            data = bytearray(raw)
            for _ in range(rng.randrange(1, 6)):
                data[rng.randrange(len(data))] = rng.randrange(32, 127)
            (self.source / "modules.json").write_bytes(data)
            with contextlib.suppress(modules.ModuleError):
                modules.catalog(self.source)

    def test_commands_and_restore(self):
        folder = self.loader()
        ini = self.write("Engine.ini", "[A]\nx=1\n")
        out = io.StringIO()
        with mock.patch.object(modules, "SOURCE", self.source), mock.patch.object(recorder, "MANGOHUD_CONF", self.dir / "m"), \
                mock.patch.object(system, "LOCK", self.dir / "lock"), mock.patch("sys.stdin", io.StringIO()), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            game = ["--game", str(self.game)]
            self.assertEqual(cli.main(["modules", "install", *game]), 0)
            self.assertEqual(cli.main(["modules", "on", "pacing", *game]), 1)  # Experimental, and nobody to ask.
            self.assertEqual(cli.main(["modules", "on", "pacing", "--yes", "--option", "budget=4", *game]), 0)
            self.assertEqual(cli.main(["apply", "low-end", "--ini", str(ini)]), 0)
            self.assertEqual(cli.main(["restore", "--ini", str(ini), *game]), 0)
            self.assertEqual(ini.read_text(), "[A]\nx=1\n")
            self.assertIn("pacing=off", (folder / "settings.txt").read_text())
            self.assertFalse((folder / "enabled.txt").exists())
            with mock.patch("palkit.backup.newest", return_value=None):
                self.assertEqual(cli.main(["uninstall", "--ini", str(ini), *game]), 0)
        self.assertFalse(folder.exists())
        self.assertIn("official servers", out.getvalue())


class Facts(Temp):
    """Everything read for a diagnosis, on a made-up Windows-like tree full of private things."""

    PRIVATE = ("Zelda", "hunter2", "76561198000000001", "zelda.example", "SECRETMACHINE", "203.0.113.9")

    def test_nothing_private_reaches_the_package(self):
        self.loader()
        self.write("Palworld/Pal/Binaries/Win64/ue4ss/Mods/mods.txt", "Cheat : 1\nKeybinds : 0\n; Zelda\n")
        self.write("Palworld/Pal/Binaries/Win64/ue4ss/Mods/Cheat/Scripts/main.lua", "--")
        self.write("Palworld/Pal/Binaries/Win64/ue4ss/UE4SS.log",
                   "[2026-12-01 10:00:00] Starting Lua mod 'Cheat'\nError: C:\\Users\\Zelda Person\\x 203.0.113.9\n")
        self.write("steam/userdata/76561198000000001/config/localconfig.vdf",
                   '"U" { "friends" { "PersonaName" "Zelda" } "S" { "apps" { "1623730" { "LaunchOptions" '
                   '"-dx11 -password=hunter2 Zelda@zelda.example +connect 203.0.113.9 %command%" } '
                   '"440" { "LaunchOptions" "-Zelda" } } } }')
        config = self.dir / "Saved/Config/Windows"
        self.write("Saved/Config/Windows/Engine.ini", "[SystemSettings]\nr.Shadow=1\nName=Zelda\nmail=a@zelda.example\n")
        self.write("Saved/Crashes/a/CrashContext.runtime-xml",
                   "<R><ErrorMessage>Fatal error: C:\\Users\\Zelda Person\\Pal a@zelda.example 76561198000000001</ErrorMessage>"
                   "<UserName>Zelda</UserName><MachineId>SECRETMACHINE</MachineId><PCallStack>UE4SS 0x1 + 2</PCallStack></R>")
        info = {"hardware": {"os": "x"}, "note": "C:\\Users\\Zelda Person\\y"}
        with mock.patch.object(facts, "game_dir", return_value=self.game), \
                mock.patch.object(system, "steam_roots", side_effect=lambda: iter([self.dir / "steam"])), \
                mock.patch.object(system, "config_dir", return_value=config):
            found = bundle.scrub_values(facts.collect(None, info))
        results = self.dir / "results/diagnose-1"
        self.write("results/diagnose-1/facts.json", json.dumps(found))
        with mock.patch.object(recorder, "RESULTS", self.dir / "results"):
            target = bundle.create(self.dir / "b.zip", only=results)
        with zipfile.ZipFile(target) as archive:
            text = "".join(archive.read(name).decode() for name in archive.namelist())
        for secret in self.PRIVATE:
            self.assertNotIn(secret, text)
        for wanted in ("Cheat", "-dx11", "%command%", "r.Shadow=1", '"mod_loader_in_stack": 1', "game_program",
                       '"bytes": 1000'):
            self.assertIn(wanted, text)

    def test_readers_survive_garbage(self):
        rng = random.Random(11)
        pieces = ['"', "{", "}", "\\", "\n", "=", ":", ";", "apps", "1623730", "LaunchOptions", "Starting Lua mod '",
                  "<PCallStack>", "<ErrorMessage>", " ", "-a=", "\x00", "é"]
        base = self.loader().parent.parent
        for round_number in range(150):
            text = "".join(rng.choice(pieces) for _ in range(rng.randrange(200)))
            facts.safe_launch_options(text)
            facts._palworld_options(text)
            (base / "UE4SS.log").write_text(text, encoding="utf-8")
            (base / "Mods").mkdir(exist_ok=True)
            (base / "Mods/mods.txt").write_text(text, encoding="utf-8")
            facts.inventory(self.game)
            if round_number % 10 == 0:
                self.write("Saved/Crashes/a/CrashContext.runtime-xml", text)
                facts.crashes(self.dir / "Saved/Config/Windows")


@unittest.skipUnless((Path(__file__).parent.parent / ".git").exists(), "needs the git checkout")
class Package(unittest.TestCase):
    """Built from the last commit, without downloads: the Linux package."""

    def test_the_linux_package(self):
        sys.path.insert(0, str(Path(__file__).parent.parent / "packaging"))
        import build
        files = build.package("linux", "0" * 40, None)
        manifest = json.loads(files["manifest.json"])
        self.assertIn("palkit/diagnose.py", files)
        for name in files:
            self.assertFalse(name.startswith(("tests/", "tools/", "packaging/", "results/")), name)
            self.assertFalse(name.startswith("mod/PalkitRuntime/") and name.endswith("enabled.txt"), name)
        self.assertEqual(manifest["modules_on_after_install"], [])
        catalog = files.get("mod/PalkitRuntime/modules.json")
        if catalog:
            self.assertEqual([m["id"] for m in manifest["modules"]], [m["id"] for m in json.loads(catalog)["modules"]])
        else:
            self.assertEqual(manifest["modules"], [])


if __name__ == "__main__":
    unittest.main()
