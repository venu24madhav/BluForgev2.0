#!/usr/bin/env python3
"""Customer report (Candela style, HTML and PDF) of an HFP profile validation run.

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "hfp"))

Built like a real-world profile test report: no charts, no headline cards. In this order:
  1. header with the overall verdict;
  2. what the device supports, in plain words (from its SDP record, AT+BRSF and AT+BAC);
  3. the KPI table: KPI, measured, target, where the target comes from (an HFP v1.10 section, or an industry target where
     the specification sets no number - always said so), result;
  4. the use cases (call, HD voice call, volume, hang up ...) as OK / PROBLEM / NOT CHECKED;
  5. a short legend and the scope note;
  6. appendix: one line per procedure with the official SIG test cases it covers, then the set-up.
The report never re-grades: the verdicts are the ones hfp_conf.py gave when the run ended.
"""
import re

import conf_runner as cr
import report_theme
import hfp_conf as hf
from report_a2dp import _cell, _safe_name
from report_avrcp_conf import LEGEND, VERDICT_STATUS

PLAIN = {
    "sdp_record": "The device describes its hands-free features correctly",
    "slc_tester": "It sets up the hands-free connection with the phone correctly",
    "audio_cvsd": "Phone-call audio works in normal quality (CVSD)",
    "audio_msbc": "Phone-call audio works in HD voice quality (mSBC)",
    "audio_lc3swb": "Phone-call audio link works in super wide band quality (LC3-SWB)",
    "volume": "The phone and the device keep the call volume in step",
    "indicators": "It accepts network, signal and battery updates from the phone",
    "call_by_ag": "It follows calls handled on the phone (rejected, answered, ended)",
    "incoming_answer": "A call can be answered and ended on the device",
    "incoming_reject": "A call can be rejected on the device",
    "outgoing_redial": "The device can redial the last number",
    "slc_release_tester": "It handles the phone closing the hands-free connection",
    "slc_dut_connect": "It can open the hands-free connection by itself",
    "slc_dut_release": "It can close the hands-free connection by itself",
    "at_syntax": "The commands it sends to the phone are correctly formatted",
}


def _spec_of(name, fallback):
    """('AT+BAC sent', 'HFP v1.10 section 4.2.1.2') from 'AT+BAC sent (both sides ..., HFP v1.10 section 4.2.1.2)'."""
    m = re.search(r"\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$", name)
    if m:
        inner = m.group(1)
        i = inner.find(hf.SPEC)
        if i >= 0:
            rest = inner[:i].rstrip(", ")
            return name[:m.start()] + (" (%s)" % rest if rest else ""), inner[i:]
    return name, fallback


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
                "detail": "The test equipment had a problem in: %s. Run the test again." % ", ".join(p["title"] for p in by[cr.ERROR]),
                "sub": sub}
    if by.get(cr.FAIL):
        bad = []
        for p in by[cr.FAIL]:
            c = next((c for c in p.get("checks", []) if c["ok"] is False), None)
            if c:
                nm, sp = _spec_of(c["name"], hf.PROCEDURES.get(p["procedure"], {}).get("spec", "").split(", ")[0])
                bad.append("%s: %s (%s; %s)" % (p["title"], nm, c.get("detail"), sp))
            else:
                bad.append(p["title"])
        return {"level": "fail", "label": "FAIL", "detail": "; ".join(bad[:3]) + ".", "sub": sub}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No check could be run on this device.", "sub": sub}
    if by.get(cr.INCONC):
        return {"level": "warn", "label": "INCOMPLETE", "detail": "%d of %d checks passed; not decided: %s." % (
            len(by.get(cr.PASS, [])), len(ran), ", ".join(p["title"] for p in by[cr.INCONC])), "sub": sub}
    return {"level": "pass", "label": "PASS", "detail": "The device meets %s in every test that ran (%d test procedures)." % (hf.SPEC, len(ran)),
            "sub": sub}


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
    head = {"pass": "%s works correctly as a Bluetooth hands-free device in every check that ran." % name,
            "fail": "%s does not meet the HFP specification in at least one check." % name,
            "warn": "Some checks on %s could not be decided." % name,
            "invalid": "This test result cannot be trusted, so it says nothing about the device."}[lv]
    advice = {"pass": "Nothing to fix. To complete the picture, run the checks marked NOT CHECKED with a person at the device.",
              "fail": "Send this report to the device maker: each PROBLEM names the specification section that is not met.",
              "warn": "Run the test again; if it stays undecided, send this report with its Bluetooth trace to the device maker.",
              "invalid": "Run the test again."}[lv]
    return {"headline": head, "checks": checks, "advice": advice}


