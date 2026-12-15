#!/usr/bin/env python3
"""Customer report (Candela style, HTML and PDF) of an HFP profile validation run.

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "hfp"))

Same trimmed format as the AVRCP report (report_avrcp_conf.py): no charts, no headline cards. A header with the verdict and
the official test-case counts, "In plain words" (one line per check and the next step), one results table (check, result,
measured value, spec section, SIG test case), a short legend, a one-sentence scope note, and the set-up. The report never
re-grades: every verdict is the one hfp_conf.py gave when the run ended.
"""
import re

import conf_runner as cr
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
            bad.append("%s%s" % (p["title"], (": %s (%s)" % (_spec_of(c["name"], "")[0], c.get("detail"))) if c else ""))
        return {"level": "fail", "label": "FAIL", "detail": "; ".join(bad[:3]) + ".", "sub": sub}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No check could be run on this device.", "sub": sub}
    if by.get(cr.INCONC):
        return {"level": "warn", "label": "INCOMPLETE", "detail": "%d of %d checks passed; not decided: %s." % (
            len(by.get(cr.PASS, [])), len(ran), ", ".join(p["title"] for p in by[cr.INCONC])), "sub": sub}
    return {"level": "pass", "label": "PASS", "detail": "All %d checks that ran passed against %s." % (len(ran), hf.SPEC),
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
    tc = {}
    for t in tcs:
        tc[t["verdict"]] = tc.get(t["verdict"], 0) + 1
    covered = len([t for t in tcs if (t.get("coverage") or "none") != "none"])
    counts = "Official HFP test cases: %d passed, %d failed, %d not applicable." % (
        tc.get(cr.PASS, 0), tc.get(cr.FAIL, 0), tc.get(cr.NA, 0))
    verdict["sub"] = " ".join(x for x in (counts, verdict.get("sub")) if x)

    facts = [("Date", date), ("BluForge", tool.get("version", "?")), ("Test radio", "hci%s" % run.get("hci", "?")),
             ("Duration", "%.0f s" % run["duration_s"] if isinstance(run.get("duration_s"), (int, float)) else "not recorded")]

    rows = []
    for p in procs:
        rows.append({"group": "%s  -  %s" % (p["title"], p["verdict"])})
        pspec = hf.PROCEDURES.get(p["procedure"], {}).get("spec", "").split(", ")[0]
        if not p.get("checks"):
            rows.append([{"text": p.get("reason") or "no check"}, _cell(VERDICT_STATUS.get(p["verdict"], "info"), p["verdict"]),
                         {"text": ""}, {"text": pspec.replace(hf.SPEC + " ", "")}, {"text": "-"}])
            continue
        for c in p["checks"]:
            nm, spec = _spec_of(c["name"], pspec)
            st = {True: ("pass", "PASS"), False: ("fail", "FAIL"), None: ("warn", "UNDECIDED")}[c["ok"]]
            ids = hf.tests_for_check(p["procedure"], c)
            rows.append([{"text": nm}, _cell(st[0], st[1]), {"text": str(c.get("detail") or "")},
                         {"text": spec.replace(hf.SPEC + " ", "")},
                         {"text": ", ".join(t.replace("HFP/HF/", "") for t in ids) or "-"}])
    results = [{"type": "table", "columns": [("Check", 4.2, "l"), ("Result", 1.4, "c"), ("Measured", 3.0, "l"),
                                             ("Spec (%s)" % hf.SPEC, 2.6, "l"), ("SIG test case", 2.4, "l")],
                "rows": rows, "size": 7.2}]

    tr = run.get("trace") or {}
    feats = prof.get("hf_brsf_names") or prof.get("sdp_feature_names") or []
    setup = [("Device", who),
             ("Hands-Free", "HFP %s, RFCOMM channel %s; features: %s; codecs: %s" % (
                 prof.get("version") or "?", prof.get("channel") or "?", ", ".join(feats) or "none",
                 ", ".join(prof.get("codecs") or []) or "CVSD only")),
             ("Person at the device", {"none": "no, so the checks that need one were not run", "gui": "yes",
                                       "tty": "yes"}.get(run.get("operator"), str(run.get("operator")))),
             ("Tested", "%s, BluForge %s as the phone (Audio Gateway), radio hci%s on %s" % (
                 date, tool.get("version", "?"), run.get("hci", "?"), run.get("host", "?"))),
             ("Bluetooth trace", (tr.get("file") or "not recorded") + " (available on request; opens in Wireshark)")]
    sections = [
        {"title": "Results", "blocks": results},
        {"title": "How to read this report", "blocks": [
            {"type": "table", "columns": [("Result", 1.6, "c"), ("Meaning", 10.0, "l")],
             "rows": [[_cell(VERDICT_STATUS[v], v), {"text": m}] for v, m in LEGEND], "size": 7.6},
            {"type": "para", "text": "HFP sets no time limits for these steps; times are shown for information and are "
                                     "measured at BluForge's radio."},
            {"type": "para", "text": "Scope: a pre-check against %s. It covers %d of the %d HFP Hands-Free test cases on the "
                                     "official Bluetooth SIG list (TCRL 105p1). It is not a Bluetooth SIG qualification."
                                     % (hf.SPEC, covered, len(tcs))}]},
        {"title": "Device and test set-up", "blocks": [{"type": "kv", "rows": setup}]},
    ]
    stamp = run.get("stamp") or started[:10]
    return {"kind": "hfp-conformance", "title": "HFP profile validation report", "subtitle": who, "verdict": verdict,
            "filename": "BluForge_HFP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | HFP profile validation (pre-check, not a Bluetooth SIG qualification) | %s" % (
                tool.get("version", "?"), who),
            "facts": facts, "sections": sections,
            "plain": _plain(procs, verdict, name or "The device"),
            "font": "century-gothic", "pdf_face": "century-gothic"}
