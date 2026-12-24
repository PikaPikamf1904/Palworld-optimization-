"""The tuning decisions, from numbers alone. Nothing here reads a file, a clock or the game.

Two users: Controller decides while the game runs, one small step at a time, and plan_steps() decides between two
sessions. Both work with frame time (milliseconds for one frame), because an average FPS hides uneven frames.
"""

import collections
import math

TARGETS = (30, 40, 45, 60, 75, 90, 120)
LOWEST, HIGHEST = 20, 240
PRIORITIES = {
    # id: (title, how much may be lost to the eye: 0 nothing to 3 very visible)
    "quality": ("Visual quality", 1),
    "balanced": ("Balanced", 2),
    "stable": ("Steady frames", 2),
    "maximum": ("Highest frame rate", 3),
    "memory": ("Low memory use", 2),
    "power": ("Less power and heat", 2),
}
# What a limit can be answered with. A limit that is not here is not a matter of picture settings.
HELPS = {"graphics": "graphics", "processor": "processor", "memory": "memory", "streaming": "hitches", "loading": "hitches",
         "shaders": "hitches"}

Window = collections.namedtuple(
    "Window", "seconds frames median_ms p95_ms p99_ms gpu_busy_pct cap state memory heat background_pct",
    defaults=(None, None, "unknown", "unknown", None, None))
Step = collections.namedtuple("Step", "id title values cost helps")  # values: from the usual one to the cheapest
Decision = collections.namedtuple("Decision", "kind limit why step value evidence", defaults=(None, None, {}))


def budget_ms(fps):
    """The time one frame may take."""
    return 1000.0 / fps


def check_target(fps):
    """A usable goal: 0 for off, or a number of frames per second. Raises ValueError otherwise."""
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps):
        raise ValueError("the target must be a number of frames per second")
    if fps == 0:
        return 0
    if not LOWEST <= fps <= HIGHEST:
        raise ValueError(f"the target must be 0 (off) or between {LOWEST} and {HIGHEST} FPS")
    return fps


def nearest(fps):
    """The offered goal closest to a number."""
    return min(TARGETS, key=lambda t: abs(t - fps))


def allowed_cost(priority, floor=None):
    """How much picture may go. `floor` is the user's own limit and always wins."""
    if priority not in PRIORITIES:
        raise ValueError(f"unknown priority: {priority}")
    if floor is not None and floor not in (0, 1, 2, 3):
        raise ValueError("the quality floor must be 0, 1, 2 or 3")
    return PRIORITIES[priority][1] if floor is None else floor


# ---------------------------------------------------------------- which limit

def limit_of(window):
    """(limit, sure, [what it rests on]) for one stretch of play. `sure` is True only where the signs agree.

    Order matters. A busy graphics chip is never a frame limit, however even the frames are.
    """
    if window.state != "play":
        return "not-gameplay", window.state in ("menu", "loading"), [f"This stretch looks like: {window.state}."]
    if window.frames < 100 or window.seconds < 5 or not window.median_ms:
        return "unknown", False, ["Too few frames to say anything."]
    busy = window.gpu_busy_pct
    if window.memory in ("high", "critical"):
        return "memory", window.memory == "critical", [f"Memory pressure is {window.memory}."]
    if window.heat:
        return "heat", True, ["The PC is slowing itself down because of heat."]
    if busy is not None and busy >= 85:
        return "graphics", busy >= 92, [f"The graphics chip is busy {busy:.0f}% of the time."]
    if window.cap:
        return "frame-limit", busy is not None and busy < 80, [f"Frames come at an even {window.cap} FPS and the graphics "
                                                              "chip has time to spare." if busy is not None else
                                                              f"Frames come at an even {window.cap} FPS."]
    if window.background_pct is not None and window.background_pct >= 15:
        return "background", False, [f"Other programs use {window.background_pct:.0f}% of the processor."]
    if busy is None:
        return "unknown", False, ["How busy the graphics chip is was not measured."]
    if busy < 70:
        return "processor", busy < 55, [f"The graphics chip waits: it is busy only {busy:.0f}% of the time, and there is no "
                                        "frame limit."]
    return "mixed", False, [f"The graphics chip is busy {busy:.0f}% of the time, so no single part is clearly the limit."]


# ---------------------------------------------------------------- while the game runs

