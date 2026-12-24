"""How full the PC's memory is: one measurement, and a state that does not jump about.

Nothing here changes anything, and nothing is "cleaned". The game is only ever opened with
PROCESS_QUERY_LIMITED_INFORMATION, which cannot read or write its memory. Graphics memory comes from the
system's own performance counters (Windows) or the graphics driver's files (Linux), not from the game.

sample(pid) measures. Monitor() turns a series of measurements into a state. advice(state) says it in words.
The limits behind the states are chosen guesses, not measurements.
"""

import collections
import os
import time
from pathlib import Path

GB = 1024 ** 3
STATES = ("normal", "elevated", "high", "critical")  # And "unknown": not enough was measured.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Seconds a worse level must hold before the state follows, and a better one before it returns.
RAISE_SECONDS = {1: 30, 2: 10, 3: 5}
LOWER_SECONDS = 60
MARGIN = 1.2  # To leave a state, free memory must be this much above the limit that led into it.
COMMIT_LIMITS = (0.85, 0.92, 0.96)  # Share of the commit limit (RAM and page file together) in use.
COMMIT_MARGIN = 0.03
PAGING = 1000  # Pages read back from the drive each second that count as heavy.
MAX_GAP = 30  # Seconds without a measurement after which the series starts over.
FIRST_SECONDS = 10  # Nothing is said before this much was watched.
TREND_MINUTES, TREND_GB_PER_MINUTE, TREND_WARN_MINUTES = 4, 0.1, 10

_rates = {}  # name -> (time, total), for numbers that need two readings.


def _rate(name, total, now=None):
    now = time.monotonic() if now is None else now
    before = _rates.get(name)
    _rates[name] = (now, total)
    if before and 0 < now - before[0] <= MAX_GAP * 10 and total >= before[1]:
        return (total - before[1]) / (now - before[0])
    return None


# ---------------------------------------------------------------- Linux

def _numbers(path):
    """{name: number} from files such as /proc/meminfo, /proc/vmstat and /proc/PID/status."""
    found = {}
    try:
        for line in Path(path).read_text(errors="replace").splitlines():
            parts = line.replace(":", " ").split()
            if len(parts) > 1 and parts[1].isdigit():
                found[parts[0]] = int(parts[1])
    except OSError:
        pass
    return found


def _linux(pid, proc=Path("/proc"), drm=Path("/sys/class/drm")):
    out = {}
    memory = _numbers(proc / "meminfo")  # In KiB.
    for key, name in (("ram_total_gb", "MemTotal"), ("ram_available_gb", "MemAvailable")):
        if name in memory:
            out[key] = memory[name] * 1024 / GB
    try:  # Linux only holds programs to its commit limit in this mode; otherwise the figures mean nothing.
        strict = (proc / "sys/vm/overcommit_memory").read_text().strip() == "2"
    except OSError:
        strict = False
    if strict and "Committed_AS" in memory and "CommitLimit" in memory:
        out["commit_used_gb"] = memory["Committed_AS"] * 1024 / GB
        out["commit_limit_gb"] = memory["CommitLimit"] * 1024 / GB
    if pid:
        status = _numbers(proc / str(int(pid)) / "status")
        if "VmRSS" in status:
            out["game_ram_gb"] = status["VmRSS"] * 1024 / GB
        if "RssAnon" in status:  # The program's own pages, in memory or swapped out.
            out["game_private_gb"] = (status["RssAnon"] + status.get("VmSwap", 0)) * 1024 / GB
    faults = _numbers(proc / "vmstat").get("pgmajfault")  # Faults that had to read from the drive.
    if faults is not None and (rate := _rate("linux-faults", faults)) is not None:
        out["pages_in_per_s"] = rate
    for key, name in (("vram_dedicated_gb", "mem_info_vram_used"), ("vram_shared_gb", "mem_info_gtt_used")):
        used = []
        for card in sorted(drm.glob("card[0-9]*")):
            try:
                used.append(int((card / "device" / name).read_text()))
            except (OSError, ValueError):
                pass
        if used:
            out[key] = sum(used) / GB
    return out


# ---------------------------------------------------------------- Windows

def _structures():
    import ctypes
    from ctypes import wintypes

    class Status(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD), ("total", ctypes.c_ulonglong),
                    ("available", ctypes.c_ulonglong), *((f"other{n}", ctypes.c_ulonglong) for n in range(5))]

    class Performance(ctypes.Structure):  # PERFORMANCE_INFORMATION
        _fields_ = [("cb", wintypes.DWORD), *((name, ctypes.c_size_t) for name in (
            "commit_total", "commit_limit", "commit_peak", "physical_total", "physical_available", "system_cache",
            "kernel_total", "kernel_paged", "kernel_nonpaged", "page_size")),
            ("handles", wintypes.DWORD), ("processes", wintypes.DWORD), ("threads", wintypes.DWORD)]

    class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS_EX
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD), *((name, ctypes.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "page_file",
            "peak_page_file", "private"))]

    return ctypes, wintypes, Status, Performance, Counters


def _windows_libraries():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE  # A handle does not fit in the default 32 bits.
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    return kernel


