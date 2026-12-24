"""The user's tuning, step by step: a recording as the starting point, a plan, the change, a comparison, keep or undo.

Everything is worked out on this PC from its own recordings. palkit never claims a gain in advance: a plan says what
is tried and why, and only a comparison of recordings says whether it helped. The state lives in my-settings/tuning.json.
"""

import datetime
import json
import math

from . import hardware, history, profiles, regress, system, tuner

FORMAT = 1
MOST_RUNS = 8
OPEN = ("needs-baseline", "proposed", "applied")
# Which shipped profile the settings and their values come from. Priority and floor then leave out what costs too much.
SOURCE = {"quality": "balanced", "balanced": "performance", "stable": "performance", "maximum": "potato",
          "memory": "performance", "power": "performance"}


class TuneError(RuntimeError):
    """Tuning cannot go on. The text says what to do."""


# ---------------------------------------------------------------- what is there now

def _file():
    return profiles.USER / "tuning.json"


CLOSE = 1.02  # A frame time within 2% of the goal meets it. That is less than two recordings differ by themselves.
NUMBER, TEXT, SOME = (int, float), (str,), (str, type(None))
PLAN = {"id": TEXT, "state": TEXT, "steps": (list,), "baseline": (list,), "before": (dict,), "game": (dict,),
        "target_fps": NUMBER, "priority": TEXT, "limit": SOME, "applied_at": SOME, "sha": TEXT, "explain": (list,),
        "doubts": (list,)}
STEP = {"kind": TEXT, "id": TEXT, "title": TEXT, "cost": NUMBER}


def _has(data, shape):
    return isinstance(data, dict) and all(
        key in data and isinstance(data[key], kinds) and not isinstance(data[key], bool) for key, kinds in shape.items())


def _whole(plan):
    """Has a plan read from the disk everything that the code here relies on?"""
    return _has(plan, PLAN) and tuner.LOWEST <= plan["target_fps"] <= tuner.HIGHEST \
        and isinstance(plan.get("evaluation"), (dict, type(None))) \
        and all(_has(s, STEP) and (s["kind"] != "setting" or _has(s, {"cvar": TEXT, "value": NUMBER})) for s in plan["steps"]) \
        and all(_has(r, {"metrics": (dict,)}) and _has(r["metrics"], {"median_fps": NUMBER, "p95_ms": NUMBER})
                for r in plan["baseline"])


def _load():
    empty = {"format": FORMAT, "choice": None, "plan": None, "past": []}
    path = _file()
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        good = data["format"] == FORMAT and isinstance(data["past"], list) and isinstance(data["choice"], (dict, type(None))) \
            and (data["plan"] is None or _whole(data["plan"]))
        if not good:
            raise ValueError("format")
        return data
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise TuneError(f"{path} is damaged. Rename it to start tuning again. Settings that are applied stay undoable "
                        "with Restore") from error


def _save(data):
    profiles.USER.mkdir(exist_ok=True)
    profiles._replace(_file(), (json.dumps(data, indent=1) + "\n").encode("utf-8"))


def _folder():
    folder = system.config_dir()
    if folder is None:
        raise TuneError("Palworld was not found on this PC. Start the game once, then try again")
    return folder


def _ini():
    return _folder() / "Engine.ini"


def _game():
    """The picture settings chosen in the game's menu."""
    folder = system.config_dir()
    return system.game_settings(folder / "GameUserSettings.ini") if folder else {}


def _now_sha():
    """The same fingerprint of all settings that a recording holds."""
    folder = _folder()
    found = {"engine_ini_sha": system.ini_fingerprint(folder / "Engine.ini"), "game_settings": _game()}
    return history.context({"system": found}, {})["settings_sha"]


def _closed():
    if system.game_running():
        raise TuneError("Close Palworld first. It reads these settings only when it starts, and writes the file itself")


def _hardware():
    if system._hardware is None:
        try:
            system._hardware = system.hardware()
        except (OSError, ValueError):  # Shown as "not recognised"; nothing depends on it.
            return {}
    return system._hardware


