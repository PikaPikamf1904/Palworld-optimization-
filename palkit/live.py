"""Watches a recording while it runs and tells the tuner what it sees. An observer for diagnose.run().

Three modes. "observe" only notes what the limit is. "recommend" also says when the target is missed for a while and
what would help from the next start on. "adapt" changes settings in the running game, one small step at a time, and
only through palkit's runtime mod in a program it was tested with. Everywhere else it says so and recommends instead.
"""

import collections
import contextlib
import csv
import json
import statistics
import time
from pathlib import Path

from . import analysis, autotune, captures, modules, pressure, profiles, recorder, stats, tuner

MODES = {"observe": "Only watch and note what the limit is.",
         "recommend": "Watch, and say what would help from the next start on.",
         "adapt": "Change settings while playing, step by step, where that is tested. Otherwise recommend."}
FILE = "live.json"
FORMAT = 1
EVERY = 4.0  # Seconds between two judgements.
SPAN = 20  # Seconds of play in one window.
MEMORY = 60  # Seconds kept, so that menus and loading can be told from play.
CHUNK = 4 << 20
MODULE = "live-settings"


class Tail:
    """New frames from a growing PresentMon or MangoHud log, as (ms, graphics-busy ms or -1)."""

    def __init__(self):
        self.path, self.at, self.rest, self.header = None, 0, b"", None

    def read(self, path):
        if path is None:
            return []
        if path != self.path:
            self.__init__()
            self.path = path
        try:
            with open(path, "rb") as handle:
                if handle.seek(0, 2) < self.at:  # The file was started again.
                    self.at, self.rest, self.header = 0, b"", None
                handle.seek(self.at)
                data = handle.read(CHUNK)
        except OSError:
            return []
        self.at += len(data)
        lines = (self.rest + data).split(b"\n")
        self.rest = lines.pop()[-65536:]  # The last line may not be finished yet.
        rows = csv.reader(line.replace(b"\0", b"").decode("utf-8", "replace").lstrip("\ufeff") for line in lines)
        found = []
        try:
            for row in rows:
                self._row(row, found)
        except csv.Error:
            pass
        return self._busiest(found)

    def _row(self, row, found):
        if self.header is None:
            names = [cell.strip().lower() for cell in row]
            if any(name in names for name in captures.FRAME_COLUMNS):
                self.header = names
                self.frame = names.index(next(n for n in captures.FRAME_COLUMNS if n in names))
                self.busy = next((names.index(n) for n in ("msgpubusy", "gpubusy", "msgpuactive") if n in names), None)
                self.load = names.index("gpu_load") if "gpu_load" in names else None
                self.owner = [names.index(n) for n in ("processid", "swapchainaddress") if n in names]
            return
        if len(row) < len(self.header):
            return
        ms = captures._number(row[self.frame])
        if ms is None or not 0 < ms < captures.MAX_FRAME_MS:
            return
        gpu = -1.0
        if self.busy is not None:
            value = captures._number(row[self.busy])
            gpu = -1.0 if value is None or value < 0 else min(value, ms)
        elif self.load is not None:
            value = captures._number(row[self.load])
            gpu = -1.0 if not value or value < 0 else ms * min(value, 100.0) / 100
        found.append((tuple(row[i] for i in self.owner), ms, gpu))

    @staticmethod
    def _busiest(found):
        """One game can own several chains of pictures. The one with the most frames is the game itself."""
        if not found:
            return []
        best = collections.Counter(owner for owner, _, _ in found).most_common(1)[0][0]
        return [(ms, gpu) for owner, ms, gpu in found if owner == best]


