"""The diagnosis as one HTML file that works by double-click and loads nothing from anywhere.

Everything can be read without a script. The one script (fixed text, allowed by its hash in the page's
Content-Security-Policy) adds hover details, zoom and filters. Everything that came from the PC, a log or the
game is escaped, or handed to the script as data that it only ever writes as text.
"""

import base64
import hashlib
import html
import json
import math
import statistics

from . import analysis, history

LABELS = {"menu": "menu", "loading": "loading", "stall": "freeze", "steady": "steady play"}
# The kinds of a hitch, in the words of the worst-moments table.
KINDS = {"loading": "area loading", "memory": "memory short", "storage": "drive busy", "streaming": "game memory growing",
         "alone": "nothing else showing"}
MOST_POINTS = 1200
TIME_LABELS = 5

STYLE = """
:root{color-scheme:light;--page:#f4f4f3;--surface:#fff;--ink:#191919;--soft:#5f5f5f;--grid:#e4e4e2;--axis:#b9b9b6;
--one:#257de0;--two:#f47230;--band:rgba(110,110,110,.13);--line:rgba(11,11,11,.12);--accent:#1b64be}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#121315;--surface:#1d1f22;--ink:#ececec;--soft:#a2a2a2;
--grid:#303236;--axis:#50535a;--one:#338ced;--two:#e76624;--band:rgba(170,170,170,.13);--line:rgba(255,255,255,.11);
--accent:#6aabf1}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:1rem/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
overflow-wrap:break-word}
@media(min-width:1600px){html{font-size:21px}}
main{max-width:60rem;margin:0 auto;padding:1rem}
h1{font-size:1.5rem;margin:.5rem 0 0}h2{font-size:1.15rem;margin:1.6rem 0 .5rem}h3{font-size:1rem;margin:0 0 .25rem}
section{background:var(--surface);border:1px solid var(--line);border-radius:.5rem;padding:.9rem 1rem;margin:.6rem 0}
p{margin:.4rem 0}ul{margin:.4rem 0;padding-left:1.2rem}a{color:var(--accent)}
.lead{font-size:1.35rem;line-height:1.3;font-weight:650;margin:0 0 .4rem}.soft{color:var(--soft)}
.next{border-left:.25rem solid var(--accent);padding-left:.75rem;margin:.7rem 0}
.chip{display:inline-block;font-size:.75rem;font-weight:600;border:1px solid var(--axis);border-radius:1rem;
padding:0 .55rem;white-space:nowrap;vertical-align:middle}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(8rem,1fr));gap:.5rem;margin:.6rem 0}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:.5rem;padding:.55rem .75rem}
.tile b{display:block;font-size:1.6rem;line-height:1.25;font-weight:650}.tile span{font-size:.8rem;color:var(--soft)}
.tools{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin:.3rem 0}
button{font:inherit;font-size:.9rem;min-height:2.5rem;min-width:2.75rem;padding:.2rem .8rem;border-radius:.4rem;
border:1px solid var(--axis);background:var(--surface);color:var(--ink);cursor:pointer}
button:hover{border-color:var(--accent)}
:focus-visible{outline:.18rem solid var(--accent);outline-offset:2px}
label.pick{display:inline-flex;gap:.35rem;align-items:center;min-height:2.5rem;margin-right:.8rem;font-size:.9rem}
label.pick input{width:1.15rem;height:1.15rem;accent-color:var(--accent)}
.js{display:none}.ready div.js{display:flex}.ready button.js{display:inline-block}
figure{margin:.9rem 0 0}figcaption{font-weight:600}
.keys{font-size:.8rem;color:var(--soft);display:flex;flex-wrap:wrap;gap:.1rem 1rem}
.key{display:inline-block;width:1rem;height:.2rem;background:var(--one);vertical-align:middle;margin-right:.35rem}
.key.two{background:var(--two)}.key.area{height:.7rem;opacity:.3}
.key.zone{height:.7rem;background:var(--band);border:1px solid var(--axis)}
.key.ref{height:0;background:none;border-top:2px dashed var(--soft)}
.key.mark{width:.2rem;height:.7rem;background:var(--ink)}
.frame{display:grid;grid-template-columns:2.6rem minmax(0,1fr);column-gap:.35rem;margin-top:.3rem}
.ylab{display:flex;flex-direction:column;justify-content:space-between;align-items:flex-end;height:11rem;
font-size:.72rem;color:var(--soft);line-height:1;font-variant-numeric:tabular-nums}
.plot{position:relative;height:11rem;touch-action:pan-y;cursor:crosshair}
.plot svg{display:block;width:100%;height:100%;overflow:hidden}
.short .ylab,.short .plot{height:7.5rem}
.xlab{grid-column:2;display:flex;justify-content:space-between;font-size:.72rem;color:var(--soft);
font-variant-numeric:tabular-nums;padding-top:.2rem}
.grid{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--axis);stroke-width:1}
.ref{stroke:var(--soft);stroke-width:1.5;stroke-dasharray:6 4}
.one,.two{fill:none;stroke:var(--one);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.two{stroke:var(--two)}
.wash{fill:var(--one);opacity:.22}.band{fill:var(--band)}
.mo{stroke:var(--ink);stroke-width:2}.ev{stroke:var(--soft);stroke-width:2}
line,polyline{vector-effect:non-scaling-stroke}.off{display:none}
.cross{position:absolute;top:0;bottom:0;width:1px;background:var(--ink);opacity:.55;pointer-events:none;display:none}
.tip{position:absolute;top:0;z-index:2;background:var(--surface);border:1px solid var(--axis);border-radius:.35rem;
padding:.3rem .55rem;font-size:.8rem;line-height:1.35;pointer-events:none;display:none;max-width:16rem;
width:max-content;box-shadow:0 .2rem .8rem rgba(0,0,0,.25)}
.table{overflow-x:auto}table{border-collapse:collapse;font-size:.85rem;font-variant-numeric:tabular-nums;min-width:100%}
th,td{border-bottom:1px solid var(--grid);padding:.3rem .8rem .3rem 0;text-align:left;vertical-align:top}
th{color:var(--soft);font-weight:600}tr.off{display:none}
pre{overflow-x:auto;font-size:.75rem}summary{cursor:pointer;color:var(--soft);min-height:2.25rem;padding-top:.35rem}
footer{font-size:.85rem;color:var(--soft);margin:1.2rem 0}
"""