def _applied():
    """{cvar: value} that palkit wrote and that is still in the file."""
    folder = system.config_dir()
    if folder is None:
        return {}
    return {cvar: value for cvar, (value, there) in profiles.status(folder / "Engine.ini").items()
            if there is not None and profiles._same(value, there)}


def _by_hand():
    """Names, in small letters, of values in Engine.ini that the user or another tool put there."""
    ini = _ini()
    ours = {cvar.lower() for cvar in profiles.status(ini)}
    return {name for name in profiles._values(ini) if name not in ours}


def usable(record):
    """True if a recording says something about the settings it began with: enough steady play, nothing changed in it."""
    metrics = record.get("metrics") or {}
    return (record.get("steady_s") or 0) >= 60 and bool(metrics.get("median_fps") and metrics.get("p95_ms")) \
        and record.get("limit") != "not-gameplay" and not (record.get("context") or {}).get("live_changes")


def _slim(record):
    return {key: value for key, value in record.items() if key != "blocks_ms"}


def _name_of(config, applied):
    """The profile that explains what is applied, "own mix" if none does."""
    if not applied:
        return ""
    best = ""
    for name in config["profiles"]:
        values = {item["cvar"]: item["value"] for item in profiles.resolve(config, name)}
        # A fitted profile leaves some lines out, so what is applied need only be a part of it.
        if all(cvar in values and profiles._same(value, str(values[cvar])) for cvar, value in applied.items()):
            if not best or len(values) < len(config["profiles"][best]["settings"]):
                best = name
    return best or "own mix"


# ---------------------------------------------------------------- what the screens show

def change(item):
    return {"id": item["id"], "title": item.get("title", item["id"]), "cvar": item["cvar"], "value": item["value"],
            "usual": item.get("server_value"), "goal": item["goal"], "visual_cost": item["visual_cost"], "risk": item["risk"],
            "evidence": item["evidence"], "when": "launch", "cost": item.get("cost", 3),
            "min": item.get("min", item["value"]), "max": item.get("max", item["value"])}


def profile(config, name, game=None):
    data = config["profiles"][name]
    use, skipped = profiles.fitting(profiles.resolve(config, name), game or {})
    return {"id": name, "title": data.get("title", name), "description": data["description"],
            "hardware": data.get("hardware", ""), "limitations": data.get("limitations", ""), "visual": data.get("visual", ""),
            "validation": data.get("validation", ""), "experimental": bool(data.get("experimental")),
            "custom": bool(data.get("custom")),
            "restore": "Choose Restore. Your Engine.ini then gets back exactly what it held before.",
            "changes": [change(item) for item in profiles.resolve(config, name)],
            "fits": [item["id"] for item in use],
            "skipped": [{"id": item["id"], "title": item.get("title", item["id"]), "why": why} for item, why in skipped]}


def overview():
    config, game = profiles.load_config(), _game()
    records = history.records()
    last = next((r for r in records if usable(r)), None)
    hw = hardware.describe(_hardware(), last)
    data, problem = None, ""
    try:
        data = _load()
    except TuneError as error:
        problem = str(error)
    applied = _applied()
    return {"hardware": hw,
            "profiles": [profile(config, name, game) for name in config["profiles"]],
            "settings": [change(item) for item in config["settings"]],
            "applied": {"profile": _name_of(config, applied), "settings": applied},
            "targets": list(tuner.TARGETS),
            "priorities": [{"id": key, "title": title, "cost": cost} for key, (title, cost) in tuner.PRIORITIES.items()],
            "choice": data and data["choice"],
            "recommended": {"target_fps": hw["target"]["fps"], "why": hw["target"]["why"], "measured": hw["target"]["measured"],
                            "profile": hw["profile"], "priority": "balanced"},
            "tuning": _shown(data["plan"], game) if data and data["plan"] else None,
            "problem": problem}


