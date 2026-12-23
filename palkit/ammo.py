"""Judge an ammo test: two copies of one world, taken before and after firing."""

import io
import zipfile
import zlib
from pathlib import Path

from . import savefile

# v1.1.1 marks these guns with an endless magazine (read from the Windows server build), in every quality (_2 to _5).
# Whether each one takes carried ammo is not known, so they prove nothing about the bug.
NO_MAGAZINE = ("overheatrifle", "beamlauncher", "octaviarevolver", "octaviashotgun", "yakushimagun001", "laserminingtool")


class _Copy:
    """A folder or zip holding before/ and after/ (or one plain world folder)."""

    def __init__(self, path):
        self.files = {}
        path = Path(path)
        if path.is_file() and path.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(path) as archive:
                    for name in archive.namelist():
                        if name.lower().endswith((".sav", ".txt")):
                            # Windows PowerShell 5.1 writes backslashes into zip names.
                            self.files[name.replace("\\", "/")] = archive.read(name)
            except (zipfile.BadZipFile, zlib.error, EOFError) as error:
                raise savefile.SaveError(f"{path} is damaged or not finished. Ask for it again") from error
        elif path.is_dir():
            for file in path.rglob("*"):
                if file.suffix.lower() in (".sav", ".txt") and "backup" not in file.relative_to(path).parts:
                    self.files[file.relative_to(path).as_posix()] = file.read_bytes()
        else:
            raise savefile.SaveError(f"{path} is not a folder or a .zip file")

    def world(self, part):
        """Read one snapshot. `part` is "before", "after" or "" for a plain world folder."""
        chosen = {n: d for n, d in self.files.items() if not part or part in n.lower().split("/")[:-1]}
        levels = [n for n in chosen if n.lower().split("/")[-1] == "level.sav"]
        if len(levels) != 1:
            raise savefile.SaveError(f"expected one Level.sav{' in ' + part if part else ''}, found {len(levels)}")
        world = savefile.read_world(savefile.decompress(chosen[levels[0]]))
        players = {}
        for name in sorted(n for n in chosen if "players" in n.lower().split("/") and n.lower().endswith(".sav")):
            if "_dps" not in name.lower():
                file = name.lower().rsplit("/", 1)[-1]
                players[file] = savefile.read_player_containers(savefile.decompress(chosen[name]))
        return world, players


def _together(players):
    return {container: place for containers in players.values() for container, place in containers.items()}


def _active(worlds):
    """Players whose weapons or ammo changed between the two copies."""
    names = sorted(set().union(*(players for _, players in worlds)))
    return [name for name in names if len({repr(savefile.summarize(world, players[name])) if players.get(name) else ""
                                           for world, players in worlds}) > 1]


def _rounds(summary):
    return sum(w["loaded"] for w in summary["weapons"] if w["loaded"] > 0), sum(summary["ammo"].values())


def inspect(path):
    """Describe one world copy, for `palkit ammo-check` without a before/after pair."""
    world, players = _Copy(path).world("")
    return {"summary": savefile.summarize(world, _together(players)), "problems": savefile.find_problems(world)}


