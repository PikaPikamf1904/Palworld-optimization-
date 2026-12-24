"""The diagnosis as one HTML file: no scripts, nothing loaded from anywhere, works by double-click."""

import html
import json
import math
import statistics

from . import analysis

WIDTH, LEFT, RIGHT = 720, 46, 8
LABELS = {"menu": "menu", "loading": "loading", "stall": "freeze", "steady": "steady play"}

STYLE = """
:root{color-scheme:light;--page:#f9f9f9;--surface:#fff;--ink:#191919;--soft:#666;--grid:#e7e7e7;--axis:#c2c2c2;
--series:#257de0;--band:rgba(120,120,120,.13);--ring:rgba(11,11,11,.10)}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--ink:#efefef;--soft:#9c9c9c;
--grid:#303030;--axis:#474747;--series:#338ced;--band:rgba(160,160,160,.16);--ring:rgba(255,255,255,.10)}}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:0 auto;padding:16px}
h1{font-size:22px;margin:8px 0}h2{font-size:17px;margin:24px 0 8px}h3{font-size:15px;margin:0 0 4px}
section{background:var(--surface);border:1px solid var(--ring);border-radius:8px;padding:14px 16px;margin:10px 0}
.lead{font-size:19px;font-weight:600;margin:0 0 4px}.soft{color:var(--soft)}
.chip{font-size:12px;font-weight:600;border:1px solid var(--axis);border-radius:10px;padding:1px 8px;white-space:nowrap}
ul{margin:6px 0;padding-left:20px}
.chart{overflow-x:auto}svg{display:block;width:100%;min-width:560px;height:auto}
svg text{fill:var(--soft);font:11px system-ui,sans-serif;font-variant-numeric:tabular-nums}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.ref{stroke:var(--soft);stroke-width:1.5;stroke-dasharray:6 4}.line{fill:none;stroke:var(--series);stroke-width:2;
stroke-linejoin:round;stroke-linecap:round}.wash{fill:var(--series);opacity:.22}.band{fill:var(--band)}
.hit{fill:transparent}.hit:hover{fill:var(--band)}
.key{display:inline-block;width:14px;height:3px;background:var(--series);vertical-align:middle;margin:0 4px 0 0}
.key.area{height:10px;opacity:.3}.key.zone{height:10px;background:var(--band);border:1px solid var(--axis)}
.table{overflow-x:auto}table{border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid var(--grid);padding:4px 10px 4px 0;text-align:left}
pre{overflow-x:auto;font-size:12px}summary{cursor:pointer;color:var(--soft)}
"""


def e(value):
    return html.escape(str(value), quote=True)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _buckets(timeline, most=600):
    """At most `most` points: long recordings share one point between neighbouring seconds."""
    size = max(1, math.ceil(len(timeline) / most))
    result = []
    for start in range(0, len(timeline), size):
        rows = timeline[start:start + size]
        point = {"t": rows[0]["t"], "label": max((r["label"] for r in rows), key=["steady", "menu", "stall", "loading"].index)}
        for key, pick in (("median", statistics.median), ("max", max), ("ram_available_gb", min)):
            values = [r[key] for r in rows if _number(r.get(key))]
            if values:
                point[key] = pick(values)
        result.append(point)
    return result, size


def _ticks(top):
    step = next(s for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000) if top / s <= 5)
    return [step * n for n in range(int(top / step) + 1)]


