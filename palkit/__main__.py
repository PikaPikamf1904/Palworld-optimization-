"""Command line entry point: python -m palkit <command>."""

import argparse
import contextlib
import errno
import getpass
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

try:
    from . import (
        TESTED_GAME_VERSION,
        __version__,
        ammo,
        analysis,
        backup,
        bundle,
        captures,
        checks,
        crashes,
        diagnose,
        facts,
        live,
        modules,
        profiles,
        recorder,
        report,
        session,
        system,
        ui,
    )
    from . import commands as tuning
    from . import menu as screens
except (ImportError, SyntaxError, AttributeError) as error:
    sys.exit(f"Error: this copy of palkit is incomplete or damaged. Extract the whole package again. ({error})")


ADVICE = {
    errno.ENOSPC: ".\nThe disk is full. Free some space, then try again",
    errno.EACCES: ".\nThis account may not use that file or folder. Check its permissions, and that no other program has it open",
}


def ini_path(args):
    if getattr(args, "ini", None):
        return Path(args.ini)
    folder = system.config_dir()
    if folder is None:
        raise profiles.ProfileError("Palworld was not found; pass --ini PATH")
    return folder / "Engine.ini"


def require_closed():
    if system.game_running():
        raise profiles.ProfileError("close Palworld first; it reads and rewrites Engine.ini")


def say_leftovers(ini):
    """Tell the user about palkit values that no record covers."""
    left = profiles.unrecorded(ini, profiles.load_config()["settings"])
    if left:
        print(f"{len(left)} line(s) in {ini} have palkit's value, but there is no record that palkit wrote them: "
              f"{', '.join(left)}.\nIf you did not add them yourself, delete those lines.")
    for copy in sorted(ini.parent.glob(profiles.BACKUP_NAME + "*")):
        print(f"{copy} is an older copy of the file, from before palkit changed it. Delete it if all is well.")


def undo(ini, cvars=None):
    if not profiles.status(ini):
        print("Nothing to undo: no palkit settings are on record.")
    else:
        kept = profiles.remove(ini, cvars)
        if cvars is None:
            tuning.autotune.end_open()
        print("Undone." if not kept else f"Undone, except values you changed by hand: {', '.join(kept)}")
    say_leftovers(ini)


def cmd_info(args):
    print(json.dumps(system.describe(), indent=2))


def cmd_list(args):
    config = profiles.load_config()
    for name, profile in config["profiles"].items():
        print(f"\n{name}: {profile['description']}")
        for item in profiles.resolve(config, name):
            print(f"  {item['id']:<22} {item['cvar']}={item['value']}\n"
                  f"  {'':<22} visual cost: {item['visual_cost']}")
    print(f"\nSettings were checked against {TESTED_GAME_VERSION}. None has a measured FPS result yet.")


def cmd_apply(args):
    require_closed()
    config = profiles.load_config()
    chosen = profiles.resolve(config, args.name)
    known = {item["id"] for item in chosen}
    if set(args.skip) - known:
        raise profiles.ProfileError(f"not in {args.name}: {sorted(set(args.skip) - known)}")
    chosen = [item for item in chosen if item["id"] not in args.skip]
    ini = ini_path(args)
    chosen, skipped = session.fitted(chosen, ini)
    for line in session.skipped_lines(skipped):
        print(line)
    if skipped and not chosen:
        print("Nothing was changed: the game is already set this low.")
        return
    profiles.apply(ini, chosen)
    print(f"Applied {len(chosen)} setting(s) to {ini}. Undo with: palkit remove")


def cmd_remove(args):
    require_closed()
    ini = ini_path(args)
    cvars = [item["cvar"] for item in profiles.resolve(profiles.load_config(), args.name)] if args.name else None
    undo(ini, cvars)


def cmd_status(args):
    found = profiles.status(ini_path(args))
    for cvar, (wanted, current) in found.items():
        state = "ok" if current is not None and profiles._same(wanted, current) else f"CHANGED (file has {current})"
        print(f"{cvar}={wanted}  {state}")
    if not found:
        print("No palkit settings are applied.")
        say_leftovers(ini_path(args))


