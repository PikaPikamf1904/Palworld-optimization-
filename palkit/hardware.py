"""What kind of PC this is, and which frame rate is a sensible goal for it. Names and numbers only; no guesses
about speed: a goal comes from a recording whenever there is one."""

import re

from . import tuner

INTEGRATED = re.compile(r"iris|uhd graphics|\bhd graphics|radeon(\(tm\))? (vega \d+ |rx vega \d+ )?graphics|radeon(\(tm\))? \d{3}m\b|"
                        r"arc(\(tm\))? (graphics|1[34]0[vt])|adreno", re.I)
CARD = re.compile(r"geforce|quadro|\brtx\b|\bgtx\b|radeon(\(tm\))? (rx|pro) |\barc(\(tm\))? [ab]\d{3}", re.I)
NOT_REAL = re.compile(r"basic (display|render)|virtual|remote|parsec|mirror|displaylink|citrix|vmware|qxl", re.I)
KINDS = {
    "integrated": "Integrated graphics that share the PC's memory",
    "card": "A graphics card with its own memory",
    "steam-machine": "Probably a Steam Machine",
    "unknown": "Not recognised",
}
PROFILE = {"integrated": "potato", "card": "vanilla-plus", "steam-machine": "steam-machine", "unknown": "vanilla-plus"}


def _vram(text):
    found = re.search(r"([\d.]+) GB VRAM", text)
    return float(found[1]) if found else None


def kind_of(info):
    """(kind, name of the graphics chip) from system.hardware()."""
    names = info.get("gpu") or []
    names = [str(n) for n in ([names] if isinstance(names, str) else names) if n and not NOT_REAL.search(str(n))]
    if re.search(r"steamos", str(info.get("os") or ""), re.I):
        # Valve lists 8 GB of graphics memory and an AMD chip (docs/steam-machine.md). A Steam Deck has far less.
        for name in names:
            if name.lower().startswith("0x1002") and 7 <= (_vram(name) or 0) <= 9:
                return "steam-machine", name
    for name in names:
        if CARD.search(name) and not re.search(r"arc(\(tm\))? graphics", name, re.I):
            return "card", name
    for name in names:
        if INTEGRATED.search(name):
            return "integrated", name
    for name in names:  # Linux gives numbers instead of names, but says how much memory of its own a chip has.
        own = _vram(name)
        if own is not None:
            return ("card" if own >= 3.5 else "integrated"), name
    return "unknown", names[0] if names else ""


def is_nvidia(info):
    return bool(re.search(r"nvidia|geforce|0x10de", kind_of(info or {})[1], re.I))


def describe(info, record=None):
    """What the screens show about this PC."""
    info = info or {}
    kind, name = kind_of(info)
    names = info.get("gpu") or []
    names = [names] if isinstance(names, str) else [str(n) for n in names]
    notes = []
    if kind == "integrated":
        notes.append("The graphics chip uses the PC's ordinary memory, so other programs take memory away from the game's picture.")
    if kind == "card" and any(INTEGRATED.search(n) for n in names):
        notes.append("This PC has two graphics chips. If the game is very slow, check in Windows' graphics settings that it uses the card.")
    if kind == "steam-machine":
        notes.append("Recognised by its system, chip maker and graphics memory. Nothing has been tested on one yet.")
    ram = info.get("ram_gb")
    if isinstance(ram, (int, float)) and ram < 17:
        notes.append("16 GB of memory is the game's minimum. Free memory matters here.")
    return {"kind": kind, "what": KINDS[kind], "gpu": re.sub(r" \| driver.*", "", name), "cpu": info.get("cpu") or "",
            "ram_gb": ram, "os": info.get("os") or "", "profile": PROFILE[kind], "notes": notes,
            "target": target(kind, record)}


def target(kind, record=None):
    """{"fps", "why", "measured"}: the goal to suggest. A recording counts for more than the kind of PC."""
    metrics = (record or {}).get("metrics") or {}
    median, p95 = metrics.get("median_fps"), metrics.get("p95_ms")
    if median and p95:
        if record.get("limit") == "frame-limit":
            cap = record.get("context", {}).get("frame_limit") or round(median)
            return {"fps": tuner.nearest(cap), "measured": True, "why":
                    f"The last recording was held at about {median:.0f} FPS by a frame limit, so more may be possible. "
                    "Turn the limit off for one recording to find out."}
        held = [fps for fps in tuner.TARGETS if p95 <= tuner.budget_ms(fps) * 1.02]
        near = [fps for fps in tuner.TARGETS if median < fps <= median * 1.25]
        if near and (not held or near[0] > held[-1]):
            return {"fps": near[0], "measured": True, "why": f"The last recording ran at about {median:.0f} FPS. "
                    f"{near[0]} is the next step within reach."}
        if held:
            return {"fps": held[-1], "measured": True, "why":
                    f"In the last recording 95 of 100 frames were fast enough for a steady {held[-1]} FPS."}
        why = "Its slower frames still took too long for a steady 30." if median >= 30 else \
            "30 is the lowest goal palkit offers, and it may be out of reach on this PC."
        return {"fps": 30, "measured": True, "why": f"The last recording ran at about {median:.0f} FPS. {why}"}
    if kind == "integrated":
        return {"fps": 30, "measured": False, "why": "A usual goal for integrated graphics. Not measured on this PC yet."}
    return {"fps": 60, "measured": False, "why": "A usual goal. Not measured on this PC yet."}
