"""The window's server: who may talk to it, what it can be asked, and when it ends. All data is made up."""

import contextlib
import http.client
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from palkit import diagnose, history, menu, profiles, recorder, system, ui, webui

PAGE = '<!doctype html><meta name="token" content="{{token}}">'


class Tuning:
    """Stands in for palkit.autotune: remembers what it was asked."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, args))
            if name == "apply_plan" and args[0] == "old":
                raise RuntimeError("That plan is no longer open. Ask for a new one")
            if name == "evaluate":
                raise KeyError("boom")
            return {"called": name}
        return call


class Process:
    def __init__(self):
        self.ended, self.killed = None, False

    def poll(self):
        return self.ended

    def terminate(self):
        self.killed = True


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.results = self.dir / "results"
        self.results.mkdir()
        for target, name, value in ((recorder, "RESULTS", self.results), (recorder, "ROOT", self.dir),
                                    (profiles, "USER", self.dir / "my-settings"), (system, "LOCK", self.dir / "lock"),
                                    (webui, "WEB", self.dir / "web")):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.dir / "web").mkdir()
        (self.dir / "web/index.html").write_text(PAGE, encoding="utf-8")
        (self.dir / "web/app.js").write_text("// app", encoding="utf-8")
        (self.dir / "web/style.css").write_text("body{}", encoding="utf-8")


class Served(Temp):
    def setUp(self):
        super().setUp()
        self.tuning, self.process, self.started = Tuning(), Process(), []

        def spawn(words, log):
            self.started.append(words)
            log.write_text("Palworld is already running.\n", encoding="utf-8")
            self.addCleanup(log.unlink, missing_ok=True)
            return self.process

        self.api = webui.Api({"autotune": self.tuning, "backup": None}, spawn=spawn, admin=lambda *a: False)
        self.server = webui.Server(self.api)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://{self.server.host}"

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            connection.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def cookie(self):
        return f"{self.server.cookie}={self.server.session}"

    def post(self, name, args=None, **changed):
        headers = {"Cookie": self.cookie(), "Origin": self.origin, "X_Palkit_Token": self.server.token,
                   "Content_Type": "application/json", **changed}
        headers = {k: v for k, v in headers.items() if v is not None}
        status, _, body = self.request("POST", f"/api/{name}", json.dumps(args or {}), **headers)
        return status, json.loads(body)

    def test_restore_says_what_became_of_the_modules(self):
        for turned, said in ((["far-sources"], "off now"), ([], ""), (OSError("no access"), "could not be turned off: no access")):
            with mock.patch.object(webui.modules, "target", return_value={}), \
                    mock.patch.object(webui.modules, "turn_off", side_effect=[turned]):
                answer = self.post("restore", {"confirmed": True})[1]
            self.assertTrue(answer["ok"])
            self.assertIn(said, answer["data"]["modules"])
            self.assertEqual(bool(said), bool(answer["data"]["modules"]))


class Door(Served):
    def test_the_address_works_once_and_then_the_cookie(self):
        path = f"/?k={self.server.launch}"
        status, headers, body = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertIn(self.server.token.encode(), body)
        self.assertNotIn(self.server.session.encode(), body)  # The cookie goes to every port of this PC.
        cookie = headers["Set-Cookie"]
        for word in ("HttpOnly", "SameSite=Strict"):
            self.assertIn(word, cookie)
        self.assertEqual(self.request("GET", path)[0], 403)  # Seen in the process list, it is useless now.
        self.assertEqual(self.request("GET", "/", Cookie=cookie.split(";")[0])[0], 200)
        self.assertEqual(self.request("GET", "/app.js", Cookie=cookie.split(";")[0])[0], 200)

    def test_nothing_without_the_secret(self):
        for path in ("/", "/app.js", "/style.css", "/report/x", "/?k=wrong", "/index.html"):
            self.assertEqual(self.request("GET", path)[0], 403, path)
        for changed in ({"Cookie": None}, {"X_Palkit_Token": None}, {"X_Palkit_Token": "x" * 43}, {"Origin": None},
                        {"Origin": "http://evil.example"}, {"Origin": "null"}, {"Sec_Fetch_Site": "cross-site"},
                        {"Sec_Fetch_Site": "same-site"}, {"Host": "evil.example"},
                        {"Host": f"localhost:{self.server.server_address[1]}"}):
            status, answer = self.post("restore", {"confirmed": True}, **changed)
            self.assertEqual((status, answer["ok"]), (403, False), changed)
        self.assertEqual(self.tuning.calls, [])

    def test_the_server_listens_to_this_pc_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_every_answer_has_the_safety_headers(self):
        for status, headers, _ in (self.request("GET", "/", Cookie=self.cookie()), self.request("GET", "/nothing")):
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe", headers["Content-Security-Policy"])
            self.assertEqual((headers["X-Content-Type-Options"], headers["X-Frame-Options"], headers["Cache-Control"]),
                             ("nosniff", "DENY", "no-store"))
            self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_no_file_is_reached_by_a_path_from_the_page(self):
        (self.dir / "secret.txt").write_text("secret", encoding="utf-8")
        (self.dir / "report.html").write_text("outside", encoding="utf-8")
        for path in ("/../secret.txt", "/report/..", "/report/.", "/report/%2e%2e", "/web/app.js", "/report/a/b"):
            status, _, body = self.request("GET", path, Cookie=self.cookie())
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"secret", body)
            self.assertNotIn(b"outside", body)

    def test_a_report_is_shown_in_a_sandbox(self):
        folder = self.results / "diagnose-20260101-000000"
        folder.mkdir()
        (folder / "report.html").write_text("<p>report</p>", encoding="utf-8")
        status, headers, body = self.request("GET", f"/report/{folder.name}", Cookie=self.cookie())
        self.assertEqual((status, body), (200, b"<p>report</p>"))
        self.assertTrue(headers["Content-Security-Policy"].startswith("sandbox allow-scripts;"))
        self.assertNotIn("allow-same-origin", headers["Content-Security-Policy"])

    def test_bad_requests(self):
        headers = {"Cookie": self.cookie(), "Origin": self.origin, "X_Palkit_Token": self.server.token}
        for body, kind, wanted in (("[1]", "application/json", 400), ("{", "application/json", 400),
                                   ("{}", "text/plain", 415), ("x" * (webui.MOST_BODY + 1), "application/json", 413)):
            status = self.request("POST", "/api/overview", body, Content_Type=kind, **headers)[0]
            self.assertEqual(status, wanted)
        self.assertEqual(self.post("no_such_thing")[0], 404)
        self.assertEqual(self.post("__init__")[0], 404)
        self.assertEqual(self.post("call")[0], 404)

    def test_the_sentence_a_call_raised_is_shown_and_a_fault_does_not_end_the_server(self):
        status, answer = self.post("apply_plan", {"plan_id": "old", "confirmed": True})
        self.assertEqual((status, answer["error"]), (200, "That plan is no longer open. Ask for a new one"))
        with mock.patch("traceback.print_exc"):
            self.assertIn("unexpected fault (KeyError)", self.post("evaluate")[1]["error"])
        self.assertEqual(self.post("propose", {"target_fps": 30, "priority": "balanced", "floor": 2})[1],
                         {"ok": True, "data": {"called": "propose"}})
        self.assertEqual(self.tuning.calls[-1], ("propose", (30, "balanced", 2)))

    def test_what_changes_something_needs_a_confirmation(self):
        for name in ("apply_plan", "undo", "apply_profile", "restore", "delete_custom", "module_on", "module_remove",
                     "delete_recordings", "set_aside", "put_back", "backup_restore", "backup_delete", "uninstall"):
            for args in ({}, {"confirmed": "yes"}, {"confirmed": 1}):
                status, answer = self.post(name, args)
                self.assertEqual((answer["ok"], answer["error"]), (False, "this needs your confirmation first"), name)
        self.assertEqual(self.tuning.calls, [])

    def test_wrong_arguments_get_a_sentence(self):
        for name, args in (("propose", {"target_fps": "30", "priority": "x"}), ("propose", {"target_fps": True}),
                           ("save_custom", {"title": "t", "values": {"a": "1"}}), ("compare", {"a": "x", "b": "y"}),
                           ("delete_preview", {"keep": 0}), ("export_preview", {"id": "../.."}),
                           ("open_folder", {"which": "C:\\"}), ("session_start", {"kind": "resume", "scenario": "x"}),
                           ("problem_save", {"answers": {"gun": "nonsense"}}),
                           ("diagnose_start", {"mode": "nope"}), ("diagnose_start", {"mode": "quick", "watch": "x"})):
            status, answer = self.post(name, args)
            self.assertEqual((status, answer["ok"]), (200, False), (name, args))
            self.assertNotIn("unexpected", answer["error"], (name, args))
        self.assertEqual(self.started, [])

    def test_a_missing_part_is_said(self):
        self.api.parts["autotune"] = None
        self.assertIn("no tuning part", self.post("optimize")[1]["data"]["missing"])
        self.assertIn("no tuning part", self.post("restore", {"confirmed": True})[1]["error"])
        self.assertIn("no save backups", self.post("backup_make")[1]["error"])

    def test_a_change_waits_for_no_one_else(self):
        with system.only_one():
            self.assertIn("busy", self.post("keep")[1]["error"])
        self.assertTrue(self.post("keep")[1]["ok"])


class Recording(Served):
    def folder(self, **status):
        folder = self.results / "diagnose-20260101-000000"
        folder.mkdir(exist_ok=True)
        (folder / "status.json").write_text(json.dumps(status), encoding="utf-8")
        return folder

    def start(self, **args):
        answer = self.post("diagnose_start", {"mode": "quick", **args})[1]
        self.assertTrue(answer["ok"], answer)
        words = self.started[-1]
        return answer["data"], words[words.index("--ticket") + 1]

    def test_start_follow_and_stop(self):
        # Windows shows what palkit says in the recording's own console, Linux on the page.
        for windows, said in ((True, []), (False, ["Palworld is already running."])):
            with self.subTest(windows=windows), mock.patch.object(system, "IS_WINDOWS", windows), \
                    mock.patch.object(webui, "_needs_admin", return_value=False):
                self.started.clear()
                self.follow_and_stop(said)

    def follow_and_stop(self, said):
        first, ticket = self.start()
        self.assertEqual((first["state"], first["running"]), ("starting", True))
        self.assertEqual(self.started[0][:3], ["diagnose", "--mode", "quick"])
        self.assertIn("--no-open", self.started[0])
        self.assertIn("already running", self.post("diagnose_start", {"mode": "quick"})[1]["error"])
        folder = self.folder(ticket=ticket, state="recording", capture_epoch=time.time() - 100, gameplay_at=40,
                             minutes=4)
        (folder / "live.json").write_text(json.dumps({"mode": "recommend", "note": "not here", "now": {"fps": 30}}))
        found = self.post("diagnose_status")[1]["data"]
        self.assertEqual((found["state"], found["id"], found["played_s"]), ("recording", folder.name, 60))
        self.assertEqual(found["live"]["note"], "not here")
        self.assertEqual(found["said"], said)
        self.assertTrue(self.post("diagnose_stop")[1]["ok"])
        self.assertTrue((folder / diagnose.STOP_FILE).is_file())
        self.folder(ticket=ticket, state="analysed", headline="h")
        found = self.post("diagnose_status")[1]["data"]
        self.assertEqual((found["running"], found["headline"]), (False, "h"))
        self.assertTrue(self.post("diagnose_forget")[1]["ok"])
        self.assertIsNone(self.post("diagnose_status")[1]["data"])

    def test_a_recorder_that_dies_is_said(self):
        _, ticket = self.start()
        self.folder(ticket=ticket, state="recording")
        self.process.ended = 1
        found = self.post("diagnose_status")[1]["data"]
        self.assertFalse(found["running"])
        self.assertIn("stopped before it was done", found["state"])

    def test_one_that_never_appears_is_said_even_while_its_window_is_open(self):
        self.start()
        self.assertTrue(self.post("diagnose_status")[1]["data"]["running"])
        self.api.job["started"] -= 91
        found = self.post("diagnose_status")[1]["data"]
        self.assertFalse(found["running"])
        self.assertIn("Look at the other palkit window", found["state"])

    @unittest.skipUnless(os.name == "nt", "starts a console window of Windows")
    def test_windows_starts_it_through_the_file_that_stays_open(self):
        for name in ("a kit & more", "palkit (1)"):
            root = self.dir / name
            root.mkdir()
            (root / "Start-Here.cmd").write_text('@echo off\r\n>"%~dp0got.txt" echo %*\r\n', newline="")
            with self.subTest(name), mock.patch.object(webui.recorder, "ROOT", root):
                self.assertEqual(webui._spawn(["diagnose", "--mode", "quick"], None).wait(30), 0)
                self.assertEqual((root / "got.txt").read_text().split(), ["diagnose", "--mode", "quick"])

    def test_the_command_for_a_batch_file_keeps_its_quotes(self):
        self.assertEqual(ui.batch_arguments(r"C:\a & b\Start-Here.cmd", "diagnose --fps 60"),
                         r'/d /s /c ""C:\a & b\Start-Here.cmd" diagnose --fps 60"')
        self.assertTrue(ui.command_shell())

    def test_options_reach_the_command(self):
        self.api.parts["live"] = mock.Mock(MODES={"observe": "watch"})
        self.post("diagnose_start", {"mode": "custom", "minutes": 3, "collectors": ["counters"], "launch": False,
                                     "watch": "observe", "fps": 45})
        words = self.started[-1]
        for pair in (["--minutes", "3"], ["--collect", "counters"], ["--watch", "observe"], ["--fps", "45"]):
            self.assertEqual(words[words.index(pair[0]) + 1], pair[1])
        self.assertIn("--no-launch", words)

    def test_the_words_are_ones_the_command_line_takes(self):
        from palkit.__main__ import build_parser
        self.api.parts["live"] = mock.Mock(MODES={"observe": "watch"})
        self.post("diagnose_start", {"mode": "custom", "minutes": 3, "collectors": [], "watch": "observe", "fps": 45})
        args = build_parser().parse_args(self.started[-1])
        self.assertEqual((args.command, args.mode, args.minutes, args.watch), ("diagnose", "custom", 3, "observe"))

    def test_another_recording_under_way_is_followed(self):
        self.folder(state="waiting for play", heartbeat=time.time())
        self.assertTrue(self.post("diagnose_status")[1]["data"]["running"])
        self.folder(state="waiting for play", heartbeat=time.time() - 300)
        self.assertIsNone(self.post("diagnose_status")[1]["data"])

    def test_windows_refusing_the_permission_is_said(self):
        with mock.patch.object(webui, "_needs_admin", return_value=True):
            self.assertIn("permission", self.post("diagnose_start", {"mode": "quick"})[1]["error"])
        self.assertEqual(self.started, [])


class Ending(Served):
    def test_it_ends_when_the_window_says_so_but_not_on_a_reload(self):
        now = time.monotonic()
        self.assertFalse(self.server.gone(now + 10_000))  # Never opened: serve() decides that.
        self.post("ping")
        self.assertFalse(self.server.gone(time.monotonic()))
        self.post("bye")
        self.assertFalse(self.server.gone(time.monotonic() + 1))
        self.assertTrue(self.server.gone(time.monotonic() + webui.BYE_S + 1))
        self.post("ping")  # The page was only reloaded.
        self.assertFalse(self.server.gone(time.monotonic() + webui.BYE_S + 1))
        self.assertTrue(self.server.gone(time.monotonic() + webui.IDLE_S + 1))

    def test_it_never_ends_in_the_middle_of_a_change(self):
        self.post("close")
        with self.api.lock:
            self.assertFalse(self.server.gone(time.monotonic()))
        self.assertTrue(self.server.gone(time.monotonic()))

    def test_serve_gives_up_when_nothing_opens(self):
        with mock.patch.object(webui, "open_window", return_value=False):
            self.assertFalse(webui.serve(say=lambda text: None))
        with mock.patch.object(webui, "open_window", return_value=True):
            self.assertFalse(webui.serve(wait_s=0.5, say=lambda text: None))

    def test_serve_ends_after_close(self):
        def open_window(url):
            def use():
                connection = http.client.HTTPConnection(url.split("/")[2], timeout=10)
                connection.request("GET", "/" + url.split("/", 3)[3])
                response = connection.getresponse()
                page = response.read().decode()
                cookie = response.getheader("Set-Cookie").split(";")[0]
                token = page.split('content="')[1].split('"')[0]
                connection.request("POST", "/api/close", "{}", {
                    "Cookie": cookie, "Origin": "http://" + url.split("/")[2], "X-Palkit-Token": token,
                    "Content-Type": "application/json"})
                connection.getresponse().read()
                connection.close()
            threading.Thread(target=use, daemon=True).start()
            return True

        with mock.patch.object(webui, "open_window", open_window):
            self.assertTrue(webui.serve(say=lambda text: None))


class Pages(unittest.TestCase):
    """The real page files, read as text."""

    def test_the_page_asks_nothing_of_the_outside_and_writes_no_markup(self):
        folder = Path(__file__).resolve().parent.parent / "palkit/web"
        for name in ("index.html", "app.js", "style.css"):
            text = (folder / name).read_text(encoding="utf-8")
            for word in ("http://", "https://", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                         "eval(", "new Function", "@import", "url("):
                self.assertNotIn(word, text, f"{name}: {word}")
        page = (folder / "index.html").read_text(encoding="utf-8")
        self.assertNotIn(" style=", page)
        self.assertNotIn("<style", page)
        self.assertEqual(page.count("<script"), page.count('<script src="/app.js">'))

    def test_every_action_the_page_names_exists(self):
        text = (Path(__file__).resolve().parent.parent / "palkit/web/app.js").read_text(encoding="utf-8")
        named = set(re.findall(r'\b(?:api|run)\("([a-z_]+)"', text))
        self.assertGreater(len(named), 30)
        self.assertEqual(named - set(webui.ACTIONS) - {"ping", "bye"}, set())


class Starting(Temp):
    def start(self, usable="", served=True, classic=False):
        from palkit import __main__ as cli
        if classic:
            profiles.USER.mkdir(exist_ok=True)
            (profiles.USER / "ui.json").write_text('{"classic_menu": true}', encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(webui, "usable", return_value=usable), \
                mock.patch.object(webui, "serve", side_effect=served if isinstance(served, Exception) else None,
                                  return_value=served) as serve, \
                mock.patch.object(cli, "menu", return_value=0) as menu_shown, contextlib.redirect_stdout(out):
            self.assertEqual(cli.main([]), 0)
        return serve.called, menu_shown.called, out.getvalue()

    def test_a_plain_start_opens_the_window(self):
        self.assertEqual(self.start()[:2], (True, False))

    def test_the_menu_is_the_way_out(self):
        for usable, served, wanted in (("there is no screen", True, "no screen"), ("", False, "no browser window"),
                                       ("", OSError("port"), "could not be started")):
            tried, shown, said = self.start(usable, served)
            self.assertEqual((tried, shown), (not usable, True))
            self.assertIn(wanted, said)

    def test_a_player_who_prefers_the_menu_gets_it(self):
        self.assertEqual(self.start(classic=True), (False, True, ""))

    def test_the_commands(self):
        from palkit import __main__ as cli
        errors = io.StringIO()
        with mock.patch.object(webui, "usable", return_value="there is no screen"), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(["window"]), 1)
        self.assertIn("palkit menu", errors.getvalue())
        with mock.patch.object(cli, "menu", return_value=0) as shown:
            self.assertEqual(cli.main(["menu"]), 0)
        shown.assert_called_once()

    def test_the_menu_can_open_the_window(self):
        items = {item.label: item.action for item in menu.more(None).items}
        self.assertEqual(items["Open palkit's window"], ["window"])


if __name__ == "__main__":
    unittest.main()