class Windows:
    """Turns frames and samples into tuner.Window objects for the last 20 seconds."""

    def __init__(self):
        self.frames, self.memory = collections.deque(), {}

    def add(self, now, frames, sample):
        """`frames` were finished between the last call and `now`; the newest ended about now."""
        at, rows = now, []
        for ms, gpu in reversed(frames):
            rows.append((at, ms, gpu))
            at -= ms / 1000
        self.frames.extend(reversed(rows))
        while self.frames and self.frames[0][0] < now - MEMORY:
            self.frames.popleft()
        if isinstance(sample.get("game_ram_gb"), (int, float)):
            self.memory[int(now)] = sample["game_ram_gb"]
        self.memory = {t: v for t, v in self.memory.items() if t >= now - MEMORY}

    def window(self, now, playing=True, memory="unknown"):
        rows = [r for r in self.frames if r[0] >= 0]
        nothing = tuner.Window(0, 0, 0, 0, 0, state="unknown", memory=memory)
        if not rows or rows[-1][0] < now - 10:
            return nothing
        times, ms, gpu = zip(*rows)
        seconds = analysis.per_second(times, ms, gpu, {"game_ram_gb": self.memory})
        analysis.label(seconds)
        recent = [s for s in seconds if s["t"] > now - SPAN - 1]
        counts = collections.Counter("play" if s["label"] in ("steady", "stall") else s["label"] for s in recent)
        state, most = counts.most_common(1)[0]
        if not playing:
            state = "menu"
        elif state == "play" and most < 0.8 * len(recent):
            state = "loading" if counts["loading"] >= counts["menu"] else "menu"
        good = {s["t"] for s in recent if s["label"] in ("steady", "stall")}
        chosen = [(m, g) for t, m, g in rows if int(t) in good] if state == "play" else \
            [(m, g) for t, m, g in rows if t > now - SPAN]
        if not chosen:
            return nothing._replace(state=state)
        values = sorted(m for m, _ in chosen)
        known = [(m, g) for m, g in chosen if g >= 0]
        busy = 100 * sum(g for _, g in known) / sum(m for m, _ in known) if len(known) > 0.5 * len(chosen) else None
        return tuner.Window(seconds=round(sum(values) / 1000, 1), frames=len(values), median_ms=statistics.median(values),
                            p95_ms=values[int(0.95 * (len(values) - 1))], p99_ms=values[int(0.99 * (len(values) - 1))],
                            gpu_busy_pct=busy, cap=stats.detect_cap(values), state=state, memory=memory)


# Settings of the kind that change while playing, but that the live-settings module does not offer: switching Lumen
# or how textures are uploaded in the middle of play is a bigger step than the others.
NOT_LIVE = {"lumen-gi", "lumen-reflections", "tsr-quality", "texture-upload-spread", "texture-upload-limit"}


def live_steps(settings, game):
    """Steps the tuner may take in the running game: only where the value the game uses now is known."""
    steps = []
    for item in settings:
        now = profiles.preset_value(item, game)
        if item.get("when") != "live" or item["id"] in NOT_LIVE or now is None or not profiles.fitting([item], game)[0]:
            continue
        between = [v for v in item["preset"]["values"] if min(now, item["value"]) < v < max(now, item["value"])]
        values = [now, *sorted(set(between), reverse=now > item["value"]), item["value"]]
        steps.append(tuner.Step(item["id"], item.get("title", item["id"]), values, item.get("cost", 3), item["helps"]))
    return steps


def _take_away(where, module, options):
    with contextlib.suppress(modules.ModuleError):  # Turned off meanwhile: then nothing is in use any more.
        modules.set_options(where, module, dict.fromkeys(options))


class ModApplier:
    """Hands values to the runtime mod's live-settings module. Refuses wherever that module may not run.

    The user turns the module on beforehand, with the game closed. This only changes its options. The recording that
    this belongs to already keeps other palkit windows out.
    """

    REPEAT = 45  # Seconds. The module gives back values it has not heard about for two minutes.

    def __init__(self, where):
        self.where, self.used, self.sent = where, set(), 0.0
        self.stale = set()  # Options that a palkit which was closed by force left behind.
        self.why_not = self._blocked(where)
        if not self.why_not:
            there = modules.options_of(modules.read_settings(where["folder"]), MODULE)
            if "set-at" in there:
                self.stale = set(there)
            elif there:
                self.why_not = "settings.txt holds values for it that were written by hand, and palkit leaves those alone."

    @staticmethod
    def _blocked(where, name=MODULE):
        if where is None:
            return "the game or the runtime mod was not found."
        try:
            data = modules.catalog()
            module = next((m for m in data["modules"] if m["id"] == name), None)
            if module is None:
                return "this copy of palkit has no module for it."
            blockers = [text for _, text in modules.module_problems(where, data, module)]
            on = modules.read_settings(where["folder"]).get(name) == "on" if where["folder"] else False
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            return f"the runtime mod could not be checked ({type(error).__name__})."
        return " ".join(blockers) or ("" if on else f"the module {name} is not turned on.")

    def set(self, values):
        self.used |= set(values)
        self._send({**dict.fromkeys(self.stale), **values})
        self.stale = set()

    def _send(self, values):
        if self.why_not:
            return
        self.sent = time.time()
        try:
            modules.set_options(self.where, MODULE, {**values, "set-at": round(self.sent)})
        except modules.ModuleError as error:  # Turned off while playing. That took palkit's values away as well.
            self.why_not = str(error)

    def refresh(self):
        """Say that palkit is still there. The module gives everything back two minutes after the last word, so
        that nothing stays when palkit is killed or the PC goes off."""
        if self.used and not 0 <= time.time() - self.sent < self.REPEAT:  # Below 0: the PC's clock was set back.
            self._send({})

    def close(self):
        if (self.used or self.stale) and not self.why_not:  # Without its options the module puts the game's values back.
            _take_away(self.where, MODULE, (*self.used, *self.stale, "set-at"))


