"""The commands 'tune' and 'saves': AutoTune, own profiles and save backups in the terminal."""

import sys
from pathlib import Path

from . import autotune, backup, profiles, tuner

ACTIONS = ("show", "plan", "apply", "compare", "keep", "undo", "export", "import", "delete")


def add_to(add):
    """Add the commands of this file to the command line. `add` is build_parser's own helper."""
    tune = add("tune", cmd_tune, "AutoTune: plan, apply, compare, keep or undo, from your own recordings")
    tune.add_argument("action", nargs="?", default="show", choices=ACTIONS,
                      help="show (default) says where things stand; export, import and delete are for own profiles")
    tune.add_argument("name", nargs="?", help="for export and delete: the profile; for import: the file")
    tune.add_argument("--fps", type=float, help="for plan: the frame rate to aim for")
    tune.add_argument("--priority", choices=list(tuner.PRIORITIES), help="for plan (default: balanced)")
    tune.add_argument("--quality-limit", type=int, choices=(0, 1, 2, 3), dest="floor",
                      help="for plan: how much picture may be lost, 0 (nothing) to 3 (very visible)")
    tune.add_argument("--to", help="for export: the file to write (default: print it)")
    saves = add("saves", cmd_saves, "list, label, check, restore or tidy up the backups of your saves")
    saves.add_argument("action", nargs="?", default="list", choices=("list", "backup", "label", "check", "restore", "delete", "tidy"))
    saves.add_argument("name", nargs="?", help="which backup, as the list shows it")
    saves.add_argument("--label", default="", help="a note, for example 'before the raid'. A labelled backup is never tidied up")
    saves.add_argument("--keep", type=int, default=backup.KEEP, help=f"for tidy: how many to keep (default {backup.KEEP})")
    saves.add_argument("--yes", action="store_true", help="do not ask before restore, delete and tidy")


def cmd_tune(args):
    ACTION[args.action](args)


def _need_name(args, what):
    if not args.name:
        raise profiles.ProfileError(f"say which {what}")
    return args.name


def say_plan(plan):
    print(f"Goal: {plan['target_fps']:g} FPS, at most {plan['budget_ms']} ms a frame. "
          f"Priority: {tuner.PRIORITIES[plan['priority']][0]}.\n{plan['headline']}")
    for number, step in enumerate(plan["steps"], 1):
        where = "in the game's menu" if step["kind"] == "in-game" else "palkit does this"
        done = {True: " [done]", False: "", None: " [cannot be checked]"}[step["done"]]
        print(f"\n {number}. {step['title']} ({where}){done}\n    Why: {step['why']}\n    What you lose: {step['visual_cost']}")
    if plan["steps"]:
        print()
    for text in plan["explain"] + plan["doubts"]:
        print(f"- {text}")
    print(f"\nNext: {plan['next']}")


def _show(args):
    found = autotune.overview()
    hw = found["hardware"]
    print(f"{hw['what']}{': ' + hw['gpu'] if hw['gpu'] else ''}")
    for note in hw["notes"]:
        print(f"- {note}")
    print(f"Suggested goal: {hw['target']['fps']} FPS. {hw['target']['why']}")
    applied = found["applied"]
    print(f"Applied now: {applied['profile'] + ' (' + str(len(applied['settings'])) + ' settings)' if applied['settings'] else 'nothing'}")
    if found["problem"]:
        print(found["problem"])
    if found["tuning"]:
        print(f"\nTuning ({found['tuning']['state']})")
        say_plan(found["tuning"])
    else:
        print("\nMake a plan with: palkit tune plan --fps " + str(hw["target"]["fps"]))


def _plan(args):
    found = autotune.overview()
    fps = args.fps if args.fps is not None else (found["choice"] or found["recommended"])["target_fps"]
    say_plan(autotune.propose(fps, args.priority or "balanced", args.floor))


def _apply(args):
    tuning = autotune.overview()["tuning"]
    if not tuning or tuning["state"] != "proposed":
        raise autotune.TuneError("There is no plan to apply. Make one with: palkit tune plan")
    say_plan(autotune.apply_plan(tuning["id"]))


def say_comparison(found):
    words = {"better": "Better", "worse": "Worse", "no-difference": "No real difference", "cannot-tell": "Cannot tell"}
    sure = {"tested": "tested", "suggested": "a hint, not a proof", "none": "not enough to go on"}
    print(f"{words[found['verdict']]} ({sure[found['sure']]}). Recordings: {found['runs'][0]} before, {found['runs'][1]} after.")
    for row in found["rows"]:
        change = "" if row["change_pct"] is None else f" ({row['change_pct']:+.1f}%)"
        print(f"  {row['label']:<32} {row['before']:>8g} -> {row['after']:>8g}{change}")
    if found.get("suspects"):
        print("Look at these first: " + ", ".join(found["suspects"]))
    for text in found["doubts"]:
        print(f"- {text}")
    print({"keep": "Advice: keep it (palkit tune keep).", "undo": "Advice: undo it (palkit tune undo).",
           "repeat": "Advice: record again in the same place, then compare."}[found["advice"]])


