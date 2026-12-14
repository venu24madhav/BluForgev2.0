#!/usr/bin/env python3
"""Customer report (Candela style, HTML and PDF) of an AVRCP profile validation run.

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "avrcp"))

Returns the same kind of model as report_profiles.py, drawn by report_theme (HTML) and report_render (PDF). The report never
re-grades: every verdict is the one avrcp_conf.py gave when the run ended. On top of it the report adds a summary for a reader
who is not a Bluetooth engineer (overall verdict, plain-words list, four headline cards, charts), and for each check the
specification section and the SIG test case(s) it feeds, so an engineer can trace every line back to AVRCP v1.6.3.
"""
import re

import avrcp_conf as av
import conf_runner as cr
from report_a2dp import _cell, _safe_name

VERDICT_STATUS = {cr.PASS: "pass", cr.FAIL: "fail", cr.INCONC: "warn", cr.ERROR: "invalid", cr.NA: "na", cr.NOT_RUN: "nm"}
VERDICT_COLOR = {cr.PASS: "#1f8f73", cr.FAIL: "#d45f7b", cr.INCONC: "#d98a00", cr.ERROR: "#6f42c1", cr.NA: "#8c959f",
                 cr.NOT_RUN: "#7aa6e8"}
COVERAGE_COLOR = {"full": "#1f8f73", "partial": "#7aa6e8", "none": "#c9d3df"}
VERDICTS_SHOWN = [cr.PASS, cr.FAIL, cr.INCONC, cr.ERROR, cr.NA, cr.NOT_RUN]

# the AVRCP timers (spec section 6.2) a check is measured against: name in the check -> (limit ms, what it covers)
TIMERS = {"TRCP": (100, "PASS THROUGH button commands"), "TMTC": (200, "CONTROL commands (set absolute volume)"),
          "TMTP": (1000, "STATUS and NOTIFY commands (capabilities, notifications)")}

PLAIN = {
    "sdp_records": "The device describes its remote-control features correctly",
    "control_connect_tester": "It accepts a remote-control connection from the phone",
    "get_capabilities": "It tells the phone which events it can report",
    "register_notification": "It reports its volume and status when the phone asks",
    "passthrough_tg": "It obeys the required remote-control keys sent by the phone",
    "absolute_volume": "The phone can set its volume directly",
    "buttons_ct": "Its own buttons control the phone",
    "control_release_tester": "It handles the phone closing the remote-control connection",
    "dut_initiated_connect": "It can open the remote-control connection by itself",
    "dut_initiated_release": "It can close the remote-control connection by itself",
    "dut_commands": "The commands it sends to the phone are correctly formatted",
}

LEGEND = [
    (cr.PASS, "The device did what the specification requires in this check."),
    (cr.FAIL, "The device broke a requirement of the specification; the detail says which and the spec section where it is written."),
    (cr.INCONC, "BluForge could not decide (for example the device did not answer in a way that can be judged). Not a failure; run again."),
    (cr.ERROR, "The test equipment had a problem. Says nothing about the device; run again."),
    (cr.NA, "Does not apply to this device: it does not claim the role or feature that the check is about. Not a failure."),
    (cr.NOT_RUN, "Not run in this test: it needs a person at the device (pressing buttons, switching it on/off), it was not "
                 "selected, or BluForge cannot do that test case yet. Not a failure."),
]


def _spec_of(name, fallback):
    """('VOLUME_UP pressed: response within TRCP', 'AVRCP v1.6.3 section 6.2') from a check name with its spec reference in brackets."""
    m = re.search(r"\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$", name)
    if m:
        inner = m.group(1)
        i = max(inner.find("AVRCP v1.6.3"), inner.find("spec "))
        if i >= 0:
            spec = inner[i:]
            spec = spec[5:] if spec.startswith("spec ") else spec
            rest = inner[:i].rstrip(", ")
            return name[:m.start()] + (" (%s)" % rest if rest else ""), spec
    return name, fallback


def _tests_for(proc, signal):
    if signal is None:
        return []
    return [e["id"] for e in sorted(av.CATALOG.values(), key=lambda x: x["id"])
            if e["procedures"] and e["procedures"][0] == proc and av._tag_matches(signal, e["tag"])]


def _ms(detail):
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*ms", str(detail or ""))
    return float(m.group(1)) if m else None


