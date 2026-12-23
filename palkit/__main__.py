"""Command line entry point: python -m palkit <command>."""

import argparse
import getpass
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from . import TESTED_GAME_VERSION, ammo, captures, profiles, recorder, report, system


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
    profiles.apply(ini, chosen)
    print(f"Applied {len(chosen)} setting(s) to {ini}. Undo with: palkit remove")


def cmd_remove(args):
    require_closed()
    ini = ini_path(args)
    cvars = [item["cvar"] for item in profiles.resolve(profiles.load_config(), args.name)] if args.name else None
    kept = profiles.remove(ini, cvars)
    print("Removed." if not kept else f"Removed, but kept values you changed by hand: {', '.join(kept)}")


def cmd_status(args):
    found = profiles.status(ini_path(args))
    for cvar, (wanted, current) in found.items():
        state = "ok" if current is not None and profiles._same(wanted, current) else f"CHANGED (file has {current})"
        print(f"{cvar}={wanted}  {state}")
    if not found:
        print("No palkit settings are applied.")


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
        folder = recorder.import_log(log, args.scenario, args.arm, args.warmup)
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


def session_order(arms, runs, seed):
    """Every arm once per round, in shuffled order, so drift hits all arms equally."""
    generator = random.Random(seed)
    order = []
    for _ in range(runs):
        block = list(arms)
        generator.shuffle(block)
        order += block
    return order


def record_once(args, arm, warmup, load_seconds):
    if system.IS_WINDOWS:
        recorder.record_windows(args.scenario, arm, args.seconds, args.delay, warmup, load_seconds)
        return
    stamp = time.time()
    input(f"Press Left Shift + F2 in game, play the route for {args.seconds} s, then press Enter.")
    log = recorder.newest_mangohud_log(stamp)
    if log is None:
        raise recorder.RecordError("no new MangoHud log appeared")
    seconds = sum(captures.read_frames(log)["frames"]) / 1000
    if seconds < 0.9 * args.seconds:
        raise recorder.RecordError(f"the log covers only {seconds:.0f} of {args.seconds} seconds")
    recorder.import_log(log, args.scenario, arm, warmup, load_seconds)


def cmd_session(args):
    config = profiles.load_config()
    arms = args.arms.split(",")
    if "vanilla" not in arms or len(set(arms)) != len(arms):
        raise profiles.ProfileError("--arms must include vanilla and have no repeats")
    for arm in arms:
        if arm not in ("vanilla", "framework"):
            profiles.resolve(config, arm)
    if system.IS_WINDOWS:
        recorder.find_presentmon()
    ini = ini_path(args)
    if profiles.status(ini):
        raise profiles.ProfileError("palkit settings are already applied; run 'palkit remove' first")
    order = [(arms[0], True)] + [(arm, False) for arm in session_order(arms, args.runs, args.seed)]
    print(f"{len(order)} runs, about {len(order) * (args.seconds + 240) // 60} minutes. Ctrl+C stops safely.")
    try:
        for number, (arm, warmup) in enumerate(order, 1):
            input(f"\n[{number}/{len(order)}] Close Palworld, then press Enter.")
            while system.game_running():
                input("Palworld is still running. Close it, then press Enter.")
            profiles.remove(ini)
            if arm not in ("vanilla", "framework"):
                profiles.apply(ini, profiles.resolve(config, arm))
            if "framework" in arms:
                print("Mod framework must be " + ("INSTALLED" if arm == "framework" else "REMOVED") + " for this run.")
            print(f"Run: {arm}{' (warm-up, not counted)' if warmup else ''}")
            input("Start Palworld. Press Enter at the moment you open the world.")
            began = time.monotonic()
            input("Press Enter as soon as you can move.")
            load_seconds = round(time.monotonic() - began, 1)
            input(f"Go to the start of '{args.scenario}', then press Enter.")
            while True:
                try:
                    record_once(args, arm, warmup, load_seconds)
                    break
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                    print(f"This run was not saved: {error}")
                    input("Return to the start of the route and press Enter to retry, or Ctrl+C to stop.")
    finally:
        # An open game rewrites Engine.ini on exit, so removing now could be undone.
        if system.game_running():
            print("\nClose Palworld, then run 'palkit remove' to finish cleaning up.")
        else:
            profiles.remove(ini)
    write_report(recorder.RESULTS / args.scenario, "vanilla")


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
    parser = argparse.ArgumentParser(prog="palkit", description="Palworld benchmark and settings kit")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, function, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(function=function)
        return command

    def positive(text):
        value = int(text)
        if value <= 0:
            raise argparse.ArgumentTypeError("must be above 0")
        return value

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
    session = add("session", cmd_session, "guided benchmark of several arms")
    session.add_argument("scenario")
    session.add_argument("--arms", required=True, help="comma-separated, e.g. vanilla,low-end")
    session.add_argument("--runs", type=positive, default=5)
    session.add_argument("--seconds", type=positive, default=120)
    session.add_argument("--delay", type=positive, default=5)
    session.add_argument("--seed", type=int, default=1)
    session.add_argument("--ini")
    record = add("record", cmd_record, "save one run (on SteamOS: the newest MangoHud log)")
    imported = add("import", cmd_import, "add an existing PresentMon or MangoHud CSV")
    imported.add_argument("file")
    for command in (record, imported):
        command.add_argument("scenario")
        command.add_argument("arm")
        command.add_argument("--warmup", action="store_true", help="keep the run but leave it out of reports")
    record.add_argument("--seconds", type=positive, default=120)
    record.add_argument("--delay", type=positive, default=5)
    steamos = add("steamos", cmd_steamos, "write the MangoHud config and show launch options")
    steamos.add_argument("--seconds", type=positive, default=120)
    steamos.add_argument("--autostart", type=positive, help="start logging this many seconds after launch")
    compare = add("compare", cmd_compare, "write a report for a scenario")
    compare.add_argument("folder", help="scenario name or results folder")
    compare.add_argument("--baseline", default="vanilla")
    ammo_check = add("ammo-check", cmd_ammo_check, "judge the .zip made by Test-PalAmmo, or a COPY of a world folder")
    ammo_check.add_argument("path")
    ammo_check.add_argument("--shots", type=positive, default=10)
    server = add("server", cmd_server, "sample a dedicated server through its REST API")
    server.add_argument("--url", default="http://127.0.0.1:8212")
    server.add_argument("--seconds", type=positive, default=60)
    server.add_argument("--output", default="server.csv")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.function(args)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.", file=sys.stderr)
        return 130
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
