"""Prompts, beeps and a start key that works while the game has focus."""

import atexit
import io
import math
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

KEYS = {f"F{n}": 0x6F + n for n in range(1, 13)}


SOUNDS = {"start": (660, 990), "stop": (990, 660), "fail": (330, 330, 330)}


def tones(notes, rate=22050):
    """A short .wav with one tone per note, so it plays through the normal sound output."""
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        for note in notes:
            tone = [int(12000 * math.sin(2 * math.pi * note * n / rate)) for n in range(int(rate * 0.18))]
            out.writeframes(struct.pack(f"<{len(tone)}h", *tone) + bytes(int(rate * 0.06) * 2))
    return data.getvalue()


def _play(notes):
    """Both ways Windows can make a sound: its speakers, and Beep. One of them is usually heard."""
    if sys.platform == "win32":
        import winsound
        try:
            winsound.PlaySound(tones(notes), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            for note in notes:
                winsound.Beep(note, 180)
                time.sleep(0.08)
        except RuntimeError:  # No sound device.
            pass
        return
    print("\a" * len(notes), end="", flush=True)
    player = shutil.which("paplay") or shutil.which("pw-play")
    if player:
        path = Path(tempfile.gettempdir()) / f"palkit-{len(notes)}-{notes[0]}.wav"
        try:
            path.write_bytes(tones(notes))
            subprocess.run([player, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                           check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass


def beep(count=1):
    _play((880,) * count)


def sound(kind):
    """"start", "stop" or "fail" of a recording."""
    _play(SOUNDS[kind])


def title(text):
    """The window title, which also shows on the task bar while the game is in front."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(text)
    elif sys.stdout is not None and sys.stdout.isatty():
        print(f"\033]0;{text}\007", end="", flush=True)


def say(text):
    print(text, flush=True)


def stop_like_ctrl_c():
    """Closing the window, signing out or shutting down stops palkit as Ctrl+C does, so it still cleans up."""
    if sys.platform == "win32":
        import ctypes
        import ctypes.wintypes
        finished = threading.Event()
        atexit.register(finished.set)

        @ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.DWORD)
        def on_event(event):
            if event == 0:
                return False  # Ctrl+C itself. Python handles it.
            signal.raise_signal(signal.SIGINT)
            finished.wait(4.5)  # Windows ends the program when this returns, or after 5 seconds.
            return True
        stop_like_ctrl_c.keep = on_event  # Windows calls it later, so it must not be freed.
        ctypes.windll.kernel32.SetConsoleCtrlHandler(on_event, True)
        return
    # nohup sets SIGHUP to "ignore", which must stay so.
    numbers = [n for n in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(n) is not signal.SIG_IGN]

    def on_signal(*_):
        for number in numbers:
            signal.signal(number, signal.SIG_IGN)  # A second one must not cut the clean-up short.
        raise KeyboardInterrupt
    for number in numbers:
        signal.signal(number, on_signal)


def command_shell():
    return os.environ.get("COMSPEC") or "cmd.exe"


def batch_arguments(path, arguments=""):
    """What cmd.exe must be given to start a .cmd file in a folder with any name. Without /s and the outer pair
    of quotes, cmd takes the path's own quotes away when it holds & or ( ), as folders of downloads often do."""
    return f'/d /s /c ""{path}" {arguments}"'


def batch_words(words):
    """Arguments for a .cmd file. cmd.exe reads & | < > ^ % and ! as commands of its own, whatever quotes stand around
    them later, so a word with one of them is refused."""
    for word in words:
        if re.search(r'["%&|<>^!\x00-\x1f]', word):
            raise ValueError(f"'{word}' holds a character that Windows' command window would act on. Rename it first")
    return " ".join(word if re.fullmatch(r"[\w.,:=+-]+", word) else f'"{word}"' for word in words)


def run_as_admin(path, arguments=None):
    """Start a .cmd file with administrator rights. Windows asks the user first."""
    import ctypes
    started = 32
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", command_shell(), batch_arguments(path, arguments or ""),
                                               str(path.parent), 1) > started


class StartKey:
    """A system-wide key press on Windows. Elsewhere, or if the key is taken, Enter is used."""

    def __init__(self, name="F9"):
        self.name = name.upper()
        self.active = False
        if self.name not in KEYS:
            raise ValueError(f"the start key must be F1 to F12, not {name}")

    def __enter__(self):
        if sys.platform == "win32":
            import ctypes
            no_repeat = 0x4000
            self.active = bool(ctypes.windll.user32.RegisterHotKey(None, 1, no_repeat, KEYS[self.name]))
        return self

    def __exit__(self, *_):
        if self.active:
            import ctypes
            ctypes.windll.user32.UnregisterHotKey(None, 1)
            self.active = False

    @property
    def label(self):
        return f"press {self.name} (or Enter here)" if self.active else "press Enter here"

    def pressed(self):
        """True if the key, or Enter in this window, was pressed since the last look. Never waits."""
        if sys.platform != "win32":
            if sys.stdin is None or not sys.stdin.isatty():
                return False
            if not select.select([sys.stdin], [], [], 0)[0]:
                return False
            sys.stdin.readline()
            return True
        import ctypes
        import ctypes.wintypes
        import msvcrt
        message, hotkey, found = ctypes.wintypes.MSG(), 0x0312, False
        while ctypes.windll.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            found = found or message.message == hotkey
        while msvcrt.kbhit():
            key = msvcrt.getwch()
            if key == "\x03":
                raise KeyboardInterrupt
            found = found or key in "\r\n"
        return found

    def wait(self, still_ok=lambda: True, check_every=2.0):
        """Wait for the key. Returns False if still_ok() turns false first (the game closed)."""
        if not self.active:
            input()
            return True
        checked = time.monotonic()
        while True:
            if self.pressed():
                return True
            if time.monotonic() - checked > check_every:
                checked = time.monotonic()
                if not still_ok():
                    return False
            time.sleep(0.02)