def cmd_verify(args):
    text = system.decode_ini(Path(args.log).read_bytes())
    results = profiles.verify(ini_path(args), text)
    for cvar, (wanted, live, matches) in results.items():
        print(f"{'ok     ' if matches else 'IGNORED'} {cvar}: wanted {wanted}, live {live}")
    if not results:
        raise profiles.ProfileError("no palkit settings are applied, so there is nothing to verify")
    if any(float(wanted) == 0 for wanted, _, _ in results.values()):
        print("Note: a setting that does not exist also reads as 0, so 'ok' is weaker for settings wanted at 0.")
    if not all(matches for _, _, matches in results.values()):
        raise profiles.ProfileError("some settings did not take effect; do not benchmark them")


def cmd_record(args):
    if system.IS_WINDOWS:
        folder = recorder.record_windows(args.scenario, args.arm, args.seconds, args.delay, args.warmup)
    else:
        log = recorder.newest_mangohud_log()
        if log is None:
            raise recorder.RecordError("no MangoHud log found; run 'palkit steamos' first")
        recorder.check_mangohud_log(log, args.seconds)
        folder = recorder.import_log(log, args.scenario, args.arm, args.warmup)
        print(f"Newest log: {log.name}, finished {time.strftime('%d %b %H:%M', time.localtime(log.stat().st_mtime))}")
    print(f"Saved {folder}")


def cmd_import(args):
    print(f"Saved {recorder.import_log(args.file, args.scenario, args.arm, args.warmup)}")


def cmd_steamos(args):
    options = recorder.write_mangohud_config(args.seconds, args.autostart)
    print(f"In Steam: Palworld > Properties > Launch options, paste:\n\n{options}\n")
    if args.autostart:
        print(f"Logging starts {args.autostart} s after launch and lasts {args.seconds} s.")
    else:
        print("Press Left Shift + F2 in game to start logging.")


def cmd_session(args):
    if not args.no_check:
        stoppers = [result for result in checks.run() if result[1] == checks.FAIL]
        if stoppers:
            raise session.SessionError("fix this first:\n" + checks.to_text(stoppers))
    if args.restart:
        session.Session.set_aside(args.scenario)
    if args.resume:
        current = session.Session.load(args.scenario)
    else:
        ini = ini_path(args)
        if profiles.status(ini):
            raise profiles.ProfileError("palkit settings are already applied; run 'palkit remove' first")
        if args.quick:
            if args.arms:
                raise session.SessionError("--quick records only the game as it is. Leave out --arms")
            args.arms, args.runs, args.laps = "vanilla", 1, 1
        if not args.arms:
            raise session.SessionError("--arms is needed, for example --arms vanilla,balanced")
        current = session.Session.create(args.scenario, args.arms.split(","), args.runs, args.seconds, args.laps,
                                         args.seed, ini, warmup=not args.quick)
    session.run(current, not args.no_launch, args.key, not args.no_backup)
    write_report(current.folder, "vanilla")


def cmd_check(args):
    results = checks.run()
    print(checks.to_text(results))
    if any(state == checks.FAIL for _, state, _ in results):
        raise RuntimeError("fix the lines marked FAIL before benchmarking")


def cmd_bundle(args):
    if args.list:
        found = bundle.manifest()
        for f in found["files"]:
            print(f"{f['name']}  {f['kb']} KB  {f['what']}")
        print("\n".join(["", *found["never"], "Nothing was written."]))
        return
    print(f"Saved {bundle.create(args.output)}\nIt has no saves. Your account and PC name, Steam ids, mail and network addresses "
          "and names in folder paths were removed. Look inside before posting it.")


def cmd_backup(args):
    if args.verify:
        folder = backup.newest(Path(args.to) if args.to else None)
        if folder is None:
            raise backup.BackupError("there is no backup yet")
        damaged = backup.verify(folder)
        if damaged:
            raise backup.BackupError(f"{len(damaged)} file(s) in {folder} are missing or changed")
        print(f"{folder} is complete.")
        return
    folder, new = backup.backup(target=args.to)
    print(f"{'Copied and verified' if new else 'Nothing changed since'} {folder}")