def _menu_done(step, before, now, target):
    """Has the user done a step in the game's menu? None if that cannot be read."""
    def number(settings, key):
        return tuner._number(settings, key)

    if not now:
        return None
    name = step["id"]
    if name == "upscaling":
        keys = ("FSRMode", "DLSSMode")
        return any(tuner._text(now, k).lower() not in ("", "off", "none") and tuner._text(now, k) != tuner._text(before, k)
                   for k in keys)
    if name == "resolution":
        sizes = [[number(s, k) for k in ("ResolutionSizeX", "ResolutionSizeY")] for s in (before, now)]
        return None if None in sizes[0] + sizes[1] else math.prod(sizes[1]) < math.prod(sizes[0])
    if name == "frame-generation":
        return tuner._text(now, "FSRFrameGenerationMode").lower() in ("", "off", "none")
    limit = number(now, "FrameRateLimit")
    if name == "raise-limit":
        return limit is not None and (limit <= 0 or limit >= target) and tuner._text(now, "bUseVSync").lower() != "true"
    if name == "set-limit":
        return limit is not None and 0 < limit <= target + 1
    keys = [key for key, _ in tuner.GROUPS] if name == "menu-quality" else ["sg.TextureQuality"]
    pairs = [(number(before, key), number(now, key)) for key in keys]
    return any(a is not None and b is not None and b < a for a, b in pairs)


def _shown(plan, game):
    """A plan as the screens see it: without the stored recordings, with menu steps checked against the game."""
    steps = []
    for step in plan["steps"]:
        step = dict(step)
        if step["kind"] == "in-game":
            step["done"] = _menu_done(step, plan["game"], game, plan["target_fps"])
        else:
            step["done"] = plan["state"] in ("applied", "kept")
        steps.append(step)
    shown = {k: v for k, v in plan.items() if k not in ("baseline", "before", "game", "sha")}
    return {**shown, "steps": steps, "baseline_runs": len(plan["baseline"]), "next": _next(plan, steps)}


def _next(plan, steps):
    state = plan["state"]
    if state == "needs-baseline":
        return "Choose 'Diagnose my game' and play normally until it stops by itself. Then ask for a plan again."
    if state == "proposed":
        if not steps:
            return "There is nothing to apply. Pick another goal or priority, or follow the advice above."
        return "Look through the steps, then choose Apply. Nothing has been changed yet."
    if state == "applied":
        left = [s["title"] for s in steps if s["kind"] == "in-game" and s["done"] is False]
        if left:
            return "In the game's own menu: " + "; ".join(left) + ". Then record again in the same place."
        found = plan.get("evaluation")
        if found and found["advice"] == "undo":
            return "Undo is recommended. You can also keep the changes if you prefer the game this way."
        if found and found["advice"] == "keep":
            return "Keep is recommended."
        return "Play the same place in the same way with 'Diagnose my game', then choose Compare."
    return "Finished."


def standing():
    """The plan as the screens see it, or None. Unlike overview() it does not look at the PC, which takes seconds."""
    plan = _load()["plan"]
    return _shown(plan, _game()) if plan else None


# ---------------------------------------------------------------- the steps

