/* Steps 2 and 3 of the profile validation: type of device and test. Step 1 (radio and device) belongs to classic.js.
   It starts the same jobs as the Advanced Settings (/api/start) and shows one progress list and one result. Guided steps at the device are drawn by conformance.js.
   All text from the server is set with textContent, never innerHTML. */
(function () {
  "use strict";
  const BF = window.BF, BC = window.BFClassic;
  if (!BF || !BC || !document.getElementById("q_panel")) return;
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  async function req(path, body) {
    const r = await fetch(path, body === undefined ? undefined :
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let j = null;
    try { j = await r.json(); } catch (e) { /* non-JSON */ }
    if (!r.ok || (j && j.ok === false)) throw new Error((j && (j.error || j.msg)) || r.statusText);
    return j;
  }

  const TOOLS = {
    a2dp: { quality: "c_a2dp", profile: "c_conformance" }, avrcp: "c_avrcp_conformance", hfp: "c_hfp_conformance", cycle: "c_cycle",
  };
  const CATALOGS = { c_conformance: "/api/conformance/catalog", c_avrcp_conformance: "/api/avrcp-conformance/catalog",
                     c_hfp_conformance: "/api/hfp-conformance/catalog" };
  const NAMES = { c_a2dp: "A2DP streaming quality", c_conformance: "A2DP profile checks", c_avrcp_conformance: "AVRCP validation",
                  c_hfp_conformance: "HFP validation", c_cycle: "Connection reliability test" };
  const PLAIN = ["c_a2dp", "c_cycle"];       // no checks and no steps at the device; classic.js draws their result
  const CONTROLS = {
    product: [["person", "I operate the device when BluForge asks", "BluForge shows one button to press at a time and moves on as soon as it sees the action."],
              ["none", "Automatic checks only", "Nobody needs to be at the device. Button, call and reconnect checks are reported as not run."]],
    board: [["ssh", "BluForge runs the commands over SSH", "Fully automatic. The device needs to be reachable from this unit."],
            ["console", "BluForge shows the commands, I type them", "For a device with only a serial console. The page shows one command at a time."],
            ["none", "Automatic checks only", "Connect, button and call checks are reported as not run."]],
  };
  // how many steps a person has at most, per test: [product by hand, board by commands]
  const STEPS = { c_conformance: [5, 2], c_avrcp_conformance: [7, 7], c_hfp_conformance: [9, 7], c_a2dp: [0, 0], c_cycle: [0, 0] };
  const TIMES = { c_a2dp: "about 4 minutes", c_conformance: "about 1 minute", c_avrcp_conformance: "about 1 minute",
                  c_hfp_conformance: "about 2 minutes" };
  // the service class each profile needs on the device
  const SERVICE = { c_a2dp: /0000110b/i, c_conformance: /0000110b/i, c_avrcp_conformance: /0000110[ce]/i, c_hfp_conformance: /0000111e/i,
                    c_cycle: /0000110b/i };
  const ACTIONS = [["connect", "Connect"], ["disconnect", "Disconnect"], ["play", "Play / Pause"], ["next", "Next track"],
                   ["previous", "Previous track"], ["volume_up", "Volume up"], ["volume_down", "Volume down"], ["call_volume", "Change call volume"],
                   ["answer", "Answer call"], ["hangup", "End call"], ["reject", "Reject call"], ["redial", "Redial"]];
  const VCLASS = { "PASS": "pass", "FAIL": "fail", "INCONCLUSIVE": "inconc", "NOT APPLICABLE": "na", "NOT RUN": "notrun", "ERROR": "err", "running": "run" };

  let run = null, busy = false;          // run: {id, tool, dev, titles}
  const radio = BC.dev;
  const checked = function (name) { return document.querySelector('input[name="' + name + '"]:checked').value; };
  const tool = function () { const t = TOOLS[checked("q_test")]; return typeof t === "string" ? t : t[$("q_a2dp_kind").value]; };
  function state(node, text, cls) { $(node).textContent = text || ""; $(node).className = (node === "q_check_result" ? "q-check" : "q-state") + (cls ? " " + cls : ""); }

  // ---------------------------------------------------------------- what is remembered between visits (no secrets)
  const SAVED = ["q_control", "q_host", "q_user", "q_port", "q_adapter", "q_a2dp_kind", "q_level"];
  function save() {
    const o = { type: checked("q_type"), test: checked("q_test"), commands: commands() };
    SAVED.forEach(function (id) { o[id] = $(id).value; });
    try { localStorage.setItem("bluforge_quick", JSON.stringify(o)); } catch (e) { /* private window */ }
  }
  function restore() {
    let o = null;
    try { o = JSON.parse(localStorage.getItem("bluforge_quick")); } catch (e) { /* nothing saved */ }
    if (!o) return;
    ["q_type", "q_test"].forEach(function (n) {
      const b = document.querySelector('input[name="' + n + '"][value="' + o[n.slice(2)] + '"]');
      if (b) b.checked = true;
    });
    fillControls();
    SAVED.forEach(function (id) { if (o[id] !== undefined) $(id).value = o[id]; });
    ACTIONS.forEach(function (a) { $("q_cmd_" + a[0]).value = (o.commands || {})[a[0]] || ""; });
  }

  function action(name, params) { return req("/api/classic/action", { dev: radio(), action: name, params: params || {} }); }

  // ---------------------------------------------------------------- step 2: the type of device
  function fillControls() {
    const sel = $("q_control"), type = checked("q_type"), prev = sel.value;
    sel.innerHTML = "";
    CONTROLS[type].forEach(function (c) { const o = el("option", null, c[1]); o.value = c[0]; sel.appendChild(o); });
    if (CONTROLS[type].some(function (c) { return c[0] === prev; })) sel.value = prev;
  }
  function showType() {
    const c = CONTROLS[checked("q_type")].find(function (x) { return x[0] === $("q_control").value; });
    $("q_control_note").textContent = c ? c[2] : "";
    $("q_ssh").classList.toggle("hidden", $("q_control").value !== "ssh");
    $("q_cmds").classList.toggle("hidden", ["ssh", "console"].indexOf($("q_control").value) === -1);
    enable();
  }
  function commands() {
    const out = {};
    ACTIONS.forEach(function (a) { const v = $("q_cmd_" + a[0]).value.trim(); if (v) out[a[0]] = v; });
    return out;
  }
  function deviceConfig() {
    const cfg = { type: checked("q_type"), control: $("q_control").value };
    if (cfg.control === "ssh" || cfg.control === "console") { cfg.adapter = $("q_adapter").value.trim() || "hci0"; cfg.commands = commands(); }
    if (cfg.control === "ssh") { cfg.host = $("q_host").value.trim(); cfg.user = $("q_user").value.trim(); cfg.port = $("q_port").value.trim(); }
    return cfg;
  }
  async function showKey() {
    try {
      const r = await action("dut-key");
      $("q_keytext").value = r.key;
      $("q_keybox").classList.remove("hidden");
      $("q_keytext").select();
    } catch (e) { state("q_check_result", e.message, "bad"); }
  }
  async function check() {
    state("q_check_result", "Connecting...");
    try {
      const r = await action("dut-check", { dut: deviceConfig(), addr: (BC.selected() || {}).addr });
      state("q_check_result", "\u2714 Connected: " + r.system + (r.bt_address ? ", Bluetooth " + r.bt_address : "") + (r.warning ? " - " + r.warning : ""), r.warning ? "bad" : "ok");
    } catch (e) { state("q_check_result", e.message, "bad"); }
  }

  // ---------------------------------------------------------------- step 3: start, progress, result
  function hint() {
    const t = tool(), by = $("q_control").value, board = checked("q_type") === "board", n = STEPS[t][board ? 1 : 0];
    if (t === "c_cycle") {                                   // each connection: both waits, plus about 3.5 s to connect and disconnect
      const min = Math.round((Number($("c_cy_n").value) || 0) * (2 * (Number($("c_cy_gap").value) || 0) + 3.5) / 60);
      return "about " + (min > 1 ? min + " minutes" : "1 minute");
    }
    let s = TIMES[t];
    if (t !== "c_a2dp" && by === "person") s += ", plus up to " + n + " short steps at the device";
    else if (t !== "c_a2dp" && by === "console") s += ", plus up to " + n + " commands to type";
    else if (t !== "c_a2dp" && by === "ssh") s += ", nothing to do by hand";
    return s;
  }
  function enable() {
    const h = radio();
    const jobOn = (BF.state().running || []).some(function (j) { return j.dev === h; });
    const d = BC.selected();
    $("q_start").disabled = busy || jobOn || !d || !d.paired;
    $("q_stop").classList.toggle("hidden", !run);
    $("q_clear").classList.toggle("hidden", !!run);          // not during a run
    [["q_a2dp_opts", "a2dp"], ["c_extra", "a2dp"], ["av_group", "avrcp"], ["q_cycle_opts", "cycle"]].forEach(function (x) {
      $(x[0]).classList.toggle("hidden", checked("q_test") !== x[1]);          // every test shows its own settings
    });
    const uu = d && d.uuids && d.uuids.length ? d.uuids.join(" ") : "";       // empty: not read yet, so no statement
    if (d && d.paired && uu && !SERVICE[tool()].test(uu)) {
      state("q_hint", checked("q_test") === "cycle" ? "This device does not offer A2DP. The test needs it: a connection counts once the audio link is ready."
        : "This device does not offer " + checked("q_test").toUpperCase() + ", so most checks will be 'not applicable'.", "bad");
      return;
    }
    state("q_hint", !d ? "Select and connect your device in step 1." : !d.paired ? "Pair and connect the device in step 1." : hint());
  }
  function badge(v) { return el("span", "cf-v " + (VCLASS[v] || ""), v); }
  function row(proc) {
    let tr = $("q_row_" + proc);
    if (tr) return tr;
    tr = el("tr");
    tr.id = "q_row_" + proc;
    tr.appendChild(el("td", null, (run.titles[proc] || proc)));
    tr.appendChild(el("td"));
    $("q_progress").querySelector("tbody").appendChild(tr);
    return tr;
  }
  function verdict(proc, v, reason) {
    const td = row(proc).cells[1];
    td.innerHTML = "";
    td.appendChild(badge(v));
    if (reason) td.appendChild(el("div", "cf-reason", reason));
  }
  async function track(id, t, dev) {
    run = { id: id, tool: t, dev: dev, titles: {}, queue: [] };
    const mine = run;
    $("q_result").classList.add("hidden");
    $("q_run").classList.remove("hidden");
    $("q_progress").classList.add("hidden");
    $("q_progress").querySelector("tbody").innerHTML = "";
    $("q_status").textContent = NAMES[t] + " is running...";
    $("q_status").scrollIntoView({ block: "nearest" });
    enable();
    if (!CATALOGS[t]) { run.ready = true; return; }
    try {
      const c = await req(CATALOGS[t]);
      Object.keys(c.procedures).forEach(function (k) { mine.titles[k] = c.procedures[k].title; });
    } catch (e) { /* the procedure's key is shown instead */ }
    mine.ready = true;
    mine.queue.forEach(message);
  }
  function message(o) {
    if (o.m === "proc_start") { $("q_progress").classList.remove("hidden"); verdict(o.procedure, "running"); }
    else if (o.m === "proc_done") { if (o.reason !== "not selected") { $("q_progress").classList.remove("hidden"); verdict(o.procedure, o.verdict, o.reason); } }
    else if (o.m === "summary" && PLAIN.indexOf(run.tool) < 0) summary(o);
    else if (o.m === "series_run") $("q_status").textContent = NAMES[run.tool] + ": run " + o.run + " of " + o.of + "...";
  }
  function summary(o) {
    const box = $("q_result");
    const v = o.covered_verdicts || o.verdicts || {};
    const bad = v.FAIL || v.ERROR;
    box.className = "c-result " + (o.pass && !bad ? "pass" : "fail");
    box.innerHTML = "";
    box.appendChild(el("h4", null, (o.pass && !bad ? "No failures" : v.FAIL ? "Failures found" : "Result not valid") + " - " + NAMES[run.tool] + " on " + o.addr));
    box.appendChild(el("div", null, "SIG test cases: " + ["PASS", "FAIL", "INCONCLUSIVE", "ERROR"].filter(function (k) { return v[k]; })
      .map(function (k) { return v[k] + " " + k.toLowerCase(); }).join(", ")));
    if ((o.fail_reasons || []).length) {
      const ul = el("ul");
      o.fail_reasons.slice(0, 5).forEach(function (r) { ul.appendChild(el("li", null, r)); });
      box.appendChild(ul);
    }
    if (o.report && window.BFConformance) {
      const p = el("div");
      [["Open the report", "report.html"]].concat(window.BFConformance.hasPdf(o.report, o) ? [["PDF", "report.pdf"]] : [], [["Packets (PCAP)", "packets.pcap"]]).forEach(function (l) {
        const a = el("a", "lf-link c-report-link", l[0]);
        a.href = window.BFConformance.reportUrl(o.report, l[1]);
        a.target = "_blank"; a.rel = "noopener";
        p.appendChild(a);
      });
      box.appendChild(p);
    }
    box.classList.remove("hidden");
    box.scrollIntoView({ block: "nearest" });
  }
  async function start() {
    const t = tool(), cfg = deviceConfig(), h = radio(), a = BC.selected().addr;
    if (cfg.control === "ssh" && !cfg.host) { state("q_hint", "Enter the device's IP address in step 2.", "bad"); return; }
    busy = true; enable();
    save();
    try {
      let params;
      if (t === "c_a2dp") {
        params = { addr: a, duration: "60", runs: "3", level: $("q_level").value, source: "sweep" };
      } else if (t === "c_cycle") {
        params = { addr: a, count: $("c_cy_n").value.trim(), gap: $("c_cy_gap").value.trim() };
      } else {
        params = { addr: a, operator: cfg.control === "none" ? "none" : "gui", dut: cfg };
        if (t === "c_conformance") params.level = $("q_level").value;
      }
      const r = await req("/api/start", { tool: t, dev: h, params: params });
      busy = false;
      await track(r.job_id, t, h);
      await BF.refresh();
    } catch (e) { busy = false; enable(); state("q_hint", "Could not start: " + e.message, "bad"); return; }
    busy = false;
  }
  function finished() {
    const t = run.tool;
    $("q_status").textContent = PLAIN.indexOf(t) >= 0 ? (t === "c_a2dp" ? "A2DP streaming quality test" : NAMES[t]) + " finished. The result and report are below."
      : NAMES[t] + " finished.";
    $("q_progress").querySelectorAll(".cf-v.run").forEach(function (b) { b.textContent = "NOT RUN"; b.className = "cf-v notrun"; });
    run = null;
    enable();
  }

  BF.hooks.push(function (evt) {
    if (evt.type === "render") {
      if (!run) {                                            // page opened or refreshed during a run
        const j = (BF.state().running || []).find(function (x) { return x.dev === radio() && NAMES[x.kind]; });
        if (j) track(j.id, j.kind, j.dev);
      }
      enable();
      return;
    }
    if (!run) return;
    if (evt.type === "status") {
      if (evt.job && evt.job.id === run.id && evt.event === "finished") setTimeout(finished, 300);   // after the last lines
      return;
    }
    if (evt.type !== "line" || evt.job_id !== run.id || !evt.text) return;
    if (evt.text.charAt(0) !== "{") {
      if (/^\[!\]|^\[x\]/.test(evt.text)) $("q_status").textContent = evt.text.slice(4);
      return;
    }
    let o;
    try { o = JSON.parse(evt.text); } catch (e) { return; }
    if (!o || !o.m) return;
    if (!run.ready) run.queue.push(o); else message(o);
  });

  ACTIONS.forEach(function (a) {
    $("q_cmdgrid").appendChild(el("label", null, a[1]));
    const i = el("input", "lf-input");
    i.id = "q_cmd_" + a[0];
    $("q_cmdgrid").appendChild(i);
  });
  fillControls();
  restore();
  showType();
  BC.changed.push(enable);
  document.querySelectorAll('input[name="q_type"]').forEach(function (b) { b.addEventListener("change", function () { fillControls(); showType(); save(); }); });
  document.querySelectorAll('input[name="q_test"]').forEach(function (b) { b.addEventListener("change", function () { enable(); save(); }); });
  ["q_control", "q_a2dp_kind", "q_level"].forEach(function (id) { $(id).addEventListener("change", function () { showType(); save(); }); });
  ["c_cy_n", "c_cy_gap"].forEach(function (id) { $(id).addEventListener("input", enable); });
  $("q_key").addEventListener("click", showKey);
  $("q_check").addEventListener("click", check);
  $("q_start").addEventListener("click", start);
  $("q_stop").addEventListener("click", function () {
    if (run && window.confirm("Stop the test?" + (PLAIN.indexOf(run.tool) < 0 ? " Steps not yet done are reported as not run." : "")))
      req("/api/stop", { job_id: run.id }).catch(function (e) { state("q_hint", "Could not stop: " + e.message, "bad"); });
  });
})();