def all_modules_off(game=None):
    """Turn every palkit module off. Returns what is known about the installation, or None."""
    try:
        where = modules.target(game)
    except modules.ModuleError:
        print("Palworld was not found, so there were no modules to turn off.")
        return None
    turned = modules.turn_off(where)
    print(f"Turned off: {', '.join(turned)}." if turned else "No palkit module was on.")
    return where


def cmd_restore(args):
    all_modules_off(args.game)
    if args.ini or system.config_dir():
        require_closed()
        undo(ini_path(args))
    else:
        print("Palworld was not found, so there was no settings file to clean.")


def cmd_uninstall(args):
    require_closed()
    if args.ini or system.config_dir():
        undo(ini_path(args))
    else:
        print("Palworld was not found, so there was no settings file to clean.")
    where = all_modules_off(args.game)
    if where and modules.read_record(where["folder"]):
        kept = modules.uninstall(where)
        print("Removed palkit's mod files from the game." if not kept else
              f"Removed palkit's mod files. These stayed in {where['folder']}, because palkit did not write them "
              f"or they changed since: {', '.join(kept)}")
    game = where["game"] if where and "game" in where else facts.game_dir()
    for record in facts.set_aside_list(Path(game)) if game else []:
        print(f"Still set aside: {record['title']}. To put it back: palkit put-back {record['record']}")
    recorder.MANGOHUD_CONF.unlink(missing_ok=True)
    if not system.IS_WINDOWS:
        print("In Steam, clear Palworld's launch options.")
    if backup.newest():
        print(f"Your save copies are in {backup.BACKUPS}. Move them out if you want to keep them.")
    print(f"Now delete this folder: {recorder.ROOT}")


def module_list(data, where, problem=None):
    lines = []
    state = modules.state(where, data) if where else None
    if state:
        word = "installed" if state["installed"] else "partly installed; install again" if state["partly"] else "not installed"
        lines.append(f"PalkitRuntime mod: {word}.")
    else:
        lines.append(f"{problem}.")
    for module in data["modules"]:
        found = state["modules"][module["id"]] if state else {"on": False, "options": {}}
        lines.append(f"\n  {module['id']}  [{'ON' if found['on'] else 'off'}]"
                     f"{'  experimental' if module['experimental'] else ''}\n    {module['title']}: {module['description']}\n"
                     f"    Risk: {module['risk']}")
        if found["options"]:
            lines.append("    Options: " + ", ".join(f"{k}={v}" for k, v in found["options"].items()))
    if where:
        blockers = modules.install_blockers(where) + modules.warnings(where)
        lines += [""] + [f"Note: {text}" for text in blockers]
    return "\n".join(lines)


def cmd_modules(args):
    data = modules.catalog()
    if args.action == "list":
        try:
            print(module_list(data, modules.target(args.game)))
        except modules.ModuleError as error:
            print(module_list(data, None, str(error)))
        return
    where = modules.target(args.game)
    if args.action == "off":
        turned = modules.turn_off(where, args.names or None)
        print(f"Turned off: {', '.join(turned)}." if turned else "Nothing was on.")
        return
    if args.names and args.action != "on":
        raise modules.ModuleError(f"'modules {args.action}' takes no names")
    if args.action == "uninstall":
        kept = modules.uninstall(where)
        print("Removed." if not kept else f"Removed, except files palkit did not write or that changed: {', '.join(kept)}")
        return
    if args.action == "install":
        folder = modules.install(where)
        print(f"Installed to {folder}. Every module starts off.\n" + "\n".join(modules.warnings(where)))
        return
    if len(args.names) != 1:
        raise modules.ModuleError("name one module: palkit modules on NAME")
    name = args.names[0]
    module = next((m for m in data["modules"] if m["id"] == name), None)
    options = {}
    for pair in args.option:
        key, equals, value = pair.partition("=")
        if not equals:
            raise modules.ModuleError(f"write an option as name=value, not '{pair}'")
        options[key] = value
    accept = args.yes
    if module and module["experimental"] and not accept:
        blockers = modules.module_blockers(where, data, module)
        if blockers:
            raise modules.ModuleError(" ".join(blockers))
        print("\n".join([f"'{name}' is experimental.", f"Risk: {module['risk']}", *modules.warnings(where)]))
        if not (sys.stdin and sys.stdin.isatty()):
            raise modules.ModuleError("add --yes to turn an experimental module on")
        accept = input("Type yes to turn it on: ").strip().lower() == "yes"
        if not accept:
            raise modules.ModuleError("not confirmed, so nothing was changed")
    modules.turn_on(where, name, options, accept)
    print(f"'{name}' is on. It takes effect when the game starts (or within 10 s if the game loaded the mod already).\n"
          "To undo everything: palkit restore")


