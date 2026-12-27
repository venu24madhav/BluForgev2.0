#!/usr/bin/env python3
"""The customer A2DP report: one test series (several runs of the A2DP test on one device), its six KPIs with median and spread,
the limits, the conditions of the runs, and a before/after comparison of two series (another firmware, another device).

The KPIs are worked out again here from every run's stored data (a2dp_kpis.run_kpis) and checked against the ones the test stored;
nothing is estimated. Same model shape as report_a2dp.py, drawn by report_render.py.
"""
import datetime
import hashlib
import json

import a2dp_kpis as K
import report_series_viz as V
from report_a2dp import ReportError, _cell, _dict as _dd, _fmt, _list, _num, _safe_name, _stamp, _utc  # noqa: F401

REPORT_VERSION = 1
REPORT_TITLE = "A2DP Audio Streaming Performance Report"

# Below these, the summary records an observation (they are not acceptance limits and do not change the verdict)
OBS_DELIVERED_PCT = 95.0        # sustained share of the negotiated codec's maximum rate
OBS_WORST_INTERVAL_PCT = 80.0   # lowest one-second throughput as % of the run's typical rate

# KPIs that a limit of the A2DP test judges: key -> (threshold name, "max"/"min", criterion text)
LIMITS = {"delivery_p99_ms": ("max_delay_ms", "max", "99th percentile at most %s ms"),
          "jitter_ms": ("max_jitter_ms", "max", "at most %s ms"),
          "disconnects": ("max_disconnects", "max", "at most %s"),
          "active_pct": ("min_active_pct", "min", "at least %s %%")}

WHAT = {
    "connect_ms": "Time from the BluForge connection request until the DUT is connected for audio (baseband link established and the "
                  "A2DP connection accepted). Measured on the BluForge host clock; it includes part of the BluForge Bluetooth stack "
                  "processing time, so compare devices on the same BluForge unit.",
    "ready_ms": "Time from the connection request until the DUT's A2DP sink is ready to receive audio. Includes the BluForge audio "
                "pipeline set-up; compare devices on the same BluForge unit.",
    "start_answer_ms": "Time taken by the DUT to respond to the AVDTP START request.",
    "first_audio_ms": "Time from the AVDTP START request until the first audio packet is acknowledged by the DUT's link. Includes the "
                      "BluForge time to send the first packet after the DUT's response.",
    "delivered_pct": "Audio data acknowledged by the DUT's link, as a percentage of the maximum rate of the negotiated codec "
                     "configuration. A fully sustained SBC stream measures 100 to 104 % (the count includes approximately 3 % packet "
                     "headers). Values clearly below 100 % indicate that the source reduced its encoding rate or that the stream stalled.",
    "delivered_kbps": "Average audio data rate acknowledged by the DUT's link over the run (exact byte counts, packet headers included). "
                      "This is the codec data rate, not the capacity of the radio link.",
    "worst_interval_pct": "Lowest one-second throughput as a percentage of the run's typical rate (the stream start-up interval is "
                          "excluded). Values well below 100 % indicate a period in which the link could not sustain the stream.",
    "delivery_p50_ms": "Median time from an audio packet being passed to the BluForge controller until the DUT's link acknowledged it.",
    "delivery_p99_ms": "99th-percentile packet delivery time. Weak reception, retransmissions and interference appear here first.",
    "jitter_ms": "Mean variation in delivery time between consecutive audio packets.",
    "disconnects": "Number of link disconnections during streaming.",
    "device_suspends": "Number of stream suspensions requested by the DUT (AVDTP SUSPEND) during streaming.",
    "radio_drops": "Number of queued audio packets discarded by the controller because they could not be delivered in time (flush events).",
    "active_pct": "Percentage of the run during which the audio stream was active.",
}

NOT_MEASURED = [
    ("End-to-end (acoustic) audio latency", "Includes the DUT's internal buffering, decoding and audio output, which cannot be observed "
                                            "over the Bluetooth link. Measurement requires an acoustic capture at the DUT's output."),
    ("Perceived audio quality and audible dropouts", "Requires a recording of the DUT's audio output. The link-level measurements indicate "
                                                     "the risk only (throughput reductions, flushed packets, delayed packets)."),
    ("Over-the-air retransmissions", "Not reported by the controller to the host; their effect is visible in the 99th-percentile "
                                     "delivery time."),
]


def _load(json_bytes):
    try:
        doc = json.loads(json_bytes)
    except (ValueError, TypeError) as e:
        raise ReportError("the result file is not valid JSON (%s)" % e)
    S = doc.get("summary") if isinstance(doc, dict) else None
    if not isinstance(S, dict):
        raise ReportError("this is not a BluForge result file (no summary)")
    if S.get("test") != "a2dp_series":
        raise ReportError("this is not an A2DP test series (test %r); run the A2DP test with several runs" % (S.get("test"),))
    return doc, S


