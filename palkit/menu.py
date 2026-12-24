"""One description of the menu, shown by whichever front end dialogs.py picks.

An item's action is a command (a list of words for palkit), or a function that gets the menu and returns
a screen, a command or None.
"""

import collections
import contextlib
import io
import sys
import time

from . import autotune, backup, dialogs, facts, modules, profiles, recorder, session, tuner

Item = collections.namedtuple("Item", "label note action")
Screen = collections.namedtuple("Screen", "title text items")
SCENARIOS = (("travel", "Fly or run the same route"), ("small-base", "Stand in a small base"),
             ("large-base", "Stand in your biggest base"))
SHOWN_RESULTS = 8
SHOWN = 30  # Lines of a command's output repeated in a window.


def top():
    """The first screen. Its numbers never change; the way out is the one after the last."""
    return Screen("Palworld optimization kit", "", [
        Item("Diagnose my game", "Play 5 minutes; it starts, stops and reports by itself", ["diagnose", "--from-menu"]),
        Item("Optimize my game", "A plan for a steady frame rate: try, compare, keep or undo", optimize),
        Item("Check PC", "Anything on this PC that slows the game or spoils a test", ["check"]),
        Item("Check mod conflicts", "Mod loaders, mods, and moving one out of the way", mods),
        Item("Manage optimization modules", "Experimental, all off by default", module_screen),
        Item("View results", "Earlier diagnoses, crashes, unfinished tests", results),
        Item("Export diagnostics", "One zip to send to someone, without private details", ["bundle"]),
        Item("Restore original settings", "Undo palkit's changes; also save copies and uninstall", restore_screen),
    ])


def optimize(menu):
    plan = autotune.standing()
    state = plan["state"] if plan else ""
    items = []
    if state == "applied":
        text = f"A plan for {plan['target_fps']:g} FPS is in use. {plan['next']}"
        items = [Item("Compare", "Your recordings before and after", ["tune", "compare"]),
                 Item("Keep the changes", "", ["tune", "keep"]), Item("Undo the changes", "", ["tune", "undo"]),
                 Item("Show the plan again", "", ["tune", "show"])]
    else:
        text = "Nothing changes before you choose Apply. No setting has a measured FPS result yet."
        if state == "proposed":
            text = plan["next"]
            if plan["steps"]:
                text = f"A plan for {plan['target_fps']:g} FPS is ready. {text}"
                items.append(Item("Apply the plan", "Close Palworld first", ["tune", "apply"]))
            items.append(Item("Show the plan", "", ["tune", "show"]))
        elif state == "needs-baseline":
            text = plan["next"]
        items += [Item("Make a plan for a steady 30 FPS", "The goal for laptops without a graphics card",
                       ["tune", "plan", "--fps", "30", "--priority", "stable"]),
                  Item("Make a plan for another goal", "", goals)]
    items += [Item("Apply a profile", "A fixed set of lower settings, without a plan", profile_screen),
              Item("Measure more", "Longer recordings and strict comparisons", benchmark)]
    return Screen("Optimize my game", text, items)


def goals(menu):
    return Screen("Which frame rate?", "", [
        Item(f"{fps} FPS", "", ["tune", "plan", "--fps", str(fps), "--priority", "stable"]) for fps in tuner.TARGETS])


def mods(menu):
    game = facts.game_dir()
    if game is None:
        menu.front.message("Check mod conflicts", "Palworld was not found. Install it with Steam and start it once.")
        return None
    items = [Item(f"Move aside: {item['title']}", "Nothing is deleted", aside(item)) for item in facts.can_set_aside(game)]
    items += [Item(f"Put back: {record['title']}", "", ["put-back", record["record"]]) for record in facts.set_aside_list(game)]
    items += [Item("Endless ammo, or you cannot jump", "Collects evidence; there is no fix yet", ["problem"]),
              Item("Show everything", "PC check, mods, crashes and what to try", ["troubleshoot"])]
    return Screen("Check mod conflicts", facts.states_text(facts.states(game)), items)


def aside(item):
    def act(menu):
        text = f"{item['what']}\nThese move to the folder '{facts.ASIDE}' inside the game:\n  " + "\n  ".join(item["paths"])
        return ["set-aside", item["id"], "--yes"] if menu.front.confirm(f"Move aside: {item['title']}?", text, "Move them") else None
    return act


def restore_screen(menu):
    return Screen("Restore original settings", "", [
        Item("Restore original settings", "Undo palkit's settings and turn its modules off", restore),
        Item("Copy my saves to a safe place", "", ["saves", "backup"]),
        Item("Put a copy of my saves back", "Asks first; your present saves are kept", save_copies),
        Item("Uninstall palkit", "Undo everything outside this folder", uninstall),
    ])


def save_copies(menu):
    items = [Item(entry["when"] + (f"  {entry['label']}" if entry["label"] else ""), f"{entry['files']} files",
                  ["saves", "restore", entry["name"]]) for entry in backup.everything() if entry["complete"]]
    if not items:
        menu.front.message("Copies of your saves", "There is no copy yet.")
        return None
    return Screen("Which copy?", "Close Palworld first. Nothing happens before you type yes.", items[:SHOWN_RESULTS])


def benchmark(menu):
    items = [Item("Diagnose for 20 minutes", "For freezes that come now and then", ["diagnose", "--mode", "detailed"]),
             Item("Diagnose and name the limit while playing", "Aims for 30 FPS and changes nothing",
                  ["diagnose", "--watch", "recommend", "--fps", "30"]),
             Item("Quick look", "One launch, one short recording: about 5 minutes", quick)]
    items += [Item(f"Compare a profile: {name}", note + "; about an hour", compare(name)) for name, note in SCENARIOS]
    return Screen("Measure more", "For an everyday answer use 'Diagnose my game' instead.", items)