USE_CASES = [   # (procedure, use case in plain words) in the order a customer thinks about a headset
    ("slc_tester", "Connects to the phone as a hands-free device"),
    ("call_by_ag", "Incoming call answered, rejected and ended on the phone"),
    ("incoming_answer", "Incoming call answered and ended on the device"),
    ("incoming_reject", "Incoming call rejected on the device"),
    ("outgoing_redial", "Last number redial from the device"),
    ("audio_cvsd", "Call audio in normal voice quality (CVSD)"),
    ("audio_msbc", "Call audio in HD voice quality (mSBC)"),
    ("audio_lc3swb", "Call audio in super wide band quality (LC3-SWB)"),
    ("volume", "Call volume kept in step with the phone"),
    ("indicators", "Shows the phone's network, signal and battery status"),
    ("slc_release_tester", "Disconnects cleanly when the phone ends the connection"),
    ("slc_dut_connect", "Reconnects to the phone by itself"),
    ("slc_dut_release", "Disconnects by itself"),
]
KPI_STATUS = {cr.PASS: "pass", cr.FAIL: "fail", hf.BELOW: "warn", hf.NOT_CHECKED: "nm", cr.NA: "na", cr.ERROR: "invalid",
              cr.INCONC: "warn", cr.NOT_RUN: "nm"}
KPI_LEGEND = [
    (cr.PASS, "pass", "Meets the target."),
    (cr.FAIL, "fail", "Breaks a rule of the HFP specification (the section is named in the Target from column)."),
    (hf.BELOW, "warn", "Works, but misses an industry target. Not a specification failure; users may notice it."),
    (hf.NOT_CHECKED, "nm", "Not measured in this test (for example it needs a person at the device). Not a failure."),
    (cr.NA, "na", "Does not apply: the device does not support that feature. Not a failure."),
]


def _yes(b):
    return "yes" if b else "no"


def _profile_rows(prof):
    feats = set(prof.get("hf_brsf_names") or prof.get("sdp_feature_names") or [])
    codecs = prof.get("codecs") or (["CVSD"] if prof.get("hf_record") else [])
    voice = ["normal (CVSD)"] + (["HD voice (mSBC)"] if "mSBC" in codecs or "wide band speech" in feats else []) + (
        ["super wide band (LC3-SWB)"] if "LC3-SWB" in codecs else [])
    rows = [("Hands-Free Profile", "version %s" % prof["version"] if prof.get("version") else
             ("not supported" if prof.get("hf_record") is False else "not read")),
            ("Call voice quality", ", ".join(voice) if prof.get("hf_record") else "-"),
            ("Three-way calling (hold, swap calls)", _yes("three-way calling" in feats)),
            ("Caller ID shown", _yes("caller ID" in feats)),
            ("Echo cancelling / noise reduction", _yes("EC/NR" in feats)),
            ("Voice assistant (voice recognition)", _yes("voice recognition" in feats)),
            ("Volume control from the phone", _yes("remote volume" in feats)),
            ("Battery level to the phone (HF indicators)", _yes(bool(prof.get("hf_indicators")) or "HF indicators" in feats)),
            ("Enhanced call status / call control", _yes(bool(feats & {"enhanced call status", "enhanced call control"})))]
    return rows


