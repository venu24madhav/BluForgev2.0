#!/usr/bin/env python3
"""The one customer report of A2DP: the streaming performance of a test series (report_a2dp_series.py) and the profile checks
against the specification (report_a2dp_conf.py) of the same device in one document.

    model = build(series_json_bytes, checks)       # checks = report.json of the profile checks as a dict; either part may be None

Nothing is worked out here: both parts are built, and judged, by their own modules, and this one puts them together. A failure in
either part makes the whole report FAIL, and a part that was not run is named as not covered.
"""
import datetime

import report_a2dp_conf as C
import report_a2dp_series as S
from report_a2dp import _cell

REPORT_TITLE = S.REPORT_TITLE
PERF, CHECKS = "Streaming performance", "Profile checks"
NOT_RUN = {PERF: "The streaming performance was not measured. It is not covered by this result.",
           CHECKS: "The profile checks against the specification were not run. They are not covered by this result."}


def _verdict(parts):
    """parts: [(name, model or None)]"""
    have = [(n, m["verdict"]) for n, m in parts if m]
    levels = [v["level"] for _n, v in have]
    if "fail" in levels:
        level, label = "fail", "FAIL"
    elif "invalid" in levels:
        level, label = "invalid", "RESULT NOT VALID"
    elif "warn" in levels:
        level, label = "warn", have[0][1]["label"] if len(have) == 1 else "INCOMPLETE"
    else:
        level, label = "pass", "PASS"
    dot = lambda t: t.rstrip(". ") + "." if t else ""  # noqa: E731
    cap = lambda t: t[:1].upper() + t[1:]  # noqa: E731
    return {"level": level, "label": label,
            "detail": " ".join("%s: %s. %s" % (n, v["label"], dot(cap(v["detail"]))) for n, v in have),
            "sub": " ".join([dot(cap(v["sub"])) for _n, v in have if v.get("sub")] + [NOT_RUN[n] for n, m in parts if not m])}


def _observations(s, c):
    a, b = (s["plain"]["checks"] if s else []), (c["plain"]["checks"] if c else [])
    out = [x for x in a + b if x[0] == "fail"] + [x for x in a if x[0] != "fail"] + [x for x in b if x[0] == "warn"]
    passed = [r[0]["text"] for r in _rows(c, "Functions") if r[3].get("status") == "pass"] if c else []
    if passed:
        out.append(("pass", "Profile checks passed: %s." % "; ".join(passed)))
    return out + [x for x in b if x[0] == "na"] + [("na", NOT_RUN[n]) for n, m in ((PERF, s), (CHECKS, c)) if not m]


def _section(m, title):
    return next((x for x in m["sections"] if x["title"] == title), None) if m else None


def _rows(m, title):
    return _section(m, title)["blocks"][-1]["rows"]


def _both(title, s, c, s_title=None):
    """One section with the blocks of both parts, each under its own name."""
    blocks = []
    for name, sec in ((PERF, _section(s, s_title or title)), (CHECKS, _section(c, title))):
        if sec:
            blocks += [{"type": "para", "style": "label", "text": name}] + sec["blocks"]
    return {"title": title, "blocks": blocks}


def _time(x):
    try:
        t = datetime.datetime.fromisoformat(str(x))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _together(s, checks):
    """Condition row: were both parts measured at about the same time, on the same radio?"""
    sm, run = s["_summary"], checks.get("run") or {}
    a0, a1, b0, b1 = (_time(x) for x in (sm.get("started_at"), sm.get("finished_at"), run.get("started"), run.get("finished")))
    if a0 and a1 and b0 and b1:
        gap, order = ((b0 - a1), "after the streaming runs") if b0 >= a0 else ((a0 - b1), "before the streaming runs")
        mins = max(0.0, gap.total_seconds()) / 60.0
        when = "The profile checks were made %s %s" % ("%.0f h" % (mins / 60) if mins >= 90 else "%.0f min" % mins if mins >= 1 else "less than 1 min", order)
    else:
        mins, when = None, "The time between the two parts is not known"
    same = (sm.get("host"), sm.get("hci")) == (run.get("host"), run.get("hci"))
    return [{"text": "Both parts of the test", "bold": True}, {"text": "%s, %s." % (when, "on the same test unit and radio" if same else
                                                                                 "on a different test unit or radio")},
            _cell("pass" if same and mins is not None and mins <= 60 else "warn")]