def recompute(doc, S):
    """KPIs of every run worked out again from the stored run data. Returns (list of run KPIs or None, aggregate, mismatches)."""
    stored = {r.get("index"): _dd(r.get("kpis")).get("kpis") for r in _list(S.get("runs")) if isinstance(r, dict)}
    mine, bad = [], []
    for r in _list(doc.get("runs")):
        if not isinstance(r, dict) or not isinstance(r.get("summary"), dict):
            continue
        k = K.run_kpis(r["summary"], [s for s in _list(r.get("samples")) if isinstance(s, dict)])
        mine.append(k)
        want = stored.get(r.get("index")) or {}
        for key in K.KPI_BY_KEY:
            a, b = _num(k["kpis"].get(key)), _num(want.get(key))
            if (a is None) != (b is None) or (a is not None and abs(a - b) > 0.011):
                bad.append("run %s %s" % (r.get("index"), key))
    return mine, K.aggregate(mine), bad


def _range(a, key):
    x = a.get(key) or {}
    if not x.get("n"):
        return "not measured"
    if x["min"] == x["max"]:
        return K.fmt(key, x["min"])
    return "%s - %s" % (K.fmt(key, x["min"]), K.fmt(key, x["max"]))


def _plain(v):
    """12.0 -> '12', 12.5 -> '12.5', 0 -> '0'."""
    return ("%.1f" % v).rstrip("0").rstrip(".") if v is not None else "?"


def _judge(key, agg_row, T, runs):
    """Status chip and criterion text for one KPI: judged on the WORST run when a limit is set, else INFO."""
    lim = LIMITS.get(key)
    if lim is None or _num(T.get(lim[0])) is None:
        if not agg_row.get("n"):
            return _cell("nm"), "-"
        return _cell("info"), "no limit set"
    v = _num(T[lim[0]])
    crit = lim[2] % _plain(v)
    if not agg_row.get("n"):
        return _cell("fail", "NOT MEASURED"), crit + " (a limit that cannot be checked fails)"
    if agg_row["n"] < len(runs):
        return _cell("fail"), crit + " (measured in only %d of %d runs)" % (agg_row["n"], len(runs))
    worst = agg_row["max"] if lim[1] == "max" else agg_row["min"]
    ok = worst <= v if lim[1] == "max" else worst >= v
    return _cell("pass" if ok else "fail"), crit + " in every run"


def _signal_text(src):
    """The test signal as a customer reads it: never a path on the test unit."""
    src = str(src or "")
    if not src:
        return "Not recorded"
    if src.startswith("file:"):
        return "Audio file (%s)" % src.rsplit("/", 1)[-1]
    return {"tone": "Synthetic tone", "sweep": "Synthetic frequency sweep", "noise": "Synthetic broadband noise"}.get(src, src)


def _codec_text(k):
    d = k.get("codec_detail")
    txt = str(k.get("codec") or "not recorded")
    if isinstance(d, dict) and d.get("freq"):
        txt += " %.1f kHz" % (d["freq"] / 1000.0)
        if d.get("bitpool_max"):
            txt += ", bitpool up to %s" % d["bitpool_max"]
    return txt