def _timings(procs):
    """{timer: [(label, ms, ok)]} from the checks named 'within TRCP / TMTC / TMTP'."""
    out = {k: [] for k in TIMERS}
    for p in procs:
        for c in p.get("checks", []):
            for t in TIMERS:
                if t in c["name"] and "within" in c["name"]:
                    v = _ms(c.get("detail"))
                    if v is not None:
                        label = re.split(r":? (?:first )?response within|Response within", c["name"])[0].strip(" :") or p.get("title", "")
                        out[t].append((label, v, c["ok"]))
    return out


def _short(label):
    """A chart label that fits the 120 px label column: 'VOLUME_UP pressed' -> 'Vol up pressed'."""
    for k, v in (("GetCapabilities answered by the DUT (TG)", "Capabilities"), ("SetAbsoluteVolume", "Set volume"), ("VOLUME_CHANGED", "Volume notify"),
                 ("VOLUME_", "Vol "), ("PLAYBACK_STATUS_CHANGED", "Play status"), ("released", "release"), ("pressed", "press")):
        label = label.replace(k, v)
    label = label.replace("Vol UP", "Vol up").replace("Vol DOWN", "Vol down")
    return label if len(label) <= 17 else label[:16] + "."


def _verdict(procs):
    by = {}
    for p in procs:
        by.setdefault(p["verdict"], []).append(p)
    ran = [p for p in procs if p["verdict"] not in (cr.NOT_RUN, cr.NA)]
    skipped = len(by.get(cr.NOT_RUN, []))
    sub = ("%d check%s not run (they need a person at the device, or were not selected); not a fault of the device." %
           (skipped, "" if skipped == 1 else "s")) if skipped else ""
    if by.get(cr.ERROR):
        return {"level": "invalid", "label": "RESULT NOT VALID",
                "detail": "The test equipment had a problem in: %s. Run the test again." % ", ".join(p["title"] for p in by[cr.ERROR]), "sub": sub}
    if by.get(cr.FAIL):
        bad = []
        for p in by[cr.FAIL]:
            c = next((c for c in p.get("checks", []) if c["ok"] is False), None)
            bad.append("%s%s" % (p["title"], (": %s (%s)" % (_spec_of(c["name"], "")[0], c.get("detail"))) if c else ""))
        return {"level": "fail", "label": "FAIL", "detail": "; ".join(bad[:3]) + ".", "sub": sub}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No check could be run on this device.", "sub": sub}
    if by.get(cr.INCONC):
        return {"level": "warn", "label": "INCOMPLETE", "detail": "%d of %d checks passed; not decided: %s." % (
            len(by.get(cr.PASS, [])), len(ran), ", ".join(p["title"] for p in by[cr.INCONC])), "sub": sub}
    return {"level": "pass", "label": "PASS", "detail": "All %d checks that ran passed against AVRCP v1.6.3." % len(ran), "sub": sub}


def _plain(procs, verdict, name):
    checks = []
    for p in procs:
        v = p["verdict"]
        st = {cr.PASS: "pass", cr.FAIL: "fail", cr.INCONC: "warn", cr.ERROR: "warn"}.get(v, "na")
        txt = PLAIN.get(p["procedure"], p["title"])
        if v == cr.NOT_RUN:
            txt += " (not checked: %s)" % (p.get("reason") or "not run")
        elif v == cr.NA:
            txt += " (does not apply: %s)" % (p.get("reason") or "not applicable")
        checks.append((st, txt))
    lv = verdict["level"]
    head = {"pass": "%s works correctly as a Bluetooth remote-control device in every check that ran." % name,
            "fail": "%s does not meet the AVRCP specification in at least one check." % name,
            "warn": "Some checks on %s could not be decided." % name,
            "invalid": "This test result cannot be trusted, so it says nothing about the device."}[lv]
    advice = {"pass": "Nothing to fix. To complete the picture, run the checks marked NOT CHECKED with a person at the device.",
              "fail": "Send this report to the device maker: each PROBLEM names the specification section that is not met.",
              "warn": "Run the test again; if it stays undecided, send this report with its Bluetooth trace to the device maker.",
              "invalid": "Run the test again."}[lv]
    return {"headline": head, "checks": checks, "advice": advice}


def _bars(title, desc, unit, groups, limit=None, decimals=0):
    spec = {"title": title, "desc": desc, "unit": unit, "decimals": decimals, "groups": groups, "pdf_bars": True}
    if limit:
        spec["limit"] = limit
    return {"type": "bars", "spec": spec}