class Rules:
    """When the controller may act. Times in seconds, shares as fractions of the frame budget."""
    over = 1.05           # Typical frame this much over the budget: too slow.
    over_p95 = 1.30       # Or the slow end of the frames this far over it.
    under = 0.78          # Everything this far under the budget: room to give quality back.
    sustained = 45        # Too slow for this long before anything is lowered.
    spare = 180           # Room to spare for this long before anything is raised.
    settle = 45           # After a change, wait this long before judging it.
    pause = 90            # At least this long between two changes.
    after_loading = 20    # Play this long after loading before the numbers count.
    cooldown = 300        # After a change that had to be taken back.
    benefit = 0.03        # A change must make the typical frame this much shorter to stay.
    most = 8              # Changes in one session, taking back not counted.
    longest_gap = 30      # A longer hole between two looks starts the clocks again.


class Controller:
    """Decides one step at a time. Call consider() every few seconds with the numbers of the last 20 seconds or so.

    It lowers one setting, waits, and keeps it only if frames really got shorter. What did not help is put back and
    not tried again. What was raised and then had to be lowered again is never raised twice. So it cannot swing.
    """

    def __init__(self, target_fps, steps, priority="balanced", floor=None, pinned=(), rules=Rules):
        self.target = check_target(target_fps)
        self.rules, self.priority = rules, priority
        most = allowed_cost(priority, floor)
        # The least visible first. Python keeps the order of equals, so the list decides among them.
        self.steps = sorted((s for s in steps if s.cost <= most and s.id not in pinned and len(s.values) > 1),
                            key=lambda s: s.cost)
        self.left_out = [s.id for s in steps if s.cost > most or s.id in pinned]
        self.level = {s.id: 0 for s in self.steps}
        self.useless, self.locked, self.order = set(), set(), []
        self.over_since = self.under_since = self.play_since = self.last_at = None
        self.changed_at = self.blocked_until = None
        self.trial = None  # (step, level before, window before, "lower" or "raise")
        self.changes = 0

    def _value(self, step):
        return step.values[self.level[step.id]]

    def values(self):
        """What is set now: only settings that are not at their usual value."""
        return {s.id: self._value(s) for s in self.steps if self.level[s.id]}

    def _reset(self):
        self.over_since = self.under_since = self.play_since = None

    def consider(self, now, window):
        rules = self.rules
        if self.last_at is not None and (now < self.last_at or now - self.last_at > rules.longest_gap):
            self._reset()
        self.last_at = now
        limit, sure, why = limit_of(window)
        text = " ".join(why)
        if not self.target:
            return Decision("off", limit, "No target is set, so palkit only watches. " + text)
        if window.state != "play":
            self._reset()
            return Decision("hold", limit, text)
        if self.play_since is None:
            self.play_since = now
        if limit == "unknown":
            return Decision("hold", limit, text)
        if now - self.play_since < rules.after_loading:
            return Decision("hold", limit, "Play has just begun. Waiting for steady numbers.")
        budget = budget_ms(self.target)
        slow = window.median_ms > budget * rules.over or window.p95_ms > budget * rules.over_p95
        easy = window.p95_ms <= budget * rules.under or \
            (window.cap is not None and abs(window.cap - self.target) <= 1 and (window.gpu_busy_pct or 100) < 65)
        self.over_since = (now if self.over_since is None else self.over_since) if slow else None
        self.under_since = (now if self.under_since is None else self.under_since) if easy else None
        numbers = {"median_ms": round(window.median_ms, 1), "p95_ms": round(window.p95_ms, 1), "budget_ms": round(budget, 1)}

        if self.trial:
            return self._judge(now, window, limit, numbers)
        if self.blocked_until is not None and now < self.blocked_until:
            return Decision("hold", limit, "Waiting a while after the last change was taken back.", evidence=numbers)
        if self.changed_at is not None and now - self.changed_at < rules.pause:
            return Decision("hold", limit, "Waiting before the next change.", evidence=numbers)
        if slow:
            if now - self.over_since < rules.sustained:
                return Decision("hold", limit, "Slower than the target, but not for long enough to act.", evidence=numbers)
            return self._lower(now, window, limit, sure, text, numbers)
        if easy and now - self.under_since >= rules.spare:
            return self._raise(now, window, limit, numbers)
        return Decision("hold", limit, "The target is met." if not easy else "The target is met with room to spare.",
                        evidence=numbers)

    def _lower(self, now, window, limit, sure, text, numbers):
        if limit == "frame-limit":
            return Decision("report", limit, f"{text} A lower picture quality would not raise the frame rate: raise or turn "
                            "off the limit.", evidence=numbers)
        if limit in ("heat", "background"):
            return Decision("report", limit, f"{text} That has to be solved first; picture settings stay.", evidence=numbers)
        if limit == "mixed" or (limit != "memory" and not sure and window.gpu_busy_pct is None):
            return Decision("hold", limit, f"{text} Nothing is changed on a guess.", evidence=numbers)
        if self.changes >= self.rules.most:
            return Decision("report", limit, "palkit has changed enough for one session.", evidence=numbers)
        wanted = HELPS[limit]
        for step in self.steps:
            if wanted in step.helps and step.id not in self.useless and self.level[step.id] < len(step.values) - 1:
                return self._change(now, step, +1, "lower", window, limit,
                                    f"{text} Frames take {window.median_ms:.0f} ms and may take {numbers['budget_ms']:.0f} ms.",
                                    numbers)
        return Decision("report", limit, f"{text} palkit has no setting left that helps with this and is within your quality "
                        "limit.", evidence=numbers)

    def _raise(self, now, window, limit, numbers):
        for name in reversed(self.order):
            step = next(s for s in self.steps if s.id == name)
            if self.level[name] and name not in self.locked:
                return self._change(now, step, -1, "raise", window, limit, "There has been room to spare for some minutes, so "
                                    "quality goes back up.", numbers)
        return Decision("hold", limit, "The target is met with room to spare.", evidence=numbers)

    def _change(self, now, step, by, kind, window, limit, why, numbers):
        before = self.level[step.id]
        self.level[step.id] = before + by
        if kind == "lower" and step.id not in self.order:
            self.order.append(step.id)
        self.trial = (step, before, window, kind)
        self.changed_at, self.over_since, self.under_since = now, None, None
        self.changes += 1
        return Decision(kind, limit, why, step.id, self._value(step), numbers)

    def _judge(self, now, window, limit, numbers):
        """Decide whether the last change stays."""
        step, before, old, kind = self.trial
        if now - self.changed_at < self.rules.settle + window.seconds:  # The window must lie fully after the change.
            return Decision("hold", limit, "Waiting to see what the last change did.", evidence=numbers)
        gain = 1 - window.median_ms / old.median_ms
        budget = budget_ms(self.target)
        self.trial = None
        numbers = {**numbers, "before_ms": round(old.median_ms, 1), "gain_pct": round(100 * gain, 1)}
        if kind == "raise":
            if window.median_ms > budget * self.rules.over:
                self.locked.add(step.id)
                return self._back(now, step, before, limit, "With it back up the target was missed again, so it stays lowered.",
                                  numbers)
            return Decision("keep", limit, "The target still holds with the better picture.", step.id, self._value(step), numbers)
        if gain < self.rules.benefit:
            self.useless.add(step.id)
            return self._back(now, step, before, limit, "It did not make frames clearly shorter, so it was put back.", numbers)
        return Decision("keep", limit, "Frames got shorter after it. The place you were in may also have changed.",
                        step.id, self._value(step), numbers)

    def _back(self, now, step, before, limit, why, numbers):
        self.level[step.id] = before
        self.changed_at, self.blocked_until = now, now + self.rules.cooldown
        return Decision("undo", limit, why, step.id, self._value(step), numbers)