SCRIPT = """
(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("data").textContent);
  var full = Math.max(1, data.length), view = [0, full], cursor = null, down = null;
  function all(query) { return Array.prototype.slice.call(document.querySelectorAll(query)); }
  var plots = all(".plot");
  function clock(s) {
    s = Math.max(0, Math.round(s));
    return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2);
  }
  function hide() { all(".cross,.tip").forEach(function (el) { el.style.display = "none"; }); }
  function draw() {
    var wide = view[1] - view[0];
    plots.forEach(function (p) { p.querySelector("svg").setAttribute("viewBox", view[0] + " 0 " + wide + " 100"); });
    all(".xlab").forEach(function (row) {
      var n = row.children.length;
      Array.prototype.forEach.call(row.children, function (span, i) {
        span.textContent = clock(view[0] + wide * i / (n - 1));
      });
    });
    var range = document.getElementById("range");
    range.textContent = view[0] <= 0 && view[1] >= full ? "Whole recording"
      : "Showing " + clock(view[0]) + " to " + clock(view[1]);
    hide();
  }
  function show(width, centre) {
    var w = Math.min(full, Math.max(Math.min(10, full), width));
    var start = Math.min(full - w, Math.max(0, centre - w / 2));
    view = [start, start + w];
    draw();
  }
  function zoom(factor) {
    var mid = cursor !== null && cursor >= view[0] && cursor <= view[1] ? cursor : (view[0] + view[1]) / 2;
    show((view[1] - view[0]) * factor, mid);
  }
  function move(part) { show(view[1] - view[0], (view[0] + view[1]) / 2 + (view[1] - view[0]) * part); }
  function nearest(t) {
    var low = 0, high = data.points.length - 1;
    while (low < high) {
      var mid = (low + high + 1) >> 1;
      if (data.points[mid][0] <= t) { low = mid; } else { high = mid - 1; }
    }
    return data.points[low];
  }
  function wanted(name) {
    var box = document.querySelector("input[data-filter='" + name + "']");
    return !box || box.checked;
  }
  function lines(p) {
    var out = [clock(p[0]) + ", " + p[1]];
    if (p[2] !== null) { out.push("typical frame " + Math.round(p[2]) + " ms, slowest " + Math.round(p[3]) + " ms"); }
    if (p[4] !== null) { out.push("free memory " + p[4].toFixed(1) + " GB"); }
    if (p[5] !== null) { out.push("game memory " + p[5].toFixed(1) + " GB"); }
    if (p[6] !== null) { out.push("graphics chip busy " + Math.round(p[6]) + "%"); }
    data.events.filter(function (e) { return Math.abs(e[0] - p[0]) <= 2 && wanted(e[1]); })
      .slice(0, 4).forEach(function (e) { out.push("near: " + e[2]); });
    return out;
  }
  function point(plot, t) {
    cursor = Math.max(0, Math.min(full, t));
    hide();
    if (!data.points.length || cursor < view[0] || cursor > view[1]) { return; }
    var at = (cursor - view[0]) / (view[1] - view[0]);
    plots.forEach(function (p) {
      var cross = p.querySelector(".cross");
      cross.style.left = (100 * at) + "%";
      cross.style.display = "block";
    });
    var tip = plot.querySelector(".tip");
    tip.textContent = "";
    lines(nearest(cursor)).forEach(function (text) {
      var row = document.createElement("div");
      row.textContent = text;
      tip.appendChild(row);
    });
    tip.style.left = "0px";
    tip.style.display = "block";
    var x = at * plot.clientWidth, width = tip.offsetWidth;
    var left = x + 12 + width > plot.clientWidth ? x - width - 12 : x + 12;
    tip.style.left = Math.max(0, Math.min(plot.clientWidth - width, left)) + "px";
  }
  function timeAt(plot, event) {
    var box = plot.getBoundingClientRect();
    return view[0] + (view[1] - view[0]) * Math.max(0, Math.min(1, (event.clientX - box.left) / box.width));
  }
  plots.forEach(function (plot) {
    plot.addEventListener("pointermove", function (e) { point(plot, timeAt(plot, e)); });
    plot.addEventListener("pointerleave", hide);
    plot.addEventListener("pointerdown", function (e) { down = timeAt(plot, e); point(plot, down); });
    plot.addEventListener("pointercancel", function () { down = null; });
    plot.addEventListener("pointerup", function (e) {
      var up = timeAt(plot, e);
      if (down !== null && Math.abs(up - down) > (view[1] - view[0]) * 0.05) {
        show(Math.abs(up - down), (up + down) / 2);
      }
      down = null;
    });
    plot.addEventListener("focus", function () { point(plot, cursor === null ? view[0] : cursor); });
    plot.addEventListener("blur", hide);
    plot.addEventListener("keydown", function (e) {
      var step = Math.max(data.step, (view[1] - view[0]) / 100), next = cursor === null ? view[0] : cursor;
      if (e.key === "ArrowLeft") { next -= step; }
      else if (e.key === "ArrowRight") { next += step; }
      else if (e.key === "+" || e.key === "=") { zoom(0.5); }
      else if (e.key === "-") { zoom(2); }
      else if (e.key === "0") { view = [0, full]; draw(); }
      else if (e.key === "Escape") { hide(); return; }
      else { return; }
      e.preventDefault();
      next = Math.max(0, Math.min(full, next));
      if (next < view[0] || next > view[1]) { show(view[1] - view[0], next); }
      point(plot, next);
    });
  });
  var actions = { in: function () { zoom(0.5); }, out: function () { zoom(2); },
    earlier: function () { move(-0.5); }, later: function () { move(0.5); },
    all: function () { view = [0, full]; draw(); } };
  all("button[data-do]").forEach(function (b) { b.addEventListener("click", actions[b.getAttribute("data-do")]); });
  all("button[data-at]").forEach(function (b) {
    b.addEventListener("click", function () {
      var at = Number(b.getAttribute("data-at"));
      show(30, at);
      plots[0].focus({ preventScroll: true });
      plots[0].scrollIntoView({ block: "center" });
      point(plots[0], at);
    });
  });
  all("input[data-filter]").forEach(function (box) {
    box.addEventListener("change", function () {
      all("." + box.getAttribute("data-filter")).forEach(function (el) { el.classList.toggle("off", !box.checked); });
      hide();
    });
  });
  document.body.classList.add("ready");
  draw();
}());
"""