def _windows(pid, kernel=None):
    ctypes, _, Status, Performance, Counters = _structures()
    kernel = kernel or _windows_libraries()
    out = {}
    status = Status(length=ctypes.sizeof(Status))
    if kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
        out["ram_total_gb"], out["ram_available_gb"] = status.total / GB, status.available / GB
    info = Performance(cb=ctypes.sizeof(Performance))
    if kernel.K32GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)) and info.page_size:
        out["commit_used_gb"] = info.commit_total * info.page_size / GB
        out["commit_limit_gb"] = info.commit_limit * info.page_size / GB
    if pid:
        # The least right that gives the two figures. It cannot read, write or stop the program.
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if handle:
            try:
                counters = Counters(cb=ctypes.sizeof(Counters))
                if kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), ctypes.sizeof(counters)):
                    out["game_ram_gb"] = counters.working_set / GB
                    if counters.private:  # Every program has some; 0 means the figure was not filled in.
                        out["game_private_gb"] = counters.private / GB
            finally:
                kernel.CloseHandle(handle)
    return out


class _Counters:
    """A few of Windows' own performance counters, read through pdh.dll. Opens no program."""

    PATHS = (("vram_dedicated_gb", r"\GPU Adapter Memory(*)\Dedicated Usage", 1 / GB),
             ("vram_shared_gb", r"\GPU Adapter Memory(*)\Shared Usage", 1 / GB),
             ("pages_in_per_s", r"\Memory\Pages Input/sec", 1))

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class Item(ctypes.Structure):  # PDH_FMT_COUNTERVALUE_ITEM_W with a floating point value.
            _fields_ = [("name", wintypes.LPWSTR), ("status", wintypes.DWORD), ("value", ctypes.c_double)]

        self.ctypes, self.wintypes, self.Item = ctypes, wintypes, Item
        pdh = self.pdh = ctypes.WinDLL("pdh")
        pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t,
                                              ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        self.query = wintypes.HANDLE()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)):
            raise OSError("the performance counters cannot be opened")
        self.counters = []
        for key, path, factor in self.PATHS:
            counter = wintypes.HANDLE()
            if not pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(counter)):
                self.counters.append((key, counter, factor))

    def read(self):
        ctypes, out = self.ctypes, {}
        if self.pdh.PdhCollectQueryData(self.query):
            return out
        for key, counter, factor in self.counters:
            size, count = self.wintypes.DWORD(0), self.wintypes.DWORD(0)
            double = 0x200
            self.pdh.PdhGetFormattedCounterArrayW(counter, double, ctypes.byref(size), ctypes.byref(count), None)
            if not size.value:
                continue  # A rate has no value until the second reading.
            data = ctypes.create_string_buffer(size.value)
            if self.pdh.PdhGetFormattedCounterArrayW(counter, double, ctypes.byref(size), ctypes.byref(count), data):
                continue
            items = ctypes.cast(data, ctypes.POINTER(self.Item))
            values = [items[n].value for n in range(count.value) if items[n].status in (0, 1)]
            if values:
                out[key] = sum(values) * factor  # One entry for each graphics adapter.
        return out


_counters = None


def _windows_counters():
    global _counters
    if _counters is None:
        try:
            _counters = _Counters()
        except (OSError, AttributeError):
            _counters = False  # Not available; do not try again.
    return _counters.read() if _counters else {}


def sample(pid=None):
    """What could be read about memory now. `pid` is the game's, or None.

    Keys, each only if it was measured: ram_total_gb, ram_available_gb, commit_used_gb, commit_limit_gb,
    game_ram_gb (working set), game_private_gb, vram_dedicated_gb, vram_shared_gb, pages_in_per_s.
    Shared graphics memory is ordinary memory: it is never added to anything.
    """
    out = {}
    try:
        out.update(_windows(pid) if os.name == "nt" else _linux(pid))
    except (OSError, ValueError, AttributeError):
        pass
    if os.name == "nt":
        try:
            out.update(_windows_counters())
        except (OSError, ValueError, AttributeError):
            pass
    return {key: round(value, 3) for key, value in out.items()}


# ---------------------------------------------------------------- the state

def limits(total_gb):
    """Free memory in GB below which the state is elevated, high and critical, for a PC with this much."""
    return tuple(min(total_gb * share, most) for share, most in ((0.18, 4.0), (0.10, 2.0), (0.05, 1.0)))


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def level(values, margin=1.0, commit_margin=0.0):
    """(0 to 3, why) for one measurement, or (None, why) if memory was not measured."""
    total, free = _number(values.get("ram_total_gb")), _number(values.get("ram_available_gb"))
    if not total or free is None:
        return None, "the amount of free memory could not be read"
    rank, why = 0, f"{free:.1f} of {total:.1f} GB of memory are free"
    for number, limit in enumerate(limits(total), 1):
        if free < limit * margin:
            rank = number
    used, limit = _number(values.get("commit_used_gb")), _number(values.get("commit_limit_gb"))
    if used is not None and limit:
        promised = sum(used / limit >= share - commit_margin for share in COMMIT_LIMITS)
        if promised > rank:
            rank, why = promised, f"programs have reserved {100 * used / limit:.0f}% of the memory Windows can give out"
    paging = _number(values.get("pages_in_per_s"))
    if rank == 1 and paging is not None and paging >= PAGING:
        rank, why = 2, why + " and the PC keeps reading memory back from the drive"
    return rank, why