def propose(target_fps, priority="balanced", floor=None):
    """Make a plan from the recordings that fit the settings as they are now. Changes nothing in the game."""
    target = tuner.check_target(target_fps)
    if not target:
        raise ValueError("choose a frame rate to aim for")
    cost = tuner.allowed_cost(priority, floor)
    data = _load()
    if data["plan"] and data["plan"]["state"] == "applied":
        raise TuneError("A tuning is still open. Choose Keep or Undo first")
    config, game, sha = profiles.load_config(), _game(), _now_sha()
    records = [r for r in history.records() if usable(r)]
    baseline = [r for r in records if r.get("context", {}).get("settings_sha") == sha][:MOST_RUNS]
    plan = {"id": datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"), "state": "proposed", "target_fps": target,
            "budget_ms": round(tuner.budget_ms(target), 1), "priority": priority, "floor": floor, "limit": "unknown",
            "headline": "", "steps": [], "explain": [], "doubts": [], "evaluation": None, "applied_at": None,
            "baseline": [], "before": {}, "game": game, "sha": sha}
    if not baseline:
        plan["state"] = "needs-baseline"
        plan["headline"] = "palkit needs a recording of the game as it is set now."
        if records:
            plan["explain"].append("The settings changed since the last recording, so it no longer shows the starting point.")
        data.update(choice={"target_fps": target, "priority": priority, "floor": floor}, plan=plan)
        _save(data)
        return _shown(plan, game)
    # Only recordings that show the same as the newest one count together.
    same = [baseline[0]] + [r for r in baseline[1:] if r["limit"] == baseline[0]["limit"]
                            and r.get("scenario") == baseline[0].get("scenario") and not history.differences(baseline[0], r)]
    plan["baseline"] = [_slim(r) for r in same]
    limit, need = baseline[0]["limit"], _need(same, target)
    if need <= CLOSE:
        need = 1.0
    plan["limit"] = limit
    use, skipped, own = candidates(config, priority, game)
    plan["steps"], plan["explain"] = tuner.plan_steps(limit, need, target, priority, floor, use, game,
                                                       hardware.is_nvidia(_hardware()))
    if own:
        plan["explain"].append("Left alone, because you set them in Engine.ini yourself: " + ", ".join(i["title"] for i in own) + ".")
    if skipped and limit == "graphics" and need > 1:
        plan["explain"].append(f"{len(skipped)} settings are left out because the game's own menu is already at least that low.")
    median = _median(same, "median_fps")
    plan["headline"] = f"The last {'recording' if len(same) == 1 else str(len(same)) + ' recordings'} ran at about " \
                       f"{median:.0f} FPS. " + ("That already meets the target." if need <= 1 else
                                                f"The target needs frames {100 * (1 - 1 / need):.0f}% shorter.")
    if need > 1.6:
        plan["doubts"].append("That is a large step. Settings alone may well not reach it. A lower target is easier to hold.")
    if baseline[0].get("confidence") == "low":
        plan["doubts"].append("The recording does not show clearly what the limit is, so the plan may miss it.")
    if len(same) == 1:
        plan["doubts"].append("There is one recording to compare with. More of the same place make the answer more reliable.")
    if not cost:
        plan["explain"].append("The quality limit allows no visible loss, so only settings without one are used.")
    data.update(choice={"target_fps": target, "priority": priority, "floor": floor}, plan=plan)
    _save(data)
    return _shown(plan, game)


def candidates(config, priority, game):
    """(settings worth trying, [(setting, why not)], settings the user chose in Engine.ini). None is applied already."""
    applied, by_hand = _applied(), _by_hand()
    found = {item["id"]: item for item in profiles.resolve(config, "vanilla-plus")}
    found.update({item["id"]: item for item in profiles.resolve(config, SOURCE[priority])})
    own = [i for i in found.values() if i["cvar"].lower() in by_hand]
    free = [i for i in found.values() if i not in own
            and not (i["cvar"] in applied and not _cheaper(i, applied[i["cvar"]]))]
    return *profiles.fitting(free, game), own


