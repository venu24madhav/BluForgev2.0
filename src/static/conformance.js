/* Conformance panels on the Classic tab: A2DP Sink / AVDTP (prefix "cf", job c_conformance) and AVRCP profile
   validation (prefix "av", job c_avrcp_conformance) and HFP profile validation (prefix "hf", job c_hfp_conformance). Vanilla JS, no libraries. One panel: starts its job, shows each
   procedure's verdict as it finishes, puts operator prompts on screen and sends the answers back
   (/api/conformance/answer), and links the HTML report when the run ends.
   Live data arrives through app.js's SSE stream (window.BF.hooks). All text from the server is set with
   textContent, never innerHTML. */
(function () {
  "use strict";
  const BF = window.BF;
  if (!BF) { console.error("conformance.js needs app.js (window.BF)"); return; }

  const VCLASS = { "PASS": "pass", "FAIL": "fail", "INCONCLUSIVE": "inconc", "NOT APPLICABLE": "na", "NOT RUN": "notrun",
                   "ERROR": "err", "running": "run" };
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  async function req(path, body) {
    const r = await fetch(path, body === undefined ? undefined :
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.status === 401) { window.location.reload(); throw new Error("signed out"); }
    let j = null;
    try { j = await r.json(); } catch (e) { /* non-JSON */ }
    if (!r.ok || (j && j.ok === false)) throw new Error((j && (j.error || j.msg)) || r.statusText);
    return j;
  }
  function radio() { const v = parseInt(document.getElementById("c_dev").value, 10); return isNaN(v) ? null : v; }
  function dutAddr() { return document.getElementById("c_addr").value.trim().toUpperCase(); }
  function badge(v) { return el("span", "cf-v " + (VCLASS[v] || ""), v); }

  function reportUrl(rel, file) {
    // summary.report = "conformance/<stamp>_<ADDR>[_avrcp|_hfp]/report.html" (relative to the logs folder)
    const parts = String(rel).split("/");
    return "/api/conformance/run/" + encodeURIComponent(parts[1]) + "/" + (file || "report.html");
  }
  function hasPdf(rel, o) {                     // older A2DP runs have no report.pdf; newer runs say so in the summary
    return o && typeof o.pdf === "boolean" ? o.pdf : /_(avrcp|hfp)\//.test(String(rel));
  }
  window.BFConformance = { reportUrl: reportUrl, hasPdf: hasPdf };

  // ---------------------------------------------------------------- guided operator steps (prompts that carry a title)
  const Guide = (function () {
    function g(id) { return document.getElementById("op_g_" + id); }
    function box() { return document.getElementById("op_guide"); }      // looked up when needed: the markup follows this script
    let cur = null;                  // {key, jobId, auto, deadline}
    let timer = null, closing = null;
    const done = {};                 // prompts already answered: a late status update must not bring them back
    function key(jobId, o) { return jobId + "|" + o.id + "|" + (o.ends_at || ""); }
    function wait(text, cls) { const w = g("wait"); w.textContent = text; w.className = "op-g-wait" + (cls ? " " + cls : ""); }
    function tick() {
      if (!cur || cur.note) return;
      const s = Math.max(0, Math.round((cur.deadline - Date.now()) / 1000));
      const left = Math.floor(s / 60) + ":" + ("0" + s % 60).slice(-2);
      wait(cur.auto ? "Waiting for the device... " + left : "Waiting for you... " + left);
    }
    function plan(o, last) {
      const ol = g("plan"), marks = {};
      ol.innerHTML = "";
      (o.done || []).forEach(function (d) { marks[d[0]] = d[1]; });
      if (last) marks[o.title] = last;
      (o.plan || []).forEach(function (label) {
        const m = marks[label];
        const now = !m && label === o.title;
        ol.appendChild(el("li", m || (now ? "now" : ""), (m === "ok" ? "\u2714 " : m ? "\u2013 " : now ? "\u25b6 " : "\u25cb ") + label));
      });
      const n = Object.keys(marks).length;
      g("fill").style.width = (o.plan && o.plan.length ? Math.round(100 * n / o.plan.length) : 0) + "%";
    }
    function show(o, jobId, left) {
      const k = key(jobId, o);
      if (done[k]) return;
      const deadline = Date.now() + 1000 * (left === undefined ? o.timeout : left);
      if (cur && cur.key === k) { if (left !== undefined) cur.deadline = deadline; return; }
      clearTimeout(closing);
      cur = { key: k, jobId: jobId, id: o.id, o: o, auto: o.auto, deadline: deadline, note: false };
      g("step").textContent = o.step ? "Step " + o.step + " of " + o.steps : "Get ready";
      g("dev").textContent = o.device || "";
      g("title").textContent = o.title;
      g("text").textContent = o.text;
      g("hint").textContent = o.hint || "";
      g("cmd").textContent = o.command || "";                          // console mode: the engineer types this on the device
      g("cmd").classList.toggle("hidden", !o.command);
      plan(o);
      const bx = g("btns");
      bx.innerHTML = "";
      o.choices.forEach(function (c, i) {
        const b = el("button", "lf-btn" + (!o.auto && i === 0 ? " primary" : ""), (o.labels || {})[c] || c);
        b.addEventListener("click", async function () {
          bx.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
          try { await req("/api/conformance/answer", { job_id: jobId, prompt: o.id, answer: c }); }
          catch (e) { alert("Answer not delivered: " + e.message); bx.querySelectorAll("button").forEach(function (x) { x.disabled = false; }); }
        });
        bx.appendChild(b);
      });
      box().classList.remove("hidden");
      if (!timer) timer = setInterval(tick, 500);
      tick();
    }
    function note(jobId, id, text) {                                    // e.g. another button than the one asked for
      if (!cur || cur.jobId !== jobId || cur.id !== id) return;
      const c = cur;
      c.note = true;
      wait(text, "other");
      setTimeout(function () { c.note = false; if (cur === c) tick(); }, 4000);
    }
    function finish(jobId, id, answer) {
      if (!cur || cur.jobId !== jobId || cur.id !== id) return;
      done[cur.key] = true;
      const c = cur;
      cur = null;
      g("btns").innerHTML = "";
      if (c.auto) {
        const ok = answer === "detected";
        plan(c.o, ok ? "ok" : "other");
        wait(ok ? "\u2714 Confirmed: " + c.o.title : answer ? "Noted. Moving on." : "Nothing was detected in time. Moving on.", ok ? "ok" : "other");
      } else wait("Please wait...");
      closing = setTimeout(close, 6000);                                // the next step normally replaces this at once
    }
    function close() {
      clearTimeout(closing); clearInterval(timer); timer = null;
      if (cur) done[cur.key] = true;
      cur = null;
      box().classList.add("hidden");
    }
    function closeJob(jobId) { if (shownJob === jobId) close(); }
    let shownJob = null;
    document.addEventListener("click", async function (e) {
      if (!e.target || e.target.id !== "op_g_stop") return;
      if (!shownJob || !window.confirm("Stop the test? Steps not yet done are reported as not run.")) return;
      try { await req("/api/stop", { job_id: shownJob }); } catch (e) { alert("Could not stop the test: " + e.message); }
    });
    return { show: function (o, jobId, left) { shownJob = jobId; show(o, jobId, left); }, note: note, finish: finish, closeJob: closeJob };
  })();

  // cfg: prefix (element ids), tool (job kind), test (summary.test), catalogUrl, what (wording)
  function panel(cfg) {
  if (!document.getElementById(cfg.prefix + "_group")) return;
  let catalog = null;
  let currentJob = null;          // job id of the run being shown
  let currentPrompt = null;
  let early = [];                 // events that came before the catalogue was loaded (page opened mid-run)
  function $(id) { return document.getElementById(id.replace(/^cf_/, cfg.prefix + "_")); }

  // ---------------------------------------------------------------- catalogue
  async function loadCatalog() {
    try { catalog = await req(cfg.catalogUrl); } catch (e) { $("cf_procs").textContent = "catalogue unavailable: " + e.message; return; }
    const box = $("cf_procs");
    box.innerHTML = "";
    catalog.order.forEach(function (k) {
      const p = catalog.procedures[k];
      const lab = el("label");
      lab.title = p.summary + "\n\nSIG test cases: " + p.testcases.join(", ");
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.value = k; cb.checked = true;
      lab.appendChild(cb);
      lab.appendChild(el("span", null, p.title));
      lab.appendChild(el("span", "cf-tag " + p.automation, p.automation === "assisted" ? "operator" : "auto"));
      box.appendChild(lab);
    });
    renderCatalog();
    applyScope();
  }

  // ---------------------------------------------------------------- scope: one choice instead of a tick per procedure
  const SCOPES = {
    auto: { operator: "none", pick: function (k, p) { return p.automation === "auto"; } },
    full: { operator: "gui", pick: function () { return true; } },
    buttons: { operator: "gui", pick: function (k) { return k === "sdp_records" || k === "buttons_ct"; } },
  };
  const SCOPE_NOTES = {
    auto: "Checks the service records, the control connection, volume control, notifications and the remote-control keys.",
    full: "Runs the automatic checks. The page then shows one step at a time: which button to press, then switching the device off and on. Each step is confirmed as soon as the device responds.",
    buttons: "The page shows which button to press, one at a time, and confirms each one as soon as the device sends it.",
    custom: "Tick the procedures to run.",
  };
  function applyScope() {
    const sel = $("cf_scope");
    if (!sel || !catalog) return;
    const sc = SCOPES[sel.value];
    $("cf_scope_note").textContent = SCOPE_NOTES[sel.value];
    $("cf_custom").classList.toggle("hidden", !!sc);
    if (!sc) return;
    $("cf_procs").querySelectorAll("input").forEach(function (c) { c.checked = sc.pick(c.value, catalog.procedures[c.value]); });
    $("cf_operator").value = sc.operator;
  }

  function renderCatalog() {
    const s = catalog.summary;
    const imp = (catalog.imported || []).map(function (d) { return (d.revision || d.file) + " " + (d.date || ""); }).join(", ");
    $("cf_cat_note").textContent = "Catalogue " + catalog.version + ": " + s.total + " " + cfg.what + " SIG test cases (" + s.source + "): " + s.coverage.full +
      " fully and " + s.coverage.partial + " partly run by a BluForge procedure, " + s.coverage.none + " not covered. Test-suite titles: " + (imp || "not imported (run conf_ts_import.py with the SIG test-suite PDFs to show official titles and list every test case)") + ". " +
      catalog.disclaimer;
    const tb = $("cf_catTable").querySelector("tbody");
    tb.innerHTML = "";
    catalog.testcases.forEach(function (t) {
      const tr = el("tr");
      const id = el("td", "cf-id", t.id);
      if (t.ts_title) id.appendChild(el("div", "cf-title", t.ts_title));
      tr.appendChild(id);
      tr.appendChild(el("td", null, catalog.groups[t.group] || t.group));
      tr.appendChild(el("td", null, t.mapping));
      tr.appendChild(el("td", null, t.coverage));
      tr.appendChild(el("td", null, t.automation.replace("_", " ")));
      tr.appendChild(el("td", "wrap", t.procedures.length ? t.procedures.map(function (p) { return catalog.procedures[p].title; }).join("; ") +
        (t.note ? " (" + t.note + ")" : "") : (t.reason || "-")));
      tb.appendChild(tr);
    });
  }

  // ---------------------------------------------------------------- start
  async function start() {
    const h = radio();
    const a = dutAddr();
    if (h === null) { alert("Select a radio first."); return; }
    if (!/^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(a)) { alert("Select or enter the DUT's Bluetooth address first."); return; }
    const procs = Array.prototype.map.call($("cf_procs").querySelectorAll("input:checked"), function (c) { return c.value; });
    if (!procs.length) { alert("Select at least one procedure."); return; }
    const declare = {};
    $("cf_group").querySelectorAll(".cf-decl").forEach(function (s) { if (s.value) declare[s.dataset.key] = s.value === "yes"; });
    const params = { addr: a, procedures: procs.length === catalog.order.length ? [] : procs, operator: $("cf_operator").value,
                     declare: declare, no_trace: !$("cf_trace").checked };
    try {
      const r = await req("/api/start", { tool: cfg.tool, dev: h, params: params });
      prepareProgress(procs, r.job_id);
    } catch (e) {
      alert("Could not start the " + cfg.what + " run: " + e.message);
    }
  }

  function prepareProgress(procs, jobId) {
    currentJob = jobId;
    hidePrompt();
    $("cf_result").classList.add("hidden");
    $("cf_progress_wrap").classList.remove("hidden");
    $("cf_progress_cap").textContent = "Procedures - run " + jobId;
    const tb = $("cf_progress").querySelector("tbody");
    tb.innerHTML = "";
    catalog.order.forEach(function (k) {
      if ($("cf_scope") && procs.indexOf(k) === -1) return;            // list only what was chosen
      const p = catalog.procedures[k];
      const tr = el("tr");
      tr.id = cfg.prefix + "_row_" + k;
      tr.appendChild(el("td", null, p.title));
      tr.appendChild(el("td", null, p.automation === "assisted" ? "operator" : "auto"));
      const v = el("td"); v.appendChild(badge(procs.indexOf(k) === -1 ? "NOT RUN" : "queued")); tr.appendChild(v);
      tr.appendChild(el("td", "wrap cf-checks"));
      tb.appendChild(tr);
    });
  }

  function setVerdict(proc, v, reason) {
    const tr = $("cf_row_" + proc);
    if (!tr) return;
    tr.cells[2].innerHTML = "";
    tr.cells[2].appendChild(badge(v));
    if (reason) tr.cells[3].appendChild(el("div", "cf-reason", reason));
    const passed = tr.cells[3].querySelectorAll("div.ok");
    if (v !== "running" && passed.length) {           // finished: passed checks fold into one line
      const det = el("details");
      det.appendChild(el("summary", null, passed.length + " check" + (passed.length === 1 ? "" : "s") + " passed"));
      passed.forEach(function (d) { det.appendChild(d); });
      tr.cells[3].insertBefore(det, tr.cells[3].firstChild);
    }
  }

  function addCheck(o) {
    const tr = $("cf_row_" + o.procedure);
    if (!tr) return;
    const mark = o.ok === true ? "✔ " : o.ok === false ? "✘ " : "? ";
    const d = el("div", o.ok === true ? "ok" : o.ok === false ? "bad" : "unk", mark + o.name + (o.detail ? " - " + o.detail : ""));
    tr.cells[3].appendChild(d);
  }

  // ---------------------------------------------------------------- prompts
  function showPrompt(o, left) {
    if (o.title) { Guide.show(o, currentJob, left); return; }
    if (currentPrompt === o.id) return;
    currentPrompt = o.id;
    $("cf_prompt_text").textContent = o.text;
    const bx = $("cf_prompt_btns");
    bx.innerHTML = "";
    o.choices.forEach(function (c) {
      const b = el("button", "lf-btn", c);
      b.addEventListener("click", async function () {
        bx.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
        try { await req("/api/conformance/answer", { job_id: currentJob, prompt: o.id, answer: c }); }
        catch (e) { alert("Answer not delivered: " + e.message); bx.querySelectorAll("button").forEach(function (x) { x.disabled = false; }); }
      });
      bx.appendChild(b);
    });
    $("cf_prompt").classList.remove("hidden");
    $("cf_prompt").scrollIntoView({ block: "nearest" });
  }
  function hidePrompt() { currentPrompt = null; $("cf_prompt").classList.add("hidden"); }

  // ---------------------------------------------------------------- summary
  function showSummary(o) {
    $("cf_progress").querySelectorAll(".cf-v").forEach(function (b) {
      if (b.textContent === "queued" || b.textContent === "running") { b.textContent = "NOT RUN"; b.className = "cf-v notrun"; }
    });
    const box = $("cf_result");
    box.className = "c-result " + (o.pass ? "pass" : "fail");
    box.innerHTML = "";
    box.appendChild(el("h4", null, (o.pass ? "No failures" : "Failures found") + " - " + cfg.what + " run on " + o.addr));
    const ul = el("ul");
    const v = o.covered_verdicts || o.verdicts || {};                  // the cases BluForge can run, when the run reports them
    ul.appendChild(el("li", null, "SIG test cases: " + Object.keys(v).sort().map(function (k) { return k + " " + v[k]; }).join(", ")));
    (o.fail_reasons || []).forEach(function (r) { ul.appendChild(el("li", null, r)); });
    if (o.report) {
      const li = el("li");
      const a = el("a", "lf-link", "Open the full report");
      a.href = reportUrl(o.report);
      a.target = "_blank"; a.rel = "noopener";
      li.appendChild(a);
      if (hasPdf(o.report, o)) {
        const pa = el("a", "lf-link", "PDF");
        pa.href = reportUrl(o.report, "report.pdf");
        pa.target = "_blank"; pa.rel = "noopener";
        li.appendChild(document.createTextNode(" \u00b7 "));
        li.appendChild(pa);
      }
      const ca = el("a", "lf-link", "Packets (PCAP)");
      ca.href = reportUrl(o.report, "packets.pcap");
      li.appendChild(document.createTextNode(" \u00b7 "));
      li.appendChild(ca);
      box.appendChild(ul);
      ul.appendChild(li);
    } else box.appendChild(ul);
    box.classList.remove("hidden");
  }

  // ---------------------------------------------------------------- enablement + stream
  function enable() {
    const h = radio();
    const st = BF.state();
    const reserved = h !== null && (st.classic_reserved || []).indexOf(h) !== -1;
    const busy = (st.running || []).some(function (j) { return j.dev === h; });
    const off = !reserved || busy || !catalog;
    if ($("cf_start").disabled !== off) $("cf_start").disabled = off;
    $("cf_clear").classList.toggle("hidden", (st.running || []).some(function (j) { return j.id === currentJob; }));   // not during a run
  }

  // a page opened, refreshed or reconnected during a run: show the question that is waiting now
  function resumePrompt() {
    if (!catalog) return;
    (BF.state().running || []).forEach(function (j) {
      if (j.kind !== cfg.tool || !(j.prompts || []).length) return;
      const live = (BF.state().running || []).some(function (r) { return r.id === currentJob; });
      if (!live) prepareProgress(catalog.order, j.id);
      if (j.id === currentJob) j.prompts.forEach(function (p) { if (p.title) showPrompt(p, p.left); else if (currentPrompt === null) showPrompt(p); });
    });
  }

  function onEvent(evt, kind) {
    if (evt.type === "render") { enable(); resumePrompt(); return; }
    if (!catalog) { if (evt.type === "line" ? kind === cfg.tool : true) early.push([evt, kind]); return; }
    if (evt.type === "status" && evt.job && evt.job.kind === cfg.tool) {
      if (evt.event === "started" && evt.job.id !== currentJob) {
        prepareProgress(catalog ? catalog.order : [], evt.job.id);       // started from another browser
      }
      if (evt.event === "finished" && evt.job.id === currentJob) { hidePrompt(); Guide.closeJob(currentJob); }
      return;
    }
    if (evt.type !== "line" || !evt.text || evt.text.charAt(0) !== "{") return;
    let o;
    try { o = JSON.parse(evt.text); } catch (e) { return; }
    if (!o || !o.m) return;
    if (currentJob === null && kind === cfg.tool && (o.m === "proc_start" || o.m === "prompt")) prepareProgress(catalog ? catalog.order : [], evt.job_id);
    if (evt.job_id !== currentJob) return;
    if (o.m === "proc_start") setVerdict(o.procedure, "running");
    else if (o.m === "check") addCheck(o);
    else if (o.m === "proc_done") setVerdict(o.procedure, o.verdict, o.reason);
    else if (o.m === "prompt") showPrompt(o);
    else if (o.m === "prompt_note") Guide.note(currentJob, o.id, o.text);
    else if (o.m === "prompt_done") { if (o.id === currentPrompt) hidePrompt(); Guide.finish(currentJob, o.id, o.answer); }
    else if (o.m === "summary" && o.test === cfg.test) showSummary(o);
  }
  BF.hooks.push(onEvent);

  if ($("cf_scope")) $("cf_scope").addEventListener("change", applyScope);
  $("cf_start").addEventListener("click", start);
  document.getElementById("c_dev").addEventListener("change", enable);
  loadCatalog().then(function () {
    const q = early;
    early = [];
    if (catalog) q.forEach(function (e) { onEvent(e[0], e[1]); });
    enable();
    resumePrompt();
  });
  }

  panel({ prefix: "cf", tool: "c_conformance", test: "conformance", catalogUrl: "/api/conformance/catalog",
          what: "A2DP Sink conformance" });
  panel({ prefix: "hf", tool: "c_hfp_conformance", test: "hfp-conformance", catalogUrl: "/api/hfp-conformance/catalog",
          what: "HFP validation" });
  panel({ prefix: "av", tool: "c_avrcp_conformance", test: "avrcp-conformance", catalogUrl: "/api/avrcp-conformance/catalog",
          what: "AVRCP validation" });
})();