def build(report):
    run, prof = report.get("run") or {}, report.get("dut_profile") or {}
    procs = report.get("procedures") or []
    tcs = report.get("testcases") or []
    tool = report.get("tool") or {}
    name, addr = prof.get("name") or "", prof.get("addr") or run.get("addr") or "unknown address"
    who = "%s (%s)" % (name, addr) if name else addr
    started = str(run.get("started") or "")
    date = started[:16].replace("T", " ") + " UTC" if started else "not recorded"
    verdict = _verdict(procs)
    pc = {}
    for p in procs:
        pc[p["verdict"]] = pc.get(p["verdict"], 0) + 1
    tc = {}
    for t in tcs:
        tc[t["verdict"]] = tc.get(t["verdict"], 0) + 1
    ran = [p for p in procs if p["verdict"] not in (cr.NOT_RUN, cr.NA)]
    cov = {"full": 0, "partial": 0, "none": 0}
    for t in tcs:
        cov[t.get("coverage") or "none"] = cov.get(t.get("coverage") or "none", 0) + 1
    timings = _timings(procs)
    worst = None
    for t, rows in timings.items():
        for label, v, _ok in rows:
            share = v / TIMERS[t][0]
            if worst is None or share > worst[0]:
                worst = (share, t, label, v)

    facts = [("Date", date), ("BluForge", "%s (catalogue %s)" % (tool.get("version", "?"), tool.get("catalog_version", "?"))),
             ("Test radio", "hci%s on %s" % (run.get("hci", "?"), run.get("host", "?"))),
             ("Duration", "%.0f s" % run["duration_s"] if isinstance(run.get("duration_s"), (int, float)) else "not recorded")]
    cards = [
        {"kicker": "Checks passed", "metric": "%d of %d" % (pc.get(cr.PASS, 0), len(ran)), "level": verdict["level"],
         "support": "%d failed, %d not run (need a person at the device), %d not applicable." % (
             pc.get(cr.FAIL, 0), pc.get(cr.NOT_RUN, 0), pc.get(cr.NA, 0))},
        {"kicker": "SIG test cases passed", "metric": str(tc.get(cr.PASS, 0)), "level": "fail" if tc.get(cr.FAIL) else "pass",
         "support": "%d failed, %d not applicable, %d not run, of the %d AVRCP test cases in the official list." % (
             tc.get(cr.FAIL, 0), tc.get(cr.NA, 0), tc.get(cr.NOT_RUN, 0), len(tcs))},
        {"kicker": "Slowest answer vs its limit", "metric": ("%.0f%% of limit" % (worst[0] * 100)) if worst else "not measured",
         "level": ("fail" if worst[0] > 1 else "pass") if worst else "",
         "support": ("%s: %.0f ms against %s %d ms (spec section 6.2)." % (worst[2], worst[3], worst[1], TIMERS[worst[1]][0]))
         if worst else "No timed answer was recorded."},
        {"kicker": "Coverage of the official list", "metric": "%d of %d" % (cov["full"] + cov["partial"], len(tcs)),
         "support": "%d fully and %d partly covered by BluForge; the rest are not tested yet (see Coverage)." % (cov["full"], cov["partial"])},
    ]

    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    roles = []
    if prof.get("tg_record"):
        roles.append("Target (receives commands) AVRCP %s, category %s" % (prof.get("tg_version"), ", ".join(str(c) for c in prof.get("tg_categories") or []) or "none"))
    if prof.get("ct_record"):
        roles.append("Controller (sends commands) AVRCP %s, category %s" % (prof.get("ct_version"), ", ".join(str(c) for c in prof.get("ct_categories") or []) or "none"))
    findings.append(("What the device says it supports:", "; ".join(roles) + "." if roles else "no AVRCP role at all."))
    if worst:
        findings.append(("Response times:", "every timed answer was within its specification limit; the slowest used %.0f%% of its limit."
                         % (worst[0] * 100) if worst[0] <= 1 else "at least one answer was slower than the specification allows (see the chart)."))
    for p in procs:
        for n in p.get("notes", []):
            if "no Volume Changed" in n:
                findings.append(("Observation (not graded):", "%s%s. The specification allows this; it only means a phone does not "
                                                             "see the volume change at once." % (n[0].upper(), n[1:])))
    findings.append(("Scope:", "a pre-check against AVRCP v1.6.3 covering %d of the %d official AVRCP test cases; it is not a Bluetooth "
                               "SIG qualification." % (cov["full"] + cov["partial"], len(tcs))))

    # ---- charts
    proc_groups = [{"label": "Checks", "bars": [{"name": v.title() if v != cr.NA else "Not applicable", "color": VERDICT_COLOR[v],
                                                 "value": pc.get(v, 0)} for v in VERDICTS_SHOWN if pc.get(v)]},
                   {"label": "SIG test cases", "bars": [{"name": v.title() if v != cr.NA else "Not applicable", "color": VERDICT_COLOR[v],
                                                         "value": tc.get(v, 0)} for v in VERDICTS_SHOWN if tc.get(v)]}]
    charts = [_bars("Results at a glance", "How many checks and official test cases ended with each result. Only PASS and FAIL judge "
                                           "the device; the other bars are checks that did not apply or were not run.", "", proc_groups)]
    for t, rows in timings.items():
        if not rows:
            continue
        lim, what = TIMERS[t]
        groups = [{"label": _short(label), "bars": [{"name": "measured", "color": "#1f8f73" if ok is not False else "#d45f7b", "value": v}]}
                  for label, v, ok in rows]
        charts.append(_bars("Response time against %s (%d ms)" % (t, lim),
                            "%s must be answered within %s = %d ms (AVRCP v1.6.3 section 6.2). Measured at the tester's radio, so it "
                            "also includes the air time; the dashed line is the limit." % (what[0].upper() + what[1:], t, lim),
                            "ms", groups, {"value": lim, "label": "%s limit %d ms" % (t, lim)}))
    cov_groups = []
    for role, label in (("TG", "Target test cases"), ("CT", "Controller test cases"), (None, "All test cases")):
        rows = [t for t in tcs if role is None or "/%s/" % role in t["id"]]
        cov_groups.append({"label": label, "bars": [{"name": k, "color": COVERAGE_COLOR[k],
                                                     "value": len([t for t in rows if (t.get("coverage") or "none") == k])}
                                                    for k in ("full", "partial", "none")]})
    coverage_chart = _bars("Coverage of the official AVRCP test-case list", "Full: BluForge performs the test case and judges it. "
                           "Partial: only part of it, so a PASS is not a PASS of the whole test case. None: not tested yet.", "test cases", cov_groups)

    # ---- per-check table
    rows = []
    for p in procs:
        rows.append({"group": "%s  -  %s" % (p["title"], p["verdict"])})
        pspec = av.PROCEDURES.get(p["procedure"], {}).get("spec", "")
        if not p.get("checks"):
            rows.append([{"text": p.get("reason") or "no check"}, _cell(VERDICT_STATUS.get(p["verdict"], "info"), p["verdict"]),
                         {"text": ""}, {"text": pspec}, {"text": ", ".join(_tests_for(p["procedure"], None)) or "-"}])
            continue
        for c in p["checks"]:
            timed = any(t in c["name"] for t in TIMERS) and "within" in c["name"].lower()
            nm, spec = _spec_of(c["name"], "AVRCP v1.6.3 section 6.2 (Timers)" if timed else pspec)
            st = {True: ("pass", "PASS"), False: ("fail", "FAIL"), None: ("warn", "UNDECIDED")}[c["ok"]]
            rows.append([{"text": nm}, _cell(st[0], st[1]), {"text": str(c.get("detail") or "")}, {"text": spec},
                         {"text": ", ".join(t.replace("AVRCP/", "") for t in _tests_for(p["procedure"], c.get("signal"))) or "-"}])
    check_table = {"type": "table", "columns": [("Check", 4.2, "l"), ("Result", 1.4, "c"), ("Measured / seen", 3.0, "l"),
                                                ("Spec (AVRCP v1.6.3)", 2.6, "l"), ("SIG test case", 2.4, "l")], "rows": rows, "size": 7.2}

    judged = [t for t in tcs if t["verdict"] not in (cr.NOT_RUN,) or t.get("procedures")]
    tc_rows = [[{"text": t["id"], "bold": True, "mono": True}, _cell(VERDICT_STATUS.get(t["verdict"], "info"), t["verdict"]),
                {"text": t.get("coverage") or "none"}, {"text": t.get("basis", "")}] for t in judged]
    untested = [t for t in tcs if t not in judged]
    reasons = {}
    for t in untested:
        r = (t.get("basis") or "").replace("not supported: ", "")
        reasons.setdefault(r, []).append(t["id"].replace("AVRCP/", ""))
    un_rows = [[{"text": r or "not stated"}, {"text": str(len(ids))}, {"text": ", ".join(ids), "mono": True}] for r, ids in
               sorted(reasons.items(), key=lambda x: -len(x[1]))]

    dut_rows = [("Device", who), ("Target role (receives commands)", "yes, AVRCP %s, features 0x%04x, category %s" % (
        prof.get("tg_version"), prof.get("tg_features") or 0, ", ".join(str(c) for c in prof.get("tg_categories") or [])) if prof.get("tg_record") else "no"),
                ("Controller role (sends commands)", "yes, AVRCP %s, features 0x%04x, category %s" % (
                    prof.get("ct_version"), prof.get("ct_features") or 0, ", ".join(str(c) for c in prof.get("ct_categories") or [])) if prof.get("ct_record") else "no"),
                ("AVCTP version", prof.get("avctp_version") or "not seen"), ("Browsing", "yes" if prof.get("browsing") else "no"),
                ("Events it can report", ", ".join(prof.get("events_supported") or []) or "none listed")]
    prompts = report.get("prompts") or []
    tr = run.get("trace") or {}
    sections = [
        {"title": "Charts", "blocks": charts},
        {"title": "Every check, with its specification section and SIG test case", "blocks": [
            {"type": "para", "text": "Each line is one requirement of the AVRCP v1.6.3 specification, checked on the Bluetooth traffic "
                                     "recorded during the test. The last column names the official SIG test case(s) the check counts "
                                     "towards (prefix AVRCP/ left out)."},
            check_table]},
        {"title": "How to read the results", "blocks": [
            {"type": "table", "columns": [("Result", 1.6, "c"), ("Meaning", 10.0, "l")],
             "rows": [[_cell(VERDICT_STATUS[v], v), {"text": m}] for v, m in LEGEND], "size": 7.6},
            {"type": "para", "text": "Timings are measured at BluForge's own radio, so they include the time on air; the limits in the "
                                     "specification are for the device alone, which makes BluForge's timing checks slightly stricter."}]},
        {"title": "Official SIG test cases checked in this run", "blocks": [
            {"type": "table", "columns": [("SIG test case", 2.6, "l"), ("Result", 1.6, "c"), ("Coverage", 1.2, "l"), ("Why", 7.0, "l")],
             "rows": tc_rows or [["", "", "", "none"]], "size": 7.2}]},
        {"title": "Coverage", "blocks": [
            {"type": "para", "text": "The official list (Bluetooth SIG TCRL, package 105p1) has %d AVRCP test cases. BluForge covers %d "
                                     "fully and %d partly. The others are not tested yet, for these reasons:" % (len(tcs), cov["full"], cov["partial"])},
            coverage_chart,
            {"type": "table", "columns": [("Reason", 5.0, "l"), ("Test cases", 1.2, "r"), ("Which", 6.0, "l")], "rows": un_rows, "size": 7.0}],
         "open": False},
        {"title": "Device under test", "blocks": [{"type": "kv", "rows": dut_rows}]},
        {"title": "Test set-up", "open": False, "blocks": [{"type": "kv", "rows": [
            ("BluForge unit", "%s, Linux %s" % (run.get("host", "?"), run.get("kernel", "?"))),
            ("Test radio", "hci%s" % run.get("hci", "?")), ("Started", started or "not recorded"), ("Finished", str(run.get("finished") or "")),
            ("Person at the device", {"none": "no (checks that need one were not run)", "gui": "yes, answered on the web page",
                                      "tty": "yes, answered on the console"}.get(run.get("operator"), str(run.get("operator")))),
            ("Questions answered", "; ".join("%s -> %s" % (q.get("text", "")[:60], q.get("answer")) for q in prompts) or "none"),
            ("Bluetooth trace", (tr.get("file") or "not recorded") + " (btsnoop, opens in Wireshark)"),
            ("Specification", "AVRCP v1.6.3; test-case list TCRL 105p1; catalogue %s" % tool.get("catalog_version", "?"))]}]},
        {"title": "Important", "open": False, "blocks": [{"type": "para", "text": report.get("disclaimer") or av.DISCLAIMER}]},
    ]
    stamp = run.get("stamp") or started[:10]
    return {"kind": "avrcp-conformance", "title": "AVRCP profile validation report", "subtitle": who, "verdict": verdict,
            "filename": "BluForge_AVRCP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | AVRCP profile validation (pre-check, not a Bluetooth SIG qualification) | %s" % (tool.get("version", "?"), who),
            "facts": facts, "cards": cards, "findings": findings, "sections": sections,
            "plain": _plain(procs, verdict, name or "The device"),
            "font": "century-gothic", "pdf_face": "century-gothic"}
