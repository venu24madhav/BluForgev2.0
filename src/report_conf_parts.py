#!/usr/bin/env python3
"""Parts shared by the AVRCP and the A2DP profile validation reports (report_avrcp_conf.py, report_a2dp_conf.py), so both follow the
style of the A2DP performance report: key observations, headline cards, key findings, charts, functions, test set-up, detailed
checks, conditions, scope, method and traceability. Nothing here grades: every verdict is the one stored when the run ended.
"""
import re

import conf_runner as cr
import report_theme
from report_a2dp import _cell

STATUS = {cr.PASS: "pass", cr.FAIL: "fail", cr.INCONC: "warn", cr.ERROR: "invalid", cr.NA: "na", cr.NOT_RUN: "nm"}
LABEL = {cr.INCONC: "NOT DECIDED", cr.ERROR: "TEST PROBLEM", cr.NA: "NOT APPLICABLE", cr.NOT_RUN: "NOT RUN"}
ORDER = {cr.FAIL: 0, cr.ERROR: 1, cr.INCONC: 2, cr.PASS: 3}
MEANING = [
    (cr.PASS, "The DUT did what the check requires."),
    (cr.FAIL, "The DUT did not do what the check requires. The detail shows what was seen."),
    (cr.INCONC, "BluForge could not decide, for example because an expected message was not seen. Not a failure of the DUT; repeat the test."),
    (cr.ERROR, "The check could not be carried out. It says nothing about the DUT; repeat the test."),
    (cr.NA, "The DUT does not claim the role or feature that the check is about. Not a failure."),
    (cr.NOT_RUN, "Not selected, or it needs a person at the DUT. Not a failure."),
]


def chip(verdict):
    return _cell(STATUS.get(verdict, "info"), LABEL.get(verdict, verdict))


def own_words(text):
    """The check list speaks of "the tester"; for the reader of a report that is BluForge."""
    text = re.sub(r"\b(?:[Tt]he )?[Tt]ester('s)?\b", lambda m: "BluForge" + (m.group(1) or ""), str(text if text is not None else ""))
    return re.sub(r"\boperator answered\b", "answer of the person at the DUT", text)


def not_completed(procs, name):
    """What to say first when BluForge itself could not carry out part of the run, so nobody takes it for the device's doing."""
    bad = [p for p in procs if p.get("verdict") == "ERROR"]
    if not bad:
        return []
    why = own_words(re.sub(r"^tester problem:\s*", "", str(bad[0].get("reason") or "")))
    return [re.sub(r"\bDUT\b", "device", "BluForge could not complete %d step(s) of this test: %s%s. The results are incomplete, so please repeat the test." % (
        len(bad), ", ".join(name(p) for p in bad[:4]) + (" and more" if len(bad) > 4 else ""), " (%s)" % why if why else ""))]


def finding(name, detail):
    """A check of the device that did not give the expected result, for the reader of a report."""
    text = 'Expected: "%s". Seen: %s.' % (own_words(name), own_words(detail) if detail else "something else")
    return re.sub(r"\bDUT\b", "device", text).replace("BlueZ", "BluForge")


def sentence(text):
    text = own_words(text).strip()
    return text[:1].upper() + text[1:]


def utc(x):
    s = str(x or "")
    return s[:19].replace("T", " ") + " UTC" if re.match(r"\d{4}-\d\d-\d\dT", s) else (s or "Not recorded")


def supported(x):
    return "Not recorded" if x is None else "Supported" if x is True else "Not supported" if x is False else str(x)


def assessed(procs):
    return [p for p in procs if p["verdict"] not in (cr.NOT_RUN, cr.NA)]


def why(p, split=lambda name: name):
    """The reason for a result that is not a pass, in one line."""
    c = next((c for c in p.get("checks") or [] if c["ok"] is (False if p["verdict"] == cr.FAIL else None)), None)
    if c:
        return own_words("%s: %s" % (split(c["name"]), c.get("detail") or "no detail recorded"))
    return own_words(p.get("reason") or "no detail recorded").rstrip(".")


