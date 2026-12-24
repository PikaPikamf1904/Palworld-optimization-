"""Runs diagnostics/pc/Check-PalPC.ps1 on recorded facts, so the advice can be tested without Windows.

Synthetic data only. Skipped when PowerShell is not installed."""

import copy
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "diagnostics" / "pc"
SCRIPT = FOLDER / "Check-PalPC.ps1"
STARTER = FOLDER / "Check-PalPC.cmd"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
STEAM_ID = "76561190000000001"
REPORT = "PalPC-report.txt"

HEALTHY = {
    "cpu_name": "13th Gen Intel(R) Core(TM) i7-1355U", "gpu_names": ["Intel(R) Iris(R) Xe Graphics"], "ram_free_gb": 9.1, "commit_used_gb": 9.8, "commit_limit_gb": 24.5,
    "memory_devices": 2, "memory_total_gb": 16, "memory_type": "LPDDR5", "on_ac_power": True, "battery_saver_on": False,
    "power_plan": "Balanced", "power_mode": "Balanced",
    "system_drive": "C:", "system_free_gb": 210.4, "game_drive": "C:",
    "game_free_gb": 210.4, "disk_media": "SSD",
    "pagefile_auto": True, "pagefile_size_gb": 4.0, "top_cpu_programs": ["Palworld-Win64-Shipping: 40%", "steam: 2%"],
    "top_memory_programs": ["Palworld-Win64-Shipping: 5.2 GB", "chrome: 1.1 GB"],
    "overlays_running": [],
    "game_mode_on": True, "hags_on": True, "pending_restart": False,
    "uptime_hours": 30.5, "thermal_passive_limit_pct": 0,
    "palworld_installed": True, "game_settings": {"ResolutionSizeX": "1280", "ResolutionSizeY": "800", "FullscreenMode": "1",
                      "bUseVSync": "False", "FrameRateLimit": "30", "sg.ResolutionQuality": "100",
                      "sg.ViewDistanceQuality": "0", "sg.ShadowQuality": "0", "sg.ShadingQuality": "0",
                      "sg.PostProcessQuality": "0", "sg.TextureQuality": "1", "GraphicsLevel": "None",
                      "GraphicsCommonQuality": "0", "AntiAliasingType": "AAM_TSR", "FSRMode": "Off",
                      "FSRFrameGenerationMode": "Off", "DLSSFrameGenerationMode": "Auto"},
}

BAD = dict(copy.deepcopy(HEALTHY), gpu_names=["Intel(R) UHD Graphics"], ram_free_gb=1.1, commit_used_gb=23.0, memory_devices=1, memory_type="DDR5", on_ac_power=False, battery_saver_on=True, power_plan="Power saver", power_mode="Best power efficiency", system_free_gb=9.2, game_drive="D:", game_free_gb=80, disk_media="HDD", pagefile_auto=False, pagefile_size_gb=0, top_cpu_programs=["Discord: 27%", "Palworld-Win64-Shipping: 30%"], overlays_running=["Discord", "RTSS"], game_mode_on=False, hags_on=False, pending_restart=True, uptime_hours=336, thermal_passive_limit_pct=70, game_settings={"ResolutionSizeX": "2560", "ResolutionSizeY": "1600", "FullscreenMode": "0",
                      "bUseVSync": "True", "FrameRateLimit": "0", "sg.ResolutionQuality": "100",
                      "sg.ShadingQuality": "3", "sg.ShadowQuality": "2", "sg.TextureQuality": "1", "FSRFrameGenerationMode": "On"})

DROPPED = ['display_scale_pct', 'cpu_cores', 'cpu_threads', 'cpu_max_mhz', 'cpu_performance_pct', 'gpu_driver_version', 'gpu_driver_date', 'gpu_resolution', 'gpu_refresh_hz', 'ram_total_gb', 'memory_speed_mts', 'battery_present', 'battery_percent', 'system_size_gb', 'pagefile_used_gb', 'windows_build', 'windows_display_version', 'windows_11', 'memory_integrity_on', 'palworld_build_id']

UNKNOWN = {key: None for key in HEALTHY}
UNKNOWN.update(palworld_installed=False, game_settings=None)

PRIVATE_VALUES = ["Alice", "Bob", "Jones", "My Tools", "ALICE-PC", STEAM_ID, "203.0.113.9", "SN-123456", "alice@example.com",
                  "C:\\Users", "D:\\Games", "\\\\server", "AppData"]

FINDING = re.compile(r"^\s*\d+\. \[(Confirmed|Likely|Worth checking)\] ", re.M)