def _kpi_summary(kpis):
    measured = [k for k in kpis if k["verdict"] in (cr.PASS, cr.FAIL, hf.BELOW)]
    met = [k for k in measured if k["verdict"] == cr.PASS]
    below = [k for k in measured if k["verdict"] == hf.BELOW]
    txt = "%d of %d measured KPIs meet their target" % (len(met), len(measured))
    if below:
        txt += "; below target: %s" % ", ".join("%s (%s)" % (k["kpi"], k["area"]) for k in below[:3])
    return txt + "."


def build(report):
    run, prof = report.get("run") or {}, report.get("dut_profile") or {}
    procs = report.get("procedures") or []
    by = {p["procedure"]: p for p in procs}
    tcs = report.get("testcases") or []
    kp = report.get("kpis")
    if kp is None:                                   # a report.json written before the KPIs existed
        kp = hf.kpis(by, prof)
    tool = report.get("tool") or {}
    name, addr = prof.get("name") or "", prof.get("addr") or run.get("addr") or "unknown address"
    who = "%s (%s)" % (name, addr) if name else addr
    started = str(run.get("started") or "")
    date = started[:16].replace("T", " ") + " UTC" if started else "not recorded"
    verdict = _verdict(procs)
    if verdict["level"] in ("pass", "fail"):
        verdict["sub"] = " ".join(x for x in (_kpi_summary(kp), verdict.get("sub")) if x)
    covered = len([t for t in tcs if (t.get("coverage") or "none") != "none"])
    facts = [("Date", date), ("BluForge", tool.get("version", "?")), ("Address", addr),
             ("Duration", "%.0f s" % run["duration_s"] if isinstance(run.get("duration_s"), (int, float)) else "not recorded")]

    # 3. KPIs
    rows, area = [], None
    for k in kp:
        if k["area"] != area:
            area = k["area"]
            rows.append({"group": area})
        src = k["source"] if k["basis"] == "spec" else "Industry target (HFP sets no number)"
        rows.append([{"text": k["kpi"]}, {"text": k["measured"]}, {"text": k["target"]}, {"text": src},
                     _cell(KPI_STATUS.get(k["verdict"], "info"), k["verdict"])])
    kpi_blocks = [{"type": "table", "columns": [("KPI", 3.6, "l"), ("Measured", 3.6, "l"), ("Target", 2.4, "l"),
                                                ("Target from", 2.2, "l"), ("Result", 1.6, "c")],
                   "rows": rows, "size": 7.6},
                  {"type": "para", "text": "Times are measured at BluForge's radio, which acts as the phone. A target marked "
                                           "%s comes from the HFP v1.10 specification; an industry target is a figure "
                                           "BluForge applies where the specification sets none, and missing it is not a "
                                           "specification failure." % hf.SPEC}]

    if any(k["verdict"] == hf.BELOW for k in kp):
        kpi_blocks.append({"type": "para", "text": "A KPI below target can also come from the test set-up (distance, other "
                                                   "2.4 GHz traffic in the room). Before treating it as a device problem, "
                                                   "repeat the test with the device about 1 m from the test radio, ideally "
                                                   "in a shielded box."})

    # 4. use cases
    uc = []
    for p, text in USE_CASES:
        r = by.get(p)
        if r is None:
            continue
        v = r["verdict"]
        st = {cr.PASS: "pass", cr.FAIL: "fail", cr.INCONC: "warn", cr.ERROR: "warn"}.get(v, "na")
        note = ""
        if v == cr.NOT_RUN:
            note = "not checked: %s" % (r.get("reason") or "not run")
        elif v == cr.NA:
            note = "does not apply: %s" % (r.get("reason") or "not supported")
        elif v == cr.FAIL:
            c = next((c for c in r.get("checks", []) if c["ok"] is False), None)
            note = (_spec_of(c["name"], "")[0] + ": " + str(c.get("detail"))) if c else (r.get("reason") or "")
        elif v in (cr.INCONC, cr.ERROR):
            note = r.get("reason") or "not decided; run again"
        label = "DOES NOT APPLY" if v == cr.NA else report_theme.PLAIN_LABEL.get(st, st.upper())
        uc.append([_cell(st, label), {"text": text}, {"text": note}])
    uc_blocks = [{"type": "table", "columns": [("Result", 1.6, "c"), ("Use case", 5.4, "l"), ("Note", 6.4, "l")],
                  "rows": uc, "size": 8.0}]

    # 5. legend and scope
    legend = [{"type": "table", "columns": [("Result", 1.8, "c"), ("Meaning", 10.0, "l")],
               "rows": [[_cell(st, v), {"text": m}] for v, st, m in KPI_LEGEND], "size": 7.6},
              {"type": "para", "text": "Scope: a pre-check against %s. It covers %d of the %d HFP Hands-Free test cases on the "
                                       "official Bluetooth SIG list (TCRL 105p1). It is not a Bluetooth SIG qualification."
                                       % (hf.SPEC, covered, len(tcs))}]

    # 6. appendix: one line per procedure with its SIG test cases
    tc_by = {}
    for t in tcs:
        for p in t.get("procedures") or []:
            tc_by.setdefault(p, []).append(t)
    app = []
    for p in procs:
        ids = [t for t in tc_by.get(p["procedure"], []) if t["verdict"] not in (cr.NOT_RUN,) or p["verdict"] == cr.NOT_RUN]
        tcids = ", ".join("%s %s" % (t["id"].replace("HFP/HF/", ""), {cr.PASS: "pass", cr.FAIL: "FAIL", cr.NA: "n/a",
                                                                     cr.NOT_RUN: "not run", cr.INCONC: "?"}.get(t["verdict"], t["verdict"]))
                          for t in ids) or "-"
        pspec = hf.PROCEDURES.get(p["procedure"], {}).get("spec", "").split(", ")[0].replace(hf.SPEC + " ", "")
        n = len(p.get("checks") or [])
        detail = ("%d of %d checks passed" % (sum(1 for c in p["checks"] if c["ok"]), n)) if n else (p.get("reason") or "")
        app.append([{"text": p["title"]}, _cell(VERDICT_STATUS.get(p["verdict"], "info"), p["verdict"]), {"text": detail},
                    {"text": pspec}, {"text": tcids}])
    appendix = [{"type": "para", "text": "For engineers: each test procedure, its result and the official Bluetooth SIG test "
                                         "cases it covers. Every check with its measured value is in the result file "
                                         "(report.json) and the Bluetooth trace."},
                {"type": "table", "columns": [("Procedure", 3.4, "l"), ("Result", 1.6, "c"), ("Checks", 2.2, "l"),
                                              ("Spec (%s)" % hf.SPEC, 1.8, "l"), ("SIG test cases", 4.4, "l")],
                 "rows": app, "size": 6.8}]

    tr = run.get("trace") or {}
    setup = [("Device", who),
             ("Person at the device", {"none": "no, so the checks that need one were not run", "gui": "yes",
                                       "tty": "yes"}.get(run.get("operator"), str(run.get("operator")))),
             ("Tested", "%s, BluForge %s as the phone (Audio Gateway), radio hci%s on %s" % (
                 date, tool.get("version", "?"), run.get("hci", "?"), run.get("host", "?"))),
             ("Bluetooth trace", (tr.get("file") or "not recorded") + " (available on request; opens in Wireshark)")]
    sections = [
        {"title": "What the device supports", "blocks": [{"type": "kv", "rows": _profile_rows(prof)}]},
        {"title": "Key performance indicators", "blocks": kpi_blocks},
        {"title": "Use cases", "blocks": uc_blocks},
        {"title": "How to read this report", "blocks": legend},
        {"title": "Appendix: test procedures and SIG test cases", "blocks": appendix},
        {"title": "Test set-up", "blocks": [{"type": "kv", "rows": setup}]},
    ]
    stamp = run.get("stamp") or started[:10]
    return {"kind": "hfp-conformance", "title": "HFP profile test report", "subtitle": who, "verdict": verdict,
            "filename": "BluForge_HFP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | HFP profile test (pre-check, not a Bluetooth SIG qualification) | %s" % (
                tool.get("version", "?"), who),
            "facts": facts, "sections": sections,
            "font": "century-gothic", "pdf_face": "century-gothic"}
