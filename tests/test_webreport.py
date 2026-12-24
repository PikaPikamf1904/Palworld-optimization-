"""The report page: nothing outside, hostile text cannot run, gaps stay gaps. All data is made up."""

import base64
import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from palkit import analysis, webreport

sys.path.insert(0, str(Path(__file__).parent))

NASTY = "</script><script>alert(1)</script><img src=x onerror=alert(2)>\u2028'\"&"


def finding(**extra):
    return {"id": "graphics", "title": NASTY, "confidence": "high", "evidence": [NASTY], "alternatives": [NASTY],
            "action": NASTY, "cost": NASTY, "rule": NASTY, "limit": "graphics", **extra}


def result(seconds=90):
    timeline = [{"t": t, "label": "loading" if t < 10 else "steady", "n": 30, "median": 30.0, "max": 40.0,
                 "ms": 1000.0, "ram_available_gb": 2.0, "game_ram_gb": 6.0, "gpu": 98.0} for t in range(seconds)]
    return {"recording": NASTY, "seconds": seconds, "gameplay_seconds": seconds - 10, "status": {"started": NASTY},
            "summary": {"headline": NASTY, "confidence": "high", "action": NASTY, "also": [NASTY], "notes": [NASTY]},
            "findings": [finding()], "timeline": timeline, "events": [{"t": 20, "module": NASTY, "what": NASTY}],
            "worst": [{"at": 30.5, "t": 30, "ms": 250.0, "part": "steady", "kind": NASTY, "nearby": [NASTY]}],
            "missing": [{"what": NASTY, "means": NASTY}], "stutter_text": [NASTY, "Second sentence."], "segments": [], "metrics": {},
            "record": {"context": {"hardware": NASTY, "mods": [NASTY]}, "metrics": {}, "limit": NASTY, "id": "a",
                       "when": "", "ended": "time", "scenario": ""},
            "runtime": {"x": NASTY}, "facts": {"x": NASTY}}


def scripts(page):
    return re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S)


class Safety(unittest.TestCase):
    def test_hostile_text_stays_text_everywhere(self):
        page = webreport.render(result(), [result()["record"]])
        self.assertEqual(len(scripts(page)), 2)
        self.assertNotIn("<img", page)
        self.assertNotIn("alert(1)</script>", page)
        data, code = scripts(page)
        self.assertIn("application/json", data[0])
        self.assertEqual(code[1], webreport.SCRIPT)
        # The data block holds the text as data and cannot end early.
        for character in "<>&\u2028":
            self.assertNotIn(character, data[1])
        self.assertIn("alert(1)", json.loads(data[1])["events"][0][2])

    def test_the_policy_allows_exactly_this_script_and_style(self):
        page = webreport.render(result())
        policy = re.search(r'Content-Security-Policy" content="([^"]*)"', page).group(1)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("unsafe", policy)
        for tag, name in (("script", "script-src"), ("style", "style-src")):
            body = re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S)[-1]
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            self.assertIn(f"{name} 'sha256-{digest}'", policy)
        # A style attribute or an on... handler would be blocked by the policy, so there is none.
        tags = re.findall(r"<[a-z][^<>]*>", page.replace(webreport.SCRIPT, ""))
        self.assertEqual([t for t in tags if re.search(r"\s(style|on\w+)\s*=", t)], [])

    def test_nothing_is_loaded_and_the_script_writes_only_text(self):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "Function(", "fetch(",
                     "XMLHttpRequest", "http:", "https:"):
            self.assertNotIn(word, webreport.SCRIPT)
        self.assertNotRegex(webreport.render(result()), r'(src|href)="(?!#)')


class Content(unittest.TestCase):
    def test_controls_exist_only_with_charts(self):
        page = webreport.render(result())
        for text in ('data-do="in"', "data-at=", "data-filter=", 'class="plot"', "Over time", "What was not measured"):
            self.assertIn(text, page)
        empty = result()
        empty.update(timeline=[], worst=[], events=[])
        bare = webreport.render(empty)
        for text in ("data-do=", "data-at=", "data-filter=", "<script", "Over time"):
            self.assertNotIn(text, bare)
        self.assertIn("no earlier session", bare)

    def test_a_gap_in_the_data_is_not_joined_up(self):
        timeline = [{"t": t, "label": "steady", "median": 30, "max": 40} for t in range(30)]
        for entry in timeline[10:20]:
            del entry["median"], entry["max"]
        self.assertEqual(webreport.frame_chart(timeline).count('class="one"'), 2)

    def test_every_grid_label_is_a_grid_line(self):
        for highest in (1.4, 2, 7.9, 50, 61, 100, 433, 9999):
            top, step = webreport._scale(highest)
            self.assertGreaterEqual(top, highest)
            self.assertLessEqual(top / step, 5)
            self.assertAlmostEqual(top / step, round(top / step))

    def test_a_long_recording_shares_points_and_says_so(self):
        timeline = [{"t": t, "label": "steady", "median": 30, "max": 40} for t in range(4000)]
        self.assertIn("Each point covers 4 seconds", webreport.frame_chart(timeline))


class FromARecording(unittest.TestCase):
    def test_the_sentences_about_stutter_are_sentences(self):
        from test_analysis import Part, record
        with tempfile.TemporaryDirectory() as temp:
            folder = record(Path(temp) / "r", [Part(60, gpu=0.9), Part(1, extra={"hitch_ms": 400}), Part(30)])
            analysis.write(folder, html=True)
            page = (folder / "report.html").read_text(encoding="utf-8")
        self.assertIn("nothing else showing", page)
        self.assertNotIn("[&#x27;", page)

    def test_the_second_session_shows_the_first(self):
        from test_analysis import Part, record
        with tempfile.TemporaryDirectory() as temp:
            for name, started in (("diagnose-20260101-100000", "2026-01-01T10:00:00"),
                                  ("diagnose-20260102-100000", "2026-01-02T10:00:00")):
                folder = record(Path(temp) / name, [Part(60, gpu=0.9)], status={"started": started, "state": "recorded"})
                analysis.write(folder, html=True)
            first = (Path(temp) / "diagnose-20260101-100000/report.html").read_text(encoding="utf-8")
            second = (folder / "report.html").read_text(encoding="utf-8")
            self.assertIn("2026-01-01 10:00", second)
            self.assertIn("no earlier session", first)


if __name__ == "__main__":
    unittest.main()