def _chart(points, length, top, height, lines, reference, title):
    """One SVG: segment shading, grid, the given series and a dashed reference line.

    `reference` is (value, name, offset of the name from the line), placed where data is unlikely."""
    bottom = height - 20
    wide = WIDTH - LEFT - RIGHT

    def x(t):
        return LEFT + wide * t / max(1, length)

    def y(value):
        return bottom - (bottom - 16) * min(value, top) / top

    out = [f'<svg viewBox="0 0 {WIDTH} {height}" role="img" aria-label="{e(title)}">']
    start = 0
    for index in range(1, len(points) + 1):
        if index < len(points) and points[index]["label"] == points[start]["label"]:
            continue
        name, left = points[start]["label"], x(points[start]["t"])
        right = x(points[index]["t"] if index < len(points) else length)
        if name != "steady":
            out.append(f'<rect class="band" x="{left:.1f}" y="16" width="{right - left:.1f}" height="{bottom - 16}"/>')
            if right - left > 40:
                out.append(f'<text x="{left + 3:.1f}" y="12">{e(LABELS[name])}</text>')
        start = index
    for tick in _ticks(top):
        out.append(f'<line class="grid" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(tick):.1f}" y2="{y(tick):.1f}"/>'
                   f'<text x="{LEFT - 6}" y="{y(tick) + 4:.1f}" text-anchor="end">{tick}</text>')
    for tick in _ticks(length)[1:]:
        anchor = "end" if x(tick) > WIDTH - 30 else "middle"
        out.append(f'<text x="{x(tick):.1f}" y="{height - 5}" text-anchor="{anchor}">{tick} s</text>')
    out.append(f'<line class="axis" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{bottom}" y2="{bottom}"/>')
    middle = [(x(p["t"] + 0.5), p) for p in points]
    for kind, key, base in lines:
        run = [(at, p) for at, p in middle if key in p]
        if not run:
            continue
        upper = " ".join(f"{at:.1f},{y(p[key]):.1f}" for at, p in run)
        if kind == "wash":
            lower = " ".join(f"{at:.1f},{y(p[base]):.1f}" for at, p in reversed(run))
            out.append(f'<polygon class="wash" points="{upper} {lower}"/>')
        else:
            out.append(f'<polyline class="line" points="{upper}"/>')
    value, name, offset = reference
    if value <= top:
        out.append(f'<line class="ref" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>'
                   f'<text x="{WIDTH - RIGHT - 2}" y="{y(value) + offset:.1f}" text-anchor="end">{e(name)}</text>')
    return out, x, y


def _hits(points, length, x, height, describe):
    """An invisible strip over each point; the browser shows its title on hover."""
    out = []
    for index, point in enumerate(points):
        left = x(point["t"])
        right = x(points[index + 1]["t"] if index + 1 < len(points) else length)
        out.append(f'<rect class="hit" x="{left:.1f}" y="16" width="{max(0.5, right - left):.1f}" height="{height - 36}">'
                   f'<title>{e(describe(point))}</title></rect>')
    return out


def frame_chart(timeline):
    points, size = _buckets(timeline)
    with_frames = [p for p in points if "median" in p]
    if len(with_frames) < 2:
        return ""
    length = timeline[-1]["t"] + 1  # Seconds since the capture began.
    ordered = sorted(p["max"] for p in with_frames)
    top = max(50.0, 1.3 * ordered[int(0.95 * (len(ordered) - 1))], 1.2 * max(p["median"] for p in with_frames))
    top = math.ceil(top / 10) * 10
    out, x, _ = _chart(points, length, top, 220, [("wash", "max", "median"), ("line", "median", None)],
                       (1000 / 30, "30 FPS", 12), "Frame time, second by second")
    worst = max(with_frames, key=lambda p: p["max"])
    if worst["max"] > top:
        at = x(worst["t"] + 0.5)
        anchor, shift = ("end", -5) if at > WIDTH - 90 else ("start", 5)
        out.append(f'<path class="wash" style="opacity:1" d="M{at - 4:.1f},22 L{at + 4:.1f},22 L{at:.1f},15 Z"/>'
                   f'<text x="{at + shift:.1f}" y="27" text-anchor="{anchor}">{worst["max"] / 1000:.1f} s</text>')

    def describe(p):
        text = f"{p['t']} s, {LABELS[p['label']]}"
        if "median" in p:
            text += f": typical frame {p['median']:.0f} ms, slowest {p['max']:.0f} ms"
        return text
    out += _hits(points, length, x, 220, describe) + ["</svg>"]
    note = f" Each point covers {size} seconds." if size > 1 else ""
    return ('<h2>Frame time</h2><section><p class="soft">Milliseconds per frame; lower is smoother.' + note + "</p>"
            '<p><span class="key"></span>typical frame &nbsp; <span class="key area"></span>up to the slowest frame &nbsp; '
            '<span class="key zone"></span>not steady play</p>'
            f'<div class="chart">{"".join(out)}</div></section>')


