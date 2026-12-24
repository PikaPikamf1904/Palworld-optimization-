// palkit's window. It only talks to the palkit program that served it, and writes everything it gets as text.
(function () {
  "use strict";

  // Only the first page holds the token. A reload finds it here: this storage belongs to this window and address.
  var token = document.querySelector('meta[name="token"]').content || sessionStorage.getItem("token") || "";
  sessionStorage.setItem("token", token);
  var main = document.getElementById("content");
  var nav = document.querySelector("nav");
  var messageBox = document.getElementById("message");
  var PAGES = [["overview", "Overview"], ["optimize", "Optimize"], ["diagnose", "Diagnose"], ["modules", "Modules"],
    ["benchmarks", "Benchmarks"], ["history", "History"], ["troubleshoot", "Troubleshoot"], ["settings", "Settings"]];
  var current = "", drawn = 0, poll = null, messageTimer = null;
  var LIMITS = { graphics: "graphics chip", processor: "processor", memory: "memory", heat: "heat", storage: "drive",
    "frame-limit": "frame limit", background: "other programs", loading: "loading", "mod-conflict": "mods",
    mixed: "more than one thing", "not-gameplay": "not gameplay", unknown: "not clear" };
  var METRICS = { avg_fps: "Average FPS", median_fps: "Typical FPS", low_1pct_fps: "Slowest 1%, FPS",
    low_01pct_fps: "Slowest 0.1%, FPS", p95_ms: "95th percentile, ms", p99_ms: "99th percentile, ms",
    hitches_per_min: "Hitches a minute", stutters_per_min: "Stutters a minute", gpu_busy_pct: "Graphics chip busy, %",
    ram_free_min_gb: "Least free memory, GB", game_ram_max_gb: "Most game memory, GB", launch_s: "Start-up, seconds" };

  // ---------------------------------------------------------------- talking to palkit

  function api(name, args) {
    return fetch("/api/" + name, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Palkit-Token": token },
      body: JSON.stringify(args || {})
    }).then(function (response) {
      return response.json();
    }, function () {
      throw new Error("palkit is not answering. It may have been closed. Start it again.");
    }).then(function (answer) {
      if (!answer.ok) { throw new Error(answer.error); }
      return answer.data;
    });
  }

  // ---------------------------------------------------------------- building the page

  // h("p", {class: "soft"}, "text", node, [nodes]). Text is always set as text, never as markup.
  function h(tag, attrs) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      var value = attrs[key];
      if (value === null || value === undefined || value === false) { return; }
      if (key === "class") { el.className = value; }
      else if (key.slice(0, 2) === "on") { el.addEventListener(key.slice(2), value); }
      else if (key === "value" || key === "checked" || key === "disabled" || key === "selected") { el[key] = value; }
      else { el.setAttribute(key, value === true ? "" : value); }
    });
    add(el, Array.prototype.slice.call(arguments, 2));
    return el;
  }
  function add(el, kids) {
    kids.forEach(function (kid) {
      if (kid === null || kid === undefined || kid === false) { return; }
      if (Array.isArray(kid)) { add(el, kid); return; }
      el.appendChild(typeof kid === "object" ? kid : document.createTextNode(String(kid)));
    });
  }
  function card(title) {
    var el = h("section", { class: "card" }, title ? h("h3", null, title) : null);
    add(el, Array.prototype.slice.call(arguments, 1));
    return el;
  }
  function p(text, cls) { return text ? h("p", { class: cls }, text) : null; }
  function soft(text) { return p(text, "soft"); }
  function list(items, ordered) {
    return items && items.length ? h(ordered ? "ol" : "ul", null, items.map(function (t) { return h("li", null, t); })) : null;
  }
  function badge(text, cls) { return h("span", { class: "badge " + (cls || "") }, text); }
  function row() { return h("div", { class: "row" }, Array.prototype.slice.call(arguments)); }
  function table(header, rows) {
    return h("div", { class: "table" }, h("table", null,
      h("tr", null, header.map(function (c) { return h("th", null, c); })),
      rows.map(function (cells) {
        return h("tr", null, cells.map(function (c) { return h("td", null, c === null || c === undefined ? "-" : c); }));
      })));
  }
  function button(label, action, attrs) {
    var all = { type: "button", "data-key": (attrs && attrs.key) || label, onclick: action };
    Object.keys(attrs || {}).forEach(function (k) { if (k !== "key") { all[k] = attrs[k]; } });
    return h("button", all, label);
  }
  function link(label, href, outside) {
    return h("a", { class: "button", href: href, target: outside ? "_blank" : null, rel: outside ? "noopener" : null }, label);
  }
  function report(id) { return link("Open report", "/report/" + encodeURIComponent(id), true); }
  // Replaced, not added to the history: a browser lets a page close its own window only while there is one entry.
  function visit(page) { location.replace("#" + page); }
  function goTo(page, label, cls) { return button(label, function () { visit(page); }, { class: cls, key: "go-" + page }); }
  function choose(name, options, value) {
    return h("select", { name: name, "data-key": name }, options.map(function (o) {
      return h("option", { value: o[0], selected: String(o[0]) === String(value) }, o[1]);
    }));
  }
  function field(label, control) { return h("label", { class: "field" }, label, control); }
  function tick(label, attrs) {
    var box = h("input", Object.assign({ type: "checkbox" }, attrs));
    return { box: box, row: h("label", { class: "pick" }, box, h("span", null, label)) };
  }

  // ---------------------------------------------------------------- messages and questions

  function say(text, isError) {
    clearTimeout(messageTimer);
    messageBox.textContent = "";
    messageBox.className = "shown" + (isError ? " error" : "");
    add(messageBox, [h("span", null, text), button("Close", hideMessage, { key: "close-message" })]);
    if (!isError) { messageTimer = setTimeout(hideMessage, 8000); }
  }
  function hideMessage() { messageBox.className = ""; messageBox.textContent = ""; }

  function dialog(title, body, actions) {
    var box = h("dialog", { "aria-labelledby": "dialog-title" }, h("h2", { id: "dialog-title" }, title), body);
    var close = function () { if (box.open) { box.close(); } box.remove(); };
    box.addEventListener("close", function () { box.remove(); });
    add(box, [row(actions(close))]);
    document.body.appendChild(box);
    box.showModal();
    return box;
  }
  function confirmThen(title, texts, yes, go) {
    var box = dialog(title, h("div", null, texts.map(function (t) { return p(t); })), function (close) {
      return [button("Cancel", close, { key: "dialog-cancel" }),
        button(yes, function () { close(); go(); }, { class: "primary", key: "dialog-yes" })];
    });
    box.querySelector("button").focus();
  }

  // Runs one action: the button waits, an error is shown as the sentence palkit gave, the page is drawn again.
  function run(name, args, done, keepPage) {
    var buttons = Array.prototype.slice.call(document.querySelectorAll("button"));
    var was = buttons.map(function (b) { return b.disabled; });
    var focused = document.activeElement;  // A button loses the focus while it is disabled.
    function restore() {
      buttons.forEach(function (b, i) { b.disabled = was[i]; });
      if (focused && focused.isConnected && document.activeElement === document.body) { focused.focus({ preventScroll: true }); }
    }
    buttons.forEach(function (b) { b.disabled = true; });
    hideMessage();
    return api(name, args).then(function (data) {
      restore();
      if (done) { done(data); }
      if (!keepPage) { draw(); }
      return data;
    }, function (error) {
      restore();
      say(error.message, true);
    });
  }

  // ---------------------------------------------------------------- pages

  var pages = {};

  pages.overview = function (d) {
    var out = [];
    if (!d.game_found) {
      out.push(h("div", { class: "notice" }, "Palworld's settings folder was not found on this PC. Start the game once; " +
        "most of this window needs it."));
    }
    if (d.game_running) { out.push(h("div", { class: "notice" }, "Palworld is running. Settings can be changed once it is closed.")); }
    if (d.recording) { out.push(h("div", { class: "notice" }, "A diagnosis is running. ", goTo("diagnose", "See it"))); }
    var tuning = d.tuning && !d.tuning.error ? d.tuning : null;
    var cards = [];
    cards.push(card("Last diagnosis", d.last ? [p(d.last.headline, "lead"), soft(when(d.last.when)),
      row(d.last.has_report ? report(d.last.id) : null, goTo("diagnose", "New diagnosis"))]
      : [p("Nothing has been recorded yet. A diagnosis tells you what is slowing the game."),
        row(goTo("diagnose", "Diagnose my game", "primary"))]));
    if (tuning) {
      var hw = tuning.hardware;
      cards.push(card("This PC", p(hw.what + (hw.gpu ? ": " + hw.gpu : "")),
        soft([hw.cpu, hw.ram_gb ? hw.ram_gb + " GB of memory" : "", hw.os].filter(Boolean).join(", ")),
        list(hw.notes), p("Suggested goal: " + tuning.recommended.target_fps + " FPS."), soft(tuning.recommended.why)));
      var applied = tuning.applied;
      var count = Object.keys(applied.settings || {}).length;
      cards.push(card("Settings", p(count ? "palkit has " + many(count, "setting") + " applied (" + applied.profile + ")."
        : "palkit has no settings applied."), tuning.tuning ? soft("Tuning: " + tuning.tuning.next) : null,
        row(goTo("optimize", "Optimize"))));
    } else if (d.tuning && d.tuning.error) {
      cards.push(card("This PC", p(d.tuning.error)));
    }
    if (d.crashes.recent) {
      cards.push(card("Crashes", p(many(d.crashes.recent, "crash or unexpected stop", "crashes or unexpected stops") +
        " in the last two weeks."),
        soft("Newest kind: " + d.crashes.newest + "."), row(goTo("troubleshoot", "See what to try"))));
    }
    if (d.unfinished.length) {
      cards.push(card("Unfinished tests", p(d.unfinished.join(", ")), row(goTo("benchmarks", "Go to Benchmarks"))));
    }
    out.push(h("div", { class: "grid" }, cards));
    out.push(soft("palkit " + d.version + ", made for Palworld " + d.tested + "."));
    return out;
  };

  // "1 crash", "3 crashes".
  function many(count, one, more) { return count + " " + (count === 1 ? one : more || one + "s"); }

  function when(text) { return text ? String(text).replace("T", " ").slice(0, 16) : ""; }

  // ------------------------------------------------ optimize

  pages.optimize = function (d) {
    if (d.missing) { return [h("div", { class: "notice" }, d.missing)]; }
    var out = [];
    if (d.problem) { out.push(h("div", { class: "notice" }, d.problem)); }
    var tuning = d.tuning, open = tuning && ["needs-baseline", "proposed", "applied"].indexOf(tuning.state) >= 0;
    var applied = Object.keys(d.applied.settings || {}).length;
    out.push(card("Applied now", p(applied ? many(applied, "setting") + ", " + d.applied.profile + "." : "Nothing. palkit has changed no setting."),
      applied ? row(button("Restore original settings", function () {
        confirmThen("Restore original settings?", ["palkit takes out everything it wrote into Engine.ini and turns its " +
          "modules off. What you chose in the game's own menu stays."], "Restore",
          function () { run("restore", { confirmed: true }, function (r) {
            say((r.kept.length ? "Restored, except values you changed by hand: " + r.kept.join(", ") + "." : "Restored.") +
              (r.modules ? " " + r.modules : ""));
          }); });
      }, { class: "danger" })) : null));

    out.push(h("h2", null, "AutoTune"));
    out.push(soft("palkit plans from your own recordings, changes nothing until you say Apply, then compares. " +
      "It promises no gain before it has measured one."));
    if (open) { out.push(planCard(tuning)); }
    if (!tuning || tuning.state !== "applied") { out.push(planForm(d, tuning)); }
    if (tuning && !open) { out.push(soft("The last tuning is finished (" + tuning.state + ").")); }

    out.push(h("h2", null, "Profiles"));
    out.push(soft("A profile is a set of lower settings in Engine.ini. Apply replaces what palkit applied before. " +
      "Lines the game's own menu already covers are left out."));
    out.push(h("div", { class: "grid" }, d.profiles.map(function (profile) { return profileCard(d, profile); })));

    var text = h("textarea", { "aria-label": "Text of a profile to import", "data-key": "import-text",
      placeholder: "Paste an exported profile here" });
    out.push(h("h2", null, "Your own profiles"));
    out.push(card(null, row(button("Make a new profile", function () { editor(d, null); })),
      h("details", null, h("summary", null, "Import a profile"), text,
        row(button("Import", function () {
          run("import_custom", { text: text.value }, function (r) { say("Imported as " + r.name + ". Nothing is applied yet."); });
        })))));
    return out;
  };

  function planForm(d, tuning) {
    var start = d.choice || d.recommended;
    var fps = choose("target_fps", d.targets.map(function (t) { return [t, t + " FPS"]; }), start.target_fps);
    var priority = choose("priority", d.priorities.map(function (x) { return [x.id, x.title]; }), start.priority || "balanced");
    var floor = choose("floor", [["", "As the priority says"], [0, "No visible loss"], [1, "Small"], [2, "Clear"],
      [3, "Very visible"]], start.floor === null || start.floor === undefined ? "" : start.floor);
    return card(tuning && tuning.state === "proposed" ? "Make a different plan" : "Make a plan",
      h("div", { class: "row" }, field("Frame rate to aim for", fps), field("What matters most", priority),
        field("Picture you may lose", floor)),
      soft(d.recommended.why),
      row(button("Make a plan", function () {
        run("propose", { target_fps: Number(fps.value), priority: priority.value,
          floor: floor.value === "" ? null : Number(floor.value) });
      }, { class: tuning && ["proposed", "needs-baseline"].indexOf(tuning.state) >= 0 ? "" : "primary" })));
  }

  var PLAN_STATES = { "needs-baseline": "needs a recording first", proposed: "not applied yet", applied: "applied, not judged yet" };

  function planCard(plan) {
    var steps = plan.steps.map(function (s) {
      var where = s.kind === "in-game" ? "you do this in the game's menu" : "palkit does this";
      return h("li", null, h("b", null, s.title), " (" + where + ")",
        s.done === true ? badge("done", "good") : (s.done === null ? badge("cannot be checked") : null),
        h("div", { class: "small soft" }, "Why: " + s.why + " What you lose: " + s.visual_cost));
    });
    var buttons = [];
    if (plan.state === "proposed" && plan.steps.length) {
      buttons.push(button("Apply the plan", function () {
        var mine = plan.steps.filter(function (s) { return s.kind === "setting"; }).map(function (s) { return s.title; });
        confirmThen("Apply this plan?", [mine.length ? "palkit writes these into Engine.ini: " + mine.join(", ") + "."
          : "This plan has only steps you do in the game's menu.", "Palworld must be closed. Undo puts it back."],
          "Apply", function () { run("apply_plan", { plan_id: plan.id, confirmed: true }); });
      }, { class: "primary" }));
    }
    if (plan.state === "needs-baseline") { buttons.push(goTo("diagnose", "Record a diagnosis", "primary")); }
    if (plan.state === "applied") {
      buttons.push(button("Compare now", function () { run("evaluate"); }, { class: "primary" }));
      buttons.push(button("Keep", function () {
        run("keep", {}, function (r) { say("Kept." + (r.profile ? " Also saved as your own profile " + r.profile + "." : "")); });
      }));
      buttons.push(button("Undo", function () {
        confirmThen("Undo this tuning?", ["Engine.ini gets back what it held before the plan. Palworld must be closed."],
          "Undo", function () {
            run("undo", { confirmed: true }, function (r) {
              say(["Undone."].concat(r.kept.length ? ["Left as you changed them by hand: " + r.kept.join(", ") + "."] : [], r.menu).join(" "));
            });
          });
      }, { class: "danger" }));
    }
    return card("Your plan: " + plan.target_fps + " FPS, " + (PLAN_STATES[plan.state] || plan.state),
      p(plan.headline, "lead"), steps.length ? h("ol", null, steps) : null, list(plan.explain), list(plan.doubts),
      plan.evaluation ? evaluation(plan.evaluation) : null, p("Next: " + plan.next), row(buttons));
  }

  function evaluation(found) {
    var words = { better: "Better", worse: "Worse", "no-difference": "No real difference", "cannot-tell": "Cannot tell" };
    var sure = { tested: "tested", suggested: "a hint, not a proof", none: "not enough to go on" };
    var advice = { keep: "Advice: keep it.", undo: "Advice: undo it.", repeat: "Advice: record again in the same place, then compare." };
    return h("div", null, h("h3", null, words[found.verdict] + " (" + sure[found.sure] + ")"),
      found.runs ? soft("Recordings: " + found.runs[0] + " before, " + found.runs[1] + " after.") : null,
      found.rows.length ? table(["Number", "Before", "After", "Change"], found.rows.map(function (r) {
        return [r.label || METRICS[r.metric] || r.metric, r.before, r.after,
          r.change_pct === null || r.change_pct === undefined ? null : r.change_pct.toFixed(1) + "%"];
      })) : null,
      found.suspects ? p("Look at these first: " + found.suspects.join(", ")) : null,
      list(found.doubts), p(advice[found.advice]));
  }

  function profileCard(d, profile) {
    var title = h("h3", null, profile.title, profile.experimental ? badge("experimental", "warn") : null,
      profile.custom ? badge("yours") : null);
    var buttons = [];
    if (profile.fits.length) {
      buttons.push(button("Apply", function () {
        var texts = ["palkit writes " + many(profile.fits.length, "setting") + " into Engine.ini. It replaces what it wrote before. " +
          "Palworld must be closed. Restore undoes it."];
        if (profile.skipped.length) { texts.push(profile.skipped.length === 1 ? "1 line is left out; the card says why."
            : profile.skipped.length + " lines are left out; the card says why."); }
        if (profile.experimental) { texts.push("This profile is experimental. " + profile.limitations); }
        texts.push("What you may see: " + profile.visual);
        confirmThen("Apply " + profile.title + "?", texts, "Apply", function () {
          run("apply_profile", { name: profile.id, confirmed: true }, function (r) {
            say("Applied " + many(r.applied.length, "setting") + "." + (r.kept.length ? " Left as you set them: " + r.kept.join(", ") + "." : ""));
          });
        });
      }, { key: "apply-" + profile.id, "aria-label": "Apply " + profile.title }));
    }
    if (profile.custom) {
      buttons.push(button("Edit", function () { editor(d, profile); }, { key: "edit-" + profile.id }));
      buttons.push(button("Export", function () {
        run("export_custom", { name: profile.id }, function (r) {
          var area = h("textarea", { readonly: true, "aria-label": "The profile as text" });
          area.value = r.text;
          dialog("Export of " + profile.title, h("div", null, p("Copy this text to share or keep the profile."), area),
            function (close) { return [button("Close", close, { key: "dialog-cancel" })]; });
          area.select();
        }, true);
      }, { key: "export-" + profile.id }));
      buttons.push(button("Delete", function () {
        confirmThen("Delete " + profile.title + "?", ["The profile is deleted. Settings that are applied stay until you restore."],
          "Delete", function () { run("delete_custom", { name: profile.id, confirmed: true }); });
      }, { class: "danger", key: "delete-" + profile.id }));
    } else {
      buttons.push(button("Make my own copy", function () { editor(d, profile); }, { key: "copy-" + profile.id }));
    }
    return card(null, title, p(profile.description), soft(profile.hardware), soft(profile.visual ? "Picture: " + profile.visual : ""),
      profile.fits.length ? null : p("Nothing to apply here: your game is already set at least this low.", "soft"),
      h("details", null, h("summary", null, "Settings, limits and what is left out"),
        soft(profile.limitations), soft(profile.validation),
        profile.skipped.length ? [p("Left out on this PC:"), list(profile.skipped.map(function (s) { return s.title + ": " + s.why; }))] : null,
        table(["Setting", "Value", "Usual", "What you lose"], profile.changes.map(function (c) {
          return [c.title, c.value, c.usual, c.visual_cost];
        }))),
      row(buttons));
  }

  function editor(d, profile) {
    var mine = {};
    (profile ? profile.changes : []).forEach(function (c) { mine[c.id] = c.value; });
    var title = h("input", { type: "text", maxlength: "60", "data-key": "title",
      value: profile ? (profile.custom ? profile.title : "My " + profile.title) : "My profile" });
    var rows = d.settings.map(function (s) {
      var use = tick(s.title, { checked: s.id in mine });
      var value = h("input", { type: "number", step: "any", min: s.min, max: s.max, "aria-label": s.title + " value",
        value: s.id in mine ? mine[s.id] : s.value });
      return { id: s.id, use: use.box, value: value,
        row: h("div", { class: "card" }, use.row, row(value, h("span", { class: "small soft" },
          "from " + s.min + " to " + s.max + (s.usual === null ? "" : ", usual " + s.usual))),
          h("div", { class: "small soft" }, s.visual_cost)) };
    });
    var problem = h("p", { class: "notice", hidden: true });
    dialog(profile && profile.custom ? "Edit your profile" : "Your own profile",
      h("div", null, field("Name", title), soft("Tick the settings it should hold."),
        rows.map(function (r) { return r.row; }), problem),
      function (close) {
        return [button("Cancel", close, { key: "dialog-cancel" }), button("Save", function () {
          var values = {};
          rows.forEach(function (r) { if (r.use.checked) { values[r.id] = Number(r.value.value); } });
          api("save_custom", { name: profile && profile.custom ? profile.id : "", title: title.value, values: values })
            .then(function () { close(); say("Saved. Nothing is applied until you choose Apply."); draw(); },
              function (error) { problem.textContent = error.message; problem.hidden = false; });
        }, { class: "primary", key: "dialog-yes" })];
      });
  }

  // ------------------------------------------------ diagnose

  var STATES = { starting: "Starting...", preparing: "Looking at this PC (about half a minute). Nothing is changed.",
    "waiting for the game": "Waiting for Palworld to start.",
    "waiting for play": "Load your world and play as you normally would. There is nothing to press.",
    recording: "Recording. Play as usual.", recorded: "Reading the recording...", analysed: "Done.",
    cancelled: "Stopped before play was seen, so there is no report." };

  pages.diagnose = function (d) {
    if (d.status) { return progress(d.status, d); }
    var chosen = d.prefs.diagnose_mode;
    var radios = d.modes.concat([{ id: "custom", title: "Custom", text: "Your own length and what is measured." }]).map(function (m) {
      var radio = h("input", { type: "radio", name: "mode", value: m.id, checked: m.id === chosen });
      return h("label", { class: "pick" }, radio, h("span", null, h("b", null, m.title),
        m.minutes ? " (" + m.minutes + " minutes of play)" : "", h("div", { class: "small soft" }, m.text)));
    });
    var minutes = h("input", { type: "number", min: "1", max: "120", value: "10", "data-key": "minutes" });
    var collect = d.collectors.map(function (c) {
      var item = tick(c.text, { checked: c.id !== "extra-counters" });
      item.id = c.id;
      return item;
    });
    var custom = h("div", { hidden: chosen !== "custom" }, field("Minutes of play", minutes),
      p("Also record:"), collect.map(function (c) { return c.row; }));
    var launch = tick("Start Palworld for me (through Steam)", { checked: true });
    var watchName = { observe: "Only note the limit", recommend: "Suggest what to change", adapt: "Change settings while playing" };
    var watch = d.watch.length ? choose("watch", [["", "Off"]].concat(d.watch.map(function (w) { return [w.id, watchName[w.id] || w.id]; })), "") : null;
    var fps = choose("fps", [["", "My last goal"], [30, "30 FPS"], [40, "40 FPS"], [45, "45 FPS"], [60, "60 FPS"], [90, "90 FPS"], [120, "120 FPS"]], "");
    var fpsField = field("Frame rate to aim for", fps), watchText = h("p", { class: "small soft" });
    fpsField.hidden = true;
    if (watch) {
      watch.addEventListener("change", function () {
        var found = d.watch.filter(function (w) { return w.id === watch.value; })[0];
        watchText.textContent = found ? found.text : "";
        fpsField.hidden = !found;
      });
    }
    var form = card("Start a diagnosis",
      p("Choose, press Start, play. palkit then says what is slowing the game and makes one report and one zip."),
      h("div", { onchange: function (e) { if (e.target.name === "mode") { custom.hidden = e.target.value !== "custom"; } } }, radios),
      custom, launch.row,
      watch ? row(field("Also watch while you play", watch), fpsField) : null, watchText,
      d.admin ? soft("Windows will ask for permission, because reading frame times needs it. The recording then runs in its own window.") : null,
      d.windows ? null : soft("On Linux and SteamOS, Palworld's launch options in Steam must hold palkit's MangoHud line. palkit shows it when you start."),
      row(button("Start diagnosis", function () {
        var mode = form.querySelector("input[name=mode]:checked").value;
        var args = { mode: mode, launch: launch.box.checked, watch: watch ? watch.value : "" };
        if (mode === "custom") {
          args.minutes = Number(minutes.value);
          args.collectors = collect.filter(function (c) { return c.box.checked; }).map(function (c) { return c.id; });
        }
        if (args.watch && fps.value) { args.fps = Number(fps.value); }
        run("diagnose_start", args);
      }, { class: "primary" })));
    return [form];
  };

  function progress(status, d) {
    var box = h("div"), seen = "";
    var show = function (s) {
      var text = JSON.stringify(s);
      if (text === seen) { return; }
      seen = text;
      var focused = document.activeElement && box.contains(document.activeElement) && document.activeElement.getAttribute("data-key");
      box.textContent = "";
      add(box, [progressCard(s), s.live ? liveCard(s.live, s.running) : null]);
      if (focused) {
        var again = box.querySelector("[data-key='" + focused + "']");
        if (again) { again.focus(); }
      }
    };
    show(status);
    if (status.running) {
      var mine = drawn;
      var look = function () {
        api("diagnose_status").then(function (s) {
          if (mine !== drawn) { return; }
          if (!s) { draw(); return; }
          show(s);
          if (s.running) { poll = setTimeout(look, 2000); }
        }, function (error) { say(error.message, true); });
      };
      poll = setTimeout(look, 2000);
    }
    return [box];
  }

  function progressCard(s) {
    var text = STATES[s.state] || s.state.replace(/^failed: /, "It did not work: ");
    var parts = [p(text, "lead")];
    if (s.state === "recording" && s.played_s !== null) {
      parts.push(p(Math.floor(s.played_s / 60) + " min " + (s.played_s % 60) + " s of play recorded" +
        (s.minutes ? ", of " + s.minutes + " min." : ".")));
    }
    if (s.headline && s.state === "analysed") { parts.push(p("What is slowing it: " + s.headline + ".")); }
    if (s.missing.length) { parts.push(p("Missing:"), list(s.missing)); }
    if (s.said.length) { parts.push(h("details", null, h("summary", null, "What palkit says"), h("pre", null, s.said.join("\n")))); }
    var buttons = [];
    if (s.running) {
      buttons.push(button(s.state === "recording" ? "Stop and make the report" : "Cancel",
        function () { run("diagnose_stop", {}, function () { say("Asked it to stop. This takes a few seconds."); }, true); },
        { class: "primary", key: "stop" }));
    } else {
      if (s.has_report) { buttons.push(report(s.id)); }
      if (s.id && s.state === "analysed") {
        buttons.push(button("Make a zip to send", function () { zipDialog(s.id); }, { key: "zip" }));
      }
      buttons.push(button("New diagnosis", function () { run("diagnose_forget"); }, { key: "new" }));
    }
    parts.push(row(buttons));
    return card("Diagnosis", parts);
  }

  function liveCard(live, running) {
    var now = live.now || {}, sum = live.summary || {};
    var fields = [["FPS right now", now.fps], ["95th percentile, ms", now.p95_ms], ["Graphics chip busy, %", now.gpu_busy_pct],
      ["Limit", LIMITS[now.limit] || now.limit], ["Memory", now.memory]].filter(function (r) { return r[1] !== null && r[1] !== undefined; });
    return card("Watching", live.note ? p(live.note, "notice") : null,
      fields.length ? table(["What", "Now"], fields) : running ? soft("No numbers yet.")
        : p(!sum.play_s ? "There was too little steady play to judge."
          : live.target_fps ? "The game missed the goal of " + live.target_fps + " FPS in " + sum.over_budget_pct + "% of the play that was watched."
            : "Watched for " + Math.round(sum.play_s) + " s of play."),
      now.why ? soft(now.why) : null,
      sum.next_start && sum.next_start.length
        ? [p("Would help from the next start on:"), list(sum.next_start.map(function (s) { return s.title + ": " + s.why; }))] : null);
  }

  // ------------------------------------------------ modules

  pages.modules = function (d) {
    if (d.missing) { return [h("div", { class: "notice" }, d.missing)]; }
    var out = [soft("Small experimental parts of a mod that runs inside the game. Every one starts off. " +
      "Never use mods on official servers.")];
    d.notes.concat(d.blockers).forEach(function (n) { out.push(h("div", { class: "notice" }, n)); });
    if (!d.installed) {
      if (!d.blockers.length) {
        out.push(row(button("Install the mod", function () { run("module_install", {}, function () { say("Installed. Every module is off."); }); },
          { class: "primary" })));
      }
      out.push(h("h2", null, "What it holds"));
    }
    out.push(h("div", { class: "grid" }, d.modules.map(function (m) {
      var control = null;
      if (d.installed && m.on) {
        control = row(button("Turn off", function () { run("module_off", { id: m.id }); },
          { key: "off-" + m.id, "aria-label": "Turn off " + m.title }));
      } else if (d.installed && !m.blocked.length) {
        control = row(button("Turn on", function () {
          confirmThen("Turn on " + m.title + "?", [m.description, "Risk: " + m.risk, "Evidence: " + m.evidence]
            .concat(m.experimental ? ["It is experimental."] : [], d.notes), "Turn it on",
            function () { run("module_on", { id: m.id, confirmed: true }); });
        }, { key: "on-" + m.id, "aria-label": "Turn on " + m.title }));
      }
      return card(null, h("h3", null, m.title, m.on ? badge("on", "good") : badge("off"),
        m.experimental ? badge("experimental", "warn") : null), p(m.description),
        h("div", { class: "small soft" }, "Risk: " + m.risk), h("div", { class: "small soft" }, "Evidence: " + m.evidence),
        m.blocked.length && !m.on ? p("Cannot be turned on here: " + m.blocked.join(" "), "small") : null, control);
    })));
    if (d.installed) {
      out.push(row(button("Turn every module off", function () { run("module_off", {}, function () { say("Every module is off."); }); }),
        button("Update the mod files", function () { run("module_install", {}, function () { say("Updated."); }); }),
        button("Remove the mod", function () {
          confirmThen("Remove the mod?", ["palkit deletes only the files it wrote itself."], "Remove", function () {
            run("module_remove", { confirmed: true }, function (r) {
              say(r.kept.length ? "Removed. Left, because palkit did not write them: " + r.kept.join(", ") : "Removed.");
            });
          });
        }, { class: "danger" })));
    }
    return out;
  };

  // ------------------------------------------------ benchmarks

  pages.benchmarks = function (d) {
    var shown = h("div");
    function start(args) {
      run("session_start", args, function (r) {
        shown.textContent = "";
        if (r.command) {
          add(shown, [card("Run this in a terminal, in palkit's folder", h("pre", null, r.command),
            soft("A benchmark asks you to press keys, so it runs in a terminal."))]);
        } else { say("The test started in its own window."); }
      }, true);
    }
    var label = d.windows ? "Start" : "Show the command";
    var scenario = choose("scenario", d.scenarios.map(function (s) { return [s.id, s.text]; }), d.scenarios[0].id);
    var profile = choose("profile", d.profiles.map(function (x) { return [x.id, x.title]; }), "performance");
    var out = [soft("A benchmark measures the game in the same way several times. For an everyday answer use Diagnose."), shown,
      h("div", { class: "grid" },
        card("Quick look", p("One launch and one short recording, about 5 minutes."),
          row(button(label, function () { start({ kind: "quick" }); }, { key: "quick", "aria-label": label + ": quick look" }))),
        card("Compare a profile", p("About an hour. The profile is compared with the game as it is now."),
          row(field("What you do in the game", scenario), field("Profile", profile)),
          row(button(label, function () { start({ kind: "compare", scenario: scenario.value, profile: profile.value }); },
            { key: "compare", "aria-label": label + ": compare a profile" }))))];
    if (d.unfinished.length) {
      out.push(card("Unfinished tests", d.unfinished.map(function (name) {
        return row(h("span", null, name), button("Continue", function () { start({ kind: "resume", scenario: name }); }, { key: "resume-" + name }));
      })));
    }
    out.push(h("h2", null, "Benchmark reports"));
    out.push(d.reports.length ? card(null, d.reports.map(function (name) {
      return row(link(name, "/report/" + encodeURIComponent(name), true));
    })) : soft("None yet."));
    return out;
  };

  // ------------------------------------------------ history

  pages.history = function (d) {
    var picked = [], result = h("div");
    var threshold = h("input", { type: "number", min: "20", max: "10000", "data-key": "threshold",
      value: d.prefs.stutter_ms || "", placeholder: "auto" });
    var cards = d.sessions.map(function (s) {
      var analysed = s.state === "analysed", m = s.metrics || {};
      var item = analysed ? tick("Compare this one", {}) : null;
      if (item) { picked.push({ id: s.id, box: item.box }); }
      var numbers = [m.avg_fps ? "average " + Math.round(m.avg_fps) + " FPS" : "",
        m.low_1pct_fps ? "slowest 1% " + Math.round(m.low_1pct_fps) + " FPS" : "",
        s.limit ? "limit: " + (LIMITS[s.limit] || s.limit) : "", s.ended === "crash" ? "the game crashed" : ""].filter(Boolean).join(", ");
      return card(null, h("h3", null, when(s.when) || s.id, analysed ? null : badge(s.state, "warn")),
        p(s.headline), soft(numbers), item ? item.row : null,
        row(s.has_report ? report(s.id) : null,
          s.state !== "empty" ? button("Analyse again", function () {
            run("reanalyse", { id: s.id, stutter_ms: threshold.value ? Number(threshold.value) : null },
              function (r) { say(r.headline + ". " + r.stutter.join(" ")); });
          }, { key: "again-" + s.id, "aria-label": "Analyse again " + when(s.when) }) : null,
          s.state !== "empty" ? button("Make a zip", function () { zipDialog(s.id); },
            { key: "zip-" + s.id, "aria-label": "Make a zip of " + when(s.when) }) : null));
    });
    var keep = h("input", { type: "number", min: "1", max: "1000", value: d.prefs.keep_recordings, "data-key": "keep" });
    var out = [];
    if (!d.sessions.length) { out.push(p("Nothing has been recorded yet."), row(goTo("diagnose", "Diagnose my game", "primary"))); return out; }
    out.push(card("Compare two recordings", p("Tick two below, then compare."), result,
      row(button("Compare the ticked two", function () {
        var ids = picked.filter(function (x) { return x.box.checked; }).map(function (x) { return x.id; });
        if (ids.length !== 2) { say("Tick exactly two recordings first. " + ids.length + " are ticked.", true); return; }
        run("compare", { a: ids[0], b: ids[1] }, function (r) {
          result.textContent = "";
          add(result, [r.differences.length ? [p("Not directly comparable:"), list(r.differences)]
            : p("Nothing that was recorded speaks against comparing them."),
            table(["Number", "Earlier", "Later"], r.rows.map(function (x) { return [METRICS[x.metric] || x.metric, x.before, x.after]; })),
            soft("palkit cannot see where you were or what you did.")]);
        }, true);
      }))));
    out.push(card(null, field("For Analyse again: a frame this long counts as a hitch (milliseconds)", threshold)));
    out.push(h("div", { class: "grid" }, cards));
    out.push(h("h2", null, "Make room"));
    out.push(card(null, soft("palkit can delete its own old recordings. It asks first and lists them."),
      row(field("Keep the newest", keep), button("Show what would be deleted", function () {
        run("delete_preview", { keep: Number(keep.value) }, function (r) {
          if (!r.recordings.length) { say("Nothing to delete: there are no more recordings than you keep."); return; }
          var total = r.recordings.reduce(function (sum, x) { return sum + x.mb; }, 0);
          confirmThen("Delete " + many(r.recordings.length, "old recording") + "?",
            [r.recordings.map(function (x) { return x.id; }).join(", "), "About " + total.toFixed(1) + " MB. This cannot be undone."],
            "Delete", function () {
              run("delete_recordings", { names: r.recordings.map(function (x) { return x.id; }), confirmed: true }, function (done) {
                var left = Object.keys(done.left);
                say("Deleted " + done.deleted.length + "." + (left.length ? " Left: " + left.join(", ") + "." : ""));
              });
            });
        }, true);
      }))));
    return out;
  };

  function zipDialog(id) {
    run("export_preview", id ? { id: id } : {}, function (found) {
      dialog("What the zip will hold", h("div", null,
        table(["File", "KB", "What it is"], found.files.map(function (f) { return [f.name, f.kb, f.what + (f.replaced ? " (names replaced)" : "")]; })),
        list(found.never)), function (close) {
        return [button("Cancel", close, { key: "dialog-cancel" }), button("Make the zip", function () {
          close();
          run("export_zip", id ? { id: id } : {}, function (r) { say("Saved " + r.file + " in palkit's folder. Send it yourself if you want to."); }, true);
        }, { class: "primary", key: "dialog-yes" })];
      });
    }, true);
  }

  // ------------------------------------------------ troubleshoot

  pages.troubleshoot = function (d) {
    var out = [h("h2", null, "Crashes and unexpected stops")];
    var crashes = d.crashes;
    if (crashes.error) { out.push(p(crashes.error)); } else {
      out.push(soft("Read: " + many(crashes.reports, "crash report") + " and " + many(crashes.logs, "game log") + "."));
      crashes.missing.forEach(function (t) { out.push(soft(t)); });
      if (!crashes.groups.length) { out.push(p("No crash and no unexpected stop was found.")); }
      crashes.groups.slice(0, 8).forEach(function (g) {
        out.push(card(null, h("h3", null, g.title, g.recent ? badge("recent", "warn") : badge("old"),
          g.last_seen ? badge(g.count + "x, last " + g.last_seen.slice(0, 10)) : null),
          p(g.message, "small"), g.related.length ? [p("Known:"), list(g.related)] : null, p("Try:"), list(g["try"])));
      });
    }

    out.push(h("h2", null, "Mods and mod loaders"));
    var mods = d.mods;
    if (mods.error) { out.push(p(mods.error)); } else {
      mods.problems.forEach(function (t) { out.push(h("div", { class: "notice" }, t)); });
      if (!mods.items.length && !mods.problems.length) { out.push(p("No mod loader and no mod was found.")); }
      mods.items.forEach(function (item) {
        var yes = [], no = [], unknown = [];
        Object.keys(d.stages).forEach(function (s) { (item[s] === true ? yes : item[s] === false ? no : unknown).push(d.stages[s]); });
        out.push(card(null, h("h3", null, item.name, badge(item.kind)), soft(item.where),
          p("Yes: " + (yes.join(", ") || "nothing")), no.length ? p("No: " + no.join(", ")) : null,
          unknown.length ? p("Cannot tell: " + unknown.join(", "), "soft") : null, soft(item.note)));
      });
    }
    if (d.aside.can.length || d.aside.done.length) {
      out.push(card("Set aside, to test without it",
        soft("palkit moves the files into a folder inside the game, deletes nothing, and can put them back. Back up your saves first."),
        d.aside.can.map(function (a) {
          return h("div", { class: "row" }, h("span", null, a.title + ": " + a.what), button("Set aside", function () {
            confirmThen("Set aside " + a.title + "?", ["These are moved: " + a.paths.join(", ") + ".", "Palworld must be closed. Put back undoes it."],
              "Set aside", function () { run("set_aside", { id: a.id, confirmed: true }); });
          }, { key: "aside-" + a.id, "aria-label": "Set aside " + a.title }));
        }),
        d.aside.done.map(function (r) {
          return h("div", { class: "row" }, h("span", null, "Set aside now: " + r.title), button("Put back", function () {
            confirmThen("Put back " + r.title + "?", ["The files go back where they were."], "Put back", function () {
              run("put_back", { record: r.record, confirmed: true }, function (done) {
                say(done.left.length ? "Not all went back: " + done.left.join("; ") : "Put back.");
              });
            });
          }, { key: "back-" + r.record }));
        })));
    }

    out.push(h("h2", null, "Infinite ammo, or not being able to jump"));
    var selects = d.tests.map(function (t) {
      return { id: t.id, select: choose(t.id, Object.keys(t.choices).map(function (k) { return [k, t.choices[k]]; })
        .sort(function (a) { return a[0] === "" ? -1 : 0; }), ""), test: t };
    });
    var verdict = h("div");
    out.push(card(null, p("The cause is not known. This collects evidence and says which test would tell the causes apart. It fixes nothing."),
      h("details", null, h("summary", null, "Answer what you have tried"),
        selects.map(function (s) { return h("div", null, h("h3", null, s.test.title), soft(s.test.steps), field("What happened", s.select)); }),
        row(button("Save what I answered", function () {
          var answers = {};
          selects.forEach(function (s) { if (s.select.value) { answers[s.id] = s.select.value; } });
          run("problem_save", { answers: answers }, function (r) {
            var a = r.assessment;
            verdict.textContent = "";
            add(verdict, [["The tests point to", a.points_to], ["The tests speak against", a.against], ["Still open", a.open],
              ["Do next", a.next], ["Notes", a.notes]].map(function (part) {
              return part[1].length ? [h("h3", null, part[0]), list(part[1])] : null;
            }));
            add(verdict, [p("Saved as " + r.file + " in palkit's folder, to send to someone who can help.")]);
          }, true);
        }))), verdict));

    out.push(h("h2", null, "Check this PC"));
    var checked = h("div");
    out.push(card(null, p("Looks for anything that would spoil a test. It changes nothing."),
      row(button("Run the PC check", function () {
        run("pc_check", {}, function (r) { checked.textContent = ""; add(checked, [h("pre", null, r.text)]); }, true);
      })), checked));

    out.push(h("h2", null, "Copies of your saves"));
    out.push.apply(out, savesPart(d.saves));
    return out;
  };

  function savesPart(saves) {
    if (!saves) { return [p("This copy of palkit cannot make backups.")]; }
    if (saves.error) { return [p(saves.error)]; }
    var label = h("input", { type: "text", maxlength: "60", "data-key": "label", placeholder: "for example: before the raid" });
    var keep = h("input", { type: "number", min: "1", max: "1000", value: "5", "data-key": "keep-saves" });
    var out = [];
    if (saves.missing) { out.push(h("div", { class: "notice" }, "The game's save folder is missing.")); }
    if (saves.unfinished.length) { out.push(h("div", { class: "notice" }, "A restore was cut short and left a copy next to your saves: " + saves.unfinished.join(", "))); }
    out.push(card(null, row(field("Note for this copy", label), button("Back up my saves now", function () {
      run("backup_make", { label: label.value }, function (r) { say(r["new"] ? "Copied and checked: " + r.name : "Nothing changed since " + r.name + "."); });
    }, { class: "primary" }))));
    saves.entries.forEach(function (e) {
      var what = e.complete ? many(e.files, "file") + ", " + many(e.worlds, "world") + (e.mb === null ? "" : ", " + e.mb + " MB") : "Not finished. Do not rely on it.";
      var controls = [];
      if (e.complete) {
        controls = [button("Check", function () {
          run("backup_check", { name: e.name }, function (r) { say(r.damaged ? many(r.damaged, "file is", "files are") + " missing or changed." : "Complete."); }, true);
        }, { key: "check-" + e.name, "aria-label": "Check " + e.name }),
          button("Restore", function () {
            confirmThen("Restore the saves of " + e.when + "?", ["Backup " + e.name + (e.label ? " (" + e.label + ")" : "") + " takes the place of your saves.",
              "Your present saves are renamed, not deleted. Palworld must be closed."], "Restore " + e.name, function () {
              run("backup_restore", { name: e.name, confirmed: true }, function (r) { say(["Restored " + r.restored + "."].concat(r.notes).join(" ")); });
            });
          }, { key: "restore-" + e.name, "aria-label": "Restore " + e.name }),
          button("Change note", function () {
            run("backup_label", { name: e.name, label: label.value }, function () { say("Note saved."); });
          }, { key: "label-" + e.name, "aria-label": "Put the note above on " + e.name }),
          button("Delete", function () {
            confirmThen("Delete the backup " + e.name + "?", ["The copy of " + e.when + " is deleted for good."], "Delete " + e.name, function () {
              run("backup_delete", { names: [e.name], confirmed: true }, function (r) {
                say(r.left[e.name] ? "Not deleted: " + r.left[e.name] : "Deleted.");
              });
            });
          }, { class: "danger", key: "delete-" + e.name, "aria-label": "Delete " + e.name })];
      }
      out.push(card(null, h("h3", null, e.when, e.label ? badge(e.label) : null), soft(what), p(e.name, "small soft"), row(controls)));
    });
    if (saves.entries.length > 1) {
      out.push(card("Tidy up", row(field("Keep the newest", keep), button("Show old copies", function () {
        run("backup_old", { keep: Number(keep.value) }, function (r) {
          if (!r.names.length) { say("There is nothing to tidy. A copy with a note is never removed."); return; }
          confirmThen("Delete " + many(r.names.length, "old backup") + "?", [r.names.join(", "), "They are deleted for good."], "Delete them", function () {
            run("backup_delete", { names: r.names, confirmed: true }, function () { say("Tidied up."); });
          });
        }, true);
      }))));
    }
    if (saves.set_aside.length) { out.push(soft("Saves that a restore set aside, still on disk: " + saves.set_aside.join(", "))); }
    return out;
  }

  // ------------------------------------------------ settings

  pages.settings = function (d) {
    var prefs = d.prefs;
    var mode = choose("diagnose_mode", d.modes.map(function (m) { return [m.id, m.title]; }), prefs.diagnose_mode);
    var stutter = h("input", { type: "number", min: "20", max: "10000", value: prefs.stutter_ms || "", placeholder: "auto", "data-key": "stutter" });
    var keep = h("input", { type: "number", min: "1", max: "1000", value: prefs.keep_recordings, "data-key": "keep" });
    var classic = tick("Start with the simple menu instead of this window", { checked: prefs.classic_menu });
    return [
      card("Preferences", row(field("Diagnosis preselected", mode), field("Hitch limit for Analyse again, ms", stutter),
        field("Recordings to keep", keep)), classic.row,
        row(button("Save", function () {
          run("settings_save", { diagnose_mode: mode.value, stutter_ms: stutter.value ? Number(stutter.value) : null,
            keep_recordings: Number(keep.value), classic_menu: classic.box.checked }, function () { say("Saved."); });
        }, { class: "primary" }))),
      card("Send results to someone", p("One zip with results and facts about this PC. You see the list first."),
        row(button("Show what a zip would hold", function () { zipDialog(""); }))),
      card("Folders", row(button("Open the results folder", function () { run("open_folder", { which: "results" }, null, true); }),
        button("Open palkit's folder", function () { run("open_folder", { which: "kit" }, null, true); }))),
      card("Uninstall", p("Undoes palkit's settings and removes its own mod files. Your saves and results stay."),
        row(button("Uninstall", function () {
          confirmThen("Uninstall palkit?", ["palkit undoes its settings and removes its own mod files. Your saves are not touched. " +
            "Then delete palkit's folder yourself."], "Uninstall", function () {
            run("uninstall", { confirmed: true }, function (r) { say(r.said.join(" ")); }, true);
          });
        }, { class: "danger" }))),
      card("About", p("palkit " + d.version + ", made for Palworld " + d.tested + "."),
        p("This window talks only to palkit on this PC. Nothing is sent anywhere."),
        row(button("Close palkit", function () {
          run("close", {}, function () {
            clearInterval(beat);
            document.body.textContent = "";
            add(document.body, [h("main", null, h("p", { class: "lead" }, "palkit has closed. You can close this window."))]);
            window.close();
          }, true);
        })))
    ];
  };

  // ---------------------------------------------------------------- moving between pages

  function draw() {
    var page = location.hash.slice(1);
    if (!pages[page]) { page = "overview"; }
    var same = page === current;
    var focused = same && document.activeElement ? document.activeElement.getAttribute("data-key") : null;
    var scroll = same ? window.scrollY : 0;
    current = page;
    var mine = ++drawn;
    clearTimeout(poll);
    Array.prototype.forEach.call(nav.children, function (a) {
      if (a.getAttribute("href") === "#" + page) { a.setAttribute("aria-current", "page"); } else { a.removeAttribute("aria-current"); }
    });
    var title = PAGES.filter(function (x) { return x[0] === page; })[0][1];
    document.title = "palkit: " + title;
    if (!same) {
      main.textContent = "";
      add(main, [h("h1", null, title), soft("Looking...")]);
    }
    api(page).then(function (data) {
      if (mine !== drawn) { return; }
      main.textContent = "";
      add(main, [h("h1", null, title), pages[page](data)]);
      if (focused) {
        var again = main.querySelector("[data-key='" + focused.replace(/['\\]/g, "\\$&") + "']");
        (again || main).focus({ preventScroll: true });  // The button may be gone: stay at this page, not at its start.
      }
      window.scrollTo(0, scroll);
    }, function (error) {
      if (mine !== drawn) { return; }
      main.textContent = "";
      add(main, [h("h1", null, title), h("div", { class: "notice" }, error.message), row(button("Try again", draw))]);
    });
  }

  PAGES.forEach(function (x) {
    nav.appendChild(h("a", { href: "#" + x[0], onclick: function (e) { e.preventDefault(); visit(x[0]); } }, x[1]));
  });
  window.addEventListener("hashchange", function () { hideMessage(); draw(); main.focus({ preventScroll: true }); });
  nav.addEventListener("keydown", function (e) {
    var step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (!step) { return; }
    e.preventDefault();
    var links = Array.prototype.slice.call(nav.children);
    links[(links.indexOf(document.activeElement) + step + links.length) % links.length].focus();
  });

  // ---------------------------------------------------------------- gamepad

  var held = {}, running = false;
  function reachable() {
    var root = document.querySelector("dialog[open]") || document.body;
    return Array.prototype.filter.call(root.querySelectorAll("a[href],button,input,select,textarea,summary"), function (el) {
      return !el.disabled && el.getClientRects().length && !el.classList.contains("skip");
    });
  }
  function step(by) {
    var all = reachable();
    if (!all.length) { return; }
    var at = all.indexOf(document.activeElement);
    var next = all[at < 0 ? 0 : (at + by + all.length) % all.length];
    next.focus();
    next.scrollIntoView({ block: "nearest" });
  }
  function adjust(by) {
    var el = document.activeElement;
    if (el && el.tagName === "SELECT") {
      el.selectedIndex = (el.selectedIndex + by + el.options.length) % el.options.length;
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (el && el.type === "number") {
      el.stepUp(by);
    } else { step(by); }
  }
  function turn(by) {
    var at = PAGES.map(function (x) { return x[0]; }).indexOf(current);
    visit(PAGES[(at + by + PAGES.length) % PAGES.length][0]);
  }
  function press(number) {
    var el = document.activeElement, open = document.querySelector("dialog[open]");
    if (number === 0) { if (el && el.tagName === "SELECT") { adjust(1); } else if (el && el !== document.body) { el.click(); } else { step(1); } }
    else if (number === 1) { if (open) { open.close(); } else { visit("overview"); } }
    else if (number === 4 && !open) { turn(-1); }
    else if (number === 5 && !open) { turn(1); }
    else if (number === 12) { step(-1); }
    else if (number === 13) { step(1); }
    else if (number === 14) { adjust(-1); }
    else if (number === 15) { adjust(1); }
  }
  function frame() {
    var pads = Array.prototype.filter.call(navigator.getGamepads ? navigator.getGamepads() : [], Boolean);
    if (!pads.length) { running = false; return; }
    // The browser reports the controller also while the game is in front. Only a window in use may act on it.
    var now = Date.now(), down = {}, here = document.hasFocus();
    pads.forEach(function (pad) {
      pad.buttons.forEach(function (b, i) { if (b.pressed) { down[i] = true; } });
      if (pad.axes[1] < -0.6) { down[12] = true; }
      if (pad.axes[1] > 0.6) { down[13] = true; }
      if (pad.axes[0] < -0.6) { down[14] = true; }
      if (pad.axes[0] > 0.6) { down[15] = true; }
    });
    Object.keys(down).forEach(function (i) {
      var n = Number(i);
      if (!(n in held)) { held[n] = now + 400; if (here) { press(n); } }
      else if (here && n >= 12 && now > held[n]) { held[n] = now + 150; press(n); }  // Holding a direction repeats it.
    });
    Object.keys(held).forEach(function (i) { if (!down[i]) { delete held[i]; } });
    requestAnimationFrame(frame);
  }
  window.addEventListener("gamepadconnected", function () {
    if (!running) { running = true; requestAnimationFrame(frame); }
  });

  // ---------------------------------------------------------------- staying open

  var lost = false;
  function ping() {
    api("ping").then(function () {
      if (lost) { lost = false; hideMessage(); }
    }, function (error) {
      lost = true;
      say(error.message, true);
    });
  }
  var beat = setInterval(ping, 3000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { ping(); } });
  window.addEventListener("pagehide", function () {
    fetch("/api/bye", { method: "POST", keepalive: true, body: "{}",
      headers: { "Content-Type": "application/json", "X-Palkit-Token": token } });
  });

  draw();
}());