def build(json_bytes, csv_bytes=None, now=None, source_name=None):
    doc, S = _load(json_bytes)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    runs, agg, mismatch = recompute(doc, S)
    T = _dd(S.get("thresholds"))
    rows_meta = [r for r in _list(S.get("runs")) if isinstance(r, dict)]
    n_req, n_done = S.get("runs_requested") or len(rows_meta), len(runs)
    dut = _dd(S.get("dut"))
    name, addr = dut.get("name") or "", S.get("addr") or "unknown address"
    who = ("%s (%s)" % (name, addr)) if name else addr

    # ---- trust: is every run's measurement usable, and do the stored KPIs agree with the run data?
    trust = []
    for i, k in enumerate(runs, 1):
        for p in k["trust_problems"]:
            trust.append("run %d: %s" % (i, p))
    if mismatch:
        trust.append("the stored KPIs differ from the run data for: " + ", ".join(mismatch[:6]))
    if not runs:
        trust.append("no run produced data")
    other_use = sorted({w for k in runs for w in k["conditions"]["other_radio_use"]})
    codecs = sorted({str(k.get("codec")) for k in runs})

    # ---- verdict
    judged = [key for key in LIMITS if _num(T.get(LIMITS[key][0])) is not None]
    fails = [_explain(str(x)) for x in _list(S.get("fail_reasons"))]
    sub = []
    if not judged:
        sub.append("no acceptance limits were configured, so no KPI was assessed; results are reported for reference")
    if other_use:
        sub.append("other activity was detected on the test radio during a run (see Test conditions)")
    if len(codecs) > 1:
        sub.append("not all runs used the same codec (%s)" % ", ".join(codecs))
    if trust:
        verdict = {"level": "invalid", "label": "RESULT NOT VALID",
                   "detail": "These results are not valid and must not be used: " + "; ".join(trust) + ".", "sub": "; ".join(sub)}
    elif fails:
        verdict = {"level": "fail", "label": "FAIL", "detail": "; ".join(fails[:3]), "sub": "; ".join(sub)}
    elif n_done < n_req:
        verdict = {"level": "warn", "label": "INCOMPLETE", "detail": "%d of %d test runs completed." % (n_done, n_req), "sub": "; ".join(sub)}
    else:
        verdict = {"level": "pass", "label": "PASS",
                   "detail": ("All %d test run(s) completed. Every KPI with an acceptance limit (%s) was within its limit in every run." % (
                       n_done, ", ".join(K.KPI_BY_KEY[j][2].lower() for j in judged))) if judged else
                   "All %d test run(s) completed without failure. No acceptance limits were configured." % n_done,
                   "sub": "; ".join(sub)}

    # ---- in short
    med = lambda key: K.fmt(key, (agg.get(key) or {}).get("median"))  # noqa: E731
    fresh = bool(runs) and all(k["kpis"].get("connect_ms") is not None for k in runs)     # every run connected afresh
    start_txt = ", from a disconnected start every time," if fresh else ""
    parts, missing = [], []
    for key, text in (("connect_ms", "connects in %s"), ("start_answer_ms", "answers a stream start in %s"),
                      ("first_audio_ms", "first audio packet acknowledged %s after the start request"),
                      ("delivery_p50_ms", "audio packets accepted in %s"), ("delivery_p99_ms", "slowest 1 %% of packets in %s"),
                      ("jitter_ms", "jitter %s"), ("worst_interval_pct", "weakest interval at %s of the normal throughput")):
        if (agg.get(key) or {}).get("n"):
            parts.append(text % med(key))
        else:
            missing.append(K.KPI_BY_KEY[key][2].lower())
    short = [
        "%s was tested %d time%s for %s each%s by BluForge's test radio%s." % (
            who, n_done, "" if n_done == 1 else "s", _fmt(S.get("run_duration_s"), 0, " s"), start_txt,
            (" at %s m" % _plain(_num(S.get("distance_m")))) if _num(S.get("distance_m")) is not None else ""),
        "Typical results (median of the runs): " + (", ".join(parts) if parts else "none could be measured") + "." +
        ((" Not measured: " + ", ".join(missing) + ".") if missing else ""),
        "Stability over all runs: %s disconnect(s), %s pause(s) asked for by the device, %s radio drop(s)." % tuple(
            _fmt(sum((k["kpis"].get(x) or 0) for k in runs), 0) for x in ("disconnects", "device_suspends", "radio_drops")),
    ]

    setup = [("Device under test (DUT)", who),
             ("DUT firmware", S.get("dut_firmware") or "Not recorded"),
             ("Distance between DUT and test radio", (_plain(_num(S.get("distance_m"))) + " m") if _num(S.get("distance_m")) is not None else "Not recorded"),
             ("Set-up notes", S.get("setup_note") or "None"),
             ("Negotiated codec", "; ".join(sorted({_codec_text(k) for k in runs})) or "Not recorded"),
             ("Test runs", "%d of %d completed, %s each%s" % (n_done, n_req, _fmt(S.get("run_duration_s"), 0, " s"),
                                                              ", each started from a disconnected state" if fresh else
                                                              "; not every run started from a disconnected state (connection time not measured)")),
             ("Test signal", _signal_text(S.get("source"))),
             ("Test radio", "hci%s%s" % (S.get("hci", "?"), (" (%s)" % _dd(S.get("radio")).get("addr")) if _dd(S.get("radio")).get("addr") else "")),
             ("Test system", "%s, BluForge %s" % (S.get("host", "not recorded"), S.get("tool_version", "?"))),
             ("Started", _utc(S.get("started_at"))), ("Finished", _utc(S.get("finished_at")))]

    # ---- KPI table
    kcols = [("KPI", 3.4, "l"), ("Median", 1.7, "r"), ("Range over runs", 2.4, "l"), ("Runs", 0.9, "c"), ("Limit", 2.6, "l"),
             ("Status", 1.6, "c"), ("What it means", 5.0, "l")]
    krows, last_group = [], None
    for key, group, kname, _u, _nd, _b, _f in K.KPIS:
        if group != last_group:
            if last_group is not None and last_group < 3 <= group:
                krows.append({"group": "3. " + K.GROUPS[3]})
                krows.append([{"text": "Codec agreed", "bold": True}, {"text": " / ".join(codecs) or "n/a"}, {"text": "; ".join(sorted({_codec_text(k) for k in runs})) or "n/a"},
                              {"text": str(n_done)}, {"text": "-"}, _cell("info"),
                              {"text": "Codec configuration accepted by the DUT. A higher bitpool or bitrate provides higher audio quality at a higher data rate."}])
            krows.append({"group": "%d. %s" % (group, K.GROUPS[group])})
            last_group = group
        a = agg.get(key) or {}
        chip, crit = _judge(key, a, T, runs)
        why = WHAT[key]
        nm = sorted({k["not_measured"][key] for k in runs if key in k["not_measured"]})
        if nm:
            why += " Not measured in %d run(s): %s." % (len([k for k in runs if key in k["not_measured"]]), "; ".join(nm))
        krows.append([{"text": kname, "bold": True}, {"text": K.fmt(key, a.get("median")) if a.get("n") else "not measured"},
                      {"text": _range(agg, key)}, {"text": "%d/%d" % (a.get("n", 0), n_done)}, {"text": crit}, chip, {"text": why}])

    # ---- per-run table
    pcols = [("Run", 0.6, "c"), ("Result", 1.1, "c"), ("Connect", 1.1, "r"), ("Start", 1.1, "r"), ("1st audio", 1.2, "r"),
             ("Median", 1.1, "r"), ("p99", 1.1, "r"), ("Jitter", 1.1, "r"), ("Dip", 1.0, "r"),
             ("Disc.", 0.8, "r"), ("Pauses", 1.0, "r"), ("RSSI", 0.9, "r"), ("Chan.", 0.9, "r")]
    prow = []
    by_index = {}
    for r in _list(doc.get("runs")):
        if isinstance(r, dict):
            by_index[r.get("index")] = r
    ki = 0
    for meta in rows_meta:
        if meta.get("error") and not meta.get("kpis"):
            prow.append([{"text": str(meta.get("index"))}, _cell("fail", "NOT RUN"), {"text": str(meta["error"])[:90]}] + [{"text": ""}] * 10)
            continue
        if ki >= len(runs):
            break
        k = runs[ki]
        ki += 1
        kk, c = k["kpis"], k["conditions"]
        prow.append([{"text": str(meta.get("index"))}, _cell("pass" if k.get("pass") else "fail")] +
                    [{"text": K.fmt(x, kk.get(x)) if kk.get(x) is not None else "n/m"} for x in
                     ("connect_ms", "start_answer_ms", "first_audio_ms", "delivery_p50_ms", "delivery_p99_ms", "jitter_ms", "worst_interval_pct",
                      "disconnects", "device_suspends")] +
                    [{"text": _fmt(c.get("rssi_min"), 0, " dB")}, {"text": _fmt(c.get("afh_channels_min"), 0)}])

    # ---- conditions and checks
    cond = []
    rssi_mins = [k["conditions"]["rssi_min"] for k in runs if k["conditions"]["rssi_min"] is not None]
    afh_mins = [k["conditions"]["afh_channels_min"] for k in runs if k["conditions"]["afh_channels_min"] is not None]
    cond.append([{"text": "Test radio dedicated to the test", "bold": True},
                 {"text": "No LE scanning, advertising, connection attempt or inquiry was detected on the test radio in any run." if not other_use
                  else "; ".join(other_use)}, _cell("pass" if not other_use else "warn")])
    cond.append([{"text": "Codec consistent across runs", "bold": True}, {"text": ", ".join(codecs) or "n/a"},
                 _cell("pass" if len(codecs) == 1 else "warn")])
    cond.append([{"text": "Received signal strength", "bold": True},
                 {"text": ("Lowest RSSI offset per run: %s dB (0 = within the controller's golden receive range; negative = weaker "
                           "signal; not an absolute dBm value)." % ", ".join(_fmt(x, 0) for x in rssi_mins)) if rssi_mins else "Not recorded"},
                 _cell("info" if not rssi_mins or min(rssi_mins) >= 0 else "warn")])
    cond.append([{"text": "Channel availability (AFH)", "bold": True},
                 {"text": ("Minimum number of Bluetooth channels in use per run: %s of 79.%s" % (", ".join(_fmt(x, 0) for x in afh_mins),
                           " 20 is the minimum permitted by adaptive frequency hopping, indicating a congested 2.4 GHz band, which "
                           "increases delivery time for any device. Compare devices only under equivalent conditions." if min(afh_mins) <= 20
                           else " Sufficient channels remained available after excluding congested channels."))
                          if afh_mins else "Not recorded"},
                 _cell("info" if not afh_mins or min(afh_mins) > 20 else "warn")])
    cond.append([{"text": "Test distance recorded", "bold": True},
                 {"text": "Yes" if _num(S.get("distance_m")) is not None else "No. Results obtained at different distances are not comparable."},
                 _cell("pass" if _num(S.get("distance_m")) is not None else "warn")])
    xr = [_dd(r.get("summary")) for r in _list(doc.get("runs")) if isinstance(r, dict) and isinstance(r.get("summary"), dict)]
    xv = [_num(x.get("xruns")) if x.get("xruns_measured") else None for x in xr]
    xl = _num(T.get("max_xruns"))
    known = bool(xv) and None not in xv
    cond.append([{"text": "Audio supply from BluForge", "bold": True},
                 {"text": ("Audio underruns on the test unit per run: %s%s. An underrun is a short gap in the audio that BluForge itself sent." % (
                     ", ".join(_fmt(x, 0) for x in xv), " (limit set for this test: %s per run)" % _plain(xl) if xl is not None else "")) if known else
                  "Underruns on the test unit could not be counted in every run."},
                 _cell("nm") if not known else _cell("pass" if not any(xv) else "fail" if xl is not None and max(xv) > xl else "warn")])
    checks = [
        [{"text": "Measurement integrity", "bold": True},
         {"text": "Complete HCI capture with kernel timestamps in every run." if not [t for t in trust if t.startswith("run ")] else
          "; ".join(t for t in trust if t.startswith("run "))}, _cell("pass" if not [t for t in trust if t.startswith("run ")] else "fail")],
        [{"text": "KPI recomputation", "bold": True},
         {"text": "Every KPI was independently recomputed from the stored data of each run and matches the recorded value." if not mismatch else
          "Differ for: " + ", ".join(mismatch[:8])}, _cell("pass" if not mismatch else "fail")],
    ]

    done_runs = [r for r in _list(doc.get("runs")) if isinstance(r, dict) and isinstance(r.get("summary"), dict)]
    run_ids = [r.get("index") for r in done_runs][:len(runs)]
    samples_by_run = {r.get("index"): [s for s in _list(r.get("samples")) if isinstance(s, dict)] for r in done_runs}
    phases_by_run = {r.get("index"): _dd(r.get("summary")).get("connect_phases") for r in done_runs}
    viz = V.sections(agg, runs, run_ids, samples_by_run, codecs, phases_by_run)
    stab_rows = []
    for i, k in zip(run_ids, runs):
        kk = k["kpis"]
        cnt = lambda key: {"text": _fmt(kk.get(key), 0) if kk.get(key) is not None else "n/m", "status": None}  # noqa: E731
        row = [{"text": "Run %s" % i, "bold": True}]
        for key in ("disconnects", "device_suspends", "radio_drops"):
            x = kk.get(key)
            row.append(_cell("nm", "n/m") if x is None else _cell("pass" if x == 0 else "warn", _fmt(x, 0)))
        a = kk.get("active_pct")
        row.append(_cell("nm", "n/m") if a is None else _cell("pass" if a >= 95 else "warn", _fmt(a, 1, " %")))
        stab_rows.append(row)
    stability = {"title": "Stability", "blocks": [
        {"type": "para", "text": "Event counts per run. Green: no events. Amber: one or more events, or the stream active for less than 95 % of the run."},
        {"type": "table", "columns": [("Run", 1.2, "l"), ("Disconnects", 1.6, "c"), ("Suspensions requested by DUT", 2.4, "c"),
                                      ("Flushed audio packets", 2.4, "c"), ("Stream active", 1.6, "c")],
         "rows": stab_rows or [["", "no runs", "", "", ""]], "size": 8.0}]}
    sections = viz + [stability,
        {"title": "Test set-up", "blocks": [{"type": "kv", "rows": setup}]},
        {"title": "Performance KPIs (median of runs)", "blocks": [
            {"type": "para", "text": "These KPIs are defined by BluForge and measured at the BluForge side of the link. They are not Bluetooth SIG "
                                     "test cases and carry no SIG pass limit; protocol conformance against SIG test-case IDs is assessed in the "
                                     "separate Conformance report. Median: middle value across runs. Range: best and worst run; a narrow range "
                                     "indicates a repeatable result. A KPI with an acceptance limit is assessed on its worst run. "
                                     "Acceptance limits are the ones set in BluForge for this test."},
            {"type": "table", "columns": kcols, "rows": krows, "size": 7.4}]},
        {"title": "Per-run results", "blocks": [
            {"type": "para", "text": "Start: DUT response to AVDTP START. 1st audio: first audio packet acknowledged. Median, p99: packet "
                                     "delivery time. Dip: lowest one-second throughput as % of the run's typical rate. Disc.: disconnects. "
                                     "Pauses: suspensions requested by the DUT. RSSI: lowest RSSI offset (dB). Chan.: minimum AFH channels in "
                                     "use. n/m: not measured in that run (reason given in the KPI table)."},
            {"type": "table", "columns": pcols, "rows": prow or [["", "no runs"] + [""] * 11], "size": 7.0}]},
        {"title": "Test conditions", "blocks": [
            {"type": "para", "text": "Test conditions do not grade the DUT. They indicate whether the runs were performed under conditions "
                                     "that allow comparison with another device or firmware version."},
            {"type": "table", "columns": [("Condition", 3.2, "l"), ("Detail", 9.2, "l"), ("Status", 1.8, "c")], "rows": cond, "size": 7.6}]},
        {"title": "Data integrity checks", "blocks": [
            {"type": "table", "columns": [("Check", 3.2, "l"), ("Detail", 9.2, "l"), ("Status", 1.8, "c")], "rows": checks, "size": 7.6}]},
        {"title": "Outside the scope of this test", "blocks": [
            {"type": "table", "columns": [("Item", 3.2, "l"), ("Reason", 11.0, "l")], "rows": NOT_MEASURED, "size": 7.6}]},
        {"title": "Measurement method", "blocks": [{"type": "bullets", "items": [
            "Stream start, throughput, delivery time, jitter and stability are derived from the HCI traffic between the BluForge test "
            "radio and the DUT, time-stamped by the Linux kernel (HCI monitor), and from exact byte counts. Connection time and time to "
            "streaming-ready are measured on the BluForge host clock around the connection request. No value is estimated; any quantity "
            "that could not be observed is reported as not measured.",
            "Timing resolution is approximately 1 ms. 'Acknowledged by the DUT's link' means the test controller reported the packet as "
            "delivered (HCI Number of Completed Packets).",
            "Each run starts from a disconnected state, so connection, set-up and stream start are measured in every run." if fresh else
            "Not every run in this series started from a disconnected state; connection time is therefore not measured for all runs.",
            "To evaluate a firmware change, test both firmware versions at the same location and distance and compare the two reports. "
            "BluForge reports a change only when every run of one series is better than every run of the other.",
        ]}]},
    ]
    jhash = hashlib.sha256(json_bytes if isinstance(json_bytes, (bytes, bytearray)) else str(json_bytes).encode()).hexdigest()
    src_rows = [("Series result file", source_name or ((S.get("saved_as") or "").rsplit("/", 1)[-1] + ".json")),
                ("Series file SHA-256", jhash)]
    for meta in rows_meta:
        if meta.get("file"):
            src_rows.append(("Run %s file" % meta.get("index"), "%s (SHA-256 %s)" % (meta["file"], meta.get("json_sha256") or "not recorded")))
    src_rows.append(("Report generated", now.strftime("%Y-%m-%d %H:%M:%S UTC") + " (customer A2DP report %d, KPI set %s)" % (REPORT_VERSION, S.get("kpi_version", "?"))))
    sections.append({"title": "Traceability", "blocks": [{"type": "kv", "rows": src_rows}]})

    fw = S.get("dut_firmware")
    plain = plain_a2dp(verdict, agg, runs, n_done, n_req, codecs,
                       [V.connect_split(k, phases_by_run.get(i)) for i, k in zip(run_ids, runs)],
                       [(m.get("index"), str(m.get("error"))) for m in rows_meta if m.get("error")],
                       sum(int((ph or {}).get("failed_pages") or 0) for ph in phases_by_run.values()))
    return {
        "plain": plain,
        "kind": "a2dp_series", "title": REPORT_TITLE,
        "subtitle": "Device under test: " + who + (("  |  Firmware %s" % fw) if fw else ""),
        "verdict": verdict,
        "filename": "BluForge_A2DP_%s_%s" % (_safe_name((name or addr) + (("_" + fw) if fw else "")), _stamp(S.get("started_at"))),
        "footer": "BluForge %s | %s | %s | Candela Technologies" % (S.get("tool_version", "?"), REPORT_TITLE, who),
        "facts": [("Runs", "%d of %d" % (n_done, n_req)), ("Codec", ", ".join(codecs) or "n/a"), ("Firmware", fw or "not recorded"),
                  ("Started", _utc(S.get("started_at")))],
        "sections": sections,
        "cards": V.cards(verdict, agg, runs, n_done, n_req),
        "findings": V.findings(verdict, agg, runs, codecs, run_ids, n_done, n_req, fresh),
        "_agg": agg, "_summary": S, "_runs": runs,
    }