class Monitor:
    """Turns measurements into a state with sustained changes only. Times come from the caller, in seconds."""

    def __init__(self):
        self._reset("nothing was measured yet")

    def _reset(self, why):
        self.history = collections.deque()  # (t, level to rise, level to fall, free GB or None)
        self.state, self.rank, self.why, self.since, self.last, self.blind = "unknown", None, why, None, None, None

    def _answer(self):
        return {"state": self.state, "why": self.why, "since": self.since}

    def _set(self, t, rank, why):
        state = "unknown" if rank is None else STATES[rank]
        if state != self.state:
            self.since = t
        self.state, self.rank, self.why = state, rank, why

    def add(self, t, values):
        """The state after the measurement `values` (as from sample()) taken at time `t`."""
        if self.last is not None and not 0 <= t - self.last <= MAX_GAP:
            self._reset("there was a gap in the measurements")
        self.last = t
        rise, why = level(values)
        if rise is None:
            self.blind = t if self.blind is None else self.blind
            if self.rank is None or t - self.blind >= MAX_GAP:
                self.history.clear()
                self._set(t, None, why)
            return self._answer()
        self.blind = None
        fall = level(values, MARGIN, COMMIT_MARGIN)[0]
        self.history.append((t, rise, fall, _number(values.get("ram_available_gb")), why))
        while self.history[0][0] < t - 60 * (TREND_MINUTES + 1):
            self.history.popleft()
        if t - self.history[0][0] < FIRST_SECONDS:
            self.why = "still measuring"
            return self._answer()

        rank = self.rank or 0
        for worse in (3, 2, 1):  # The worst level that has held long enough.
            if worse > rank and self._held(t, RAISE_SECONDS[worse], lambda entry: entry[1] >= worse):
                rank, self.why = worse, why
                break
        if self.rank and rank == self.rank and self._held(t, LOWER_SECONDS, lambda entry: entry[2] < self.rank):
            rank = max(entry[2] for entry in self._recent(t, LOWER_SECONDS))
        reason = why if rank == rise else self.why
        if rank == 0:
            trend = self._trend(t, values)
            if trend:
                rank, reason = 1, trend
            else:
                reason = why
        self._set(t, rank, reason)
        return self._answer()

    def _recent(self, t, seconds):
        return [entry for entry in self.history if entry[0] >= t - seconds]

    def _held(self, t, seconds, test):
        """True if the series reaches back `seconds` and every measurement in that time passes."""
        return t - self.history[0][0] >= seconds and all(test(entry) for entry in self._recent(t, seconds))

    def _trend(self, t, values):
        """A sentence if free memory has fallen minute after minute and would run short soon."""
        minutes = [[entry[3] for entry in self.history if t - 60 * (n + 1) < entry[0] <= t - 60 * n]
                   for n in range(TREND_MINUTES)]
        if t - self.history[0][0] < 60 * TREND_MINUTES - 1 or not all(minutes):
            return None
        means = [sum(found) / len(found) for found in reversed(minutes)]  # Oldest first.
        if any(later >= earlier for earlier, later in zip(means, means[1:])):
            return None
        slope = (means[0] - means[-1]) / (TREND_MINUTES - 1)  # GB a minute.
        left = means[-1] - limits(values["ram_total_gb"])[0]
        if slope < TREND_GB_PER_MINUTE or left / slope > TREND_WARN_MINUTES:
            return None
        return (f"free memory has fallen for {TREND_MINUTES} minutes; at this rate it runs short in about "
                f"{max(1, round(left / slope))} minutes")


# ---------------------------------------------------------------- in words

ADVICE = {
    "normal": ["Memory is fine."],
    "elevated": ["Memory is getting full.",
                 "Other open programs, such as a web browser or a recorder, use memory too."],
    "high": ["Memory is nearly full, so stutters and crashes are more likely.",
             "Lower texture quality in the game's graphics options may use less.",
             "Before the next session, think about which other programs you need open."],
    "critical": ["Memory is almost used up. The game may freeze or close.",
                 "Get to a safe place in the game, so that little is lost if it does.",
                 "Lower texture quality in the game's graphics options may use less."],
    "unknown": ["Memory could not be measured, so palkit says nothing about it."],
}


def advice(state, values=None):
    """{"sentences": [...], "gc_pressure": value} for a state. Pure: nothing is read or changed.

    "gc_pressure" is what the mod's gc-pacing.pressure option takes (see docs/runtime-mod.md).
    """
    if state not in ADVICE:
        state = "unknown"
    sentences = list(ADVICE[state])
    total = _number((values or {}).get("ram_total_gb"))
    free = _number((values or {}).get("ram_available_gb"))
    if total and free is not None and state != "unknown":
        sentences.insert(1, f"{free:.1f} of {total:.1f} GB are free.")
    return {"sentences": sentences, "gc_pressure": state}
