"""Prompts, beeps and a start key that works while the game has focus."""

import atexit
import signal
import sys
import threading
import time

KEYS = {f"F{n}": 0x6F + n for n in range(1, 13)}


def beep(count=1):
    if sys.platform == "win32":
        import winsound
        for _ in range(count):
            winsound.Beep(880, 180)
            time.sleep(0.08)
    else:
        print("\a" * count, end="", flush=True)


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


def run_as_admin(path):
    """Open a file with administrator rights. Windows asks the user first."""
    import ctypes
    started = 32
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", str(path), None, str(path.parent), 1) > started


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

    def wait(self, still_ok=lambda: True, check_every=2.0):
        """Wait for the key. Returns False if still_ok() turns false first (the game closed)."""
        if not self.active:
            input()
            return True
        import ctypes
        import ctypes.wintypes
        import msvcrt
        message, hotkey, checked = ctypes.wintypes.MSG(), 0x0312, time.monotonic()
        while True:
            while ctypes.windll.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                if message.message == hotkey:
                    return True
            while msvcrt.kbhit():
                key = msvcrt.getwch()
                if key == "\x03":
                    raise KeyboardInterrupt
                if key in "\r\n":
                    return True
            if time.monotonic() - checked > check_every:
                checked = time.monotonic()
                if not still_ok():
                    return False
            time.sleep(0.02)