# ------------------------------------------------------------------ before / after
PLAIN_ERRORS = (("page-timeout", "page timeout: the DUT did not respond to the BluForge connection request within the page timeout (5.12 s, the Linux default used by the BluForge radios)"),
                ("connection-refused", "the DUT refused the connection"),
                ("no A2DP profile for codec", "the audio system of the test unit did not offer the requested codec for this DUT; this does not show "
                                             "whether the DUT supports the codec"),
                ("Host is down", "the DUT did not respond (powered off, out of range, or connected to another device)"))


def _explain(reason):
    """A failure reason as stored, with the meaning of a Bluetooth error code added."""
    for key, txt in PLAIN_ERRORS:
        if key.lower() in reason.lower():
            return "%s (%s)" % (reason, txt)
    return reason


def plain_error(err):
    for key, txt in PLAIN_ERRORS:
        if key.lower() in err.lower():
            return txt
    return "terminated with: " + err


def _secs(ms):
    return ("%.1f s" % (ms / 1000.0)) if ms >= 1000 else "%d ms" % round(ms)


def observations(agg, runs, codecs):
    """Measured conditions worth a reader's attention although no acceptance limit was exceeded: (status, sentence)."""
    med = lambda key: (agg.get(key) or {}).get("median") if (agg.get(key) or {}).get("n") else None  # noqa: E731
    out = []
    dp = med("delivered_pct")
    if dp is not None and dp < OBS_DELIVERED_PCT:
        out.append(("warn", "Sustained audio data rate: %.1f %% of the maximum rate of the negotiated %s configuration (a fully "
                            "sustained stream measures 100 to 104 %%). The source reduced its encoding rate, or the stream stalled, "
                            "during the run." % (dp, ", ".join(codecs) or "codec")))
    wk = med("worst_interval_pct")
    if wk is not None and wk < OBS_WORST_INTERVAL_PCT:
        out.append(("warn", "Minimum one-second throughput: %.1f %% of the run's typical rate, indicating at least one period in "
                            "which the link did not sustain the stream." % wk))
    rssi = [k["conditions"].get("rssi_min") for k in runs if k["conditions"].get("rssi_min") is not None]
    if rssi and min(rssi) < 0:
        out.append(("warn", "Received signal strength was below the controller's golden receive range (lowest RSSI offset %d dB)."
                    % min(rssi)))
    afh = [k["conditions"].get("afh_channels_min") for k in runs if k["conditions"].get("afh_channels_min") is not None]
    if afh and min(afh) <= 20:
        out.append(("warn", "The 2.4 GHz band was congested: adaptive frequency hopping reduced the channel map to %d of 79 channels."
                    % min(afh)))
    return out