@unittest.skipUnless(SHELL, "PowerShell is not installed")
class PcCheckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def run_check(self, facts, label="run"):
        out = self.dir / label
        out.mkdir()
        (out / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
        done = subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
                               "-FactsFile", str(out / "facts.json"), "-OutputFolder", str(out)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        report_path = out / REPORT
        self.assertTrue(report_path.is_file(), "the report must be written")
        return done.stdout, report_path.read_text(encoding="utf-8-sig")

    def findings_block(self, report):
        return report.split("FACTS THAT WERE READ")[0]

    def test_healthy_pc_has_no_important_problems(self):
        output, report = self.run_check(HEALTHY, "healthy")
        self.assertIn("No important problems were found", output)
        self.assertEqual(report.count("Nothing found."), 3)
        self.assertNotIn("What to do:", self.findings_block(report))

    def test_bad_pc_findings_are_ordered_grouped_and_complete(self):
        output, report = self.run_check(BAD, "bad")
        first = output.index("The laptop is running on battery")
        second = output.index("Battery saver is on")
        self.assertLess(first, second, "the most important finding must come first")
        self.assertLessEqual(len(re.findall(r"^\d+\. ", output, re.M)), 5, "the summary shows at most five")
        block = self.findings_block(report)
        groups = [block.index(name) for name in ("SYSTEM FIXES", "IN-GAME SETTINGS", "WORTH TESTING")]
        self.assertEqual(groups, sorted(groups))
        for title in ("Frame rate is not capped", "Graphics quality is set high", "Game resolution is high",
                      "Heat is limiting the processor", "One memory module is fitted",
                      "Graphics is named UHD, not Iris Xe", "Page file is small or off",
                      "Memory is nearly full", "Frame generation is on"):
            self.assertIn(title, block)
        self.assertEqual(len(FINDING.findall(block)), block.count("What to do:"))
        self.assertEqual(len(FINDING.findall(block)), block.count("Why it matters:"))

    def test_unknown_facts_do_not_crash(self):
        output, report = self.run_check(UNKNOWN, "unknown")
        self.assertNotIn("Traceback", output)
        self.assertIn("Some facts could not be read", output)
        self.assertIn("Palworld was not found", output)
        self.assertIn("unknown", report)

    def test_one_module_is_not_claimed_when_the_type_is_unknown(self):
        facts = dict(BAD, memory_type="not reported")
        _, report = self.run_check(facts, "unknown-type")
        self.assertNotIn("One memory module is fitted", report)

    def test_uhd_name_on_a_desktop_is_not_a_hint(self):
        facts = dict(BAD, cpu_name="Intel(R) Core(TM) i5-12400")
        _, report = self.run_check(facts, "desktop")
        self.assertNotIn("Graphics is named UHD", report)

    def test_pending_restart_uses_only_the_reboot_flags(self):
        text = SCRIPT.read_text(encoding="ascii")
        self.assertNotIn("PendingFileRenameOperations", text, "browsers and Steam set it all the time")
        self.assertIn("Component Based Servicing\\RebootPending", text)
        self.assertIn("WindowsUpdate\\Auto Update\\RebootRequired", text)

    def test_missing_frame_limit_is_not_a_problem(self):
        facts = copy.deepcopy(HEALTHY)
        del facts["game_settings"]["FrameRateLimit"]
        _, report = self.run_check(facts, "no-limit")
        self.assertNotIn("Frame limit is not in the settings file", report)
        self.assertNotIn("Frame rate is not capped", report)

    def test_resolution_advice_says_to_test_fsr(self):
        _, report = self.run_check(BAD, "resolution")
        self.assertIn("then test FSR in the graphics menu.", report)
        self.assertNotIn("turn on FSR", report)

    def test_report_shows_the_real_upscaler_and_quality_keys(self):
        _, report = self.run_check(HEALTHY, "keys")
        for key in ("GraphicsLevel", "GraphicsCommonQuality", "AntiAliasingType", "FSRMode",
                    "FSRFrameGenerationMode", "DLSSFrameGenerationMode"):
            self.assertIn(key, report)

    def test_frame_generation_on_is_a_finding_and_off_is_not(self):
        _, report = self.run_check(BAD, "framegen-on")
        self.assertIn("Frame generation is on", self.findings_block(report))
        _, report = self.run_check(HEALTHY, "framegen-off")
        self.assertNotIn("Frame generation is on", report)

    def test_low_memory_and_full_commit_give_one_finding(self):
        _, report = self.run_check(BAD, "both-memory")
        block = self.findings_block(report)
        self.assertEqual(block.count("Memory is nearly full"), 1)
        self.assertNotIn("Little memory is free", block)
        self.assertNotIn("Memory and page file are nearly full", block)
        _, report = self.run_check(dict(HEALTHY, ram_free_gb=1.1), "ram-only")
        self.assertIn("Little memory is free", self.findings_block(report))
        self.assertNotIn("Memory is nearly full", report)
        _, report = self.run_check(dict(HEALTHY, commit_used_gb=23.0), "commit-only")
        self.assertIn("Memory and page file are nearly full", self.findings_block(report))
        self.assertNotIn("Memory is nearly full", report)

    def test_facts_that_lead_to_no_advice_are_gone(self):
        text = SCRIPT.read_text(encoding="ascii")
        for name in DROPPED:
            self.assertNotIn(name, text)

    def test_privacy_fixture_hides_private_values(self):
        private = dict(HEALTHY, user_name="Alice", computer_name="ALICE-PC", steam_last_owner=STEAM_ID,
                       profile_path="C:\\Users\\Alice\\AppData\\Local", ip_address="203.0.113.9",
                       serial_number="SN-123456", email="alice@example.com", game_drive="D:\\Games\\Palworld",
                       gpu_names=["Intel(R) UHD Graphics", "\\\\server\\share from 203.0.113.9", "C:\\Users\\Bob Jones\\My Tools\\x.exe"])
        output, report = self.run_check(private, "privacy")
        for secret in PRIVATE_VALUES:
            self.assertNotIn(secret, output)
            self.assertNotIn(secret, report)
        self.assertNotIn("user_name", report)
        self.assertIn("(path hidden)", report)

    def test_report_goes_beside_the_script_and_nothing_else_changes(self):
        kit = self.dir / "kit"
        kit.mkdir()
        shutil.copyfile(SCRIPT, kit / SCRIPT.name)
        (kit / "facts.json").write_text(json.dumps(HEALTHY), encoding="utf-8")
        before = sorted(p.name for p in kit.iterdir())
        done = subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(kit / SCRIPT.name),
                               "-FactsFile", str(kit / "facts.json")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(p.name for p in kit.iterdir()), sorted(before + [REPORT]))

    def test_same_facts_give_the_same_summary(self):
        first, _ = self.run_check(BAD, "first")
        second, _ = self.run_check(BAD, "second")
        self.assertEqual(first, second)

    def test_script_has_no_setting_changes_or_admin_requests(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for forbidden in ("Set-ItemProperty", "New-ItemProperty", "Remove-ItemProperty", "Remove-Item", "New-Item",
                          "Stop-Process", "Set-Service", "Stop-Service", "Start-Process", "RunAs",
                          "RequireAdministrator", "Set-ExecutionPolicy", "Invoke-CimMethod", "Set-CimInstance",
                          "Copy-Item", "Move-Item", "Out-File", "Invoke-WebRequest", "Invoke-RestMethod",
                          "/setactive", "/change", "/setacvalueindex", "/setdcvalueindex", "Enable-", "Disable-"):
            self.assertNotIn(forbidden.lower(), text.lower(), forbidden)
        writes = re.findall(r"Set-Content -LiteralPath (\$\w+)", text)
        self.assertEqual((writes, text.count("Set-Content")), (["$report", "$FactsOut"], 2), "no other writes")

    def test_facts_file_for_palkit(self):
        folder = self.dir / "out"
        folder.mkdir()
        source = folder / "in.json"
        source.write_text(json.dumps(dict(BAD, top_cpu_programs=["Alice: 30%"], power_mode="C:\\Users\\Alice\\x")),
                          encoding="utf-8")
        output = folder / "facts.json"
        done = subprocess.run([SHELL, "-NoProfile", "-File", str(SCRIPT), "-FactsFile", str(source), "-OutputFolder",
                               str(folder), "-FactsOut", str(output)], capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(output.read_text(encoding="utf-8-sig"))
        self.assertEqual(data["facts"]["disk_media"], "HDD")
        self.assertIn("(path hidden)", data["facts"]["power_mode"])
        self.assertIn("Plug in the charger", " ".join(f["ToDo"] for f in data["findings"]))

    def test_script_and_starter_are_ascii_with_crlf(self):
        for path in (SCRIPT, STARTER):
            data = path.read_bytes()
            data.decode("ascii")
            self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), f"{path.name} needs CRLF line endings")

    def test_starter_runs_the_script_with_no_admin(self):
        text = STARTER.read_text(encoding="ascii").lower()
        self.assertIn("check-palpc.ps1", text)
        self.assertIn("-executionpolicy bypass", text)
        self.assertIn("pause", text)
        self.assertNotIn("runas", text)


if __name__ == "__main__":
    unittest.main()