def _median(records, metric):
    values = sorted(r["metrics"][metric] for r in records)
    return values[len(values) // 2]


def _need(records, target):
    """How far the slower typical frames are over the budget. 1.0 meets it. P95 may lie a little above."""
    budget = tuner.budget_ms(target)
    return max(1000 / _median(records, "median_fps") / budget, _median(records, "p95_ms") / budget / 1.25)


def _cheaper(item, than):
    """Is the setting's value cheaper than one that is already applied?"""
    values = item.get("preset", {}).get("values", [0])
    return item["value"] < float(than) if values[-1] >= values[0] else item["value"] > float(than)


def _open(plan_id=None, states=("applied",)):
    data = _load()
    plan = data["plan"]
    if not plan or plan["state"] not in states or (plan_id is not None and plan["id"] != plan_id):
        raise TuneError("That plan is no longer open. Ask for a new one")
    return data, plan


def apply_plan(plan_id):
    data, plan = _open(plan_id, ("proposed",))
    if not plan["steps"]:
        raise TuneError("This plan has no steps to apply")
    _closed()
    if _now_sha() != plan["sha"]:
        raise TuneError("The game's settings changed since the plan was made. Ask for a new plan")
    config = profiles.load_config()
    by_id = {item["id"]: item for item in config["settings"]}
    items = [{**by_id[s["id"]], "value": profiles._in_range(by_id[s["id"]], s["value"])}
             for s in plan["steps"] if s["kind"] == "setting" and s["id"] in by_id]
    ini = _ini()
    plan["before"] = _applied()
    plan["state"], plan["applied_at"] = "applied", _time()
    # The plan is saved first: if palkit is cut off in between, Undo still knows what was there.
    _save(data)
    try:
        profiles.apply(ini, items)
    except (OSError, ValueError, RuntimeError):
        plan["state"], plan["applied_at"] = "proposed", None
        _save(data)
        raise
    return _shown(plan, _game())


def _time():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _since(plan):
    """Recordings made after the plan was applied, with the settings as they are now.

    Those of the same situation on the same PC and game version are preferred. If there are none, regress.compare
    says why the others cannot be compared.
    """
    sha = _now_sha()
    found = [r for r in history.records() if usable(r) and str(r.get("when") or "") > plan["applied_at"]
             and r.get("context", {}).get("settings_sha") == sha]
    return ([r for r in found if not regress.unlike(plan["baseline"][:1], [r])] or found)[:MOST_RUNS]


def _none_yet(plan):
    """Why there is nothing to compare with: no recording at all, or only ones that do not count."""
    made = [r for r in history.records() if str(r.get("when") or "") > plan["applied_at"]]
    if any((r.get("context") or {}).get("live_changes") for r in made):
        return "palkit changed settings while you played the last recording, so it does not show this plan alone. Record " \
               "again without 'Change settings while playing', then compare."
    if made:
        return "The recordings made since do not count: too little steady play, or the settings changed again. Record " \
               "one more, then compare."
    return "There is no recording yet with the settings as they are now. Record one, then compare."


def evaluate():
    """Compare the recordings made since with the starting point. Saves and returns an evaluation."""
    data, plan = _open()
    game = _game()
    made = [s["id"] for s in _shown(plan, game)["steps"] if s["done"]]
    after = _since(plan)
    found = regress.compare(plan["baseline"], after, made)
    if not after:
        found["doubts"] = [_none_yet(plan)]
    applied = _applied()
    gone = [s["title"] for s in plan["steps"] if s["kind"] == "setting"
            and not (s["cvar"] in applied and profiles._same(applied[s["cvar"]], str(s["value"])))]
    if gone:
        found.update(verdict="cannot-tell", sure="none", advice="repeat")
        found["doubts"].insert(0, "No longer in Engine.ini as planned: " + "; ".join(gone) + ". So the recordings do not show "
                               "this plan. Choose Undo to end it, then ask for a new one.")
    left = [s["title"] for s in _shown(plan, game)["steps"] if s["kind"] == "in-game" and s["done"] is False]
    if left:
        found["doubts"].insert(0, "Not done yet in the game's menu: " + "; ".join(left) + ".")
    if after:
        found["target_met"] = _need(after, plan["target_fps"]) <= CLOSE
    if found["verdict"] == "worse" and len(made) > 1:
        found["suspects"] = _suspects(plan, made)
        found["doubts"].append("Several things changed together, so this does not show which one did it. To find out, undo, "
                               "then try half of the steps.")
    plan["evaluation"] = found
    _save(data)
    return found


def _suspects(plan, made):
    """What to look at first when things got worse: the changes with least reason to help the limit that was found."""
    wanted = tuner.HELPS.get(plan["limit"])
    by_id = {item["id"]: item for item in profiles.load_config()["settings"]}
    steps = [s for s in plan["steps"] if s["id"] in made]
    steps.sort(key=lambda s: (wanted in by_id.get(s["id"], {}).get("helps", ()), s["cost"]))
    return [s["title"] for s in steps[:3]]


def _finish(data, plan, state):
    plan["state"], plan["ended_at"] = state, _time()
    short = {k: plan[k] for k in ("id", "state", "target_fps", "priority", "limit", "applied_at", "ended_at")}
    short["steps"] = [s["id"] for s in plan["steps"]]
    short["verdict"] = (plan.get("evaluation") or {}).get("verdict")
    data["past"] = [short, *data["past"]][:20]
    _save(data)


def keep(title=""):
    """End the tuning and leave the changes in place. They are also saved as the user's own profile."""
    data, plan = _open()
    values = {s["id"]: s["value"] for s in plan["steps"] if s["kind"] == "setting"}
    name = profiles.save_custom(title or f"Tuned for {plan['target_fps']:g} FPS", values) if values else None
    _finish(data, plan, "kept")
    return {"state": "kept", "profile": name}


def undo():
    """Put Engine.ini back to how it was before the tuning, and say what to put back in the game's menu."""
    data, plan = _open()
    _closed()
    ini, before = _ini(), plan["before"]
    ours = [s["cvar"] for s in plan["steps"] if s["kind"] == "setting"]
    applied = profiles.status(ini)
    kept = profiles.remove(ini, [c for c in ours if c not in before and c in applied])
    again = [{"cvar": c, "value": before[c]} for c in ours if c in before and c in applied]
    hand = [i["cvar"] for i in again if applied[i["cvar"]][1] is None or not profiles._same(*applied[i["cvar"]])]
    profiles.apply(ini, [i for i in again if i["cvar"] not in hand])
    game = _game()
    menu = [_was(s, plan["game"]) for s in _shown(plan, game)["steps"] if s["kind"] == "in-game" and s["done"]]
    _finish(data, plan, "undone")
    return {"state": "undone", "kept": kept + hand, "menu": menu}


def _was(step, before):
    keys = {"upscaling": ("FSRMode", "DLSSMode"), "resolution": ("ResolutionSizeX", "ResolutionSizeY"),
            "raise-limit": ("FrameRateLimit", "bUseVSync"), "set-limit": ("FrameRateLimit",),
            "frame-generation": ("FSRFrameGenerationMode",), "textures": ("sg.TextureQuality",),
            "menu-quality": tuple(key for key, _ in tuner.GROUPS)}[step["id"]]
    return "In the game's menu, before: " + ", ".join(f"{k} {tuner._text(before, k) or 'not known'}" for k in keys)


# ---------------------------------------------------------------- profiles

def _no_open_tuning():
    try:
        plan = _load()["plan"]
    except TuneError:
        return
    if plan and plan["state"] == "applied":
        raise TuneError("A tuning is still open. Choose Keep or Undo first")


def apply_profile(name, skip=()):
    """Replace what palkit applied with a profile. Lines the game's menu already covers are left out."""
    _no_open_tuning()
    config = profiles.load_config()
    chosen = profiles.resolve(config, name)
    unknown = sorted(set(skip) - {item["id"] for item in chosen})
    if unknown:
        raise ValueError(f"not in this profile: {', '.join(unknown)}")
    _closed()
    ini, by_hand = _ini(), _by_hand()
    mine = [i for i in chosen if i["cvar"].lower() in by_hand]
    use, skipped = profiles.fitting([i for i in chosen if i["id"] not in skip and i not in mine], _game())
    skipped += [(item, "you set it in Engine.ini yourself") for item in mine if item["id"] not in skip]
    kept = profiles.remove(ini)
    # What was changed by hand since palkit wrote it is now the user's own line. It stays.
    use, late = [i for i in use if i["cvar"] not in kept], [i for i in use if i["cvar"] in kept]
    skipped += [(item, "you changed it by hand") for item in late]
    profiles.apply(ini, use)
    return {"profile": config.get("aliases", {}).get(name, name), "applied": [i["id"] for i in use], "kept": kept,
            "skipped": [{"id": i["id"], "title": i.get("title", i["id"]), "why": why} for i, why in skipped]}


def restore():
    """Take out everything palkit wrote into Engine.ini. An open tuning ends with it."""
    _closed()
    kept = profiles.remove(_ini())
    end_open()
    return {"kept": kept}


def end_open():
    """Close an open tuning after its settings were taken out in another way."""
    try:
        data = _load()
    except TuneError:
        return
    if data["plan"] and data["plan"]["state"] == "applied":
        _finish(data, data["plan"], "undone")


def save_custom(name, title, values):
    return profiles.save_custom(title, values, name or None)


delete_custom = profiles.delete_custom
export_custom = profiles.export_custom
import_custom = profiles.import_custom
