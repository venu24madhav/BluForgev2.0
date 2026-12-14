#!/usr/bin/env python3
"""Customer report (Candela style, HTML and PDF) of an AVRCP profile validation run.

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "avrcp"))

Returns the same kind of model as report_profiles.py, drawn by report_theme (HTML) and report_render (PDF). The report never
re-grades: every verdict is the one avrcp_conf.py gave when the run ended. On top of it the report adds a summary for a reader
who is not a Bluetooth engineer (overall verdict and a plain-words list), and for each check the
specification section and the SIG test case(s) it feeds, so an engineer can trace every line back to AVRCP v1.6.3.
"""
import re

import avrcp_conf as av
import conf_runner as cr
from report_a2dp import _cell, _safe_name

VERDICT_STATUS = {cr.PASS: "pass", cr.FAIL: "fail", cr.INCONC: "warn", cr.ERROR: "invalid", cr.NA: "na", cr.NOT_RUN: "nm"}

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
    counts = "Official AVRCP test cases: %d passed, %d failed, %d not applicable." % (tc.get(cr.PASS, 0), tc.get(cr.FAIL, 0), tc.get(cr.NA, 0))
    verdict["sub"] = " ".join(x for x in (counts, verdict.get("sub")) if x)

    facts = [("Date", date), ("BluForge", tool.get("version", "?")), ("Test radio", "hci%s" % run.get("hci", "?")),
             ("Duration", "%.0f s" % run["duration_s"] if isinstance(run.get("duration_s"), (int, float)) else "not recorded")]

    # ---- the results: one row per check
    rows, notes = [], []
    for p in procs:
        rows.append({"group": "%s  -  %s" % (p["title"], p["verdict"])})
        pspec = av.PROCEDURES.get(p["procedure"], {}).get("spec", "")
        if not p.get("checks"):
            rows.append([{"text": p.get("reason") or "no check"}, _cell(VERDICT_STATUS.get(p["verdict"], "info"), p["verdict"]),
                         {"text": ""}, {"text": pspec}, {"text": "-"}])
            continue
        for c in p["checks"]:
            timer = next((t for t in TIMERS if t in c["name"] and "within" in c["name"].lower()), None)
            nm, spec = _spec_of(c["name"], "AVRCP v1.6.3 section 6.2" if timer else pspec)
            st = {True: ("pass", "PASS"), False: ("fail", "FAIL"), None: ("warn", "UNDECIDED")}[c["ok"]]
            seen = str(c.get("detail") or "").replace(" (measured at the tester's HCI)", "")
            if timer and _ms(seen) is not None:
                seen = "%s (limit %d ms)" % (seen, TIMERS[timer][0])
            rows.append([{"text": nm}, _cell(st[0], st[1]), {"text": seen}, {"text": spec},
                         {"text": ", ".join(t.replace("AVRCP/", "") for t in _tests_for(p["procedure"], c.get("signal"))) or "-"}])
        for n in p.get("notes", []):
            if "no Volume Changed" in n:
                notes.append("%s%s: allowed by the specification, not graded; a phone just does not see the change at once." % (n[0].upper(), n[1:]))
    results = [{"type": "table", "columns": [("Check", 4.2, "l"), ("Result", 1.4, "c"), ("Measured", 3.0, "l"),
                                             ("Spec (AVRCP v1.6.3)", 2.6, "l"), ("SIG test case", 2.4, "l")], "rows": rows, "size": 7.2}]
    if notes:
        results.append({"type": "para", "text": "Note: " + " ".join(notes)})

    roles = []
    for key, label in (("tg", "Target (receives commands)"), ("ct", "Controller (sends commands)")):
        if prof.get("%s_record" % key):
            roles.append("%s: AVRCP %s, category %s" % (label, prof.get("%s_version" % key),
                                                        ", ".join(str(c) for c in prof.get("%s_categories" % key) or []) or "none"))
    tr = run.get("trace") or {}
    setup = [("Device", who), ("AVRCP roles", "; ".join(roles) or "none"),
             ("Person at the device", {"none": "no, so the checks that need one were not run", "gui": "yes",
                                       "tty": "yes"}.get(run.get("operator"), str(run.get("operator")))),
             ("Tested", "%s, BluForge %s, radio hci%s on %s" % (date, tool.get("version", "?"), run.get("hci", "?"), run.get("host", "?"))),
             ("Bluetooth trace", (tr.get("file") or "not recorded") + " (available on request; opens in Wireshark)")]

    sections = [
        {"title": "Results", "blocks": results},
        {"title": "How to read this report", "blocks": [
            {"type": "table", "columns": [("Result", 1.6, "c"), ("Meaning", 10.0, "l")],
             "rows": [[_cell(VERDICT_STATUS[v], v), {"text": m}] for v, m in LEGEND], "size": 7.6},
            {"type": "para", "text": "Times are measured at BluForge's radio, so they also include the time on air. That makes the "
                                     "timing checks slightly stricter than the specification."},
            {"type": "para", "text": "Scope: a pre-check against AVRCP v1.6.3. It covers %d of the %d AVRCP test cases on the "
                                     "official Bluetooth SIG list (TCRL 105p1). It is not a Bluetooth SIG qualification." % (covered, len(tcs))}]},
        {"title": "Device and test set-up", "blocks": [{"type": "kv", "rows": setup}]},
    ]
    stamp = run.get("stamp") or started[:10]
    return {"kind": "avrcp-conformance", "title": "AVRCP profile validation report", "subtitle": who, "verdict": verdict,
            "filename": "BluForge_AVRCP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | AVRCP profile validation (pre-check, not a Bluetooth SIG qualification) | %s" % (tool.get("version", "?"), who),
            "facts": facts, "sections": sections,
            "plain": _plain(procs, verdict, name or "The device"),
            "font": "century-gothic", "pdf_face": "century-gothic"}
