"""Crash reports and logs: kinds, grouping, old and new, and no cause claimed. All data is made up."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from palkit import crashes, system

NOW = 1_700_000_000.0
DAY = 86400
GAME_FRAME = "Palworld-Win64-Shipping 0x00007ff6aa000000 + 1a2b3c"
SECRETS = ("Zelda Person", "SECRETMACHINE")


def report(message, stack=GAME_FRAME, extra="", build="1.1.1-test"):
    return (f"<FGenericCrashContext><RuntimeProperties><ErrorMessage>{message}</ErrorMessage>"
            f"<UserName>Zelda Person</UserName><MachineId>SECRETMACHINE</MachineId>"
            f"<PCallStack>{stack}</PCallStack><BuildVersion>{build}</BuildVersion>{extra}"
            "</RuntimeProperties></FGenericCrashContext>")


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.saved = self.dir / "Saved"
        self.config = self.saved / "Config" / "Windows"
        self.config.mkdir(parents=True)
        self.game = self.dir / "Palworld"
        (self.game / "Pal/Binaries/Win64").mkdir(parents=True)
        self.count = 0
        patcher = mock.patch.object(system, "game_running", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, path, text, age_days):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        os.utime(path, (NOW - age_days * DAY,) * 2)
        return path

    def crash(self, message, age_days=1, **named):
        self.count += 1
        self.put(self.saved / f"Crashes/UECC-{self.count}/CrashContext.runtime-xml", report(message, **named), age_days)

    def analyse(self):
        return crashes.analyse(self.config, self.game, NOW)


class Kinds(Temp):
    def test_each_kind_from_what_the_report_says(self):
        cases = (("LowLevelFatalError DXGI_ERROR_DEVICE_REMOVED", "device-removed", {}),
                 ("Fatal error", "device-removed", {"extra": "<CrashType>GPUCrash</CrashType>"}),
                 ("Ran out of memory allocating 65536 bytes", "out-of-memory", {}),
                 ("Fatal error", "out-of-memory", {"extra": "<MemoryStats.bIsOOM>1</MemoryStats.bIsOOM>"}),
                 ("GameThread timed out waiting for RenderThread", "rendering", {}),
                 ("Failed to load Binaries/ThirdParty/thing.dll", "missing-dependency", {}),
                 ("Package was built with a different engine version", "unsupported-version", {}),
                 ("Failed to read Engine.ini", "damaged-settings", {}),
                 ("EXCEPTION_ACCESS_VIOLATION reading address 0x0", "mod",
                  {"stack": "UE4SS 0x00007ff8 + 44\n" + GAME_FRAME}),
                 ("EXCEPTION_ACCESS_VIOLATION reading address 0x0", "unknown", {}))
        for message, kind, named in cases:
            with self.subTest(kind=kind, message=message):
                self.assertEqual(crashes.read_report(self.put(self.dir / "r.xml", report(message, **named), 1))["kind"],
                                 kind)

    def test_a_loader_further_down_is_not_the_kind_and_never_the_cause(self):
        deep = "\n".join([GAME_FRAME] * 8 + ["UE4SS 0x00007ff8 + 44", "dwmapi 0x1 + 2"])
        self.crash("EXCEPTION_ACCESS_VIOLATION", stack=deep)
        group = self.analyse()["groups"][0]
        self.assertEqual(group["kind"], "unknown")
        self.assertIn("without being the cause", " ".join(group["related"]))
        # Windows' own dwmapi alone says nothing about a mod.
        self.assertFalse(crashes.MOD_MODULES.match("dwmapi"))

    def test_installed_is_never_blamed(self):
        (self.game / "Pal/Binaries/Win64/dwmapi.dll").write_bytes(b"x")
        os.utime(self.game / "Pal/Binaries/Win64/dwmapi.dll", (NOW - 40 * DAY,) * 2)
        self.crash("EXCEPTION_ACCESS_VIOLATION")
        text = crashes.to_text(self.analyse())
        self.assertNotIn("mod", text.lower())

    def test_no_account_or_machine_names_get_out(self):
        self.crash(r"Fatal error in C:\Users\Zelda Person\AppData\thing.dll")
        text = crashes.to_text(self.analyse()) + str(self.analyse())
        for secret in (*SECRETS, "AppData"):
            self.assertNotIn(secret, text)


class Grouping(Temp):
    def test_repeats_are_one_group_with_first_and_last(self):
        for age, address in ((30, "0x10"), (3, "0x20"), (1, "0x30")):
            self.crash(f"EXCEPTION_ACCESS_VIOLATION reading address {address}", age)
        self.crash("EXCEPTION_ACCESS_VIOLATION reading address 0x40", 2,
                   stack="Palworld-Win64-Shipping 0x00007ff6aa000000 + ffff")
        groups = self.analyse()["groups"]
        self.assertEqual(sorted(g["count"] for g in groups), [1, 3])
        many = next(g for g in groups if g["count"] == 3)
        self.assertLess(many["first_seen"], many["last_seen"])
        self.assertTrue(many["recent"])
        # The same crash gets the same name the next time the game is read.
        self.assertEqual(sorted(g["signature"] for g in self.analyse()["groups"]), sorted(g["signature"] for g in groups))

    def test_old_reports_are_marked_old(self):
        self.crash("Fatal error", 100)
        result = self.analyse()
        self.assertFalse(result["groups"][0]["recent"])
        self.assertIn("older and may not matter", crashes.to_text(result))

    def test_before_the_last_update_is_said(self):
        self.crash("Fatal error", 20)
        self.put(self.game / "Pal/Binaries/Win64/Palworld-Win64-Shipping.exe", b"x", 5)
        self.assertIn("before the game's last update", " ".join(self.analyse()["groups"][0]["related"]))

    def test_a_change_just_before_is_mentioned_but_not_blamed(self):
        self.put(self.config / "palkit-state.json", "{}", 3)
        self.crash("Fatal error", 2)
        related = " ".join(self.analyse()["groups"][0]["related"])
        self.assertIn("palkit changed settings", related)
        self.assertIn("does not show it was the cause", related)


class Logs(Temp):
    CLEAN = "LogInit: started\nLogExit: Exiting.\nLog file closed, 01/01/26\n"

    def test_a_log_that_was_never_closed_is_an_unexpected_stop(self):
        self.put(self.saved / "Logs/Pal.log", self.CLEAN, 1)
        self.put(self.saved / "Logs/Pal-backup-1.log", "LogInit: started\nLogWorld: loading\n", 2)
        result = self.analyse()
        self.assertEqual([g["kind"] for g in result["groups"]], ["unexpected-shutdown"])
        self.assertEqual(result["logs"], 2)

    def test_a_log_names_the_kind_and_a_crash_report_is_not_counted_twice(self):
        self.put(self.saved / "Logs/Pal-backup-1.log", "LogD3D12RHI: Error: DXGI_ERROR_DEVICE_REMOVED\n", 2)
        self.assertEqual(self.analyse()["groups"][0]["kind"], "device-removed")
        self.crash("LowLevelFatalError DXGI_ERROR_DEVICE_REMOVED", 2)
        self.assertEqual(sum(g["count"] for g in self.analyse()["groups"]), 1)

    def test_the_log_of_a_running_game_is_left_alone(self):
        self.put(self.saved / "Logs/Pal.log", "LogInit: started\n", 0)
        with mock.patch.object(system, "game_running", return_value=True):
            self.assertEqual(self.analyse()["groups"], [])

    def test_no_logs_is_said(self):
        self.assertIn("no log file", " ".join(self.analyse()["missing"]))


class Damaged(Temp):
    def test_broken_settings_files(self):
        self.put(self.config / "Engine.ini", b"\x00" * 100, 1)
        self.put(self.config / "GameUserSettings.ini", "junk without sections", 1)
        groups = self.analyse()["groups"]
        self.assertEqual([g["kind"] for g in groups], ["damaged-settings"] * 2)

    def test_junk_and_missing_things_give_a_result(self):
        self.put(self.saved / "Crashes/a/CrashContext.runtime-xml", b"\x00\xff\x00", 1)
        self.put(self.saved / "Crashes/b/CrashContext.runtime-xml", "<ErrorMessage>", 1)
        result = self.analyse()
        self.assertEqual(result["reports"], 2)
        self.assertIn("could not be read", " ".join(result["missing"]))
        crashes.to_text(result)
        with mock.patch.object(system, "config_dir", return_value=None), mock.patch.object(crashes.facts, "game_dir",
                                                                                          return_value=None):
            self.assertIn("not found", " ".join(crashes.analyse(now=NOW)["missing"]))


if __name__ == "__main__":
    unittest.main()