def _compare(args):
    say_comparison(autotune.evaluate())


def _keep(args):
    name = autotune.keep()["profile"]
    print("Kept." + (f" The settings are also saved as your own profile {name}." if name else "")
          + " Undo later with: palkit restore")


def _undo(args):
    found = autotune.undo()
    print("Undone." if not found["kept"] else f"Undone, except values you changed by hand: {', '.join(found['kept'])}")
    for text in found["menu"]:
        print(f"- {text}")


def _export(args):
    text = autotune.export_custom(_need_name(args, "profile to export"))
    if not args.to:
        sys.stdout.write(text)
        return
    path = Path(args.to)
    if path.exists():
        raise profiles.ProfileError(f"{path} exists already. Pick another name")
    path.write_text(text, encoding="utf-8")
    print(f"Written: {path}")


def _import(args):
    path = Path(_need_name(args, "file to import"))
    if path.stat().st_size > 100_000:
        raise profiles.ProfileError(f"{path} is too big to be a palkit profile")
    print(f"Saved as {autotune.import_custom(path.read_text(encoding='utf-8-sig'))}. Nothing is applied yet.")


def _delete(args):
    autotune.delete_custom(_need_name(args, "profile to delete"))
    print("Deleted. Settings that are applied stay until you restore.")


ACTION = {"show": _show, "plan": _plan, "apply": _apply, "compare": _compare, "keep": _keep, "undo": _undo,
          "export": _export, "import": _import, "delete": _delete}


# ---------------------------------------------------------------- saves

def cmd_saves(args):
    SAVES[args.action](args)


def _agreed(args, question):
    if args.yes:
        return True
    try:
        return input(f"{question} Type yes to go on: ").strip().lower() == "yes"
    except EOFError:
        return False


def _saves_list(args):
    found = backup.everything()
    for entry in found:
        text = f"{entry['files']} files, {entry['worlds']} world(s)" + (f", {entry['mb']} MB" if entry["mb"] is not None else "")
        print(f"{entry['name']}  {entry['when']}  {text if entry['complete'] else 'NOT FINISHED, do not rely on it'}"
              + (f"  [{entry['label']}]" if entry["label"] else ""))
    if not found:
        print("There is no backup yet. Make one with: palkit saves backup")
    left = None
    try:
        left = backup.leftovers()
    except (backup.BackupError, OSError):
        pass  # No game on this PC: the backups can still be listed.
    if left and left["missing"]:
        print("The game's save folder is missing." + (f" An earlier one is there as {left['set_aside'][-1]}." if left["set_aside"] else ""))
    if left and left["unfinished"]:
        print(f"A restore was cut short and left {', '.join(left['unfinished'])} next to your saves. It is only a copy.")


def _saves_backup(args):
    folder, new = backup.backup(label=args.label)
    print(f"{'Copied and verified' if new else 'Nothing changed since'} {folder}")


def _chosen(args):
    if args.name:
        return backup._pick(args.name, None)
    folder = backup.newest()
    if folder is None:
        raise backup.BackupError("there is no backup yet")
    return folder


def _saves_label(args):
    backup.relabel(_chosen(args), args.label)
    print("Labelled." if args.label else "Label removed.")


def _saves_check(args):
    folder = _chosen(args)
    damaged = backup.verify(folder)
    if damaged:
        raise backup.BackupError(f"{len(damaged)} file(s) in {folder} are missing or changed")
    print(f"{folder} is complete.")


def _saves_restore(args):
    name = _need_name(args, "backup to restore (palkit saves shows them)")
    if not _agreed(args, f"This puts the saves of {name} in place of the ones you have now. Yours are renamed, not deleted."):
        print("Nothing was changed.")
        return
    found = backup.restore(name, confirmed=True)
    print(f"Restored {found['restored']}.")
    for text in found["notes"]:
        print(f"- {text}")


def _remove(args, names):
    if not names:
        print("There is nothing to remove.")
    elif not _agreed(args, f"This deletes {len(names)} backup(s): {', '.join(names)}."):
        print("Nothing was deleted.")
    else:
        left = backup.delete(names)
        print(f"Deleted {len(names) - len(left)}.")
        for name, why in left.items():
            print(f"{name} stays: {why}")


def _saves_delete(args):
    _remove(args, [_need_name(args, "backup to delete")])


def _saves_tidy(args):
    _remove(args, backup.old(args.keep))


SAVES = {"list": _saves_list, "backup": _saves_backup, "label": _saves_label, "check": _saves_check,
         "restore": _saves_restore, "delete": _saves_delete, "tidy": _saves_tidy}