def verdict(procs, name_of, split, passed_text):
    by = {}
    for p in procs:
        by.setdefault(p["verdict"], []).append(p)
    ran, skipped = assessed(procs), by.get(cr.NOT_RUN, [])
    sub = ("%d function%s not run (user action at the DUT required, or not selected). They are not covered by this result." % (
        len(skipped), " was" if len(skipped) == 1 else "s were")) if skipped else ""
    failed = "; ".join("%s: %s" % (name_of(p), why(p, split)) for p in by.get(cr.FAIL, [])[:3])
    more = len(by.get(cr.FAIL, [])) - 3
    if more > 0:
        failed += "; and %d more" % more
    undecided = ", ".join(name_of(p) for p in by.get(cr.INCONC, []))
    if by.get(cr.ERROR):
        return {"level": "invalid", "label": "RESULT NOT VALID", "sub": sub,
                "detail": "The test could not be completed. %s. Repeat the test.%s" % (
                    "; ".join("%s: %s" % (name_of(p), why(p, split)) for p in by[cr.ERROR]),
                    " Failed in the part that was completed: %s." % failed if failed else "")}
    if failed:
        return {"level": "fail", "label": "FAIL", "sub": sub,
                "detail": failed + "." + (" No decision for: %s." % undecided if undecided else "")}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No check could be run on this DUT.", "sub": sub}
    if undecided:
        return {"level": "warn", "label": "INCOMPLETE", "sub": sub,
                "detail": "%d of %d functions passed; no decision for: %s." % (len(by.get(cr.PASS, [])), len(ran), undecided)}
    return {"level": "pass", "label": "PASS", "detail": passed_text % len(ran), "sub": sub}


def observations(procs, functions, split):
    """Failures first, then what worked, then what was not assessed."""
    out = []
    name_of = lambda p: functions.get(p["procedure"], (p["title"],))[0]  # noqa: E731
    for p in sorted((p for p in procs if p["verdict"] in ORDER), key=lambda p: ORDER[p["verdict"]]):
        if p["verdict"] == cr.PASS:
            out.append(("pass", functions.get(p["procedure"], (p["title"], "%s: passed." % p["title"]))[1]))
        else:
            word = {cr.FAIL: "failed", cr.INCONC: "no decision", cr.ERROR: "could not be tested"}[p["verdict"]]
            out.append(("fail" if p["verdict"] == cr.FAIL else "warn", "%s: %s (%s)." % (name_of(p), word, why(p, split))))
    for v, label in ((cr.NOT_RUN, "Not tested in this run"), (cr.NA, "Not applicable to this DUT")):
        names = [name_of(p) for p in procs if p["verdict"] == v]
        if names:
            out.append(("na", "%s: %s." % (label, "; ".join(names))))
    return out


def tc_counts(tcs):
    """What the SIG test case list says, with nothing left out of the total."""
    n = lambda v: len([t for t in tcs if t["verdict"] == v])  # noqa: E731
    part = len([t for t in tcs if t["verdict"] == cr.PASS and (t.get("coverage") == "partial" or t.get("partial"))])
    rest = len(tcs) - n(cr.PASS) - n(cr.FAIL) - n(cr.NA)
    return {"total": len(tcs), "passed": n(cr.PASS), "part": part, "failed": n(cr.FAIL), "na": n(cr.NA), "rest": rest,
            "covered": len([t for t in tcs if (t.get("coverage") or "none") != "none"]),
            "text": "Of the %d SIG test cases: %d passed%s, %d failed, %d not applicable, %d not decided or not run." % (
                len(tcs), n(cr.PASS), " (%d of them checked only in part)" % part if part else "", n(cr.FAIL), n(cr.NA), rest)}


def functions_card(procs):
    ran = assessed(procs)
    ok = [p for p in ran if p["verdict"] == cr.PASS]
    lv = "fail" if any(p["verdict"] == cr.FAIL for p in ran) else "pass" if ran and len(ok) == len(ran) else "warn"
    return {"kicker": "Functions passed", "metric": "%d of %d" % (len(ok), len(ran)) if ran else "not run", "level": lv,
            "support": "Functions assessed in this run. Not run or not applicable: %d." % (len(procs) - len(ran))}


def tc_card(c):
    return {"kicker": "SIG test cases passed", "metric": "%d of %d" % (c["passed"], c["total"]),
            "support": "%d failed, %d not applicable, %d not decided or not run.%s" % (
                c["failed"], c["na"], c["rest"], " %d of the passed ones were checked only in part." % c["part"] if c["part"] else "")}


def functions_table(procs, tcs, functions, split, short_id):
    rows = []
    for p in procs:
        name, ok_text = functions.get(p["procedure"], (p["title"], "%s: passed." % p["title"]))
        cs = p.get("checks") or []
        v = p["verdict"]
        text = ok_text if v == cr.PASS else own_words(p.get("reason") or "Not run.") if v in (cr.NA, cr.NOT_RUN) else why(p, split)
        ids = [short_id(t["id"]) for t in tcs if p["procedure"] in (t.get("procedures") or []) and t["verdict"] in (cr.PASS, cr.FAIL, cr.INCONC)]
        rows.append([{"text": name, "bold": True}, {"text": sentence(text)},
                     {"text": "%d of %d" % (sum(c["ok"] is True for c in cs), len(cs)) if cs else "-"}, chip(v), {"text": ", ".join(ids) or "-"}])
    return {"type": "table", "columns": [("Function", 3.2, "l"), ("Observation", 5.0, "l"), ("Checks passed", 1.4, "c"), ("Status", 2.0, "c"),
                                         ("SIG test cases", 4.0, "l")], "rows": rows, "size": 7.4}


