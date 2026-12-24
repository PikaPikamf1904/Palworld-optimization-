"""Show the menu as numbered lines in the terminal. With PALKIT_UI=dialog: a Windows task dialog, kdialog or zenity.

If a dialog cannot be shown, the terminal takes over.
"""

import os
import shutil
import subprocess
import sys

TITLE = "palkit"


class Terminal:
    """Numbered lines. Works everywhere, also over SSH."""

    name = "terminal"

    def choose(self, screen, back="Back"):
        """Index of the chosen item, or None to go back. The first screen's way out is its last number."""
        top = back == "Exit"
        last = len(screen.items) + 1 if top else 0
        while True:
            print(f"\n{screen.title}")
            if screen.text:
                print(screen.text)
            for number, item in enumerate(screen.items, 1):
                print(f"  {number}. {item.label}" + (f"  ({item.note})" if item.note else ""))
            print(f"  {last}. {back}")
            choice = input("Type a number, then press Enter: ").strip()
            if choice == "0" or choice == str(last) or not choice and not top:  # A stray Enter does not close palkit.
                return None
            if choice.isdecimal() and 0 < int(choice) <= len(screen.items):
                return int(choice) - 1
            print(f"There is no choice '{choice}'. The numbers are {min(1, last)} to {max(last, len(screen.items))}.")

    def confirm(self, title, text, yes):
        print(f"\n{title}\n{text}")
        return input(f"Type yes to {yes.lower()}: ").strip().lower() == "yes"

    def message(self, title, text):
        print(f"\n{title}\n{text}")


