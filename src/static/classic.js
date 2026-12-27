/* Bluetooth Classic (BR/EDR) tab. Pure vanilla JS, no libraries. Talks to
   /api/classic/* (one-shot actions, reservation, results) and /api/start for
   the long-running tests; live data arrives through app.js's SSE stream via
   window.BF.hooks. */
(function () {
  "use strict";
  const BF = window.BF;
  if (!BF) { console.error("classic.js needs app.js (window.BF)"); return; }

  const JOB_LABEL = { c_a2dp: "A2DP stream", c_a2dp_series: "A2DP test", c_load: "Realistic Classic interference", c_traffic: "Realistic Classic traffic", c_avrcp_watch: "AVRCP button watch", c_cycle: "Connect cycling", c_hfp: "HFP call", c_conformance: "Conformance (A2DP Sink / AVDTP)", c_avrcp_conformance: "AVRCP profile validation", c_hfp_conformance: "HFP profile validation" };
  const ADDR_RE = /^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$/;
  const MAX_POINTS = 300;
  const ACL_CAP = "ACL throughput, exact (kbit/s) - TX sent / controller-completed / RX";

  let pending = 0;                 // in-flight one-shot actions (UI is locked while > 0)
  let lastDevices = [];
  let infoTimer = null;
  const live = { rssi: [], kbps: [], done: [], rx: [], dAvg: [], dP95: [], dMax: [], jit: [], lost: 0, lb: false,
                 sum: { kbps: 0, done: 0, rx: 0 }, n: 0, active: 0, total: 0, dc: 0, keys: 0, job: null };

  // ---------------------------------------------------------------- utils
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  async function post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    let j = null;
    try { j = await r.json(); } catch (e) { /* non-JSON error body */ }
    if (!r.ok || (j && j.ok === false)) throw new Error((j && (j.error || j.msg)) || r.statusText);
    return j;
  }
  async function get(path) {
    const r = await fetch(path);
    if (!r.ok) throw new Error(r.statusText);
    return r.json();
  }
  function num(id) { return $(id).value.trim(); }
  function dev() { const v = parseInt($("c_dev").value, 10); return isNaN(v) ? null : v; }
  function addr() { return $("c_addr").value.trim().toUpperCase(); }
  function fmt(v, unit, digits) {
    if (v === null || v === undefined || v === "") return "-";
    return (typeof v === "number" && digits !== undefined ? v.toFixed(digits) : String(v)) + (unit || "");
  }
  function state() { return BF.state(); }
  function isReserved(h) { return (state().classic_reserved || []).indexOf(h) !== -1; }
  // An audio file is opened by the unit that OWNS the radio, not by the unit serving this page and not by the browser's computer, so the
  // path field names that unit (a path that exists only on the manager is refused when the radio is on a resource).
  function unitLabel(h) {
    const base = Math.floor(h / 100) * 100;
    const u = (state().units || []).find(function (x) { return x.base === base; });
    return u ? ((u.eid || "") + (u.host ? " (" + u.host + ")" : "")) || "this unit" : "this unit";
  }
  function setFileLabel(fieldId, h) {
    const f = $(fieldId);
    const l = f && f.querySelector("label");
    const t = "Audio file path on " + (h === null ? "the unit that owns the radio" : unitLabel(h)) + " (loops)";
    if (l && l.textContent !== t) l.textContent = t;
  }
  function jobOn(h) {
    return (state().running || []).find(function (j) { return j.dev === h && j.kind.indexOf("c_") === 0; });
  }
  function bleJobOn(h) {
    return (state().running || []).find(function (j) { return j.dev === h && j.kind.indexOf("c_") !== 0; });
  }

  // ---------------------------------------------------------------- console / banner
  function consoleLine(text, dev_, forceCls) {
    const box = $("c_console");
    const line = el("div");
    let cls = "dim";
    if (forceCls) cls = forceCls;
    else if (text.indexOf("[*]") === 0) cls = "s";
    else if (text.indexOf("[+]") === 0) cls = "g";
    else if (text.indexOf("[!]") === 0) cls = "y";
    else if (text.indexOf("[x]") === 0) cls = "r";
    line.className = cls;
    line.textContent = (dev_ !== null && dev_ !== undefined ? BF.label(dev_) + ": " : "") + text;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
    while (box.childElementCount > 400) box.removeChild(box.firstChild);
  }
  function banner(text, bad) {
    const b = $("c_pf_banner");
    if (!text) { b.classList.add("hidden"); return; }
    b.className = "c-banner" + (bad ? " bad" : "");
    b.textContent = text;
  }

  // ---------------------------------------------------------------- enablement
  function applyEnablement() {
    const h = dev();
    $("c_live_clear").classList.toggle("hidden", (state().running || []).some(function (j) { return j.kind.indexOf("c_") === 0; }));   // not during a run
    setFileLabel("c_a2_file_f", h);
    const reserved = h !== null && isReserved(h);
    const job = h !== null ? jobOn(h) : null;
    const ble = h !== null ? bleJobOn(h) : null;
    const locked = pending > 0;
    // always allowed: choosing a radio, reserving/releasing (server re-checks)
    const needReserved = ["c_scan", "c_list", "c_pair", "c_connect", "c_disconnect", "c_remove", "c_info",
      "c_a2_start", "c_vol_test", "c_w_start", "c_cy_start", "c_hf_start"];
    const stopsStream = ["c_scan", "c_pair", "c_connect", "c_disconnect", "c_remove", "c_a2_start", "c_w_start", "c_cy_start", "c_hf_start"];
    function setDis(node, off) { if (node.disabled !== off) node.disabled = off; }
    needReserved.forEach(function (id) {
      let off = !reserved || locked;
      if (job && stopsStream.indexOf(id) !== -1) off = true;
      setDis($(id), off);
    });
    document.querySelectorAll("[data-plr]").forEach(function (b) { setDis(b, !reserved || locked); });
    setDis($("c_reserve"), locked || (!!ble && !reserved));
    const rlabel = reserved ? "Release to BLE engine" : "Reserve for Classic";
    if ($("c_reserve").textContent !== rlabel) $("c_reserve").textContent = rlabel;
    document.querySelectorAll("#c_devTable .mini-btn").forEach(function (b) {
      setDis(b, locked || !!(job && b.dataset.needsIdle === "1"));
    });
    let txt = "not reserved";
    let pill = "off";
    if (ble) { txt = "BLE job " + ble.id + " running"; pill = "busy"; }
    else if (job) { txt = "Classic job " + job.id + " (" + (JOB_LABEL[job.kind] || job.kind) + ")"; pill = "busy"; }
    else if (reserved) { txt = "reserved - idle"; pill = "ok"; }
    const rs = $("c_radio_state");
    const sig = pill + "|" + txt;
    if (rs.dataset.sig !== sig) {
      rs.dataset.sig = sig;
      rs.innerHTML = "";
      rs.appendChild(el("span", "pill " + pill, txt));
    }
  }

  function populateDev() {
    const sel = $("c_dev");
    const prev = sel.value;
    const all = state().all_hci || [];
    const sig = all.join(",") + "|" + (state().classic_reserved || []).join(",");
    if (sel.dataset.sig === sig) return;
    sel.dataset.sig = sig;
    sel.innerHTML = "";
    all.forEach(function (h) {
      const o = el("option", null, BF.label(h) + (isReserved(h) ? "  (Classic)" : ""));
      o.value = h;
      sel.appendChild(o);
    });
    if (prev && all.indexOf(parseInt(prev, 10)) !== -1) sel.value = prev;
    else if ((state().classic_reserved || []).length) sel.value = state().classic_reserved[0];
    else if (all.length) {                                       // default away from hci0 (bluetoothctl's default), on this unit if it has radios
      const here = all.filter(function (h) { return h < 100; });
      sel.value = (here.length ? here : all).slice(-1)[0];
    }
  }

  // ---------------------------------------------------------------- step 1: one line that says what to do next
  const DOING = { scan: "Searching for devices...", pair: "Pairing...", connect: "Connecting...", disconnect: "Disconnecting...", remove: "Forgetting the device..." };
  const changed = [];                                    // quick.js: called whenever the radio, the device or its state changes
  let doing = "", failed = "", listKey = "";
  function selected() { return lastDevices.find(function (d) { return d.addr === addr(); }) || null; }
  function stepState() {
    const h = dev(), d = selected(), name = d ? d.name || d.addr : "";
    let t, cls = "";
    if (h === null) t = "No Bluetooth radio found.";
    else if (doing) t = doing;
    else if (jobOn(h)) t = "A test is running on this radio.";
    else if (bleJobOn(h)) t = "A Bluetooth LE job is running on this radio. Choose another radio or wait until it ends.";
    else if (failed) { t = failed; cls = "bad"; }
    else if (!isReserved(h)) t = "Choose a radio and press Reserve for Classic.";
    else if (!lastDevices.length) t = "Put your device in pairing mode and press Scan.";
    else if (!d) t = "Press Select next to your device in the list. Not listed? Put it in pairing mode and press Scan.";
    else if (!d.paired) t = name + " is selected. Press Pair.";
    else if (!d.connected) t = name + " is paired. Press Connect.";
    else { t = "\u2714 " + name + " is connected. Continue with step 2."; cls = "ok"; }
    const n = $("c_step_state");
    if (n.textContent !== t) n.textContent = t;
    n.className = "q-next" + (cls ? " " + cls : "");
    changed.forEach(function (fn) { fn(); });
  }
  window.BFClassic = { dev: dev, selected: selected, changed: changed };

  // ---------------------------------------------------------------- one-shot actions
  async function act(action, params, quiet) {
    const h = dev();
    if (h === null) throw new Error("no radio selected");
    // Background polls (quiet) must not lock the page: locking on every 5 s
    // auto-refresh made every button grey out and flash back.
    if (!quiet) { pending++; failed = ""; doing = DOING[action] || ""; applyEnablement(); stepState(); }
    try {
      const r = await post("/api/classic/action", { dev: h, action: action, params: params || {} });
      if (!quiet) banner(null);
      return r;
    } catch (e) {
      if (!quiet) { consoleLine("[x] " + action + ": " + e.message, h); banner(action + " failed: " + e.message, true); failed = action.charAt(0).toUpperCase() + action.slice(1) + " failed: " + e.message; }
      throw e;
    } finally {
      if (!quiet) { pending--; doing = ""; applyEnablement(); stepState(); }
    }
  }
  function needAddr() {
    const a = addr();
    if (!ADDR_RE.test(a)) { banner("Enter or select a DUT address first (AA:BB:CC:DD:EE:FF).", true); return null; }
    return a;
  }

  // ---------------------------------------------------------------- adapter + devices
  function shortProfiles(uuids) {
    const keep = [];
    (uuids || []).forEach(function (u) {
      const m = u.match(/^(.*) \(([0-9a-f]{8})\)$/i);
      if (m && m[1] !== "PnP" && m[1] !== "GAP" && m[1] !== "GATT") keep.push(m[1]);
    });
    return keep.join(", ");
  }

  function renderAdapter(a) {
    if (!a) { $("c_adapter").textContent = "-"; return; }
    $("c_adapter").textContent = a.addr + (a.powered ? "  powered" : "  OFF") + (a.discovering ? "  scanning" : "");
  }

  let devSig = "";
  function renderDevices(list) {
    lastDevices = list || [];
    stepState();
    const sig = JSON.stringify(lastDevices) + "|" + addr();
    if (sig === devSig) return;
    devSig = sig;
    const tb = document.querySelector("#c_devTable tbody");
    tb.innerHTML = "";
    if (!lastDevices.length) {
      const tr = el("tr"); const td = el("td", null, "No Classic devices known on this radio yet - run Scan with the DUT in pairing/discoverable mode.");
      td.colSpan = 8; tr.appendChild(td); tb.appendChild(tr); return;
    }
    lastDevices.forEach(function (d) {
      const tr = el("tr", d.addr === addr() ? "running" : (d.connected ? "running" : null));
      tr.appendChild(el("td", null, d.name || "(unnamed)"));
      tr.appendChild(el("td", null, d.addr));
      tr.appendChild(el("td", null, (d.icon || "") + (d.class ? " " + d.class : "")));
      tr.appendChild(el("td", "num", fmt(d.rssi)));
      tr.appendChild(el("td", null, d.paired ? "yes" : "no"));
      tr.appendChild(el("td", null, d.connected ? "yes" : "no"));
      tr.appendChild(el("td", "wrap", shortProfiles(d.uuids)));
      const td = el("td");
      function btn(label, fn, needsIdle) {
        const b = el("button", "mini-btn", label);
        if (needsIdle) b.dataset.needsIdle = "1";
        b.addEventListener("click", fn);
        td.appendChild(b); td.appendChild(document.createTextNode(" "));
      }
      btn(d.addr === addr() ? "Selected" : "Select", function () { failed = ""; $("c_addr").value = d.addr; renderDevices(lastDevices); refreshInfo(true); });
      tr.appendChild(td);
      tb.appendChild(tr);
    });
    applyEnablement();
  }

  async function loadDevices(scan) {
    const h = dev();
    if (h === null || !isReserved(h)) { renderDevices([]); renderAdapter(null); return; }
    try {
      let r;
      if (scan) {
        consoleLine("[*] scanning (BR/EDR inquiry) on " + BF.label(h) + " ...", null);
        r = await act("scan", { duration: num("c_scan_dur") || 12 });
      } else {
        r = await act("devices", {}, true);
      }
      renderAdapter(r.adapter);
      const on = r.devices.filter(function (d) { return d.connected; });
      const pick = !addr() && on.length === 1;           // page reopened with the device still connected
      if (pick) $("c_addr").value = on[0].addr;
      renderDevices(r.devices);
      if (pick) refreshInfo(true);
      if (scan) consoleLine("[+] scan finished: " + r.devices.length + " device(s)", null);
    } catch (e) { /* already reported by act() for scans; silent for passive list */ }
  }

  // ---------------------------------------------------------------- DUT info
  function setText(id, v) { const n = $(id); if (n.textContent !== String(v)) n.textContent = v; }
  function renderInfo(d) {
    const t = d.transport || {};
    const link = d.link || {};
    setText("c_d_conn", d.connected ? "connected" + (d.paired ? " (paired)" : "") : (d.paired ? "paired, not connected" : "not paired"));
    setText("c_d_state", t.state || "-");
    let codec = t.codec || "-";
    if (t.sbc && t.sbc.bitrate_kbps_max) codec += " (" + t.sbc.freq / 1000 + " kHz " + t.sbc.mode + ", bitpool " + t.sbc.bitpool_min + "-" + t.sbc.bitpool_max + ", <= " + t.sbc.bitrate_kbps_max + " kbit/s)";
    setText("c_d_codec", codec);
    setText("c_d_rssi", fmt(link.rssi, " dB (offset)"));
    setText("c_d_lq", fmt(link.lq, " / 255"));
    setText("c_d_txp", fmt(link.tx_power, " dBm"));
    setText("c_d_vol", t.volume !== undefined && t.volume !== null ? t.volume + " / 127" : "n/a");
    setText("c_d_bat", d.battery !== undefined && d.battery !== null ? d.battery + " %" : "n/a");
    setText("c_d_prof", d.audio_card ? d.audio_card.active_profile : "-");
    setText("c_d_uuids", shortProfiles(d.uuids) || "-");
  }
  async function refreshInfo(force) {
    const h = dev();
    const a = addr();
    if (h === null || !isReserved(h) || !ADDR_RE.test(a)) return;
    if (!force && (pending > 0 || document.hidden)) return;
    try {
      const r = await act("info", { addr: a }, true);
      renderInfo(r.device);
      const d = lastDevices.find(function (x) { return x.addr === a; });      // the device may drop or come back by itself
      if (d && h === dev() && (!!d.connected !== !!r.device.connected || !!d.paired !== !!r.device.paired)) {
        renderDevices(lastDevices.map(function (x) { return x === d ? Object.assign({}, d, { connected: r.device.connected, paired: r.device.paired }) : x; }));
      }
    } catch (e) {
      ["c_d_conn", "c_d_state", "c_d_codec", "c_d_rssi", "c_d_lq", "c_d_txp", "c_d_vol", "c_d_bat", "c_d_prof", "c_d_uuids"]
        .forEach(function (id) { setText(id, "-"); });
      setText("c_d_conn", /not known/.test(e.message) ? "unknown to this radio (scan first)" : "-");
    }
  }
  function startInfoTimer() {
    if (infoTimer) clearInterval(infoTimer);
    infoTimer = setInterval(function () {
      if ($("tab-classic").classList.contains("show") && $("c_autoinfo").checked) refreshInfo(false);
    }, 5000);
  }

  // ---------------------------------------------------------------- start / stop tests
  async function startJob(tool, params) {
    const h = dev();
    const a = needAddr();
    if (a === null || h === null) return;
    params.addr = a;
    try {
      const r = await post("/api/start", { tool: tool, dev: h, params: params });
      consoleLine("[*] started " + JOB_LABEL[tool] + " as " + r.job_id, h);
      banner(null);
    } catch (e) {
      consoleLine("[x] could not start " + JOB_LABEL[tool] + ": " + e.message, h);
      banner("Could not start " + JOB_LABEL[tool] + ": " + e.message, true);
    }
  }

  // ---------------------------------------------------------------- results box
  // The delay figures say what they are: link delay is host-observed delivery time of one audio packet, not the audio latency a
  // listener hears, and anything the sink only reports is labelled as reported.
  function delayLines(sm, li) {
    const ld = sm.link_delay;
    if (ld && ld.available) {
      const d = ld.delay_ms, j = ld.jitter_ms;
      li("link delay of " + d.n + " audio packets (ms) min/avg/p50/p95/p99/max " + [d.min, d.avg, d.p50, d.p95, d.p99, d.max].join(" / ") +
        (j ? "; jitter (mean difference between consecutive packets) " + j.avg + " ms, p95 " + j.p95 + " ms, max " + j.max + " ms" : "") +
        (ld.late ? "; " + ld.late.n + " packet(s) over " + ld.late.limit_ms + " ms" : "") +
        (ld.flush_events ? "; " + ld.flush_events + " flush event(s) (the controller dropped audio data)" : ""));
      li("  how: first ACL fragment handed to the controller until the controller reports the last fragment completed, kernel timestamps (" +
        (ld.clock || "?") + (ld.valid ? "" : ", NOT TRUSTWORTHY: " + (ld.notes || []).join("; ")) + "). This is the link, not the audio latency a listener hears: the host's audio buffer (" +
        (sm.stream_latency_setting_ms != null ? sm.stream_latency_setting_ms + " ms requested" : "?") + ") and the sink's own buffer and decoder are not included.");
    } else if (ld) {
      li("link delay: not measured (" + (ld.reason || "no data") + ")");
    }
    const cx = ld && ld.coexistence;                                   // what else the radio did: it shares its time with the Classic link
    if (cx) {
      (cx.warnings || []).forEach(function (w) { li("WARNING: " + w); });
      li("other use of the radio during the run (share of the run): LE scan " + cx.le_scan.enabled_pct + " %, LE advertising " + cx.le_adv.enabled_pct +
        " %, LE connection attempt " + cx.le_connect.enabled_pct + " %, inquiry " + cx.inquiry.enabled_pct + " %");
    }
    const lb = sm.loopback;
    if (lb) {
      li("loopback (internal receiver, both radios of this unit): " + lb.matched + " of " + (lb.matched + lb.lost) + " audio packets received, " + lb.lost + " lost (" + lb.loss_pct +
        " %)" + (lb.delay_ms ? ", true one-way delay avg/p95/max " + lb.delay_ms.avg + " / " + lb.delay_ms.p95 + " / " + lb.delay_ms.max + " ms" : "") +
        (lb.jitter_ms ? ", jitter " + lb.jitter_ms.avg + " ms" : "") + (lb.duplicates ? ", " + lb.duplicates + " duplicate(s)" : "") + (lb.reordered ? ", " + lb.reordered + " out of order" : ""));
      if (lb.completion_minus_arrival_ms) li("  check: the sender-side delay reads " + lb.completion_minus_arrival_ms.p50 + " ms (median) from the receiver's own timestamp of the same packet, range " +
        lb.completion_minus_arrival_ms.min + " to " + lb.completion_minus_arrival_ms.max + " ms");
    }
    const sc = sm.stream_control;                                      // what the two ends said to each other about starting and stopping the stream
    if (sc && sc.counts) {
      const names = Object.keys(sc.counts).sort().map(function (k) { return k.replace(/_/g, " ") + " x" + sc.counts[k]; });
      const sus = (sc.events || []).filter(function (e) { return e.from === "remote" && e.signal === "SUSPEND"; }).map(function (e) { return e.t_s + " s"; });
      li((sc.counts.remote_suspend ? "WARNING: the receiving device suspended the stream (AVDTP SUSPEND, at " + sus.join(", ") + (sc.events_total > (sc.events || []).length ? ", ..." : "") + "). " : "") +
        "stream control seen on the air: " + names.join(", ") +
        (sc.suspended_pct !== undefined && sc.counts.remote_suspend ? "; the other end held the stream suspended for " + sc.suspended_s + " s of " + sc.stream_window_s +
          " s (" + sc.suspended_pct + " %), which is what the active share above is based on (state sampled during the run: " + sm.active_pct_sampled + " %)" : ""));
    }
    if (sm.pulse_sink_resumes) li("PulseAudio suspended the Bluetooth sink " + sm.pulse_sink_resumes + " time(s) and it was resumed each time. With an internal receiver on PulseAudio the receiving radio's device is not an audio device for PulseAudio, so the receiver suspends the stream about every 5 s; use PipeWire, or a speaker as the receiver, to avoid the gaps.");
    if (sm.sink_reported_delay_ms) li("delay reported by the sink itself (AVDTP delay report, not measured): " + sm.sink_reported_delay_ms.last + " ms" +
      (sm.sink_reported_delay_ms.min !== sm.sink_reported_delay_ms.max ? " (range " + sm.sink_reported_delay_ms.min + " to " + sm.sink_reported_delay_ms.max + ")" : ""));
    else if (sm.test === "a2dp") li("the sink did not report its own delay (AVDTP delay reporting not offered)");
  }

  // Downloads of a finished A2DP / interference-stream run. The result files live on the unit that ran it; this page's own server
  // fetches them from there and builds the report ('<unit base>__<file>' names a resource's file), so nothing is stored in the browser.
  function resultName(sm, gdev) {
    const base = String(sm.saved_as || "").split("/").pop();
    const unit = typeof gdev === "number" ? Math.floor(gdev / 100) * 100 : 0;
    return base ? (unit ? unit + "__" : "") + base : null;
  }
  // The six A2DP KPIs of a test series, as the median of the runs and the range (a2dp_kpis.py has the definitions).
  const SERIES_LINES = [
    ["Connection time", "connect_ms", " ms"], ["Stream start: DUT response to START", "start_answer_ms", " ms"],
    ["Stream start: first audio acknowledged", "first_audio_ms", " ms"], ["Sustained rate vs codec rate", "delivered_pct", " %"], ["Average audio data rate", "delivered_kbps", " kbit/s"],
    ["Minimum one-second throughput", "worst_interval_pct", " % of typical"], ["Packet delivery time, median", "delivery_p50_ms", " ms"],
    ["Packet delivery time, 99th percentile", "delivery_p99_ms", " ms"], ["Jitter", "jitter_ms", " ms"],
    ["Disconnects", "disconnects", ""], ["Suspensions requested by the DUT", "device_suspends", ""],
    ["Flushed audio packets", "radio_drops", ""], ["Stream active", "active_pct", " %"]];
  function seriesLines(sm, li) {
    const k = sm.kpis || {};
    li(sm.runs_done + " of " + sm.runs_requested + " runs completed, " + sm.run_duration_s + " s each, codec " + ((sm.codecs || []).join(", ") || "?") +
      (sm.dut_firmware ? ", firmware " + sm.dut_firmware : "") + (sm.distance_m !== null && sm.distance_m !== undefined ? ", at " + sm.distance_m + " m" : ""));
    SERIES_LINES.forEach(function (x) {
      const v = k[x[1]] || {};
      if (!v.n) { li(x[0] + ": not measured"); return; }
      li(x[0] + ": " + v.median + x[2] + (v.min !== v.max ? "  (runs: " + v.min + " to " + v.max + ")" : ""));
    });
    (sm.runs || []).forEach(function (r) {
      li("run " + r.index + ": " + (r.error ? "not completed - " + r.error : (r.pass ? "PASS" : "FAIL")));
    });
    li("The report has every KPI with its meaning, the limits, each run and the conditions.");
  }

  function reportLinks(sm, gdev) {
    const name = resultName(sm, gdev);
    if (!name || ["a2dp", "load", "a2dp_series", "hfp", "avrcp-volume", "avrcp-watch"].indexOf(sm.test) < 0) return null;
    const wrap = el("div", "c-reports");
    wrap.appendChild(el("span", "c-reports-label", "Report: "));
    const links = [["View (HTML)", "/api/classic/report/" + name + ".html", true], ["Download HTML", "/api/classic/report/" + name + ".html?download=1", false],
     ["Download PDF", "/api/classic/report/" + name + ".pdf", false], ["Result (JSON)", "/api/classic/result/" + name + ".json", false]];
    if (sm.test === "a2dp" || sm.test === "load" || sm.test === "hfp") links.push(["Samples (CSV)", "/api/classic/result/" + name + ".csv", false]);
    const unit = (/^\d+__/.exec(name) || [""])[0];               // the packet captures lie next to the result, on the same unit
    (sm.test === "a2dp_series" ? sm.runs || [] : [sm]).forEach(function (r) {
      if (r.pcap && r.pcap.file) links.push([(sm.test === "a2dp_series" ? "Test " + r.index + " packets" : "Packets") + " (PCAP)" + (r.pcap.complete ? "" : " - incomplete"),
        "/api/classic/result/" + unit + r.pcap.file, false]);
    });
    links.forEach(function (l) {
      const a = el("a", "c-report-link", l[0]);
      a.href = l[1];
      a.rel = "noopener";
      if (l[2]) a.target = "_blank";
      wrap.appendChild(a);
    });
    return wrap;
  }

  function showResult(sm, gdev) {
    const box = $("c_result");
    box.className = "c-result " + (sm.pass ? "pass" : "fail");
    box.innerHTML = "";
    const isLoad = sm.test === "load" || sm.test === "traffic";
    const where = typeof gdev === "number" ? BF.label(gdev) : (typeof sm.hci === "number" ? BF.label(sm.hci) : "bluphy" + (sm.hci + 1));
    const notMeasured = (sm.not_measured || []).map(function (n) { return n === "xruns" ? "underruns" : n; });
    box.appendChild(el("h4", null, (sm.pass ? (isLoad ? "OK" : "PASS") : (isLoad ? "FLAGGED" : "FAIL")) + (sm.pass && notMeasured.length ? " (" + notMeasured.join(", ") + " not measured)" : "") +
      " - " + (JOB_LABEL["c_" + String(sm.test).replace("-", "_")] || sm.test) + " on " + sm.addr + " (" + where + ")"));
    const ul = el("ul");
    (sm.fail_reasons || []).forEach(function (r) { ul.appendChild(el("li", null, r)); });
    function li(t) { ul.appendChild(el("li", null, t)); }
    if (sm.test === "a2dp_series") {
      seriesLines(sm, li);
    } else if (sm.test === "a2dp" || sm.test === "load") {
      li("duration " + sm.duration_s + " s, codec " + (sm.codec || "?") + ", active " + sm.active_pct + " %, " +
        (sm.xruns_measured === false ? "underruns not measured (PulseAudio cannot count them)" : "xruns " + sm.xruns) +
        ", disconnects " + sm.disconnects + (sm.reconnect_ms && sm.reconnect_ms.length ? ", reconnects " + sm.reconnect_ms.join("/") + " ms" : ""));
      if (sm.rssi) li("RSSI offset min/avg/max " + sm.rssi.min + " / " + sm.rssi.avg + " / " + sm.rssi.max + " dB (BR/EDR Read RSSI: 0 = inside the golden receive range, not dBm)");
      if (sm.tx_kbps) li("ACL TX throughput min/avg/max " + sm.tx_kbps.min + " / " + sm.tx_kbps.avg + " / " + sm.tx_kbps.max + " kbit/s (" + (sm.throughput_src || "?") + ")");
      if (sm.acl_total) li("exact totals over " + sm.acl_total.seconds + " s: sent " + sm.acl_total.tx_bytes + " B, controller-completed " +
        sm.acl_total.done_bytes + " B, received " + sm.acl_total.rx_bytes + " B  =>  average " + sm.acl_total.avg_tx_kbps + " kbit/s TX");
      if (sm.afh) li("Classic hop channels in use (AFH): " + (sm.afh.enabled ? sm.afh.channels_min + " to " + sm.afh.channels_max + " of 79" : "AFH off, all 79") + " (" + sm.afh.reads + " reads)");
      delayLines(sm, li);
      if (sm.avrcp_keys && Object.keys(sm.avrcp_keys).length) li("AVRCP keys seen: " + JSON.stringify(sm.avrcp_keys));
    } else if (sm.test === "traffic") {
      li(sm.kind_label + ": links up " + sm.active_pct + " % of " + sm.duration_s + " s, delivered " + sm.delivered_bytes + " B, average " +
        (sm.app_kbps ? sm.app_kbps.avg : "?") + " kbit/s (busy " + sm.busy_pct + " % of the time), drops " + sm.disconnects +
        (sm.reconnects ? ", reconnects " + sm.reconnects : ""));
      (sm.streams || []).forEach(function (st) {
        const bits = [];
        if (st.files !== undefined) bits.push(st.files + " file(s)" + (st.file_kbps_avg ? ", avg " + st.file_kbps_avg + " kbit/s each" : ""));
        if (st.segments !== undefined) bits.push(st.segments + " segment(s)" + (st.late_segments ? ", " + st.late_segments + " late" : ""));
        li("  " + st.name + " (" + st.proto + ", " + (st.direction === "up" ? "sent" : "received") + " by the radio): " + st.rx_bytes + " B delivered" + (bits.length ? ", " + bits.join(", ") : ""));
      });
      if (sm.acl_kbps) li("ACL traffic, both directions, min/avg/max " + sm.acl_kbps.min + " / " + sm.acl_kbps.avg + " / " + sm.acl_kbps.max + " kbit/s (" + (sm.throughput_src || "?") + ")");
      if (sm.rssi) li("RSSI offset min/avg/max " + sm.rssi.min + " / " + sm.rssi.avg + " / " + sm.rssi.max + " dB");
      if (sm.afh) li("Classic hop channels in use (AFH): " + (sm.afh.enabled ? sm.afh.channels_min + " to " + sm.afh.channels_max + " of 79" : "AFH off, all 79") + " (" + sm.afh.reads + " reads)");
    } else if (sm.test === "hfp") {
      li("scenario " + sm.scenario + ": RFCOMM ch " + sm.rfcomm_channel + " in " + sm.rfcomm_ms + " ms, service link " + (sm.slc_ok ? "UP" : "FAILED") +
        (sm.sco_ms !== null && sm.sco_ms !== undefined ? ", SCO up in " + sm.sco_ms + " ms" : ""));
      if (sm.hf_feature_names) li("DUT features: " + (sm.hf_feature_names.join(", ") || "none") + "; codecs offered: " + (sm.hf_codecs ? sm.hf_codecs.map(function (c) { return ({1: "CVSD", 2: "mSBC", 3: "LC3-SWB"})[c] || c; }).join(", ") : "none sent"));
      if (sm.scenario !== "slc") li("voice codec " + (sm.codec || "none") + (sm.voice_link_settings_requested ? ", link settings " + sm.voice_link_settings_requested : "") +
        (sm.voice_link_result ? " (" + sm.voice_link_result.link_type + ", interval " + sm.voice_link_result.tx_interval_slots + " slots, window " + sm.voice_link_result.retrans_window_slots + ")" : ""));
      if (sm.scenario !== "slc") li("audio: sent " + sm.sco_tx_bytes + " B (" + fmt(sm.sco_tx_pct_of_expected, " % of expected") + "), received " + sm.sco_rx_bytes + " B" +
        (sm.mic_rms_dbfs !== undefined && sm.mic_rms_dbfs !== null ? ", mic level " + sm.mic_rms_dbfs + " dBFS" : "") +
        (sm.mic_msbc_frames_ok !== undefined ? ", " + sm.mic_msbc_frames_ok + " valid mSBC frames from the mic" : "") + "; DUT answered: " + (sm.dut_answered ? "yes" : "no"));
      if (sm.rssi) li("RSSI offset min/avg/max " + sm.rssi.min + " / " + sm.rssi.avg + " / " + sm.rssi.max + " dB");
    } else if (sm.test === "cycle") {
      li(sm.ok + "/" + sm.cycles + " cycles OK (" + sm.success_pct + " %)");
      if (sm.connect_ms) li("connect ms min/avg/p95/max " + sm.connect_ms.min + " / " + sm.connect_ms.avg + " / " + sm.connect_ms.p95 + " / " + sm.connect_ms.max);
      if (sm.transport_ms) li("A2DP transport ready ms min/avg/p95/max " + sm.transport_ms.min + " / " + sm.transport_ms.avg + " / " + sm.transport_ms.p95 + " / " + sm.transport_ms.max);
    } else if (sm.test === "avrcp-watch") {
      if (sm.keys_seen_on_air) li("keys seen on the air: " + (sm.keys_seen_on_air.join(", ") || "none") + "; volume changes reported: " + (sm.volume_notifications || []).filter(function (n) { return n.ctype === "CHANGED"; }).length);
      else li("keys seen: " + JSON.stringify(sm.keys) + (sm.volume_changes && sm.volume_changes.length ? "; volume changes " + sm.volume_changes.length : ""));
    }
    (sm.test_cases || []).forEach(function (tc) {
      li(tc.id + " " + tc.title + ": " + tc.verdict + " - " + tc.evidence + (tc.coverage && tc.coverage !== "full" ? " [" + tc.coverage + "]" : ""));
    });
    if (sm.saved_as) li("saved: " + sm.saved_as + ".json / .csv");
    box.appendChild(ul);
    const rl = reportLinks(sm, gdev);
    if (rl) box.appendChild(rl);
    if (sm.report && (sm.test === "conformance" || sm.test === "avrcp-conformance" || sm.test === "hfp-conformance") && window.BFConformance) {
      const wrap = el("div", "c-reports");
      wrap.appendChild(el("span", "c-reports-label", "Report: "));
      const a = el("a", "c-report-link", "View (HTML)");
      a.href = window.BFConformance.reportUrl(sm.report);
      a.target = "_blank"; a.rel = "noopener";
      wrap.appendChild(a);
      if (window.BFConformance.hasPdf && window.BFConformance.hasPdf(sm.report, sm)) {
        const pa = el("a", "c-report-link", "Download (PDF)");
        pa.href = window.BFConformance.reportUrl(sm.report, "report.pdf");
        pa.target = "_blank"; pa.rel = "noopener";
        wrap.appendChild(document.createTextNode(" "));
        wrap.appendChild(pa);
      }
      const ca = el("a", "c-report-link", "Packets (PCAP)");
      ca.href = window.BFConformance.reportUrl(sm.report, "packets.pcap");
      wrap.appendChild(document.createTextNode(" "));
      wrap.appendChild(ca);
      box.appendChild(wrap);
    }
  }

  // The saved A2DP test series of every unit, for the before/after comparison.
  async function loadSeries() {
    let res;
    try { res = (await get("/api/classic/results")).results || []; } catch (e) { banner("Could not list the saved tests: " + e.message, true); return; }
    const series = res.filter(function (r) { return r.test === "a2dp_series" && r.file; });
    ["c_cmp_a", "c_cmp_b"].forEach(function (id, i) {
      const sel = $(id), keep = sel.value;
      sel.innerHTML = "";
      series.forEach(function (r) {
        const sm = r.summary || {}, d = sm.dut || {};
        const when = r.mtime ? new Date(r.mtime * 1000).toLocaleString() : "";
        const o = el("option", null, when + " - " + (d.name || r.addr || "?") + (sm.dut_firmware ? " FW " + sm.dut_firmware : "") +
          " - " + (sm.runs_done || "?") + " runs" + (r.pass ? "" : " (FAIL)"));
        o.value = r.file.replace(/\.json$/, "");
        sel.appendChild(o);
      });
      if (keep) sel.value = keep;
      if (!sel.value && series.length) sel.selectedIndex = Math.min(i === 0 ? 1 : 0, series.length - 1);
    });
    setText("c_cmp_hint", series.length ? series.length + " A2DP test(s) found. A = before, B = after. Test both in the same place, at the same distance, with the same number of runs."
      : "No A2DP test with several runs saved yet: run the A2DP test first.");
  }

  // ---------------------------------------------------------------- operator prompts (HFP, button watch)
  const OP_JOBS = {};
  function isOpJob(id) {
    // known from its "started" event, or (page opened after the start) from the running-jobs list
    if (OP_JOBS[id]) return true;
    return (BF.state().running || []).some(function (r) { return r.id === id && (r.kind === "c_hfp" || r.kind === "c_avrcp_watch"); });
  }
  // every open prompt is shown (stacked), so a later question never hides an earlier one
  const opOpen = {};               // "<job>|<prompt id>" -> element
  function showOpPrompt(o, jobId) {
    const key = jobId + "|" + o.id;
    if (opOpen[key]) return;
    const card = el("div", "op-card");
    card.appendChild(el("div", "cf-prompt-text", o.text));
    const bx = el("div", "c-btns");
    o.choices.forEach(function (c) {
      const b = el("button", "lf-btn", c);
      b.addEventListener("click", async function () {
        bx.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
        try { await post("/api/conformance/answer", { job_id: jobId, prompt: o.id, answer: c }); }
        catch (e) { banner("Answer not delivered: " + e.message, true); bx.querySelectorAll("button").forEach(function (x) { x.disabled = false; }); }
      });
      bx.appendChild(b);
    });
    card.appendChild(bx);
    opOpen[key] = card;
    $("c_prompt_list").appendChild(card);
    $("c_prompt").classList.remove("hidden");
  }
  function hideOpPrompt(jobId, pid) {
    Object.keys(opOpen).forEach(function (key) {
      const parts = key.split("|");
      if (parts[0] === jobId && (pid === undefined || parts[1] === pid)) { opOpen[key].remove(); delete opOpen[key]; }
    });
    if (!Object.keys(opOpen).length) $("c_prompt").classList.add("hidden");
  }

  function showVolumeResult(r) {
    showResult({ pass: r.pass, test: "avrcp-volume", addr: addr(), hci: dev(), fail_reasons: r.fail_reasons || [], saved_as: r.saved_as });
    const ul = $("c_result").querySelector("ul");
    ul.appendChild(el("li", null, "Test case " + (r.test_case || "AVRCP/TG/VLH/BV-02-C") + ": verdict " + String(r.verdict || "").toUpperCase().replace("_", " ") +
      " (taken from the earbud's own SetAbsoluteVolume responses in the Bluetooth trace)"));
    (r.steps || []).forEach(function (s) {
      let t = "asked " + s.requested + ": ";
      if (s.verdict === "not_sent") t += "not sent - " + s.reason;
      else t += "earbud answered " + (s.response || "nothing") + (s.actually_set !== undefined ? ", actually set " + s.actually_set : "") +
        (s.response_ms !== undefined ? " in " + s.response_ms + " ms" : "") + (s.note ? " (" + s.note + ")" : "") +
        (s.problems && s.problems.length ? " - FAIL: " + s.problems.join("; ") : " - pass");
      ul.appendChild(el("li", null, t));
    });
    if (r.trace && !r.trace.ok) ul.appendChild(el("li", null, "Trace problems: " + r.trace.notes.join("; ")));
  }

  // ---------------------------------------------------------------- jobs table
  let jobsSig = "";
  function renderJobs() {
    const tb = document.querySelector("#c_jobsTable tbody");
    const running = (state().running || []).filter(function (j) { return j.kind.indexOf("c_") === 0; });
    // uptime ticks every refresh; compare ids only so the table (and its Stop
    // buttons) is not rebuilt under the user's cursor
    const sig = running.map(function (j) { return j.id; }).join(",");
    if (sig === jobsSig) {
      running.forEach(function (j, i) { const t = tb.rows[i] && tb.rows[i].cells[3]; if (t && j.uptime != null) t.textContent = j.uptime.toFixed(1) + "s"; });
      return;
    }
    jobsSig = sig;
    tb.innerHTML = "";
    running.forEach(function (j) {
      const tr = el("tr", "running");
      tr.appendChild(el("td", null, j.id));
      tr.appendChild(el("td", null, BF.label(j.dev)));
      tr.appendChild(el("td", null, JOB_LABEL[j.kind] || j.kind));
      tr.appendChild(el("td", "num", j.uptime != null ? j.uptime.toFixed(1) + "s" : "-"));
      const td = el("td");
      const b = el("button", "mini-btn", "Stop");
      b.addEventListener("click", function () {
        post("/api/stop", { job_id: j.id }).catch(function (e) { banner("Stop failed: " + e.message, true); });
      });
      td.appendChild(b); tr.appendChild(td); tb.appendChild(tr);
    });
  }

  // ---------------------------------------------------------------- live metrics + charts
  // ---------------------------------------------------------------- headline: the few numbers that matter, in plain words
  // Facts, not a verdict: link delay and jitter have no universal limit (set one before a run and the report judges it). The signal tile does
  // have an objective meaning: the controller reports 0 while the received power is inside its normal ("golden") range and a negative number
  // of dB below it. The full set of numbers stays under "More live details".
  function signalTile(r) {
    if (r === null || r === undefined) return { text: "-", cls: "" };
    return r >= 0 ? { text: "in range (" + r + " dB)", cls: "ok" } : { text: "below range (" + r + " dB)", cls: "warn" };
  }
  function headlineFor(s, active, total) {
    const out = { stream: { text: "-", cls: "" }, delay: { text: "n/a", cls: "" }, jitter: { text: "n/a", cls: "" }, signal: signalTile(s.rssi), note: "" };
    if (s.connect_ms !== undefined || s.error !== undefined) {                       // a connect-cycle row
      out.stream = { text: "cycle " + s.n + ": " + (s.ok ? "ok" : "FAILED"), cls: s.ok ? "ok" : "warn" };
      out.note = s.ok ? "" : "This connect attempt failed.";
      return out;
    }
    if (s.sco_tx_Bps !== undefined) {                                                // an HFP voice row
      out.stream = { text: "voice link up", cls: "ok" };
      return out;
    }
    const share = total ? " (" + (100 * active / total).toFixed(0) + " % of the run)" : "";
    out.stream = s.state === "active" ? { text: "flowing" + share, cls: "ok" } : { text: (s.state || "no audio") + share, cls: "warn" };
    if (s.delay_n !== undefined) {                                                   // A2DP rows carry the per-interval link delay
      if (s.delay_n > 0 && s.delay_avg_ms != null) {
        out.delay = { text: "avg " + s.delay_avg_ms.toFixed(1) + " ms, slowest " + s.delay_max_ms.toFixed(1) + " ms", cls: "" };
        out.jitter = { text: s.jitter_ms == null ? "-" : s.jitter_ms.toFixed(1) + " ms", cls: "" };
      } else {
        out.delay = { text: "no audio packets", cls: "warn" };
        out.jitter = { text: "-", cls: "" };
      }
    } else if (s.tx_kbps !== undefined) {
      out.delay = { text: "n/a (A2DP only)", cls: "" };
      out.jitter = { text: "n/a (A2DP only)", cls: "" };
    }
    if (s.rssi !== null && s.rssi !== undefined && s.rssi < 0) out.note = "Signal is below the controller's normal range: delay and jitter are often worse while it lasts.";
    else if (s.state !== "active") out.note = "Audio is not flowing right now.";
    else if (s.rssi === null || s.rssi === undefined) out.note = "Audio is flowing; no signal reading is available.";
    else out.note = "Signal is inside the normal range and audio is flowing.";
    return out;
  }
  function setTile(id, t) {
    const box = $(id), v = $(id + "_v");
    if (v.textContent !== t.text) v.textContent = t.text;
    const cls = "c-tile" + (t.cls ? " " + t.cls : "");
    if (box.className !== cls) box.className = cls;
  }
  function applyHeadline(o) {
    setTile("c_hs", o.stream); setTile("c_hd", o.delay); setTile("c_hj", o.jitter); setTile("c_hr", o.signal);
    setText("c_h_note", o.note || "");
  }

  function resetLive(jobLabel) {
    live.rssi = []; live.kbps = []; live.done = []; live.rx = []; live.sum = { kbps: 0, done: 0, rx: 0 }; live.n = 0; live.active = 0; live.total = 0; live.dc = 0; live.keys = 0; live.job = jobLabel;
    live.dAvg = []; live.dP95 = []; live.dMax = []; live.jit = []; live.lost = 0; live.lb = false;
    $("c_l_lb_box").classList.add("hidden");
    setText("c_l_job", jobLabel || "idle");
    ["c_l_t", "c_l_state", "c_l_rssi", "c_l_lq", "c_l_kbps", "c_l_xr", "c_l_dly", "c_l_jit", "c_l_lb", "c_l_act"].forEach(function (id) { setText(id, "-"); });
    setText("c_l_dc", "0"); setText("c_l_keys", "0");
    setText("c_ch_kbps_cap", ACL_CAP);
    applyHeadline({ stream: { text: "starting", cls: "" }, delay: { text: "-", cls: "" }, jitter: { text: "-", cls: "" }, signal: { text: "-", cls: "" },
                    note: "Waiting for the first measurement (about one interval)." });
    drawAll();
  }
  function onSample(s) {
    if (s.acl_kbps != null) s = Object.assign({}, s, { tx_kbps: s.acl_kbps, done_kbps: s.acl_kbps, rx_kbps: 0 });   // data traffic: both directions
    if (s.connect_ms !== undefined || s.error !== undefined) {           // connect-cycle row
      setText("c_l_state", "cycle " + s.n + ": " + (s.ok ? "ok" : "FAILED"));
      setText("c_l_t", s.t + " s");
      if (s.rssi !== null && s.rssi !== undefined) { live.rssi.push(s.rssi); setText("c_l_rssi", s.rssi + " dB"); }
      applyHeadline(headlineFor(s, 0, 0));
      drawAll();
      return;
    }
    if (s.sco_tx_Bps !== undefined) {                                  // HFP voice sample: SCO byte rates only
      const tx = s.sco_tx_Bps * 8 / 1000, rx = s.sco_rx_Bps * 8 / 1000;
      setText("c_l_t", s.t.toFixed(0) + " s");
      setText("c_l_state", "SCO voice");
      setText("c_l_rssi", fmt(s.rssi, " dB"));
      setText("c_l_lq", fmt(s.lq, " / 255"));
      setText("c_l_kbps", tx.toFixed(1) + " TX / " + rx.toFixed(1) + " RX kbit/s (SCO)");
      setText("c_l_act", "n/a (A2DP only)");
      setText("c_ch_kbps_cap", "SCO voice throughput (kbit/s) - TX / RX");
      if (s.rssi !== null && s.rssi !== undefined) live.rssi.push(s.rssi);
      live.kbps.push(tx); live.rx.push(rx);
      live.n++; live.sum.kbps += tx; live.sum.rx += rx;
      [live.rssi, live.kbps, live.rx].forEach(function (a) { if (a.length > MAX_POINTS) a.shift(); });
      applyHeadline(headlineFor(s, 0, 0));
      drawAll();
      return;
    }
    setText("c_ch_kbps_cap", ACL_CAP);
    setText("c_l_t", s.t.toFixed(0) + " s");
    setText("c_l_state", s.state || "-");
    setText("c_l_rssi", fmt(s.rssi, " dB"));
    setText("c_l_lq", fmt(s.lq, " / 255"));
    setText("c_l_kbps", s.tx_kbps == null ? "-" : s.tx_kbps.toFixed(1) + " kbit/s" +
      (s.done_kbps != null && Math.abs(s.done_kbps - s.tx_kbps) > 0.5 ? " (completed " + s.done_kbps.toFixed(1) + ")" : ""));
    setText("c_l_xr", fmt(s.xruns));
    if (s.delay_n !== undefined) {                                     // A2DP rows carry the per-interval link delay (absent in older results)
      if (s.delay_n > 0 && s.delay_avg_ms != null) {
        setText("c_l_dly", s.delay_avg_ms.toFixed(1) + " / " + s.delay_p95_ms.toFixed(1) + " / " + s.delay_max_ms.toFixed(1) + " ms");
        setText("c_l_jit", s.jitter_ms == null ? "-" : s.jitter_ms.toFixed(2) + " ms");
        live.dAvg.push(s.delay_avg_ms); live.dP95.push(s.delay_p95_ms); live.dMax.push(s.delay_max_ms);
        if (s.jitter_ms != null) live.jit.push(s.jitter_ms);
      } else {
        setText("c_l_dly", "no audio packets in this interval");
        setText("c_l_jit", "-");
      }
    }
    if (s.lb_lost !== undefined) {                                     // internal receiver: packets the other radio never received
      live.lb = true; live.lost += s.lb_lost;
      $("c_l_lb_box").classList.remove("hidden");
      setText("c_l_lb", String(live.lost));
    }
    live.total++;
    if (s.state === "active") live.active++;
    setText("c_l_act", live.total ? (100 * live.active / live.total).toFixed(1) + " %" : "-");
    applyHeadline(headlineFor(s, live.active, live.total));
    if (s.rssi !== null && s.rssi !== undefined) live.rssi.push(s.rssi);
    if (s.tx_kbps !== null && s.tx_kbps !== undefined) {
      live.kbps.push(s.tx_kbps);
      live.done.push(s.done_kbps == null ? s.tx_kbps : s.done_kbps);
      live.rx.push(s.rx_kbps == null ? 0 : s.rx_kbps);
      // whole-run averages: the arrays above are capped at MAX_POINTS for drawing, so average separately
      live.n++;
      live.sum.kbps += s.tx_kbps;
      live.sum.done += (s.done_kbps == null ? s.tx_kbps : s.done_kbps);
      live.sum.rx += (s.rx_kbps == null ? 0 : s.rx_kbps);
    }
    [live.rssi, live.kbps, live.done, live.rx, live.dAvg, live.dP95, live.dMax, live.jit].forEach(function (a) { if (a.length > MAX_POINTS) a.shift(); });
    drawAll();
  }
  function onEvent(e) {
    if (e.event === "disconnect") { live.dc++; setText("c_l_dc", String(live.dc)); }
    if (e.event === "avrcp_key") { live.keys++; setText("c_l_keys", String(live.keys)); }
    const skip = { ready: 1 };
    const extra = Object.keys(e).filter(function (k) { return k !== "m" && k !== "event" && k !== "t"; })
      .map(function (k) { return k + "=" + e[k]; }).join(" ");
    consoleLine("[!] +" + e.t + "s " + e.event + (extra && !skip[e.event] ? " " + extra : ""), null, e.event === "disconnect" ? "r" : "y");
  }

  // series: [{ data: [...], color, label }]; opts.zero pins the axis at 0 (throughput must not be auto-zoomed
  // into a flat line that looks like a swing)
  function drawChart(cv, series, unit, opts) {
    opts = opts || {};
    const dpr = window.devicePixelRatio || 1;
    const w = cv.clientWidth || 520, h = cv.clientHeight || 130;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
    const g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    g.font = "10px sans-serif";
    const all = [].concat.apply([], series.map(function (s) { return s.data; }));
    if (!all.length) { g.fillStyle = "#99a"; g.fillText("no data yet", 8, 16); return; }
    let lo = opts.zero ? 0 : Math.min.apply(null, all), hi = Math.max.apply(null, all);
    if (opts.zero) { hi = hi <= 0 ? 1 : hi * 1.1; }
    else if (hi - lo < 4) { const mid = (hi + lo) / 2; lo = mid - 2; hi = mid + 2; }
    const pad = { l: 44, r: 8, t: 8, b: 16 };
    const n = Math.max.apply(null, series.map(function (s) { return s.data.length; }));
    const X = function (i) { return pad.l + (n <= 1 ? 0 : i * (w - pad.l - pad.r) / (n - 1)); };
    const Y = function (v) { return pad.t + (hi - v) * (h - pad.t - pad.b) / (hi - lo); };
    g.strokeStyle = "#dde3ea"; g.fillStyle = "#678"; g.lineWidth = 1;
    [lo, (lo + hi) / 2, hi].forEach(function (v) {
      g.beginPath(); g.moveTo(pad.l, Y(v)); g.lineTo(w - pad.r, Y(v)); g.stroke();
      g.fillText(v.toFixed(Math.abs(hi - lo) < 20 ? 1 : 0), 2, Y(v) + 3);
    });
    series.forEach(function (s, si) {
      if (!s.data.length) return;
      g.strokeStyle = s.color; g.lineWidth = si === 0 ? 1.8 : 1.2; g.beginPath();
      s.data.forEach(function (v, i) { if (i === 0) g.moveTo(X(i), Y(v)); else g.lineTo(X(i), Y(v)); });
      g.stroke();
    });
    // legend with current value and run average, per series
    let lx = pad.l;
    series.forEach(function (s) {
      if (!s.data.length) return;
      const cur = s.data[s.data.length - 1];
      const avg = s.avg != null ? s.avg : s.data.reduce(function (a, b) { return a + b; }, 0) / s.data.length;
      const t = (s.label ? s.label + " " : "") + cur.toFixed(1) + " " + unit + (opts.avg ? " (run avg " + avg.toFixed(1) + ")" : "");
      g.fillStyle = s.color; g.fillRect(lx, h - 11, 8, 3);
      g.fillText(t, lx + 11, h - 5);
      lx += 11 + g.measureText(t).width + 12;
    });
  }
  function drawAll() {
    drawChart($("c_ch_rssi"), [{ data: live.rssi, color: "#1f5fbf" }], "dB", {});
    drawChart($("c_ch_kbps"), [
      { data: live.kbps, color: "#0a8a3a", label: "TX", avg: live.n ? live.sum.kbps / live.n : null },
      { data: live.done, color: "#d9822b", label: "completed", avg: live.n ? live.sum.done / live.n : null },
      { data: live.rx, color: "#7a4fbf", label: "RX", avg: live.n ? live.sum.rx / live.n : null }], "kbit/s", { zero: true, avg: true });
    drawChart($("c_ch_dly"), [
      { data: live.dAvg, color: "#0a8a3a", label: "avg" },
      { data: live.dP95, color: "#d9822b", label: "p95" },
      { data: live.dMax, color: "#c0392b", label: "max" }], "ms", { zero: true });
    drawChart($("c_ch_jit"), [{ data: live.jit, color: "#7a4fbf", label: "jitter" }], "ms", { zero: true });
  }

  // ---------------------------------------------------------------- SSE hook
  BF.hooks.push(function (evt, kind, dev_) {
    if (evt.type === "render") {
      populateDev(); applyEnablement(); renderJobs(); stepState();
      const key = dev() + "|" + isReserved(dev());          // page opened, or the radio reserved or released, also from another page
      if (key !== listKey) { listKey = key; loadDevices(false); }
      (BF.state().running || []).forEach(function (j) { if (j.kind.indexOf("c_") === 0) showLive(j.kind); });
      return;
    }
    if (evt.type === "status" && evt.job && evt.job.kind.indexOf("c_") === 0) {
      if (evt.job.kind === "c_hfp" || evt.job.kind === "c_avrcp_watch") OP_JOBS[evt.job.id] = true;
      if (evt.event === "finished") hideOpPrompt(evt.job.id);
      if (evt.event === "started") { $("c_result").classList.add("hidden"); showLive(evt.job.kind); resetLive(JOB_LABEL[evt.job.kind] + " (" + evt.job.id + ")"); }
      if (evt.event === "finished") {
        consoleLine("[*] " + JOB_LABEL[evt.job.kind] + " " + evt.job.id + " finished (exit " + evt.job.exit_code + ")", evt.job.dev);
        setText("c_l_job", "idle (last: " + evt.job.id + ")");
        setText("c_h_note", "Run " + evt.job.id + " finished (exit " + evt.job.exit_code + "). The result is in the box above.");
        refreshInfo(true);
      }
      return;
    }
    if (evt.type !== "line") return;
    const text = evt.text || "";
    if (text.charAt(0) === "{") {
      let o;
      try { o = JSON.parse(text); } catch (e) { return; }
      if (o.m === "sample") onSample(o);
      else if (o.m === "event") onEvent(o);
      else if (o.m === "series_run") resetLive("A2DP test, run " + o.run + " of " + o.of);
      else if (o.m === "prompt" && isOpJob(evt.job_id)) showOpPrompt(o, evt.job_id);
      else if (o.m === "prompt_done") hideOpPrompt(evt.job_id, o.id);
      else if (o.m === "summary" && o.test !== "conformance" && o.test !== "avrcp-conformance" && o.test !== "hfp-conformance") { showResult(o, dev_); $("c_result").classList.remove("hidden"); if (o.test === "a2dp_series") loadSeries(); }
      return;
    }
    consoleLine(text, dev_);
  });

  // the live panel belongs to the streaming tests; profile validations have their own progress
  function showLive(kind) {
    if (/conformance/.test(kind || "") || !$("c_live_group").classList.contains("hidden")) return;
    $("c_live_group").classList.remove("hidden");
    drawAll();
  }

  // ---------------------------------------------------------------- wiring
  function wire() {
    $("c_dev").addEventListener("change", function () { failed = ""; applyEnablement(); loadDevices(false); refreshInfo(true); });
    $("c_reserve").addEventListener("click", async function () {
      const h = dev();
      if (h === null) return;
      const on = !isReserved(h);
      try {
        const r = await post("/api/classic/reserve", { dev: h, on: on });
        consoleLine("[+] " + r.msg, h);
        await BF.refresh();
        if (on) await loadPreflight();
      } catch (e) { consoleLine("[x] " + e.message, h); banner(e.message, true); }
    });
    $("c_scan").addEventListener("click", function () { loadDevices(true); });
    $("c_list").addEventListener("click", function () { loadDevices(false); });
    $("c_addr").addEventListener("input", function () { renderDevices(lastDevices); });
    $("c_addr").addEventListener("change", function () { refreshInfo(true); });

    $("c_pair").addEventListener("click", async function () {
      const a = needAddr(); if (!a) return;
      consoleLine("[*] pairing " + a + " ...", dev());
      try { await act("pair", { addr: a, pin: num("c_pin") || "0000" }); consoleLine("[+] paired + trusted " + a, dev()); }
      catch (e) { return; }
      loadDevices(false); refreshInfo(true);
    });
    $("c_connect").addEventListener("click", async function () {
      const a = needAddr(); if (!a) return;
      consoleLine("[*] connecting " + a + " ...", dev());
      try {
        const r = await act("connect", { addr: a });
        consoleLine("[+] connected in " + r.connect_ms + " ms" + (r.transport_ms ? ", A2DP transport ready after " + r.transport_ms + " ms" : ""), dev());
      } catch (e) { return; }
      loadDevices(false); refreshInfo(true);
    });
    $("c_disconnect").addEventListener("click", async function () {
      const a = needAddr(); if (!a) return;
      try { await act("disconnect", { addr: a }); } catch (e) { return; }
      loadDevices(false); refreshInfo(true);
    });
    $("c_remove").addEventListener("click", async function () {
      const a = needAddr(); if (!a) return;
      if (!confirm("Forget " + a + "? This deletes its pairing from " + BF.label(dev()) + ".")) return;
      try { await act("remove", { addr: a }); } catch (e) { return; }
      loadDevices(false); refreshInfo(true);
    });
    $("c_info").addEventListener("click", function () { if (needAddr()) refreshInfo(true); });

    $("c_a2_src").addEventListener("change", function () {
      $("c_a2_file_f").classList.toggle("hidden", $("c_a2_src").value !== "file");
    });
    $("c_a2_start").addEventListener("click", function () {
      let src = $("c_a2_src").value;
      if (src === "file") {
        const p = $("c_a2_file").value.trim();
        if (!p) { banner("Enter the audio file path (on this unit).", true); return; }
        src = "file:" + p;
      }
      startJob("c_a2dp", {
        duration: num("c_a2_dur"), level: num("c_a2_lvl"), source: src, codec: $("c_a2_codec").value,
        min_active_pct: num("c_a2_act"), max_xruns: num("c_a2_xr"), max_disconnects: num("c_a2_dc"),
        min_rssi: num("c_a2_rssi"), max_delay_ms: num("c_a2_dly"), max_jitter_ms: num("c_a2_jit"),
        runs: num("c_a2_runs") || "3", dut_firmware: $("c_a2_fw").value.trim(), distance_m: num("c_a2_dist"),
        setup_note: $("c_a2_note").value.trim(),
      });
    });
    $("c_cmp_load").addEventListener("click", loadSeries);
    function openCompare(fmt) {
      const a = $("c_cmp_a").value, b = $("c_cmp_b").value;
      if (!a || !b) { banner("Pick two A2DP tests to compare (Refresh list first).", true); return; }
      if (a === b) { banner("A and B are the same test: pick two different ones.", true); return; }
      const url = "/api/classic/compare/" + encodeURIComponent(a) + "/" + encodeURIComponent(b) + "." + fmt;
      if (fmt === "html") window.open(url, "_blank", "noopener"); else window.location.href = url;
    }
    $("c_cmp_html").addEventListener("click", function () { openCompare("html"); });
    $("c_cmp_pdf").addEventListener("click", function () { openCompare("pdf"); });
    $("c_vol_test").addEventListener("click", async function () {
      const a = needAddr(); if (!a) return;
      consoleLine("[*] AVRCP absolute-volume test ...", dev());
      try {
        const r = await act("avrcp-volume", { addr: a, steps: num("c_vol_steps") });
        showVolumeResult(r);
        $("c_result").classList.remove("hidden");
      } catch (e) { /* reported */ }
    });
    document.querySelectorAll("[data-plr]").forEach(function (b) {
      b.addEventListener("click", async function () {
        const a = needAddr(); if (!a) return;
        try {
          const r = await act("avrcp-player", { addr: a, cmd: b.dataset.plr });
          const p = r.player || {};
          consoleLine("[+] DUT player: " + (p.name || "?") + " status=" + (p.status || "?") +
            (p.track && p.track.Title ? " track=" + p.track.Title : ""), dev());
        } catch (e) { /* reported */ }
      });
    });
    $("c_w_start").addEventListener("click", function () {
      const keys = [...document.querySelectorAll("#c_keys input:checked")].map(function (c) { return c.value; });
      startJob("c_avrcp_watch", { duration: num("c_w_dur"), expect: keys.join(","), operator: $("c_w_op").checked ? "gui" : "none" });
    });
    $("c_hf_start").addEventListener("click", function () {
      startJob("c_hfp", { scenario: $("c_hf_scn").value, duration: num("c_hf_dur"), number: num("c_hf_num"), ring_timeout: num("c_hf_ring"),
                         codec: $("c_hf_codec").value, level: num("c_hf_lvl"), operator: $("c_hf_op").checked ? "gui" : "none" });
    });
    $("c_cy_start").addEventListener("click", function () {
      startJob("c_cycle", { count: num("c_cy_n"), gap: num("c_cy_gap"), min_success: num("c_cy_ok") });
    });

    document.querySelector('.lf-tab[data-tab="classic"]').addEventListener("click", function () {
      loadPreflight(); drawAll(); loadSeries();
      if (dev() !== null && isReserved(dev())) { loadDevices(false); refreshInfo(true); }
    });
    window.addEventListener("resize", drawAll);
    document.querySelectorAll("[data-clear]").forEach(function (b) {    // "x Clear": empties the screen only, never a saved report
      b.addEventListener("click", function () {
        b.dataset.clear.split(" ").forEach(function (id) {
          const n = $(id);
          if (id === "c_console") { n.innerHTML = ""; return; }
          n.classList.add("hidden");
          n.querySelectorAll("tbody").forEach(function (t) { t.innerHTML = ""; });
        });
      });
    });
    $("c_more").addEventListener("toggle", drawAll);                    // charts under the fold are drawn at their real width once it opens
  }

  async function loadPreflight() {
    try {
      const pf = await get("/api/classic/preflight");
      const notes = (pf.notes || []).slice();
      if (pf.error) notes.push(pf.error);
      const perUnit = {};
      (pf.all_hci || []).forEach(function (h) { const b = Math.floor(h / 100); perUnit[b] = (perUnit[b] || 0) + 1; });
      const blocks = Object.keys(perUnit);
      if (!blocks.length) notes.push("This unit has no Bluetooth controller.");
      blocks.forEach(function (b) {
        if (perUnit[b] < 2) notes.push((blocks.length > 1 ? "Unit " + BF.unitName(b * 100) : "This unit") + " has only " + perUnit[b] +
          " Bluetooth controller(s): reserving it for Classic disables BLE jobs on it.");
      });
      // hard error only when the engine cannot run at all (PyGObject missing); otherwise a soft warning
      banner(notes.length ? "Check: " + notes.join("  |  ") : null, pf.gi === false);
    } catch (e) { banner("Could not run the Classic preflight: " + e.message, true); }
  }

  // ---------------------------------------------------------------- Interference tab: realistic Classic load (A2DP stream)
  const CL = { ids: {}, err: {}, hops: null, reconnects: 0, active: 0, total: 0, last: null, traffic: false };

  function clDev() { const v = parseInt($("cl_dev").value, 10); return isNaN(v) ? null : v; }
  function isClKind(k) { return k === "c_load" || k === "c_traffic"; }
  function clJobOn(h) { return (state().running || []).find(function (j) { return j.dev === h && isClKind(j.kind); }); }
  function clKind() { return $("cl_kind").value; }
  function clIsAudio() { return clKind() === "audio"; }
  function clMsg(text, bad) { const n = $("cl_msg"); n.textContent = text || ""; n.style.color = bad ? "#b00020" : ""; }

  function populateClDev() {
    const sel = $("cl_dev");
    const all = state().all_hci || [];
    const sig = all.join(",") + "|" + (state().classic_reserved || []).join(",") + "|" +
      (state().running || []).map(function (j) { return j.dev + j.kind; }).join(",");
    if (sel.dataset.sig === sig) return;
    sel.dataset.sig = sig;
    const prev = sel.value;
    sel.innerHTML = "";
    all.forEach(function (h) {
      const job = jobOn(h), ble = bleJobOn(h);
      let label = BF.label(h);
      if (job) label += " (" + (JOB_LABEL[job.kind] || job.kind) + " running)";
      else if (ble) label += " (BLE job running)";
      else if (isReserved(h)) label += " (Classic, reserved)";
      else label += " (will be reserved for Classic)";
      const o = el("option", null, label);
      o.value = h;
      o.disabled = !!ble;
      sel.appendChild(o);
    });
    const ok = function (v) { const o = [...sel.options].find(function (x) { return x.value === v; }); return o && !o.disabled; };
    if (prev && ok(prev)) sel.value = prev;
    else {
      const pick = (state().classic_reserved || []).find(function (h) { return ok(String(h)); });
      const usable = [...sel.options].filter(function (o) { return !o.disabled; });
      const freeHere = usable.filter(function (o) { return parseInt(o.value, 10) < 100; });
      const free = (freeHere.length ? freeHere : usable).slice(-1)[0];                    // away from hci0, on this unit first, like the Classic tab
      if (pick !== undefined) sel.value = String(pick); else if (free) sel.value = free.value;
    }
    clRenderAddr();
  }

  // Streaming-device list: this radio's paired devices, plus every OTHER radio of this unit as an internal receiver.
  function clRenderAddr(paired) {
    const list = paired === undefined ? (CL.paired || []) : paired;
    CL.paired = list;
    const h = clDev();
    const sel = $("cl_addr");
    const keep = sel.value;
    sel.innerHTML = "";
    const kind = clKind();
    const needsLocal = kind !== "audio" && kind !== "file";     // only BluForge's own receiving end can take the other data types
    (needsLocal ? [] : list).forEach(function (d) {
      const sink = (d.uuids || []).some(function (u) { return /(a2dp|audio) sink/i.test(u); });
      const o = el("option", null, (d.name || "(unnamed)") + " (" + d.addr + ")" + (sink && kind === "audio" ? " - A2DP sink" : "") + (d.connected ? " - connected" : ""));
      o.value = d.addr;
      sel.appendChild(o);
    });
    (state().all_hci || []).filter(function (x) { return x !== h && BF.sameUnit(x, h) && !bleJobOn(x) && !jobOn(x); }).forEach(function (x) {
      const o = el("option", null, "Same unit: " + BF.label(x) + " (internal receiver" + (clIsAudio() ? " - no earbuds needed)" : ")"));
      o.value = "local:" + x;
      sel.appendChild(o);
    });
    if (!sel.options.length) {
      const o = el("option", null, '(press "Reserve radio & list devices")');
      o.value = "";
      sel.appendChild(o);
    }
    if (keep && [...sel.options].some(function (o) { return o.value === keep; })) sel.value = keep;
  }

  async function clLoadDevices() {
    const h = clDev();
    if (h === null) { clMsg("No Bluetooth radio is available for Classic.", true); return; }
    clMsg("Reserving " + BF.label(h) + " for Classic and reading its devices ...");
    try {
      if (!isReserved(h)) { await post("/api/classic/reserve", { dev: h, on: true }); await BF.refresh(); }
      const r = await post("/api/classic/action", { dev: h, action: "devices", params: {} });
      const paired = (r.devices || []).filter(function (d) { return d.paired; });
      clRenderAddr(paired);
      clMsg(paired.length + " paired device(s) on " + BF.label(h) + ". Pick one, or pick another radio of the same unit as an internal receiver.");
    } catch (e) { clMsg("Could not list devices: " + e.message, true); }
  }

  function clEnable() {
    const h = clDev();
    setFileLabel("cl_file_f", h);
    const busy = h === null || !!jobOn(h) || !!bleJobOn(h);
    const b = $("cl_start");
    if (b.disabled !== busy) b.disabled = busy;
  }

  let clJobsSig = "";
  function renderClJobs() {
    const tb = document.querySelector("#clJobsTable tbody");
    const running = (state().running || []).filter(function (j) { return isClKind(j.kind); });
    const sig = running.map(function (j) { return j.id; }).join(",");
    if (sig === clJobsSig) {
      running.forEach(function (j, i) { const t = tb.rows[i] && tb.rows[i].cells[3]; if (t && j.uptime != null) t.textContent = j.uptime.toFixed(1) + "s"; });
      return;
    }
    clJobsSig = sig;
    tb.innerHTML = "";
    running.forEach(function (j) {
      CL.ids[j.id] = true;
      const tr = el("tr", "running");
      tr.appendChild(el("td", null, j.id));
      tr.appendChild(el("td", null, BF.label(j.dev)));
      tr.appendChild(el("td", null, j.addr || "-"));
      tr.appendChild(el("td", "num", j.uptime != null ? j.uptime.toFixed(1) + "s" : "-"));
      const td = el("td");
      const b = el("button", "mini-btn", "Stop");
      b.addEventListener("click", function () {
        post("/api/stop", { job_id: j.id }).catch(function (e) { clMsg("Stop failed: " + e.message, true); });
      });
      td.appendChild(b); tr.appendChild(td); tb.appendChild(tr);
    });
  }

  function clShowLive() {
    const l = CL.last;
    if (!l) { $("cl_live").textContent = ""; return; }
    const audio = !CL.traffic;
    $("cl_live").textContent = "Delivering: " + (l.state === "active" ? (audio ? "streaming" : "traffic flowing") : (audio ? "NOT streaming (" : "links DOWN (") + l.state + ")") +
      (audio ? "" : "  |  delivered " + (l.app == null ? "-" : l.app.toFixed(1) + " kbit/s")) +
      "  |  ACL " + (l.kbps == null ? "-" : l.kbps.toFixed(1) + " kbit/s") +
      "  |  hop channels in use " + (CL.hops == null ? "-" : CL.hops + " of 79") +
      "  |  " + (audio ? "streaming " : "links up ") + (CL.total ? (100 * CL.active / CL.total).toFixed(1) : "-") + " % of the time" +
      "  |  reconnects " + CL.reconnects;
  }

  function clShowResult(sm, gdev) {
    const parts = [];
    const traffic = sm.test === "traffic";
    parts.push((sm.pass ? "Run finished: " : "Run FLAGGED: ") + (traffic ? "links up " : "streaming ") + sm.active_pct + " % of " + sm.duration_s + " s");
    if (traffic) {
      if (sm.app_kbps) parts.push("delivered avg " + sm.app_kbps.avg + " kbit/s (max " + sm.app_kbps.max + ")");
      if (sm.acl_kbps) parts.push("ACL avg " + sm.acl_kbps.avg + " kbit/s both directions");
    } else if (sm.tx_kbps) parts.push("average ACL TX " + sm.tx_kbps.avg + " kbit/s (max " + sm.tx_kbps.max + ")");
    if (sm.afh) parts.push("hop channels " + (sm.afh.enabled ? sm.afh.channels_min + " to " + sm.afh.channels_max : "79 (AFH off)") + " of 79");
    parts.push("reconnects " + (sm.reconnects !== undefined ? sm.reconnects : (sm.reconnect_ms ? sm.reconnect_ms.length : 0)) + " (failed attempts " + (sm.reconnect_failures || 0) + ")");
    if (sm.fail_reasons && sm.fail_reasons.length) parts.push(sm.fail_reasons.join("; "));
    const n = $("cl_result");
    n.textContent = parts.join("  |  ");
    n.style.color = sm.pass ? "" : "#b00020";
    const rl = reportLinks(sm, gdev);
    if (rl) n.appendChild(rl);
  }

  function clApplyKind() {
    const audio = clIsAudio();
    document.querySelectorAll("#cl_group .cl-a").forEach(function (n) { n.classList.toggle("hidden", !audio); });
    document.querySelectorAll("#cl_group .cl-t").forEach(function (n) { n.classList.toggle("hidden", audio); });
    if (audio) $("cl_file_f").classList.toggle("hidden", $("cl_src").value !== "file");
    else $("cl_file_f").classList.add("hidden");
    const k = clKind();
    $("cl_fmb_f").classList.toggle("hidden", !(k === "file"));
    $("cl_vbr_f").classList.toggle("hidden", !(k === "video"));
    clRenderAddr();
  }

  function wireLoad() {
    $("cl_kind").addEventListener("change", clApplyKind);
    $("cl_src").addEventListener("change", function () { $("cl_file_f").classList.toggle("hidden", !clIsAudio() || $("cl_src").value !== "file"); });
    $("cl_dev").addEventListener("change", function () { clRenderAddr([]); clEnable(); });
    $("cl_refresh").addEventListener("click", clLoadDevices);
    $("cl_start").addEventListener("click", async function () {
      const h = clDev();
      let a = $("cl_addr").value;
      let local = null;
      if (h === null) { clMsg("Choose a Classic radio first.", true); return; }
      if (a.indexOf("local:") === 0) {
        local = parseInt(a.slice(6), 10);
        $("cl_start").disabled = true;
        clMsg("Preparing " + BF.label(local) + " as the internal receiver (the two radios pair with each other the first time, about 10 s) ...");
        try {
          if (!isReserved(h)) await post("/api/classic/reserve", { dev: h, on: true });
          if (!isReserved(local)) await post("/api/classic/reserve", { dev: local, on: true });
          await BF.refresh();
          const lk = await post("/api/classic/action", { dev: h, action: "link-local", params: { peer: local } });
          a = lk.addr;
        } catch (e) { clMsg("Could not prepare the internal receiver: " + e.message, true); clEnable(); return; }
        clEnable();
      }
      if (!ADDR_RE.test(a)) { clMsg('Choose a paired streaming device first (press "Reserve radio & list devices").', true); return; }
      const audio = clIsAudio();
      let tool, params;
      if (audio) {
        let src = $("cl_src").value;
        if (src === "file") {
          const p = $("cl_file").value.trim();
          if (!p) { clMsg("Enter the audio file path (on this unit).", true); return; }
          src = "file:" + p;
        }
        tool = "c_load";
        params = { addr: a, duration: $("cl_dur").value.trim(), source: src, codec: $("cl_codec").value };
      } else {
        tool = "c_traffic";
        params = { addr: a, kind: clKind(), duration: $("cl_dur").value.trim(),
                   file_mb: $("cl_fmb").value.trim(), video_kbps: $("cl_vbr").value.trim() };
      }
      try {
        const r = await post("/api/start", { tool: tool, dev: h, params: params });
        CL.traffic = !audio;
        CL.ids[r.job_id] = true;
        CL.hops = null; CL.reconnects = 0; CL.active = 0; CL.total = 0; CL.last = null;
        $("cl_result").textContent = "";
        clMsg("Started " + r.job_id + " on " + BF.label(h) + ": " + (audio ? "streaming to " : "sending " + $("cl_kind").selectedOptions[0].text + " to ") + (local !== null ? BF.label(local) + " of the same unit (" + a + "), which stays reserved for Classic until you release it on the Bluetooth Classic tab" : a) +
          ". The Bluetooth Classic Profile Tests tab shows the full live charts.");
      } catch (e) { clMsg("Could not start: " + e.message, true); }
    });
    BF.hooks.push(function (evt, kind, dev_) {
      if (evt.type === "render") { populateClDev(); clEnable(); renderClJobs(); return; }
      if (evt.type === "status" && evt.job && isClKind(evt.job.kind)) {
        CL.ids[evt.job.id] = true;
        if (evt.event === "finished") {
          CL.last = null; clShowLive();
          if (evt.job.exit_code === 1 && CL.err[evt.job.id]) {
            clMsg("Job " + evt.job.id + " stopped with an error: " + CL.err[evt.job.id] + " (check the streaming device is on, in range and paired).", true);
          } else clMsg("Job " + evt.job.id + " finished (exit " + evt.job.exit_code + ").", evt.job.exit_code === 1);
        }
        return;
      }
      if (evt.type !== "line" || !CL.ids[evt.job_id]) return;
      const text = evt.text || "";
      if (text.indexOf("[x]") === 0) CL.err[evt.job_id] = text.replace(/^\[x\]\s*/, "");
      if (text.charAt(0) !== "{") return;
      let o;
      try { o = JSON.parse(text); } catch (e) { return; }
      if (o.m === "sample" && o.state !== undefined) {
        const k = o.acl_kbps !== undefined ? o.acl_kbps : o.tx_kbps;
        CL.last = { state: o.state, kbps: k === undefined ? null : k, app: o.app_kbps === undefined ? null : o.app_kbps };
        CL.total++;
        if (o.state === "active") CL.active++;
        clShowLive();
      } else if (o.m === "event") {
        if (o.event === "afh" && o.channels !== undefined) CL.hops = o.channels;
        if (o.event === "reconnected") CL.reconnects++;
      } else if (o.m === "summary" && (o.test === "load" || o.test === "traffic")) clShowResult(o, dev_);
    });
  }

  wire();
  wireLoad();
  clApplyKind();
  startInfoTimer();
  drawAll();
})();