class MemoryNews:
    """Tells the mod's gc-pacing module how full the memory is, because scripts in the game cannot read it.

    The module treats news older than two minutes as unknown and goes back to the game's own interval, so nothing
    is left behind when palkit stops.
    """

    REPEAT = 45  # Seconds. The same state is sent again this often, to keep it fresh.

    def __init__(self, where):
        self.where, self.state, self.at = where, None, 0.0
        self.why_not = ModApplier._blocked(where, "gc-pacing")

    def tell(self, now, state):
        if self.why_not or (state == self.state and now - self.at < self.REPEAT):
            return
        self.state, self.at = state, now
        try:
            modules.set_options(self.where, "gc-pacing", {"pressure": state})
        except modules.ModuleError as error:  # Turned off while playing. Then there is nobody to tell.
            self.why_not = str(error)

    def close(self):
        if self.state is not None and not self.why_not:
            _take_away(self.where, "gc-pacing", ("pressure",))


class Live:
    """The observer. `applier` is only used in the mode "adapt"."""

    def __init__(self, mode="observe", target_fps=0, priority="balanced", floor=None, settings=(), game=None, applier=None,
                 monitor=None, log=None, rules=tuner.Rules, news=None):
        if mode not in MODES:
            raise ValueError(f"unknown mode: {mode}")
        self.asked, self.target = mode, tuner.check_target(target_fps)
        self.priority, self.floor = priority, floor
        self.settings, self.game, self.applier = list(settings), game or {}, applier
        self.note, steps = "", []
        if mode == "adapt":
            self.note = "" if applier and not applier.why_not else \
                "Changing settings while playing is not possible here: " + (applier.why_not if applier else "no runtime mod.")
            steps = [] if self.note else live_steps(self.settings, self.game)
        self.mode = "recommend" if self.note else mode
        self.controller = tuner.Controller(self.target if self.mode != "observe" else 0, steps, priority, floor, rules=rules)
        self.monitor, self.log, self.news = monitor, log, news
        self.tail, self.windows = Tail(), Windows()
        self.folder, self.status, self.next = None, {}, 0.0
        self.pending, self.events, self.limits = [], [], collections.Counter()
        self.over, self.play, self.cost, self.looks, self.last = 0.0, 0.0, 0.0, 0, None

    def begin(self, folder, status):
        self.folder, self.status, self.since = Path(folder), status, time.time()
        self._write({}, "running")

    def _frames_file(self):
        if self.log:
            return self.log
        own = self.folder / "frames.csv"
        return own if own.is_file() else recorder.newest_mangohud_log(self.since - 5)

    def look(self, now, sample):
        begun = time.perf_counter()
        frames = self.tail.read(self._frames_file())
        self.windows.add(now, frames, sample)
        state = self.monitor.add(now, sample).get("state", "unknown") if self.monitor else "unknown"
        if self.news:
            self.news.tell(now, state)
        if self.applier:
            self.applier.refresh()
            self._still_allowed()
        if now >= self.next:
            self.next = now + EVERY
            window = self.windows.window(now, self.status.get("state", "recording") == "recording", state)
            decision = self.controller.consider(now, window)
            self._count(now, window, decision)
            self._act(now, window, decision)
            self._write(self._shown(now, window, decision), "running")
        self.cost += time.perf_counter() - begun
        self.looks += 1

    def _count(self, now, window, decision):
        passed = 0 if self.last is None else min(now - self.last, 3 * EVERY)
        self.last = now
        if window.state == "play" and window.frames:
            self.play += passed
            self.limits[tuner.limit_of(window)[0]] += passed
            if self.target and window.median_ms > tuner.budget_ms(self.target) * tuner.Rules.over:
                self.over += passed

    def _still_allowed(self):
        """Go on without changing anything once the module was turned off while playing. True if that just happened."""
        if self.mode != "adapt" or not self.applier.why_not:
            return False
        self.mode, self.note = "recommend", "palkit stopped changing settings while playing: " + self.applier.why_not
        self.controller = tuner.Controller(self.target, [], self.priority, self.floor, rules=self.controller.rules)
        return True

    def _act(self, now, window, decision):
        if decision.kind in ("lower", "raise", "undo") and self.applier:
            level = self.controller.level  # A step at its usual value is given back to the game.
            self.applier.set({s.id: s.values[level[s.id]] if level[s.id] else None
                              for s in self.controller.steps if s.id in self.controller.order})
            if self._still_allowed():
                return
        if decision.kind in ("hold", "off"):
            return
        last = self.events[-1] if self.events else None
        if last and decision.kind == "report" and (last["kind"], last["limit"]) == ("report", decision.limit):
            last["until"] = round(now)
            return
        self.events.append({"t": round(now), "kind": decision.kind, "limit": decision.limit, "why": decision.why,
                            "step": decision.step, "value": decision.value, "numbers": decision.evidence})
        del self.events[:-200]

    def _shown(self, now, window, decision):
        return {"t": round(now), "state": window.state, "fps": round(1000 / window.median_ms, 1) if window.median_ms else None,
                "p95_ms": round(window.p95_ms, 1), "gpu_busy_pct": None if window.gpu_busy_pct is None else round(window.gpu_busy_pct),
                "memory": window.memory, "limit": decision.limit, "decision": decision.kind, "why": decision.why}

    def next_start(self):
        """What would help from the next start on, for the limit that held longest."""
        if not self.target or self.play < 60 or not self.limits:
            return []
        limit, held = self.limits.most_common(1)[0]
        if self.over < 0.25 * self.play or held < 0.4 * self.play:
            return []
        use, _ = profiles.fitting(self.settings, self.game)
        steps, _ = tuner.plan_steps(limit, 1.2, self.target, self.priority, self.floor, use, self.game)
        return [{key: step[key] for key in ("kind", "id", "title", "why", "visual_cost")} for step in steps]

    def _write(self, now, state, reason=""):
        play = self.play or 1
        data = {"format": FORMAT, "asked": self.asked, "mode": self.mode, "note": self.note, "state": state, "reason": reason,
                "target_fps": self.target, "priority": self.priority, "now": now, "events": self.events,
                "summary": {"play_s": round(self.play), "over_budget_pct": round(100 * self.over / play) if self.target else None,
                            "limits_pct": {k: round(100 * v / play) for k, v in self.limits.most_common()},
                            "in_use": self.controller.values(), "next_start": self.next_start() if state == "ended" else []},
                "cost_ms_per_look": round(1000 * self.cost / self.looks, 2) if self.looks else None}
        profiles._replace(self.folder / FILE, (json.dumps(data, indent=1) + "\n").encode("utf-8"))

    def close(self, reason):
        try:
            try:
                if self.applier:
                    self.applier.close()
            finally:
                if self.news:
                    self.news.close()
        finally:
            self._write({}, "ended", str(reason))


def observer(mode, target_fps=None, priority=None, floor=None):
    """A ready observer for diagnose.run() on this PC. Without a goal, the last one chosen in AutoTune is used."""
    choice = {}
    if target_fps is None:
        try:
            choice = autotune._load()["choice"] or {}
        except autotune.TuneError:
            pass
        target_fps = choice.get("target_fps", 0 if mode == "observe" else 30)
        floor = choice.get("floor") if floor is None else floor
    priority = priority or choice.get("priority", "balanced")
    where, game = None, autotune._game()
    try:
        settings, _, _ = autotune.candidates(profiles.load_config(), priority, game)
    except autotune.TuneError:  # The game's folder was not found. Watching still works.
        settings = []
    if mode == "adapt":
        try:
            where = modules.target()
        except (OSError, RuntimeError):
            pass
    return Live(mode, target_fps, priority, floor, settings, game, ModApplier(where) if mode == "adapt" else None,
                pressure.Monitor(), news=MemoryNews(where) if mode == "adapt" else None)