def memory_chart(timeline):
    points, _ = _buckets(timeline)
    values = [p["ram_available_gb"] for p in points if "ram_available_gb" in p]
    if len(values) < 2:
        return ""
    length = timeline[-1]["t"] + 1
    top = max(2, math.ceil(max(values)))
    out, x, _ = _chart(points, length, top, 150, [("line", "ram_available_gb", None)], (1.5, "1.5 GB: low", -4),
                       "Free memory, second by second")

    def describe(p):
        return f"{p['t']} s: " + (f"{p['ram_available_gb']:.1f} GB free" if "ram_available_gb" in p else "no data")
    out += _hits(points, length, x, 150, describe) + ["</svg>"]
    return ('<h2>Free memory</h2><section><p class="soft">Gigabytes of memory still free on the PC.</p>'
            f'<div class="chart">{"".join(out)}</div></section>')


def _table(header, rows):
    head = "".join(f"<th>{e(c)}</th>" for c in header)
    body = "".join("<tr>" + "".join(f"<td>{e('-' if c is None else c)}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="table"><table><tr>{head}</tr>{body}</table></div>'


def render(result):
    summary = result["summary"]
    status = result.get("status") or {}
    when = str(status.get("started") or result["recording"])
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        f"<title>palkit diagnosis</title><style>{STYLE}</style></head><body><main><h1>Diagnosis</h1>",
        f'<p class="soft">Recording {e(when)}: {e(result["seconds"])} s, of which {e(result["gameplay_seconds"])} s of play.</p>',
        f'<section><p class="lead">{e(summary["headline"])}</p><p><span class="chip">{e(summary["confidence"])} confidence</span></p>']
    parts += [f"<p>Also: {e(text)}.</p>" for text in summary["also"]]
    parts.append(f'<p><strong>Do this next:</strong> {e(summary["action"])}</p>')
    parts += [f'<p class="soft">{e(note)}</p>' for note in summary["notes"]]
    parts.append("</section>")
    parts.append(frame_chart(result["timeline"]) + memory_chart(result["timeline"]))
    parts.append("<h2>Findings</h2>")
    for finding in result["findings"]:
        evidence = "".join(f"<li>{e(text)}</li>" for text in finding["evidence"])
        parts.append(
            f'<section><h3>{e(finding["title"])} <span class="chip">{e(finding["confidence"])}</span></h3>'
            f"<ul>{evidence}</ul><p><strong>Next:</strong> {e(finding['action'])}</p>"
            f"<details><summary>Could it be something else?</summary><ul>"
            + "".join(f"<li>{e(text)}</li>" for text in finding["alternatives"])
            + f'</ul><p class="soft">How sure: {e(finding["rule"])}</p></details></section>')
    if not result["findings"]:
        parts.append("<section>No findings.</section>")
    parts.append(f'<h2>For developers</h2><section><p class="soft">{e(analysis.program_line(result["facts"]))}</p>'
                 "<details><summary>Parts of the recording</summary>")
    parts.append(_table(("From (s)", "To (s)", "Part", "FPS", "Longest (ms)", "Graphics busy (%)", "Game memory (GB)"),
                        [[p[k] for k in ("from", "to", "label", "fps", "longest_ms", "gpu_busy_pct", "game_ram_change_gb")]
                         for p in result["segments"][:200]]))
    parts.append("</details><details><summary>Numbers</summary>")
    keys = ("avg_fps", "median_fps", "low_1pct_fps", "low_01pct_fps", "p95_ms", "p99_ms", "stutters_per_min", "hitches_per_min")
    parts.append(_table(("Set", "Avg FPS", "Median", "1% low", "0.1% low", "P95 ms", "P99 ms", "Stutters/min", "Hitches/min"),
                        [[name, *(values[k] for k in keys)] for name, values in result["metrics"].items() if values]))
    extra = {"runtime": result["runtime"], "facts": result["facts"]}
    parts.append("</details><details><summary>Runtime mod and facts about this PC</summary>"
                 f"<pre>{e(json.dumps(extra, indent=1, ensure_ascii=False))}</pre></details></section>")
    parts.append('<p class="soft">Made on this PC by palkit. It was not sent anywhere. These are rules of thumb that say '
                 "what to try first; they do not prove a cause or promise a higher frame rate.</p></main></body></html>\n")
    return "".join(parts)