def _hash(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii") + "'"


def policy():
    return (f"default-src 'none'; style-src {_hash(STYLE)}; script-src {_hash(SCRIPT)}; base-uri 'none'; "
            "form-action 'none'")


def e(value):
    return html.escape(str(value), quote=True)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clock(seconds):
    seconds = max(0, round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _buckets(timeline, most=MOST_POINTS):
    """At most `most` points: long recordings share one point between neighbouring seconds."""
    size = max(1, math.ceil(len(timeline) / most))
    order = ["steady", "menu", "stall", "loading"]
    picks = (("median", statistics.median), ("max", max), ("ram_available_gb", min), ("game_ram_gb", max),
             ("gpu", statistics.median))
    result = []
    for start in range(0, len(timeline), size):
        rows = timeline[start:start + size]
        point = {"t": rows[0]["t"], "label": max((r.get("label") for r in rows if r.get("label") in order),
                                                 key=order.index, default="steady")}
        for key, pick in picks:
            values = [r[key] for r in rows if _number(r.get(key))]
            if values:
                point[key] = pick(values)
        result.append(point)
    return result, size


def _scale(highest):
    """(top, step) so that the grid lines are evenly spaced, at most four steps."""
    step = next((s for s in (0.5, 1, 2, 4, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000)
                 if highest / s <= 4), highest / 4)
    return step * max(1, math.ceil(highest / step)), step


def _plot(points, size, length, highest, series, title, reference=None, marks=(), events=(), short=False):
    """One chart. `series` is [(class, key)], or ("wash", upper key, lower key) for the shaded range.

    Seconds are the SVG's x units and the SVG is stretched to fit, so the script zooms by changing the viewBox.
    All text is outside the SVG, where it keeps its size on every screen.
    """
    top, step = _scale(highest)

    def y(value):
        return f"{100 - 100 * max(0, min(value, top)) / top:.2f}"

    out = [f'<svg viewBox="0 0 {length} 100" preserveAspectRatio="none" role="img" aria-label="{e(title)}">']
    start = 0
    for index in range(1, len(points) + 1):
        if index < len(points) and points[index]["label"] == points[start]["label"]:
            continue
        if points[start]["label"] != "steady":
            end = points[index]["t"] if index < len(points) else length
            out.append(f'<rect class="band zones" x="{points[start]["t"]}" y="0" '
                       f'width="{end - points[start]["t"]}" height="100"/>')
        start = index
    ticks = [step * n for n in range(int(round(top / step)) + 1)]
    out += [f'<line class="{"grid" if t else "axis"}" x1="0" x2="{length}" y1="{y(t)}" y2="{y(t)}"/>' for t in ticks]
    for kind, key, *base in series:
        run = []
        for point in points + [{}]:  # A gap in the data stays a gap.
            if key in point:
                run.append(point)
                continue
            if run:
                upper = " ".join(f"{p['t'] + size / 2:g},{y(p[key])}" for p in run)
                if kind == "wash":
                    lower = " ".join(f"{p['t'] + size / 2:g},{y(p.get(base[0], 0))}" for p in reversed(run))
                    out.append(f'<polygon class="wash" points="{upper} {lower}"/>')
                else:
                    out.append(f'<polyline class="{kind}" points="{upper}"/>')
                run = []
    if reference is not None and reference <= top:
        out.append(f'<line class="ref" x1="0" x2="{length}" y1="{y(reference)}" y2="{y(reference)}"/>')
    out += [f'<line class="mo moments" x1="{at:g}" x2="{at:g}" y1="0" y2="9"/>' for at in marks]
    out += [f'<line class="ev {group}" x1="{at:g}" x2="{at:g}" y1="91" y2="100"/>' for at, group in events]
    out.append("</svg>")
    labels = "".join(f"<span>{t:g}</span>" for t in reversed(ticks))
    times = "".join(f"<span>{_clock(length * n / (TIME_LABELS - 1))}</span>" for n in range(TIME_LABELS))
    return (f'<div class="frame{" short" if short else ""}"><div class="ylab" aria-hidden="true">{labels}</div>'
            f'<div class="plot" tabindex="0" aria-label="{e(title)}. Arrow keys move, plus and minus zoom.">'
            f'{"".join(out)}<div class="cross"></div><div class="tip" role="status"></div></div>'
            f'<div class="xlab" aria-hidden="true">{times}</div></div>')


def _figure(caption, keys, plot):
    legend = "".join(f'<span><span class="key {kind}"></span>{e(text)}</span>' for kind, text in keys)
    return f'<figure><figcaption>{e(caption)}</figcaption><div class="keys">{legend}</div>{plot}</figure>'


def _marker_key(marks, events):
    parts = (["worst moments (marks at the top)"] if marks else []) + (["mod events (bottom)"] if events else [])
    return [("mark", ", ".join(parts))] if parts else []


def frame_chart(timeline, marks=(), events=()):
    points, size = _buckets(timeline)
    with_frames = [p for p in points if "median" in p]
    if len(with_frames) < 2:
        return ""
    length = timeline[-1]["t"] + 1  # Seconds since the capture began.
    # The scale follows play: a loading screen's long frames would flatten everything else.
    played = [p for p in with_frames if p["label"] in ("steady", "stall")] or with_frames
    ordered = sorted(p["max"] for p in played)
    highest = max(50.0, 1.3 * ordered[int(0.95 * (len(ordered) - 1))], 1.2 * max(p["median"] for p in played))
    plot = _plot(points, size, length, highest, [("wash", "max", "median"), ("one", "median")],
                 "Frame time, second by second", 1000 / 30, marks, events)
    worst = max(with_frames, key=lambda p: p["max"])
    keys = [("", "typical frame"), ("area", "up to the slowest frame"), ("ref", "33 ms is 30 FPS"),
            ("zone", "not steady play")] + _marker_key(marks, events)
    note = f"Each point covers {size} seconds. " if size > 1 else ""
    if worst["max"] > _scale(highest)[0]:
        note += f"The tallest spike, {worst['max'] / 1000:.1f} s at {_clock(worst['t'])}, is cut off."
    return _figure("Frame time in milliseconds (lower is smoother)", keys,
                   plot + (f'<p class="soft">{note.strip()}</p>' if note else ""))


def memory_chart(timeline, marks=(), events=()):
    points, size = _buckets(timeline)
    free = [p["ram_available_gb"] for p in points if "ram_available_gb" in p]
    if len(free) < 2:
        return ""
    game = [p["game_ram_gb"] for p in points if "game_ram_gb" in p]
    plot = _plot(points, size, timeline[-1]["t"] + 1, max([2, *free, *game]),
                 [("one", "ram_available_gb"), ("two", "game_ram_gb")], "Memory, second by second", 1.5,
                 marks, events, short=True)
    keys = [("", "free on the PC")] + ([("two", "used by the game")] if game else []) + [("ref", "1.5 GB free is low")]
    return _figure("Memory in gigabytes", keys, plot)


def graphics_chart(timeline, marks=(), events=()):
    points, size = _buckets(timeline)
    if sum("gpu" in p for p in points) < 2:
        return ""
    plot = _plot(points, size, timeline[-1]["t"] + 1, 100, [("one", "gpu")], "Graphics chip busy, second by second",
                 None, marks, events, short=True)
    return _figure("Graphics chip busy, percent of each frame", [("", "near 100 means it is the slow part")], plot)


def _table(header, rows, raw=(), classes=()):
    """A table. Columns whose number is in `raw` already hold HTML. `classes` names each row for the filters."""
    head = "".join(f"<th>{e(c)}</th>" for c in header)
    body = ""
    for number, cells in enumerate(rows):
        kind = classes[number] if classes else ""
        body += (f'<tr class="{e(kind)}">' if kind else "<tr>") + "".join(
            f"<td>{c if n in raw else e('-' if c is None else c)}</td>" for n, c in enumerate(cells)) + "</tr>"
    return f'<div class="table"><table><tr>{head}</tr>{body}</table></div>'


def _tiles(result):
    metrics = result.get("metrics") or {}
    numbers = metrics.get("steady") or metrics.get("played")
    if not numbers or any(f.get("id") == "not-gameplay" for f in result["findings"]):
        return ""
    stutter = result.get("stutter") or {}
    tiles = [(f"{numbers['avg_fps']:.0f}", "average FPS"), (f"{numbers['median_fps']:.0f}", "typical FPS (median)"),
             (f"{numbers['low_1pct_fps']:.0f}", "slowest 1% of play, FPS"),
             (f"{numbers['low_01pct_fps']:.0f}", "slowest 0.1%, FPS"),
             (f"{numbers['p95_ms']:.0f} ms", "95 of 100 frames are faster"),
             (f"{numbers['p99_ms']:.0f} ms", "99 of 100 frames are faster")]
    if _number(stutter.get("per_min")):
        tiles.append((f"{stutter['per_min']:g}", f"hitches over {stutter['threshold_ms']:.0f} ms per minute"))
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><b>{e(value)}</b><span>{e(label)}</span></div>' for value, label in tiles) + "</div>"


def _joined(value):
    if isinstance(value, dict):
        value = list(value)
    return ", ".join(str(v) for v in value) if isinstance(value, list) else value


def _hardware(result):
    context = (result.get("record") or {}).get("context") or {}
    quality = context.get("quality") or {}
    rows = [("Processor, graphics, memory", context.get("hardware")), ("Resolution", context.get("resolution")),
            ("Quality levels (0 is lowest)", ", ".join(f"{k.replace('Quality', '')} {v}" for k, v in quality.items())),
            ("Upscaling", context.get("upscaling")),
            ("V-Sync", {True: "on", False: "off"}.get(context.get("vsync"))),
            ("Frame limit", context.get("frame_limit")), ("palkit profile", context.get("profile")),
            ("Runtime modules on", _joined(context.get("modules"))), ("Mods on", _joined(context.get("mods"))),
            ("Power", {True: "battery", False: "plugged in"}.get(context.get("on_battery"))),
            ("Game build", context.get("game_build")), ("palkit version", context.get("palkit"))]
    rows = [(name, value) for name, value in rows if value not in (None, "")]
    return _table(("What", "Value"), rows) if rows else '<p class="soft">Nothing about this PC was recorded.</p>'


def _earlier(record, earlier):
    """This session next to the last few, with what keeps each one from being a fair comparison."""
    if not record or not earlier:
        return '<p class="soft">There is no earlier session to compare with yet.</p>'

    def row(found, name):
        numbers = found.get("metrics") or {}

        def value(key, form):
            return form.format(numbers[key]) if _number(numbers.get(key)) else None

        return [name, value("avg_fps", "{:.0f}"), value("low_1pct_fps", "{:.0f}"), value("p99_ms", "{:.0f} ms"),
                value("ram_free_min_gb", "{:.1f} GB"), found.get("limit")]

    rows = [row(record, "this one")]
    notes = []
    for found in earlier[:5]:
        when = str(found.get("when") or found.get("id"))[:16].replace("T", " ")
        rows.append(row(found, when))
        reasons = history.differences(found, record)
        notes.append(f"<li><b>{e(when)}</b>: " + (e(" ".join(reasons[:3])) if reasons else
                     "nothing recorded speaks against comparing it with this one.") + "</li>")
    return (_table(("Session", "Average FPS", "Slowest 1%", "99th percentile", "Least free memory", "Main limit"), rows)
            + "<ul>" + "".join(notes) + "</ul>"
            + '<p class="soft">palkit cannot see where you were or what you did, so a difference between two sessions '
              "may come from the place, not from a change.</p>")


def _data(length, points, size, events):
    def pick(point, key):
        return round(point[key], 3) if key in point else None

    value = {"length": length, "step": size, "events": events,
             "points": [[p["t"], LABELS[p["label"]], pick(p, "median"), pick(p, "max"), pick(p, "ram_available_gb"),
                         pick(p, "game_ram_gb"), pick(p, "gpu")] for p in points]}
    text = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render(result, earlier=()):
    """The page. `earlier` is the history records of older sessions, newest first."""
    summary = result["summary"]
    status = result.get("status") or {}
    timeline = result.get("timeline") or []
    worst = result.get("worst") or []
    events = [x for x in result.get("events") or [] if _number(x.get("t"))]
    modules = list(dict.fromkeys(str(x.get("module")) for x in events))[:12]
    marked = [(x["t"], f"m{modules.index(str(x.get('module')))}", f"{x.get('module')}: {x.get('what')}")
              for x in events if str(x.get("module")) in modules]
    marks = [m["at"] for m in worst if _number(m.get("at"))]
    ticks = [(t, group) for t, group, _ in marked]
    charts = (frame_chart(timeline, marks, ticks) + memory_chart(timeline, marks, ticks)
              + graphics_chart(timeline, marks, ticks))
    when = str(status.get("started") or result["recording"]).replace("T", " ")[:19]

    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             f'<meta http-equiv="Content-Security-Policy" content="{policy()}">'
             f"<title>palkit diagnosis</title><style>{STYLE}</style></head><body><main><h1>Diagnosis</h1>",
             f'<p class="soft">Recording of {e(when)}: {e(_clock(result["seconds"]))} long, '
             f'{e(_clock(result["gameplay_seconds"]))} of it play.</p>',
             f'<section><p class="lead">{e(summary["headline"])}</p>'
             f'<p><span class="chip">{e(summary["confidence"])} confidence</span></p>']
    head = next((f for f in result["findings"] if f["title"] == summary["headline"]), {})
    parts.append(f'<div class="next"><p><b>Do this next:</b> {e(summary["action"])}</p>')
    if head.get("cost"):
        parts.append(f'<p class="soft">What it costs: {e(head["cost"])}</p>')
    parts.append("</div>")
    parts += [f"<p>Also: {e(text)}.</p>" for text in summary["also"]]
    parts += [f'<p class="soft">{e(note)}</p>' for note in summary["notes"]]
    absent = result.get("missing") or []
    if absent:
        parts.append(f'<p class="soft">Not measured: {e("; ".join(m["what"] for m in absent))}. '
                     '<a href="#missing">What that means</a></p>')
    parts.append("</section>" + _tiles(result))

    if charts:
        picks = ([("moments", "Worst moments")] if marks else []) + [("zones", "Shade what is not steady play")]
        picks += [(f"m{n}", f"Events of {name}") for n, name in enumerate(modules)]
        parts.append('<h2>Over time</h2><section><div class="tools js">'
                     '<button type="button" data-do="in">Zoom in</button>'
                     '<button type="button" data-do="out">Zoom out</button>'
                     '<button type="button" data-do="earlier">Earlier</button>'
                     '<button type="button" data-do="later">Later</button>'
                     '<button type="button" data-do="all">Show all</button>'
                     '<span class="soft" id="range">Whole recording</span></div><div class="tools js">'
                     + "".join(f'<label class="pick"><input type="checkbox" checked data-filter="{e(name)}">{e(text)}'
                               "</label>" for name, text in picks)
                     + "</div>" + charts + "</section>")

    parts.append("<h2>Worst moments</h2><section>" + "".join(f"<p>{e(text)}</p>" for text in result.get("stutter_text")
                                                           or []))
    if worst:
        parts.append(_table(
            ("At", "Frame", "Part", "Kind", "What was going on around it", ""),
            [[_clock(m["at"]), f"{m['ms']:.0f} ms", LABELS.get(m.get("part"), m.get("part")),
              KINDS.get(m.get("kind"), m.get("kind")),
              "; ".join(str(x) for x in m.get("nearby") or []) or "nothing else was recorded",
              f'<button type="button" class="js" data-at="{float(m["at"]):g}">Show</button>' if charts else ""]
             for m in worst], raw=(5,)))
        parts.append('<p class="soft">Being close in time does not make something the cause.</p>')
    else:
        parts.append("<p>No frame was long enough to count.</p>")
    parts.append("</section>")

    if marked:
        parts.append(f'<h2>What the runtime mod did</h2><section><details><summary>{len(marked)} events</summary>'
                     + _table(("At", "Module", "What"),
                              [[_clock(t), modules[int(group[1:])], text.partition(": ")[2]]
                               for t, group, text in marked[:300]], classes=[group for _, group, _ in marked[:300]])
                     + "</details></section>")

    parts.append("<h2>Findings</h2>")
    for finding in result["findings"]:
        evidence = "".join(f"<li>{e(text)}</li>" for text in finding["evidence"])
        cost = f'<p class="soft">What it costs: {e(finding["cost"])}</p>' if finding.get("cost") else ""
        parts.append(
            f'<section><h3>{e(finding["title"])} <span class="chip">{e(finding["confidence"])}</span></h3>'
            f"<ul>{evidence}</ul><p><b>Next:</b> {e(finding['action'])}</p>{cost}"
            "<details><summary>Could it be something else? How sure is this?</summary><ul>"
            + "".join(f"<li>{e(text)}</li>" for text in finding["alternatives"])
            + f'</ul><p class="soft">How sure: {e(finding["rule"])}</p></details></section>')
    if not result["findings"]:
        parts.append("<section>No findings.</section>")

    parts.append('<h2 id="missing">What was not measured</h2><section>')
    parts.append("<ul>" + "".join(f"<li><b>{e(m['what'])}</b>: {e(m['means'])}</li>" for m in absent) + "</ul>"
                 if absent else "<p>Every part palkit looks for was there.</p>")
    parts.append("</section><h2>Compared with earlier sessions</h2><section>"
                 + _earlier(result.get("record"), list(earlier)) + "</section>")
    parts.append("<h2>This PC and its settings</h2><section>" + _hardware(result) + "</section>")

    parts.append(f'<h2>For developers</h2><section><p class="soft">{e(analysis.program_line(result["facts"]))}</p>'
                 "<details><summary>Parts of the recording</summary>")
    parts.append(_table(("From (s)", "To (s)", "Part", "FPS", "Longest (ms)", "Graphics busy (%)", "Game memory (GB)"),
                        [[p[k] for k in ("from", "to", "label", "fps", "longest_ms", "gpu_busy_pct", "game_ram_change_gb")]
                         for p in result["segments"][:200]]))
    parts.append("</details><details><summary>Numbers</summary>")
    keys = ("avg_fps", "median_fps", "low_1pct_fps", "low_01pct_fps", "p95_ms", "p99_ms", "stutters_per_min",
            "hitches_per_min")
    parts.append(_table(("Set", "Avg FPS", "Median", "1% low", "0.1% low", "P95 ms", "P99 ms", "Stutters/min",
                         "Hitches/min"),
                        [[name, *(values[k] for k in keys)] for name, values in result["metrics"].items() if values]))
    extra = {"runtime": result["runtime"], "facts": result["facts"]}
    parts.append("</details><details><summary>Runtime mod and facts about this PC</summary>"
                 f"<pre>{e(json.dumps(extra, indent=1, ensure_ascii=False))}</pre></details></section>")
    parts.append("<footer>Made on this PC by palkit. It was not sent anywhere. These are rules of thumb that say what "
                 "to try first; they do not prove a cause or promise a higher frame rate.</footer></main>")
    if charts:
        points, size = _buckets(timeline)
        parts.append(f'<script type="application/json" id="data">{_data(timeline[-1]["t"] + 1, points, size, marked)}'
                     f"</script><script>{SCRIPT}</script>")
    parts.append("</body></html>\n")
    return "".join(parts)