def _conditions(s, c, checks):
    if not (s and c):
        return _section(s or c, "Test conditions")
    a, b = _section(s, "Test conditions"), _section(c, "Test conditions")
    rows = [_together(s, checks)] + a["blocks"][-1]["rows"]
    for r in b["blocks"][-1]["rows"]:
        if r[0]["text"] not in ("Number of runs", "Test distance recorded"):
            rows.append([{"text": r[0]["text"] + " (profile checks)", "bold": True}] + r[1:])
    return {"title": a["title"], "blocks": a["blocks"][:-1] + [dict(a["blocks"][-1], rows=rows)]}


def _sections(s, c, checks):
    out = []
    if s:
        i = [x["title"] for x in s["sections"]].index("Stability")
        out += s["sections"][:i + 1]
    else:
        out.append({"title": PERF, "blocks": [{"type": "para", "text": NOT_RUN[PERF]}]})
    if c:
        out += [x for x in (_section(c, "Response to stream commands"), _section(c, "Functions")) if x]
    else:
        out.append({"title": "Functions", "blocks": [{"type": "para", "text": NOT_RUN[CHECKS]}]})
    out.append(_both("Test set-up", s, c))
    if s:
        k = _section(s, "Performance KPIs (median of runs)")
        text = k["blocks"][0]["text"].replace("in the separate Conformance report", "in the sections Functions and SIG test cases of this report")
        out += [{"title": k["title"], "blocks": [dict(k["blocks"][0], text=text)] + k["blocks"][1:]}, _section(s, "Per-run results")]
    if c:
        out += [_section(c, x) for x in ("Detailed checks", "SIG test cases", "Capabilities reported by the DUT")]
    out.append(_conditions(s, c, checks))
    if s:
        out.append(_section(s, "Data integrity checks"))
    scope = [r for r in (list(S.NOT_MEASURED) if s else []) + (C.OUTSIDE if c else []) if not (s and r[0] in ("Streaming performance", "Audio delay and sound quality"))]
    out.append({"title": "Outside the scope of this test", "blocks": [dict(_section(s or c, "Outside the scope of this test")["blocks"][0], rows=scope)]})
    if c:
        out.append(_section(c, "How to read this report"))
    return out + [_both("Measurement method", s, c), _both("Traceability", s, c)]


def build(series=None, checks=None, now=None, source_name=None):
    s = S.build(series, now=now, source_name=source_name) if series is not None else None
    c = C.build(checks) if checks is not None else None
    if not (s or c):
        raise S.ReportError("no A2DP result to report")
    verdict = _verdict(((PERF, s), (CHECKS, c)))
    main = s or c
    sf, cf = dict(s["facts"]) if s else {}, dict(c["facts"]) if c else {}
    codecs = ["%s (streaming)" % sf["Codec"]] if s else []
    codecs += ["%s (profile checks)" % cf["Codec"]] if c else []
    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    if s:
        findings += s["findings"][1:]
    if c:
        findings += c["findings"][1:]
    cards = s["cards"][:3] if s else [{"kicker": "Test runs completed", "metric": "not run", "support": NOT_RUN[PERF]}]
    cards = cards + ([c["cards"][0]] if s and c else c["cards"][:3] if c else [{"kicker": "Functions passed", "metric": "not run", "support": NOT_RUN[CHECKS]}])
    if s and c:
        cards[-1] = dict(cards[-1], support="Profile checks against the specification. " + cards[-1]["support"])
    return dict({k: v for k, v in main.items() if k not in ("font", "pdf_face")},
                kind="a2dp-report", title=REPORT_TITLE, verdict=verdict, findings=findings, cards=cards,
                plain={"headline": verdict["label"], "checks": _observations(s, c), "advice": ""},
                filename=main["filename"].replace("_A2DP_validation_", "_A2DP_"), footer=main["footer"].replace(C.REPORT_TITLE, REPORT_TITLE),
                facts=[("Streaming runs", sf.get("Runs", "not run")), ("Functions", cf.get("Functions", "not run")), ("Codec", ", ".join(codecs))]
                + ([("Firmware", sf["Firmware"])] if s else []) + [("Started", dict(main["facts"])["Started"])],
                sections=_sections(s, c, checks))