def meaning_table():
    return {"type": "table", "columns": [("Status", 2.0, "c"), ("Meaning", 10.0, "l")], "rows": [[chip(v), {"text": m}] for v, m in MEANING], "size": 7.6}


def tc_section(tcs, c, short_id):
    """Every SIG test case with a result; the ones without are counted here and listed in testcases.csv."""
    rows = [[{"text": short_id(t["id"])}, chip(t["verdict"]),
             {"text": "In part" if t.get("coverage") == "partial" or t.get("partial") else "Yes"}, {"text": own_words(t.get("basis") or "")}]
            for t in tcs if t["verdict"] in (cr.PASS, cr.FAIL, cr.INCONC, cr.ERROR)]
    blocks = [{"type": "para", "text": c["text"] + " This table lists the ones with a result. \"In part\" means that BluForge checks only a part of "
                                                   "the test case, so a pass is not a pass of the whole test case. All test cases are in testcases.csv."}]
    if rows:
        blocks.append({"type": "table", "columns": [("Test case", 3.4, "l"), ("Status", 2.0, "c"), ("Checked completely", 1.8, "c"), ("Based on", 6.0, "l")],
                       "rows": rows, "size": 7.4})
    return {"title": "SIG test cases", "blocks": blocks}


def setup_rows(run, who, ver, role, extra=()):
    d = run.get("duration_s")
    return [("Device under test (DUT)", who), *extra, *report_theme.device_rows(run),
            ("Test radio", "hci%s, acting as the phone (%s)" % (run.get("hci", "?"), role)),
            ("Test system", "%s, BluForge %s" % (run.get("host") or "not recorded", ver)),
            ("Duration", "%.0f s" % d if isinstance(d, (int, float)) else "Not recorded"),
            ("Started", utc(run.get("started"))), ("Finished", utc(run.get("finished")))]


def conditions(run):
    person, tr = run.get("operator") in ("gui", "tty"), run.get("trace") or {}
    notes = "; ".join(str(x) for x in tr.get("notes") or [])
    rows = [[{"text": "Number of runs", "bold": True}, {"text": "One run. Repeat the test before comparing two devices or firmware versions."}, _cell("info")],
            [{"text": "Test distance recorded", "bold": True}, {"text": "No. Results obtained at different distances are not comparable."}, _cell("warn")],
            [{"text": "Signal strength", "bold": True}, {"text": "Not measured in this test."}, _cell("nm")],
            [{"text": "User action available", "bold": True}, {"text": "Yes" if person else "No. Functions operated on the DUT were not tested."},
             _cell("pass" if person else "info")],
            [{"text": "Bluetooth trace", "bold": True}, {"text": ("Recorded, but incomplete: %s." % notes if notes else "Recorded for the complete test.")
                                                         if tr.get("file") else "Not recorded.%s" % (" %s." % notes if notes else "")},
             _cell("pass" if tr.get("file") and not notes else "warn")]]
    return {"title": "Test conditions", "blocks": [
        {"type": "para", "text": "Test conditions do not grade the DUT. They indicate whether the result can be compared with another device or "
                                 "firmware version."},
        {"type": "table", "columns": [("Condition", 3.2, "l"), ("Detail", 9.2, "l"), ("Status", 1.8, "c")], "rows": rows, "size": 7.6}]}


def scope(items):
    return {"title": "Outside the scope of this test", "blocks": [
        {"type": "table", "columns": [("Item", 3.2, "l"), ("Reason", 11.0, "l")], "rows": items, "size": 7.6}]}


def traceability(run):
    tr = run.get("trace") or {}
    return {"title": "Traceability", "blocks": [{"type": "kv", "rows": [
        ("Result files", "report.json, testcases.csv" + (", " + tr["file"] if tr.get("file") else "")),
        ("Test identifier", run.get("stamp") or str(run.get("started") or "")[:10] or "Not recorded")]}]}


def bars(title, desc, unit, groups, limit=None):
    return {"type": "bars", "spec": {"title": title, "desc": desc, "unit": unit, "decimals": 0, "groups": groups,
                                     **({"limit": limit} if limit else {})}}