def quick(menu):
    return ["session", "--quick", time.strftime("quick-%Y%m%d-%H%M%S")] if menu.admin() else None


def compare(scenario):
    def choose_profile(menu):
        config = profiles.load_config()
        return Screen(f"Which profile to compare for '{scenario}'?", "It is compared with the game as it is now.", [
            Item(name, profile["description"], run(scenario, name)) for name, profile in config["profiles"].items()])

    def run(name_of_test, profile):
        return lambda menu: ["session", "--arms", f"vanilla,{profile}", "--", name_of_test] if menu.admin() else None
    return choose_profile


def profile_screen(menu):
    config = profiles.load_config()
    items = [Item(f"Apply '{name}'", profile["description"], ["apply", name]) for name, profile in config["profiles"].items()]
    items += [Item("Show what each profile changes", "", ["list"]), Item("Show what is applied now", "", ["status"]),
              Item("Undo all settings", "", ["remove"])]
    return Screen("Performance profile", "No profile has a measured FPS result yet. Close the game first.", items)


def restore(menu):
    if menu.front.confirm("Restore original settings?",
                          "palkit undoes the settings it wrote and turns its modules off.", "Restore"):
        return ["restore"]
    return None


def uninstall(menu):
    if menu.front.confirm("Uninstall palkit?",
                          "palkit undoes its settings and removes its own mod files. Your saves are not touched.",
                          "Uninstall"):
        return ["uninstall"]
    return None


def results(menu):
    items = [Item(text, "", ["results", "--open", folder.name]) for folder, text in _history()[:SHOWN_RESULTS]]
    reports = sorted((p.parent for p in recorder.RESULTS.glob("*/report.md")), key=lambda p: p.stat().st_mtime, reverse=True)
    items += [Item(f"Benchmark report: {folder.name}", "", ["results", "--open", folder.name]) for folder in reports[:5]]
    text = "Newest first." if items else "Nothing has been recorded yet. Choose 'Diagnose my game' first."
    items += [Item(f"Continue the unfinished test '{name}'", "", ["session", "--resume", "--", name])
              for name in session.unfinished()]
    items.append(Item("Crashes and unexpected stops", "Grouped, with what to try", ["crashes"]))
    return Screen("View results", text, items)


def _history():
    from . import diagnose
    return diagnose.history()


def module_screen(menu):
    try:
        data = modules.catalog()
        where = modules.target()
        state = modules.state(where, data)
    except (modules.ModuleError, OSError) as error:
        menu.front.message("Optimization modules", f"{error}.")
        return None
    notes = modules.install_blockers(where) + modules.warnings(where)
    items = []
    if state["installed"]:
        for module in data["modules"]:
            on = state["modules"][module["id"]]["on"]
            label = f"{module['title']}: {'ON' if on else 'off'}" + (" [experimental]" if module["experimental"] else "")
            items.append(Item(label, module["description"], toggle(module, on)))
        items.append(Item("Turn every module off", "", ["modules", "off"]))
        items.append(Item("Update the mod files", "After installing a newer palkit", ["modules", "install"]))
        items.append(Item("Remove the mod", "Deletes only the files palkit wrote", ["modules", "uninstall"]))
    else:
        items.append(Item("Install the mod", "Every module starts off", ["modules", "install"]))
    return Screen("Optimization modules", "\n".join(notes), items)


def toggle(module, on):
    def act(menu):
        name = module["id"]
        if on:
            return ["modules", "off", name]
        where = modules.target()
        text = "\n\n".join([module["description"], f"Risk: {module['risk']}", f"Evidence: {module['evidence']}",
                            *modules.warnings(where)])
        title = f"Turn on '{module['title']}'?" + (" It is experimental." if module["experimental"] else "")
        return ["modules", "on", name, "--yes"] if menu.front.confirm(title, text, "Turn it on") else None
    return act


class _Copy(io.TextIOBase):
    """Passes text on and remembers it."""

    def __init__(self, stream):
        self.stream, self.parts = stream, []

    def write(self, text):
        self.stream.write(text)
        self.parts.append(text)
        return len(text)

    def flush(self):
        self.stream.flush()

    def isatty(self):
        return self.stream.isatty()


class Menu:
    def __init__(self, run_command, admin, front=None):
        """`run_command` runs palkit with a list of words; `admin()` is true when recording is allowed."""
        self.front = front or dialogs.Front()
        self.run_command, self.admin = run_command, admin

    def do(self, command):
        """Run a command. With windows in use, its output is also shown in one."""
        if not self.front.windows:
            self.run_command(command)
            if sys.stdin and sys.stdin.isatty():
                input("\nPress Enter to go back to the menu. ")
            return
        out, err = _Copy(sys.stdout), _Copy(sys.stderr)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.run_command(command)
        lines = "".join(out.parts + err.parts).strip().splitlines()
        if lines:
            self.front.message("palkit", "\n".join(lines[-SHOWN:]))

    def show(self):
        """Screens until the player quits. A screen is rebuilt after an action, so it shows the new state."""
        path = [lambda menu: top()]
        while path:
            screen = path[-1](self)
            if screen is None:
                path.pop()
                continue
            chosen = self.front.choose(screen, "Exit" if len(path) == 1 else "Back")
            if chosen is None:
                path.pop()
                continue
            action = screen.items[chosen].action
            result = action
            if callable(action):
                try:
                    result = action(self)
                except (ValueError, RuntimeError, OSError) as error:
                    self.front.message("palkit", f"Error: {error}")
                    continue
                if isinstance(result, Screen):
                    path.append(lambda menu, make=action: make(menu))
                    continue
            if result:
                self.do(result)
        return 0