def diagnose_words(args):
    """The diagnose command as typed, for starting it again in an administrator window."""
    words = ["diagnose", "--mode", args.mode, "--key", args.key]
    if args.minutes:
        words += ["--minutes", str(args.minutes)]
    if args.collect is not None:
        words += ["--collect", args.collect]
    if args.ticket:
        words += ["--ticket", args.ticket]
    if args.watch:
        words += ["--watch", args.watch] + (["--fps", str(args.fps)] if args.fps is not None else [])
    words += [flag for flag, on in (("--no-launch", args.no_launch), ("--html", args.html)) if on]
    return words


def cmd_diagnose(args):
    collectors = None if args.collect is None else [w for w in args.collect.split(",") if w]
    mode = "custom" if args.mode == "custom" else args.mode
    diagnose.plan(mode, args.minutes, collectors)  # Say what is wrong with the choice before asking for anything.
    if args.ticket and not re.fullmatch(r"[A-Za-z0-9-]{1,64}", args.ticket):
        raise diagnose.DiagnoseError("a ticket is letters, digits and '-'")
    watcher = live.observer(args.watch, args.fps) if args.watch else None
    if watcher and watcher.note:
        print(f"{watcher.note} palkit recommends instead.")
    if not checks.may_capture():
        print("Recording frames needs administrator rights. Windows asks now; the diagnosis goes on in the new window.")
        if ui.run_as_admin(recorder.ROOT / "Start-Here.cmd", ui.batch_words(["menu", "--diagnose"] if args.from_menu else diagnose_words(args))):
            sys.exit(0)
    with system.only_one():  # Not around the lines above: the new window needs the lock.
        diagnose.run(args.minutes, not args.no_launch, args.key, args.html, mode=mode, collectors=collectors,
                     ticket=args.ticket, observer=watcher)


def results_folder(name):
    path = Path(name)
    return path if path.is_dir() else recorder.RESULTS / name


def cmd_analyze(args):
    folder = results_folder(args.folder) if args.folder else next(iter(analysis.recordings()), None)
    if folder is None:
        raise captures.CaptureError("there is no diagnosis yet. Run: palkit diagnose")
    result = analysis.write(folder, args.stutter_ms, args.html)
    print(analysis.summary_text(result))
    print(f"\nSaved {analysis.locate(folder) / ('report.html' if args.html else 'report.txt')}")


def cmd_results(args):
    if not args.open:
        lines = [f"{folder.name}: {text}" for folder, text in diagnose.history()]
        print("\n".join(lines) if lines else "No diagnosis yet. Run: palkit diagnose")
        return
    folder = results_folder(args.open)
    if folder.name.startswith("diagnose-") and not (folder / ("report.html" if args.html else "report.txt")).is_file():
        analysis.write(folder, html=args.html)
    page = next((folder / n for n in ("report.txt", "report.md") if (folder / n).is_file()), None)
    if page is None:
        raise captures.CaptureError(f"there is no report in {folder}")
    print(page.read_text(encoding="utf-8", errors="replace").strip())
    if args.html and (folder / "report.html").is_file():
        page = folder / "report.html"
        diagnose.open_file(page)
    print(f"\nThis report: {page}")


