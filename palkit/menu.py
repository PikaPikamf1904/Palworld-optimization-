"""One description of the menu, shown by whichever front end dialogs.py picks.

An item's action is a command (a list of words for palkit), or a function that gets the menu and returns
a screen, a command or None.
"""

import collections
import contextlib
import io
import sys
import time

from . import dialogs, modules, profiles, recorder, session

Item = collections.namedtuple("Item", "label note action")
Screen = collections.namedtuple("Screen", "title text items")
SCENARIOS = (("travel", "Fly or run the same route"), ("small-base", "Stand in a small base"),
             ("large-base", "Stand in your biggest base"))
SHOWN = 30  # Lines of a command's output repeated in a window.


def top():
    """The first screen. Its first six numbers never change; unfinished tests come after them."""
    items = [
        Item("Diagnose my game", "Play normally for a few minutes; palkit says what is slowing it", ["diagnose"]),
        Item("Benchmark", "Measure and compare settings", benchmark),
        Item("View results", "Open earlier diagnoses and reports", results),
        Item("Optimization modules", "Experimental mod modules: install, turn on or off", module_screen),
        Item("Restore original settings", "Undo palkit's settings and turn its modules off", restore),
        Item("More", "Profiles, PC check, send results, troubleshoot, uninstall", more),
    ]
    items += [Item(f"Continue the unfinished test '{name}'", "", ["session", "--resume", "--", name])
              for name in session.unfinished()]
    return Screen("Palworld optimization kit", "", items)


def more(menu):
    return Screen("More", "", [
        Item("Performance profile", "Apply a set of lower game settings", profile_screen),
        Item("Check this PC", "Look for anything that would spoil a test", ["check"]),
        Item("Export diagnostic package", "One zip of results to send to someone", ["bundle"]),
        Item("Troubleshoot", "What is installed, what failed, what to try", ["troubleshoot"]),
        Item("Copy my saves to a safe place", "", ["backup-saves"]),
        Item("Uninstall palkit", "Undo everything outside this folder", uninstall),
        Item("Open palkit's window", "The same jobs on larger pages, in your browser", ["window"]),
    ])


def benchmark(menu):
    items = [Item("Quick look", "One launch, one short recording: about 5 minutes", quick)]
    items += [Item(f"Compare a profile: {name}", note + "; about an hour", compare(name)) for name, note in SCENARIOS]
    return Screen("Benchmark", "For an everyday answer use 'Diagnose my game' instead.", items)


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
    items = [Item(text, "", ["results", "--open", folder.name]) for folder, text in _history()[:8]]
    reports = sorted((p.parent for p in recorder.RESULTS.glob("*/report.md")), key=lambda p: p.stat().st_mtime, reverse=True)
    items += [Item(f"Benchmark report: {folder.name}", "", ["results", "--open", folder.name]) for folder in reports[:5]]
    if not items:
        menu.front.message("View results", "Nothing has been recorded yet. Choose 'Diagnose my game' first.")
        return None
    items.append(Item("Export diagnostic package", "One zip of results to send to someone", ["bundle"]))
    return Screen("Results", "Newest first.", items)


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
        if not self.front.windows or command == ["window"]:  # The window shows its own results.
            self.run_command(command)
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
            chosen = self.front.choose(screen, "Quit" if len(path) == 1 else "Back")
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
