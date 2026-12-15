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
  function hasPdf(rel) { return /_(avrcp|hfp)\//.test(String(rel)); }   // AVRCP and HFP runs also write report.pdf
  window.BFConformance = { reportUrl: reportUrl, hasPdf: hasPdf };

  // cfg: prefix (element ids), tool (job kind), test (summary.test), catalogUrl, what (wording)
  function panel(cfg) {
  if (!document.getElementById(cfg.prefix + "_group")) return;
  let catalog = null;
  let currentJob = null;          // job id of the run being shown
  let currentPrompt = null;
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
  }

  function addCheck(o) {
    const tr = $("cf_row_" + o.procedure);
    if (!tr) return;
    const mark = o.ok === true ? "✔ " : o.ok === false ? "✘ " : "? ";
    const d = el("div", o.ok === true ? "ok" : o.ok === false ? "bad" : "unk", mark + o.name + (o.detail ? " - " + o.detail : ""));
    tr.cells[3].appendChild(d);
  }

  // ---------------------------------------------------------------- prompts
  function showPrompt(o) {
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
    const v = o.verdicts || {};
    ul.appendChild(el("li", null, "SIG test cases: " + Object.keys(v).sort().map(function (k) { return k + " " + v[k]; }).join(", ")));
    (o.fail_reasons || []).forEach(function (r) { ul.appendChild(el("li", null, r)); });
    if (o.report) {
      const li = el("li");
      const a = el("a", "lf-link", "Open the full report");
      a.href = reportUrl(o.report);
      a.target = "_blank"; a.rel = "noopener";
      li.appendChild(a);
      if (hasPdf(o.report)) {
        const pa = el("a", "lf-link", "PDF");
        pa.href = reportUrl(o.report, "report.pdf");
        pa.target = "_blank"; pa.rel = "noopener";
        li.appendChild(document.createTextNode(" \u00b7 "));
        li.appendChild(pa);
      }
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
  }

  BF.hooks.push(function (evt, kind) {
    if (evt.type === "render") { enable(); return; }
    if (evt.type === "status" && evt.job && evt.job.kind === cfg.tool) {
      if (evt.event === "started" && evt.job.id !== currentJob) {
        prepareProgress(catalog ? catalog.order : [], evt.job.id);       // started from another browser
      }
      if (evt.event === "finished" && evt.job.id === currentJob) hidePrompt();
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
    else if (o.m === "prompt_done" && o.id === currentPrompt) hidePrompt();
    else if (o.m === "summary" && o.test === cfg.test) showSummary(o);
  });

  $("cf_start").addEventListener("click", start);
  document.getElementById("c_dev").addEventListener("change", enable);
  loadCatalog().then(enable);
  }

  panel({ prefix: "cf", tool: "c_conformance", test: "conformance", catalogUrl: "/api/conformance/catalog",
          what: "A2DP Sink conformance" });
  panel({ prefix: "hf", tool: "c_hfp_conformance", test: "hfp-conformance", catalogUrl: "/api/hfp-conformance/catalog",
          what: "HFP validation" });
  panel({ prefix: "av", tool: "c_avrcp_conformance", test: "avrcp-conformance", catalogUrl: "/api/avrcp-conformance/catalog",
          what: "AVRCP validation" });
})();