# ---------------------------------------------------------------- between two sessions

def _text(settings, key):
    return str(next((v for k, v in (settings or {}).items() if str(k).lower() == key.lower()), "")).strip()


def _number(settings, key):
    try:
        value = float(_text(settings, key))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


GROUPS = (("sg.ShadowQuality", "shadows"), ("sg.EffectsQuality", "effects"), ("sg.PostProcessQuality", "post-processing"),
          ("sg.FoliageQuality", "grass and plants"), ("sg.ViewDistanceQuality", "view distance"))
LEVELS = ("Low", "Medium", "High", "Epic")


def in_game_steps(limit, need, target, priority, cost, game, nvidia=False):
    """Things only the game's own menu can do. `need` is the typical frame time divided by the budget."""
    steps = []

    def add(name, title, why, visual, done, weight):
        steps.append({"kind": "in-game", "id": name, "title": title, "why": why, "visual_cost": visual, "when": "menu",
                      "done": done, "cost": weight})

    known = bool(game)
    upscaler = "DLSS" if nvidia else "FSR"
    # On other chips the game's file names a DLSS mode too, but that does nothing there.
    modes = [_text(game, key).lower() for key in (("DLSSMode", "FSRMode") if nvidia else ("FSRMode",))]
    upscaling = next((mode for mode in modes if mode not in ("", "off", "none")), "off")
    if limit == "graphics" and need > 1.0 and cost >= 1:
        if known and upscaling == "off":
            level = "Quality" if need < 1.3 or cost < 2 else "Balanced"
            add("upscaling", f"Turn on {upscaler} and choose {level}",
                "The game then draws fewer pixels, which is the most direct help when the graphics chip is the limit.",
                "A slightly softer picture.", False, 1)
        elif not known:
            add("upscaling", f"If {upscaler} is off, turn it on", "It makes the game draw fewer pixels.",
                "A slightly softer picture.", None, 1)
        elif need > 1.1 and cost >= 2:
            size = "x".join(f"{v:.0f}" for v in (_number(game, "ResolutionSizeX"), _number(game, "ResolutionSizeY")) if v)
            add("resolution", "Lower the resolution one step" + (f" (it is {size})" if size else ""),
                "Upscaling is already on, so the resolution is the next most direct help.", "A visibly softer picture.", False, 2)
        if cost >= 2 and priority not in ("quality",):
            high = [(name, int(level)) for key, name in GROUPS if (level := _number(game, key)) is not None and level >= 2]
            if high:
                add("menu-quality", "Lower these one step: " + ", ".join(f"{n} (now {LEVELS[min(v, 3)]})" for n, v in high[:3]),
                    "The game's own levels change several things together that palkit does not touch one by one.",
                    "Depends on the level; the game shows it at once.", False, 2)
    if _text(game, "FSRFrameGenerationMode").lower() not in ("", "off", "none") and need * budget_ms(target) > 1000 / 60:
        add("frame-generation", "Turn off frame generation",
            "AMD does not recommend it under 60 real frames per second: controls feel late.", "None.", False, 0)
    frame_limit = _number(game, "FrameRateLimit")
    if limit == "frame-limit":
        if need > 1.02:
            add("raise-limit", f"Raise the frame limit to {target:g} or more, and turn V-Sync off for the next recording",
                "A limit holds the game below your target.", "Without V-Sync the picture can tear.", False, 0)
    elif known and priority in ("stable", "power") and need <= 1.0 and (not frame_limit or frame_limit > target + 1):
        add("set-limit", f"Set the frame limit to {target:g}",
            "The PC reaches this. Holding it there gives even frames" + (" and saves power." if priority == "power" else "."),
            "None.", False, 0)
    if (limit == "memory" or priority == "memory") and cost >= 1:
        level = _number(game, "sg.TextureQuality")
        if level is None or level >= 1:
            add("textures", "Lower the texture quality one step", "Textures take the most memory of all picture settings.",
                "Surfaces look less sharp.", None if level is None else False, 1)
    return steps