def cmd_troubleshoot(args):
    print("Checks\n" + checks.to_text(checks.run()))
    game = facts.game_dir()
    if game:
        program = facts.game_program(game)
        print(f"\n{analysis.program_line({'game_program': program})}")
        inventory = facts.inventory(game)
        print(f"\nMod loader: {inventory['loader']}")
        for item in inventory["loader_files"]:
            print(f"  {item['name']}  changed {item['changed']}  version {item['version'] or 'unknown'}")
        print("\nHow far each one gets:\n" + facts.states_text(facts.states(game)))
        others = facts.other_mods(inventory)
        print(f"Other mods: {', '.join(others) if others else 'none found'}")
        log = inventory["ue4ss_log"]
        if log:
            print(f"UE4SS.log, last written {log['written']}: started {', '.join(log['started']) or 'no mods'}; "
                  f"{log['error_lines']} error lines")
        if inventory["loader"] != "none":
            print("Delete nothing yet. If you did not install a mod loader: first run palkit bundle and send the zip. "
                  "Then close the game, run palkit set-aside to move the loader out of the way, and test again. "
                  "palkit put-back undoes this.")
    else:
        print("\nPalworld was not found, so its mods were not looked at.")
    print("\nCrashes and unexpected stops\n" + crashes.to_text(crashes.analyse(game=game)))
    ini = ini_path(args) if args.ini or system.config_dir() else None
    print(f"\nSettings palkit applied: {len(profiles.status(ini)) if ini else 'unknown'}")
    for name in session.unfinished():
        print(f"Unfinished test: palkit session --resume {name}")
    for folder, text in diagnose.history()[:5]:
        print(f"Diagnosis {folder.name}: {text}")
    print("\nIf something is wrong after using palkit: palkit restore undoes its settings and turns its modules off. "
          "Steam's 'Verify integrity of game files' repairs game files.")


def game_folder(args):
    game = Path(args.game) if args.game else facts.game_dir()
    if game is None or not game.is_dir():
        raise ValueError("Palworld was not found. Give its folder with --game")
    return game


def cmd_mods(args):
    print(facts.states_text(facts.states(game_folder(args))))


def cmd_set_aside(args):
    game = game_folder(args)
    offered = facts.can_set_aside(game)
    if not args.name:
        for item in offered:
            print(f"  {item['id']}\n    {item['title']}: {item['what']}\n    Files: {', '.join(item['paths'])}")
        print("Name one: palkit set-aside NAME. Nothing is deleted; palkit put-back undoes it." if offered else
              "There is no third-party loader or mod that could be set aside.")
        for record in facts.set_aside_list(game):
            print(f"Set aside now: {record['title']} (palkit put-back {record['record']})")
        return
    chosen = next((item for item in offered if item["id"] == args.name), None)
    if chosen is None:
        raise ValueError(f"there is nothing called '{args.name}'. Run: palkit set-aside")
    if not args.yes:
        print(f"{chosen['title']}: these would be moved to the folder '{facts.ASIDE}' inside the game:\n  " +
              "\n  ".join(chosen["paths"]))
        if not (sys.stdin and sys.stdin.isatty()) or input("Type yes to move them: ").strip().lower() != "yes":
            raise ValueError("not confirmed, so nothing was moved")
    record = facts.set_aside(game, args.name)
    print(f"Moved {len(record['moved'])} item(s). Nothing was deleted. To undo: palkit put-back {record['record']}")


def cmd_put_back(args):
    game = game_folder(args)
    waiting = facts.set_aside_list(game)
    names = [args.record] if args.record else [record["record"] for record in waiting]
    if not names:
        print("Nothing is set aside.")
    for name in names:
        left = facts.put_back(game, name)
        print(f"Put back: {name}." if not left else f"Not everything of {name} went back:\n  " + "\n  ".join(left))