def plain_a2dp(verdict, agg, runs, n_done, n_req, codecs, splits=(), errors=(), missed_pages=0):
    """The executive summary: overall outcome, the main measured facts, observations and a recommendation, in formal wording."""
    med = lambda key: (agg.get(key) or {}).get("median") if (agg.get(key) or {}).get("n") else None  # noqa: E731
    checks = [("pass" if n_done == n_req and n_done else "fail",
               "Connection and audio streaming were established in %d of %d test run(s)." % (n_done, n_req))]
    for idx, err in errors:
        checks.append(("fail", "Run %s: audio streaming could not be established; %s." % (idx, plain_error(err))))
    ready = med("ready_ms")
    if ready is not None:
        txt = "Median time from connection request to streaming-ready state: %s." % _secs(ready)
        sp_ok = [sp for sp in splits if sp]
        if sp_ok:
            ans = sorted(sp[0] for sp in sp_ok)
            tot = sorted(sum(sp) for sp in sp_ok)
            a_, t_ = ans[len(ans) // 2], tot[len(tot) // 2]
            txt += (" Paging (the DUT's response to the connection request) accounted for %.1f s of %.1f s%s; its duration is "
                    "governed by the DUT's page-scan interval." % (a_ / 1000.0, t_ / 1000.0,
                                                                   "" if len(sp_ok) > 1 else " in the run in which it was measured"))
            if missed_pages:
                txt += (" %d connection request(s) received no response within the page timeout (5.12 s each) before the DUT "
                        "responded; this time is included." % missed_pages)
        checks.append(("info", txt))
    tot = [sum((k["kpis"].get(x) or 0) for k in runs) for x in ("disconnects", "device_suspends", "radio_drops")]
    if tot[0]:
        # a disconnection during streaming fails the run (the test allows none)
        checks.append(("fail", "The link disconnected %d time(s) during streaming; audio was interrupted at each disconnection." % tot[0]))
    if tot[1] or tot[2]:
        checks.append(("warn", "Stream interruptions recorded: %d suspension(s) requested by the DUT and %d flushed audio packet(s)."
                       % (tot[1], tot[2])))
    if runs and not any(tot):
        checks.append(("pass", "No disconnections, stream suspensions or flushed audio packets were recorded."))
    p50, p99 = med("delivery_p50_ms"), med("delivery_p99_ms")
    if p50 is not None and p99 is not None:
        checks.append(("info", "Audio packet delivery time: median %s, 99th percentile %s (delivery to the DUT's radio; excludes the "
                               "DUT's internal audio latency)." % (_secs(p50), _secs(p99))))
    if codecs:
        cd = sorted({_codec_text(k) for k in runs})
        checks.append(("info", "Negotiated codec: %s." % ("; ".join(cd) if cd else ", ".join(codecs))))
    obs = observations(agg, runs, codecs)
    checks += obs
    lv = verdict["level"]
    if lv == "invalid":
        head, adv = ("The measurement is not valid; no conclusion can be drawn about the DUT.",
                     "Repeat the test. " + verdict["detail"])
    elif lv == "fail":
        head, adv = ("The DUT did not meet one or more acceptance criteria.",
                     "Review the failed criteria in the detailed results below and provide this report to the device manufacturer.")
    elif lv == "pass" and obs:
        head, adv = ("The DUT met all configured acceptance criteria. %d observation(s) recorded during the test require review."
                     % len(obs),
                     "Review the observations above. Before comparing this result with another device or firmware version, repeat the "
                     "test at a recorded distance under controlled RF conditions.")
    elif lv == "pass":
        head, adv = "The DUT met all configured acceptance criteria.", "No corrective action is required."
    else:
        head, adv = ("The test series did not complete; the results are partial.",
                     "Repeat the test series to obtain results for all runs.")
    return {"headline": head, "checks": checks, "advice": adv}


def build_compare(json_a, json_b, now=None, names=(None, None)):
    """Model of the comparison of two series: A = before (or device A), B = after (or device B)."""
    A, B = build(json_a, now=now, source_name=names[0]), build(json_b, now=now, source_name=names[1])
    now = now or datetime.datetime.now(datetime.timezone.utc)
    sa, sb = A["_summary"], B["_summary"]
    cmp_ = K.compare(A["_agg"], B["_agg"])

    def label(S):
        d = _dd(S.get("dut"))
        who = d.get("name") or S.get("addr") or "?"
        return "%s, firmware %s" % (who, S.get("dut_firmware") or "not recorded")
    la, lb = label(sa), label(sb)

    warn = []
    if A["verdict"]["level"] == "invalid" or B["verdict"]["level"] == "invalid":
        warn.append("one of the two series is not valid (see its own report); its figures must not be compared")
    ca, cb = sorted({str(k.get("codec")) for k in A["_runs"]}), sorted({str(k.get("codec")) for k in B["_runs"]})
    if ca != cb:
        warn.append("different codecs (%s against %s): delivery time and throughput depend on the codec" % (", ".join(ca), ", ".join(cb)))
    if _num(sa.get("distance_m")) != _num(sb.get("distance_m")):
        warn.append("different or unrecorded distances (%s against %s m)" % (sa.get("distance_m"), sb.get("distance_m")))
    if _dd(sa.get("radio")).get("addr") != _dd(sb.get("radio")).get("addr"):
        warn.append("different test radios")
    if sa.get("run_duration_s") != sb.get("run_duration_s"):
        warn.append("different run lengths (%s s against %s s)" % (sa.get("run_duration_s"), sb.get("run_duration_s")))

    res_chip = {"better": _cell("pass", "BETTER"), "worse": _cell("fail", "WORSE"), "no clear change": _cell("info", "NO CLEAR CHANGE"),
                "cannot tell": _cell("na", "CANNOT TELL"), "not measured": _cell("nm")}
    rows, last = [], None
    better = worse = 0
    for key, group, kname, _u, nd, _b, _f in K.KPIS:
        if group != last:
            if last is not None and last < 3 <= group:
                rows.append({"group": "3. " + K.GROUPS[3]})
                rows.append([{"text": "Codec agreed", "bold": True}, {"text": ", ".join(ca) or "n/a"}, {"text": ", ".join(cb) or "n/a"},
                             {"text": "-"}, _cell("info", "SAME") if ca == cb else _cell("warn", "DIFFERENT"),
                             {"text": "" if ca == cb else "Different codecs carry different amounts of data: the other KPIs are not like for like."}])
            rows.append({"group": "%d. %s" % (group, K.GROUPS[group])})
            last = group
        c = cmp_[key]
        better += c["result"] == "better"
        worse += c["result"] == "worse"
        diff = c.get("diff")
        dtxt = "-" if diff is None else (("+" if diff > 0 else "") + K.fmt(key, diff))
        note = ""
        if c.get("chance_by_luck") is not None:
            note = "Every run of one is better than every run of the other; chance of that by luck alone: %.1f %%." % (100 * c["chance_by_luck"])
        elif c.get("why"):
            note = c["why"]
        rows.append([{"text": kname, "bold": True},
                     {"text": "%s (%s)" % (K.fmt(key, A["_agg"][key]["median"]), _range(A["_agg"], key)) if A["_agg"][key]["n"] else "not measured"},
                     {"text": "%s (%s)" % (K.fmt(key, B["_agg"][key]["median"]), _range(B["_agg"], key)) if B["_agg"][key]["n"] else "not measured"},
                     {"text": dtxt}, res_chip[c["result"]], {"text": note}])
    if warn:
        verdict = {"level": "warn", "label": "NOT LIKE FOR LIKE", "detail": "; ".join(warn) + ".",
                   "sub": "%d KPI(s) better, %d worse; read them with the differences above in mind." % (better, worse)}
    else:
        verdict = {"level": "fail" if worse else ("pass" if better else "warn"),
                   "label": ("%d BETTER, %d WORSE" % (better, worse)) if (better or worse) else "NO CLEAR CHANGE",
                   "detail": "B against A, same codec, distance, radio and run length.", "sub": ""}
    sections = [
        {"title": "What is compared", "blocks": [{"type": "kv", "rows": [
            ("A (before)", "%s - %d run(s), %s" % (la, len(A["_runs"]), _utc(sa.get("started_at")))),
            ("B (after)", "%s - %d run(s), %s" % (lb, len(B["_runs"]), _utc(sb.get("started_at")))),
            ("A's own result", A["verdict"]["label"]), ("B's own result", B["verdict"]["label"])]}]},
        {"title": "KPIs, A against B", "blocks": [
            {"type": "para", "text": "Median of the runs, with the range (best - worst run) in brackets. A change is called only when every run of "
                                     "one is better than every run of the other and the difference is larger than the measurement can resolve; "
                                     "otherwise it says no clear change. More runs on each side make a real change easier to show."},
            {"type": "table", "columns": [("KPI", 3.2, "l"), ("A (before)", 3.0, "l"), ("B (after)", 3.0, "l"), ("Change", 1.6, "r"),
                                          ("Result", 2.1, "c"), ("Note", 4.0, "l")], "rows": rows, "size": 7.4}]},
        {"title": "Source files", "blocks": [{"type": "kv", "rows": [
            ("A", names[0] or ((sa.get("saved_as") or "").rsplit("/", 1)[-1] + ".json")),
            ("B", names[1] or ((sb.get("saved_as") or "").rsplit("/", 1)[-1] + ".json")),
            ("Report generated", now.strftime("%Y-%m-%d %H:%M:%S UTC"))]}]},
    ]
    return {"kind": "a2dp_compare", "title": "A2DP comparison report", "subtitle": "A: %s  |  B: %s" % (la, lb),
            "verdict": verdict, "filename": "BluForge_A2DP_compare_%s_vs_%s" % (_safe_name(sa.get("dut_firmware") or "A"), _safe_name(sb.get("dut_firmware") or "B")),
            "footer": "BluForge | A2DP comparison | A: %s | B: %s" % (la, lb),
            "facts": [("Runs A", str(len(A["_runs"]))), ("Runs B", str(len(B["_runs"])))], "sections": sections}