class TaskDialog:
    """The Windows dialog with large buttons. Arrow keys move, Enter chooses, Esc goes back."""

    name = "windows"
    OK, YES, NO, CANCEL, CLOSE = 0x1, 0x2, 0x4, 0x8, 0x20

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class Button(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("id", ctypes.c_int), ("text", wintypes.LPCWSTR)]

        class Config(ctypes.Structure):  # TASKDIALOGCONFIG, packed as the Windows headers declare it.
            _pack_ = 1
            _fields_ = [
                ("cbSize", wintypes.UINT), ("hwndParent", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                ("dwFlags", wintypes.UINT), ("dwCommonButtons", wintypes.UINT), ("pszWindowTitle", wintypes.LPCWSTR),
                ("hMainIcon", ctypes.c_void_p), ("pszMainInstruction", wintypes.LPCWSTR),
                ("pszContent", wintypes.LPCWSTR), ("cButtons", wintypes.UINT), ("pButtons", ctypes.POINTER(Button)),
                ("nDefaultButton", ctypes.c_int), ("cRadioButtons", wintypes.UINT), ("pRadioButtons", ctypes.c_void_p),
                ("nDefaultRadioButton", ctypes.c_int), ("pszVerificationText", wintypes.LPCWSTR),
                ("pszExpandedInformation", wintypes.LPCWSTR), ("pszExpandedControlText", wintypes.LPCWSTR),
                ("pszCollapsedControlText", wintypes.LPCWSTR), ("hFooterIcon", ctypes.c_void_p),
                ("pszFooter", wintypes.LPCWSTR), ("pfCallback", ctypes.c_void_p), ("lpCallbackData", ctypes.c_ssize_t),
                ("cxWidth", wintypes.UINT)]

        self.ctypes, self.Button, self.Config = ctypes, Button, Config
        self.show = ctypes.WinDLL("comctl32").TaskDialogIndirect  # Missing before Windows Vista: the terminal is used.

    def _dialog(self, heading, text, buttons=(), common=0, default=0):
        """The id of the button pressed."""
        ctypes = self.ctypes
        array = (self.Button * len(buttons))(*[self.Button(100 + i, label) for i, label in enumerate(buttons)])
        flags = 0x8  # Esc closes.
        config = self.Config(cbSize=ctypes.sizeof(self.Config), dwFlags=flags | (0x10 if buttons else 0),
                             dwCommonButtons=common, pszWindowTitle=TITLE, pszMainInstruction=heading,
                             pszContent=text or None, cButtons=len(buttons), pButtons=array if buttons else None,
                             nDefaultButton=default, cxWidth=340)  # Dialog units: room for a folder path.
        pressed = ctypes.c_int()
        result = self.show(ctypes.byref(config), ctypes.byref(pressed), None, None)
        if result != 0:
            raise OSError(f"the dialog failed with code {result & 0xffffffff:#x}")
        return pressed.value

    def choose(self, screen, back="Back"):
        labels = [item.label + (f"\n{item.note}" if item.note else "") for item in screen.items]
        common = self.CLOSE if back == "Exit" else self.CANCEL
        pressed = self._dialog(screen.title, screen.text, labels, common)
        return pressed - 100 if 100 <= pressed < 100 + len(screen.items) else None

    def confirm(self, title, text, yes):
        return self._dialog(title, text, [yes], self.CANCEL, default=2) == 100  # Cancel is the button Enter hits.

    def message(self, title, text):
        self._dialog(title, text, common=self.OK)


class _Program:
    """A dialog drawn by another program."""

    def __init__(self, program):
        self.program = program

    def _run(self, *arguments, stdin=None):
        """(accepted, output). Raises OSError if the program could not show the window."""
        try:
            done = subprocess.run([self.program, *arguments], input=stdin, capture_output=True, text=True,
                                  errors="replace")
        except subprocess.SubprocessError as error:
            raise OSError(str(error)) from error
        if done.returncode not in (0, 1) or (done.returncode and "cannot open display" in done.stderr.lower()):
            raise OSError(f"{self.program} stopped with code {done.returncode}: {done.stderr.strip()[-200:]}")
        return done.returncode == 0, done.stdout.strip()


def _plain(text):
    """zenity reads its texts as markup."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Zenity(_Program):
    name = "zenity"

    def choose(self, screen, back="Back"):
        rows = []
        for number, item in enumerate(screen.items, 1):
            rows += [str(number), item.label, item.note or ""]
        accepted, out = self._run(
            "--list", f"--title={TITLE}", f"--text={_plain(screen.title + chr(10) + screen.text).strip()}",
            "--column=n", "--column=Action", "--column=What it does", "--hide-column=1", "--print-column=1",
            "--width=760", "--height=460", f"--cancel-label={back}", "--ok-label=Choose", *rows)
        first = out.split("|")[0]
        return int(first) - 1 if accepted and first.isdecimal() and 0 < int(first) <= len(screen.items) else None

    def confirm(self, title, text, yes):
        return self._run("--question", f"--title={TITLE}", f"--text={_plain(title + chr(10) * 2 + text)}",
                         f"--ok-label={yes}", "--cancel-label=Cancel", "--default-cancel", "--width=560")[0]

    def message(self, title, text):
        self._run("--text-info", f"--title={title}", "--width=760", "--height=520", stdin=text + "\n")


class KDialog(_Program):
    name = "kdialog"

    def choose(self, screen, back="Back"):
        rows = []
        for number, item in enumerate(screen.items, 1):
            rows += [str(number), item.label + (f" - {item.note}" if item.note else "")]
        accepted, out = self._run("--title", TITLE, "--cancel-label", back, "--menu",
                                  f"{screen.title}\n{screen.text}".strip(), *rows)
        return int(out) - 1 if accepted and out.isdecimal() and 0 < int(out) <= len(screen.items) else None

    def confirm(self, title, text, yes):
        return self._run("--title", TITLE, "--yes-label", yes, "--no-label", "Cancel",
                         "--warningyesno", f"{title}\n\n{text}")[0]

    def message(self, title, text):
        self._run("--title", title, "--msgbox", text)


def native():
    """The dialogs of this desktop, or None."""
    if sys.platform == "win32":
        return TaskDialog()
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    kde = "kde" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    order = (("kdialog", KDialog), ("zenity", Zenity))
    for program, kind in order if kde else order[::-1]:
        path = shutil.which(program)
        if path:
            return kind(path)
    return None


class Front:
    """The terminal, or dialogs where they were asked for. One failed dialog means the terminal from then on."""

    def __init__(self, choice=None):
        choice = choice or os.environ.get("PALKIT_UI", "")
        self.terminal = Terminal()
        self.current = self.terminal
        if choice == "dialog":
            try:
                self.current = native() or self.terminal
            except (OSError, AttributeError, ImportError, ValueError) as error:
                print(f"(Dialog windows are not available here: {error})")

    @property
    def windows(self):
        """True while dialog windows are in use."""
        return self.current is not self.terminal

    def _try(self, method, *arguments):
        try:
            return getattr(self.current, method)(*arguments)
        except (OSError, AttributeError, ValueError) as error:
            if not self.windows:
                raise
            print(f"(The dialog window failed, so the menu is shown here instead: {error})")
            self.current = self.terminal
            return getattr(self.current, method)(*arguments)

    def choose(self, screen, back="Back"):
        return self._try("choose", screen, back)

    def confirm(self, title, text, yes="Yes"):
        return self._try("confirm", title, text, yes)

    def message(self, title, text):
        self._try("message", title, text)