def cmd_problem(args):
    game = Path(args.game) if args.game else facts.game_dir()
    print("Infinite ammo and not being able to jump: this collects evidence and says which test to do next.\n"
          "It changes nothing. The cause is not known yet.\n")
    evidence = checks.collect_problem(game, system.config_dir())
    answers = dict(pair.partition("=")[::2] for pair in args.answer)
    interactive = not args.answer and sys.stdin and sys.stdin.isatty()
    for name, title, steps, choices in checks.TESTS if interactive else ():
        keys = [key for key in choices if key]
        print(f"\n{title}\n  {steps}")
        for number, key in enumerate(keys, 1):
            print(f"  {number}. {choices[key]}")
        choice = input("Number, or Enter if you have not tried this: ").strip()
        if choice.isdecimal() and 0 < int(choice) <= len(keys):
            answers[name] = keys[int(choice) - 1]
    folder = checks.save_problem(answers, evidence, recorder.RESULTS)
    print("\n" + (folder / "evidence.md").read_text(encoding="utf-8", errors="replace"))
    target = bundle.create(recorder.ROOT / f"palkit-bundle-{folder.name}.zip", only=folder)
    print(f"Saved {folder}\nTo send it to someone, send this one file: {target}")


def cmd_crashes(args):
    print(crashes.to_text(crashes.analyse(game=Path(args.game) if args.game else None)))


def admin_ready():
    watcher = live.observer(args.watch, args.fps) if args.watch else None
    if watcher and watcher.note:
        print(f"{watcher.note} palkit recommends instead.")
    if not checks.may_capture():
        print("Recording frames needs administrator rights. Windows will ask, then choose this again in the new window.")
        if ui.run_as_admin(recorder.ROOT / "Start-Here.cmd"):
            sys.exit(0)
        return False
    return True


def menu():
    """The menu of numbered choices in the terminal."""
    return screens.Menu(main, admin_ready).show()


def start():
    """No command, for example a double click: the menu. Nothing here starts a browser or a web server."""
    return menu()


def cmd_menu(args):
    if args.diagnose:  # The administrator window that the menu's first choice opened.
        main(["diagnose"])
    menu()


def cmd_window(args):
    from . import webui  # Only here: its web server would slow down every other command.
    problem = webui.usable()
    if problem:
        raise ValueError(f"the window cannot be shown: {problem}. Use: palkit menu")
    if not webui.serve():
        raise ValueError("no browser window appeared. Use: palkit menu")