def judge(path, shots):
    """Compare before/ and after/. Returns a dict with a plain-language verdict."""
    copy = _Copy(path)
    states = {}
    worlds = [copy.world(part) for part in ("before", "after")]
    active = _active(worlds)
    for part, (world, players) in zip(("before", "after"), worlds):
        containers = _together({name: players.get(name, {}) for name in active} if active else players)
        problems = savefile.find_problems(world)
        states[part] = {"summary": savefile.summarize(world, containers), "problems": problems,
                        "his": [p for p in problems if p["container"] in containers]}
    before, after = states["before"]["summary"], states["after"]["summary"]
    loaded = [_rounds(s)[0] for s in (before, after)]
    carried = [_rounds(s)[1] for s in (before, after)]
    used = sum((loaded[0], carried[0])) - sum((loaded[1], carried[1]))
    earlier = {w["id"]: w for w in before["weapons"]}
    changes = [(w["item"], earlier[w["id"]]["loaded"], w["loaded"]) for w in after["weapons"] if w["id"] in earlier]
    # Firing wears a weapon down, which shows that the shots reached the save.
    worn = sorted({w["item"] for w in after["weapons"]
                   if w["id"] in earlier and w["durability"] < earlier[w["id"]]["durability"]})
    if not all(players for _, players in worlds):
        verdict = ("UNCLEAR: there is no player file in this copy, so the ammo of the whole world was counted, chests and "
                   "all. Copy the complete world folder.")
    elif len(active) > 1:
        verdict = (f"UNCLEAR: the weapons or ammo of {len(active)} players changed, so nobody can say who fired. "
                   "Repeat the test alone in the world.")
    elif used == shots:
        verdict = (f"NORMAL IN THE SAVE: {shots} rounds were used, as expected. If the number on screen did not move, "
                   "it is only a display problem.")
    elif used == 0 and not worn:
        verdict = ("UNCLEAR: no ammo was used, but no weapon shows wear either. The shots were not saved, or this gun's "
                   "record is never updated. Repeat the test and return to the title screen before quitting.")
    elif used == 0 and all(item.lower().startswith(NO_MAGAZINE) for item in worn):
        verdict = (f"UNCLEAR: {', '.join(worn)} has an endless magazine by design, so this may be normal. "
                   "Repeat the test with an ordinary gun, such as a handgun or an assault rifle.")
    elif used == 0:
        verdict = (f"BUG CONFIRMED IN THE SAVE: {shots} shots used no ammo at all. This is not a display problem.")
    elif 0 < used < shots:
        verdict = (f"PARTLY WRONG: only {used} of {shots} rounds were used. "
                   + ("The magazine changed but the carried ammo did not, so the reload looks free."
                      if carried[0] == carried[1] else "Check that exactly the requested shots were fired."))
    else:
        verdict = (f"UNCLEAR: the total changed by {-used:+d}, not -{shots}. Ammo was probably picked up, crafted, "
                   "stored or dropped, or another number of shots was fired. Repeat the test.")
    return {"verdict": verdict, "players": len(worlds[1][1]), "loaded": loaded, "carried": carried, "weapons": changes, "worn": worn, "broken": states["after"]["his"],
            "ammo": {k: (before["ammo"].get(k, 0), after["ammo"].get(k, 0))
                     for k in sorted(set(before["ammo"]) | set(after["ammo"]))},
            "problems": states["after"]["problems"],
            "notes": next((d.decode("utf-8-sig", "replace") for n, d in copy.files.items()
                           if n.lower().endswith("answers.txt")), "")}


def to_text(result):
    out = io.StringIO()
    print(result["verdict"], "\n", file=out)
    if result["players"] > 1:
        print(f"This world has {result['players']} players. The numbers below are for whoever used or gained ammo. If that "
              "was not the person testing, the result means nothing.\n", file=out)
    print(f"Rounds in weapons: {result['loaded'][0]} -> {result['loaded'][1]}", file=out)
    print(f"Rounds carried:    {result['carried'][0]} -> {result['carried'][1]}", file=out)
    for item, (first, last) in result["ammo"].items():
        print(f"  {item}: {first} -> {last}", file=out)
    for item, first, last in result["weapons"]:
        print(f"  {item}: loaded {first} -> {last}", file=out)
    print(f"Weapons that show wear: {', '.join(result['worn']) or 'none'} (the gun he fired should be here)", file=out)
    if result["broken"]:
        print("\nDAMAGED RECORDS on items he carries (a likely cause if one is the gun with the bug):", file=out)
        for problem in result["broken"]:
            print(f"  {problem['item']}: {problem['text']}", file=out)
        print("Try a newly crafted weapon of the same type. Keep the old one until this is settled.", file=out)
    elif result["problems"]:
        print(f"\n{len(result['problems'])} odd item record(s) elsewhere in the world, none on items he carries.", file=out)
    else:
        print("\nEvery item record in this world fits together, so a damaged record is unlikely to be the cause.", file=out)
    if result["notes"]:
        print("\nHis answers:\n" + result["notes"].strip(), file=out)
    return out.getvalue()