def plan_steps(limit, need, target, priority, floor, settings, game, nvidia=False):
    """What to try next, as (steps, explanations). `settings` must already be worth writing (profiles.fitting)."""
    cost = allowed_cost(priority, floor)
    if limit in ("not-gameplay", "unknown"):
        return [], ["There is no clear limit yet, so palkit proposes nothing."]
    if limit in ("heat", "background", "mod-conflict", "storage"):
        return [], ["Picture settings do not solve this. Follow the advice in the diagnosis first, then record again."]
    menu = in_game_steps(limit, need, target, priority, cost, game, nvidia)
    explain, wanted = [], set()
    if need > 1.0 and limit in HELPS:
        wanted.add(HELPS[limit])
    if need > 1.0 and limit == "mixed":
        wanted.update(("graphics", "processor"))
        explain.append("No single part is the limit, so settings that help either are proposed. Expect less from them.")
    if priority == "memory":
        wanted.add("memory")
    if priority == "stable":
        wanted.add("hitches")
    chosen = [s for s in settings if s.get("cost", 3) <= cost and wanted & set(s.get("helps", ()))]
    if limit == "processor" and need > 1.0:
        explain.append("The processor is the limit, so settings that only help the graphics chip are left out: they would cost "
                       "picture quality for nothing.")
    if need <= 1.0:
        explain.append("The last recording already met this target.")
    steps = menu + [{"kind": "setting", "id": s["id"], "title": s.get("title", s["id"]), "why": s["goal"],
                     "visual_cost": s["visual_cost"], "when": "launch", "done": False, "cost": s.get("cost", 3),
                     "cvar": s["cvar"], "value": s["value"]} for s in sorted(chosen, key=lambda s: s.get("cost", 3))]
    return steps, explain