def write_report(folder, baseline):
    result = report.compare(folder, baseline)
    text = report.to_markdown(result)
    (Path(folder) / "report.md").write_text(text, encoding="utf-8")
    (Path(folder) / "report.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(text)
    print(f"Saved {Path(folder) / 'report.md'}")


def cmd_compare(args):
    folder = Path(args.folder)
    write_report(folder if folder.is_dir() else recorder.RESULTS / args.folder, args.baseline)


def cmd_server(args):
    password = os.environ.get("PALKIT_ADMIN_PASSWORD") or getpass.getpass("Server admin password: ")
    count = recorder.sample_server(args.url, password, args.seconds, args.output)
    print(f"{count} samples saved to {args.output}")
    print(json.dumps(captures.read_server(args.output), indent=2))


def cmd_ammo_check(args):
    path = Path(args.path)
    if path.is_dir() and not (path / "before").is_dir():
        found = ammo.inspect(path)
        print(json.dumps(found["summary"], indent=2))
        for problem in found["problems"]:
            print(f"PROBLEM  {problem['item']}: {problem['text']}")
        if not found["problems"]:
            print("Every item record is intact.")
        return
    print(ammo.to_text(ammo.judge(path, args.shots)))


def build_parser():
    parser = argparse.ArgumentParser(prog="palkit", description="Palworld diagnosis, benchmark and settings kit")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")

    def add(name, function, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(function=function)
        return command

    def positive(text):
        value = int(text)
        if value <= 0:
            raise argparse.ArgumentTypeError("must be above 0")
        return value

    add("window", cmd_window, "the same jobs on pages in your browser. Optional; nothing else opens it")
    add("menu", cmd_menu, "the menu of numbered choices, which a plain start shows too").add_argument(
        "--diagnose", action="store_true", help=argparse.SUPPRESS)
    add("info", cmd_info, "show hardware and game details")
    add("list", cmd_list, "list profiles, settings and their visual cost")
    for name, function, text in (("apply", cmd_apply, "apply a profile or one setting"),
                                 ("remove", cmd_remove, "undo everything, or one profile or setting"),
                                 ("status", cmd_status, "show applied settings"),
                                 ("verify", cmd_verify, "check live values in a UE4SS.log written by PalkitProbe")):
        command = add(name, function, text)
        command.add_argument("--ini", help="path to Engine.ini, if it is not found automatically")
        if name == "apply":
            command.add_argument("name")
            command.add_argument("--skip", nargs="*", default=[], metavar="SETTING")
        if name == "verify":
            command.add_argument("log")
        if name == "remove":
            command.add_argument("name", nargs="?")
    guided = add("session", cmd_session, "guided benchmark of several arms")
    guided.add_argument("scenario", help="any name, for example travel")
    guided.add_argument("--arms", help="comma-separated, e.g. vanilla,balanced")
    guided.add_argument("--quick", action="store_true", help="one launch, one recording: shows what to test first")
    guided.add_argument("--runs", type=positive, default=5, help="game launches per arm (default 5)")
    guided.add_argument("--laps", type=positive, default=2, help="recordings per launch (default 2)")
    guided.add_argument("--seconds", type=positive, default=60, help="length of one recording (default 60)")
    guided.add_argument("--key", default="F9", help="start key on Windows (default F9)")
    guided.add_argument("--resume", action="store_true", help="continue an interrupted session")
    guided.add_argument("--restart", action="store_true", help="set old results aside and begin again")
    guided.add_argument("--no-launch", action="store_true", help="start the game yourself")
    guided.add_argument("--no-check", action="store_true", help="skip the PC check")
    guided.add_argument("--no-backup", action="store_true", help="do not copy the saves first")
    guided.add_argument("--seed", type=int, default=1)
    guided.add_argument("--ini")
    add("check", cmd_check, "look for anything that would spoil a benchmark")
    packed = add("bundle", cmd_bundle, "pack results into one zip that is safe to send")
    packed.add_argument("--output")
    packed.add_argument("--list", action="store_true", help="only show what would be in it")
    for name, function, text in (("uninstall", cmd_uninstall, "undo everything outside this folder"),
                                 ("restore", cmd_restore, "undo palkit's settings and turn its modules off")):
        command = add(name, function, text)
        command.add_argument("--ini")
        command.add_argument("--game", help="Palworld's folder, if it is not found automatically")
    mods = add("modules", cmd_modules, "install, list and switch the experimental runtime modules")
    mods.add_argument("action", nargs="?", default="list", choices=["list", "install", "uninstall", "on", "off"])
    mods.add_argument("names", nargs="*")
    mods.add_argument("--option", action="append", default=[], metavar="NAME=VALUE")
    mods.add_argument("--yes", action="store_true", help="accept that a module is experimental")
    mods.add_argument("--game")
    one = add("diagnose", cmd_diagnose, "record while you play and say what slows the game")
    one.add_argument("--mode", default="standard", choices=[*diagnose.MODES, "custom"],
                     help="quick (3 min), standard (5 min, default), detailed (20 min) or custom")
    one.add_argument("--minutes", type=positive, help="stop after this much play, instead of the mode's length")
    one.add_argument("--collect", metavar="LIST", help="what to record besides frames, comma-separated: " +
                     ", ".join(diagnose.COLLECTORS))
    one.add_argument("--watch", choices=("observe", "recommend", "adapt"),
                     help="watch the limit while you play. adapt changes settings only where that was tested")
    one.add_argument("--fps", type=float, help="for --watch: the frame rate to aim for (default: your last goal)")
    one.add_argument("--ticket", default="", help=argparse.SUPPRESS)
    one.add_argument("--no-launch", action="store_true", help="start the game yourself")
    one.add_argument("--html", action="store_true", help="also write the report as a page with charts, report.html")
    one.add_argument("--from-menu", action="store_true", help=argparse.SUPPRESS)
    one.add_argument("--key", default="F9", help="stop key on Windows (default F9)")
    again = add("analyze", cmd_analyze, "read a recording again")
    again.add_argument("folder", nargs="?")
    again.add_argument("--stutter-ms", type=positive, help="count a frame this long as a hitch (default: from the "
                       "usual frame, at least 50)")
    again.add_argument("--html", action="store_true", help="also write report.html, with charts")
    shown = add("results", cmd_results, "list earlier diagnoses, or show one")
    shown.add_argument("--open", metavar="NAME")
    shown.add_argument("--html", action="store_true", help="also show it as a page with charts, in your browser")
    add("crashes", cmd_crashes, "read crash reports and logs, group repeats and say what to try").add_argument(
        "--game", help="Palworld's folder, if it is not found automatically")
    add("mods", cmd_mods, "show every mod loader and mod, and how far each gets").add_argument("--game")
    aside = add("set-aside", cmd_set_aside, "move a mod loader or mod out of the way, without deleting it")
    aside.add_argument("name", nargs="?")
    aside.add_argument("--yes", action="store_true", help="do not ask before moving")
    aside.add_argument("--game")
    back = add("put-back", cmd_put_back, "undo set-aside")
    back.add_argument("record", nargs="?", help="what to put back (everything without it)")
    back.add_argument("--game")
    problem = add("problem", cmd_problem, "collect evidence on infinite ammo and not being able to jump")
    problem.add_argument("--answer", action="append", default=[], metavar="TEST=CHOICE",
                         help="a test you did, instead of being asked")
    problem.add_argument("--game")
    add("troubleshoot", cmd_troubleshoot, "show mods, crashes and what to try").add_argument("--ini")
    saves = add("backup-saves", cmd_backup, "copy your saves and verify the copy")
    saves.add_argument("--to", help="folder for the copies")
    saves.add_argument("--verify", action="store_true", help="only check the newest copy")
    record = add("record", cmd_record, "save one run (on SteamOS: the newest MangoHud log)")
    imported = add("import", cmd_import, "add an existing PresentMon or MangoHud CSV")
    imported.add_argument("file")
    for command in (record, imported):
        command.add_argument("scenario")
        command.add_argument("arm")
        command.add_argument("--warmup", action="store_true", help="keep the run but leave it out of reports")
    record.add_argument("--seconds", type=positive, default=60)
    record.add_argument("--delay", type=positive, default=5)
    steamos = add("steamos", cmd_steamos, "write the MangoHud config and show launch options")
    steamos.add_argument("--seconds", type=positive, default=60)
    steamos.add_argument("--autostart", type=positive, help="start logging this many seconds after launch")
    compare = add("compare", cmd_compare, "write a report for a scenario")
    compare.add_argument("folder", help="scenario name or results folder")
    compare.add_argument("--baseline", default="vanilla")
    ammo_check = add("ammo-check", cmd_ammo_check, "judge the .zip made by Test-PalAmmo, or a COPY of a world folder")
    ammo_check.add_argument("path")
    ammo_check.add_argument("--shots", type=positive, default=10)
    tuning.add_to(add)
    server = add("server", cmd_server, "sample a dedicated server through its REST API")
    server.add_argument("--url", default="http://127.0.0.1:8212")
    server.add_argument("--seconds", type=positive, default=60)
    server.add_argument("--output", default="server.csv")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command is None:
            return start()
        changes_settings = args.function in (cmd_apply, cmd_remove, cmd_restore, cmd_uninstall, cmd_modules, cmd_session,
                                             tuning.cmd_tune, tuning.cmd_saves,
                                             cmd_set_aside, cmd_put_back)
        if args.command == "modules" and args.action == "off":
            changes_settings = False  # Off must work at any time, also while a recording holds the lock.
        with system.only_one() if changes_settings else contextlib.nullcontext():
            args.function(args)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.", file=sys.stderr)
        return 130
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"Error: {error}{ADVICE.get(getattr(error, 'errno', None), '')}", file=sys.stderr)
        return 1
    except AttributeError as error:
        if not str(error).startswith("module 'palkit."):
            raise
        print(f"Error: this copy of palkit is incomplete or damaged. Extract the whole package again. ({error})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    ui.stop_like_ctrl_c()
    sys.exit(main())
