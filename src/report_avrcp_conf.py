#!/usr/bin/env python3
"""Customer report (HTML and PDF) of an AVRCP profile validation run, in the style of the A2DP performance report
(report_a2dp_series.py).

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "avrcp"))

The report never re-grades: every verdict is the one avrcp_conf.py gave when the run ended. For each check it names the
specification section and the SIG test case(s) it feeds, so an engineer can trace every line back to AVRCP v1.6.3. The result of
every SIG test case is in testcases.csv.
"""
import re

import avrcp_conf as av
import report_conf_parts as P
from report_a2dp import _cell, _safe_name
from report_theme import BLUE, LIGHT, NAVY

REPORT_TITLE = "AVRCP Remote Control Validation Report"

# the AVRCP timers (spec section 6.2) a check is measured against: name in the check -> (limit ms, chart title, what it covers)
TIMERS = {"TRCP": (100, "Response to remote-control keys", "Time from a key command of the phone until the answer of the DUT."),
          "TMTC": (200, "Response to volume commands", "Time from a volume command of the phone until the answer of the DUT."),
          "TMTP": (1000, "Response to information requests", "Time from a request of the phone (capabilities, notifications) until the first answer of the DUT.")}

# procedure -> (function as the customer knows it, observation when it passed)
FUNCTIONS = {
    "sdp_records": ("Remote-control service description", "The DUT publishes valid AVRCP service records."),
    "control_connect_tester": ("Control connection opened by the phone", "The DUT accepted the remote-control connection."),
    "get_capabilities": ("Supported events", "The DUT reported its supported events correctly."),
    "register_notification": ("Notifications", "The DUT answered the notification requests correctly."),
    "passthrough_tg": ("Remote-control keys received", "The DUT accepted every mandatory remote-control key within the time limit."),
    "absolute_volume": ("Volume set by the phone", "The DUT accepted the volume commands and reported the volume it set."),
    "buttons_ct": ("Buttons on the DUT", "Button presses on the DUT were sent to the phone as valid commands."),
    "control_release_tester": ("Control connection closed by the phone", "The DUT handled the release of the control connection correctly."),
    "protocol_commands": ("Information and invalid commands", "The DUT identified itself and refused the invalid commands."),
    "dut_initiated_connect": ("Control connection opened by the DUT", "The DUT opened the control connection itself."),
    "dut_initiated_release": ("Control connection closed by the DUT", "The DUT closed the control connection itself."),
    "dut_commands": ("Commands sent by the DUT", "The commands sent by the DUT were correctly formatted."),
}
EVENTS = {"NOW_PLAYING_CONTENT": "Now playing", "AVAILABLE_PLAYERS": "Players", "ADDRESSED_PLAYER": "Player", "PLAYBACK_STATUS": "Play status",
          "PLAYBACK_POS": "Position", "PLAYER_APPLICATION_SETTING": "Settings", "TRACK_REACHED_START": "Track start", "TRACK_REACHED_END": "Track end"}
OUTSIDE = [
    ("Effect at the DUT", "The checks read the Bluetooth traffic. Whether the loudness changes, or what a display shows, cannot be observed over the "
                          "Bluetooth link."),
    ("Media browsing, player settings and cover art", "Features of a phone or a media player. BluForge tests headphones and speakers."),
    ("Audio streaming and calls", "Assessed in the A2DP and HFP reports."),
]


def _name(p):
    return FUNCTIONS.get(p["procedure"], (p.get("title") or p["procedure"],))[0]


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


def _plain_name(name):
    return _spec_of(name, "")[0]


def _timer(c):
    return next((t for t in TIMERS if t in c["name"] and "within" in c["name"].lower()), None)


def response_times(procs):
    """{timer: [(what, press or release or "Response", ms or None, ok)]} from the stored checks, in test order."""
    out = {}
    for p in procs:
        for c in p.get("checks") or []:
            t = _timer(c)
            if not t:
                continue
            what, sep, _rest = c["name"].partition(":")
            bar = "Response"
            if t == "TRCP" and what.rsplit(" ", 1)[-1] in ("pressed", "released"):
                what, bar = what.rsplit(" ", 1)
            what = what.replace("SetAbsoluteVolume", "Volume") if sep else "Capabilities"
            if t == "TMTP" and sep:
                what = re.sub("_CHANGED$", "", what)
                what = EVENTS.get(what, what)
            if t != "TMTC":
                what = what.replace("_", " ").capitalize()
            out.setdefault(t, []).append((what, bar.capitalize(), _ms(c.get("detail")), c["ok"]))
    return out


def _charts(times):
    blocks = []
    for t, (limit, title, desc) in TIMERS.items():
        groups = []
        for what, bar, ms, _ok in times.get(t, []):
            if not groups or groups[-1]["label"] != what or bar in [b["name"] for b in groups[-1]["bars"]]:
                groups.append({"label": what, "bars": []})
            groups[-1]["bars"].append({"name": bar, "color": {"Pressed": NAVY, "Released": LIGHT}.get(bar, BLUE), "value": ms})
        if groups:
            blocks.append(P.bars(title, "%s Limit: %d ms (AVRCP v1.6.3 section 6.2, %s). Lower values are better." % (desc, limit, t), "ms", groups,
                                 {"value": float(limit), "label": "limit %d ms" % limit}))
    return [{"title": "Response times", "blocks": blocks}] if blocks else []


def _guided(procs):
    return [g for p in procs for g in (p.get("evidence") or {}).get("guided") or []]


def _cards(procs, count, times):
    keys = times.get("TRCP") or []
    vals = [ms for _w, _b, ms, _ok in keys if ms is not None]
    key = {"kicker": "Slowest key response", "metric": "%.0f ms" % max(vals) if vals else "not measured",
           "support": "Longest time the DUT took to answer a remote-control key. Limit: %d ms." % TIMERS["TRCP"][0] if vals else
           "No answer to a remote-control key was timed."}
    if keys:
        key["level"] = "fail" if any(ok is False for *_x, ok in keys) else "pass" if all(ok for *_x, ok in keys) else "warn"
    steps = _guided(procs)
    got = [g for g in steps if g.get("result") == "received"]
    btn = next((p for p in procs if p["procedure"] == "buttons_ct"), None)
    b = {"kicker": "Buttons received", "metric": "%d of %d" % (len(got), len(steps)) if steps else "not tested",
         "support": "Buttons of the DUT that a person pressed and the phone received. %s" % (
             "Others: %s." % ", ".join("%s (%s)" % (g["button"], g["result"]) for g in steps if g not in got) if len(got) < len(steps) else "")
         if steps else "The button check needs a person at the DUT."}
    if steps and btn:
        b["level"] = P.STATUS[btn["verdict"]]
    b["support"] = b["support"].strip()
    return [P.functions_card(procs), key, b, P.tc_card(count)]


def _findings(verdict, prof, procs, times, count):
    f = [("Result: %s." % verdict["label"], verdict["detail"])]
    roles = [t for k, t in (("tg", "receives commands from the phone (Target)"), ("ct", "sends commands to the phone (Controller)")) if prof.get(k + "_record")]
    if roles:
        f.append(("Roles:", "The DUT %s." % " and ".join(roles)))
    parts = []
    for t, what in (("TRCP", "remote-control keys"), ("TMTC", "volume commands"), ("TMTP", "information requests")):
        v = [ms for _w, _b, ms, _ok in times.get(t, []) if ms is not None]
        if v:
            parts.append("%s %s (limit %d ms)" % (what, "%.0f ms" % v[0] if min(v) == max(v) else "%.0f to %.0f ms" % (min(v), max(v)), TIMERS[t][0]))
    if parts:
        f.append(("Response times:", "; ".join(parts)[:1].upper() + "; ".join(parts)[1:] + "."))
    steps = _guided(procs)
    if steps:
        f.append(("Buttons:", "; ".join("%s: %s%s" % (g["button"], g["result"], " (%s)" % g["received"] if g.get("received") else "") for g in steps) + "."))
    f.append(("SIG test cases:", count["text"]))
    return f


def _capabilities(prof):
    rows = []
    for k, label, role in (("tg", "Receives commands (Target)", "Target"), ("ct", "Sends commands (Controller)", "Controller")):
        rows.append((label, P.supported(prof.get(k + "_record"))))
        if prof.get(k + "_record"):
            feat = prof.get(k + "_features")
            rows += [(role + ": AVRCP version", prof.get(k + "_version") or "Not recorded"),
                     (role + ": categories", ", ".join(str(c) for c in prof.get(k + "_categories") or []) or "None"),
                     (role + ": feature bits", "Not recorded" if feat is None else "0x%04X" % feat)]
    return rows + [("AVCTP version", prof.get("avctp_version") or "Not recorded"), ("Media browsing", P.supported(prof.get("browsing"))),
                   ("Events the DUT can report", ", ".join(prof.get("events_supported") or []) or "Not recorded")]


def build(report):
    run, prof = report.get("run") or {}, report.get("dut_profile") or {}
    procs, tcs = report.get("procedures") or [], report.get("testcases") or []
    ver = (report.get("tool") or {}).get("version", "?")
    name, addr = prof.get("name") or "", prof.get("addr") or run.get("addr") or "unknown address"
    who = "%s (%s)" % (name, addr) if name else addr
    count = P.tc_counts(tcs)
    verdict = P.verdict(procs, _name, _plain_name, "All %d functions assessed passed their AVRCP v1.6.3 checks.")
    verdict["sub"] = " ".join(x for x in (count["text"], verdict["sub"]) if x)
    times, ran = response_times(procs), P.assessed(procs)
    short_id = lambda i: i.replace("AVRCP/", "")  # noqa: E731

    rows, notes = [], []
    for p in procs:
        rows.append({"group": _name(p)})
        pspec = av.PROCEDURES.get(p["procedure"], {}).get("spec", "")
        if not p.get("checks"):
            rows.append([{"text": P.sentence(p.get("reason") or "No check was made")}, {"text": "-"}, P.chip(p["verdict"]), {"text": pspec}, {"text": "-"}])
        for c in p.get("checks") or []:
            timer = _timer(c)
            nm, spec = _spec_of(c["name"], "AVRCP v1.6.3 section 6.2" if timer else pspec)
            seen = str(c.get("detail") or "").replace(" (measured at the tester's HCI)", "")
            if timer and _ms(seen) is not None:
                seen = "%s (limit %d ms)" % (seen, TIMERS[timer][0])
            rows.append([{"text": P.own_words(nm), "bold": True}, {"text": P.own_words(seen) or "-"},
                         _cell(*{True: ("pass", "PASS"), False: ("fail", "FAIL"), None: ("warn", "NOT DECIDED")}[c["ok"]]), {"text": spec},
                         {"text": ", ".join(short_id(t) for t in _tests_for(p["procedure"], c.get("signal"))) or "-"}])
        for n in p.get("notes") or []:
            if "no Volume Changed" in n:
                n += ": allowed by the specification, not graded; a phone does not see the change at once"
            elif "same volume after" in n:
                n += ": the volume display of a phone may not follow the DUT's buttons"
            notes.append("%s: %s." % (_name(p), P.own_words(n)))
    detail = [{"type": "table", "columns": [("Check", 4.2, "l"), ("Observed", 3.0, "l"), ("Status", 1.7, "c"), ("Specification", 2.6, "l"),
                                            ("SIG test case", 2.4, "l")], "rows": rows, "size": 7.2}]
    if notes:
        detail += [{"type": "para", "text": "Notes", "style": "label"}, {"type": "bullets", "items": notes}]

    sections = _charts(times) + [
        {"title": "Functions", "blocks": [P.functions_table(procs, tcs, FUNCTIONS, _plain_name, short_id)]},
        {"title": "Test set-up", "blocks": [{"type": "kv", "rows": P.setup_rows(run, who, ver, "remote control and audio source", [
            ("Functions assessed", "%d of %d" % (len(ran), len(procs)))])}]},
        {"title": "Detailed checks", "blocks": detail},
        P.tc_section(tcs, count, short_id),
        {"title": "Capabilities reported by the DUT", "blocks": [{"type": "kv", "rows": _capabilities(prof)}]},
        P.conditions(run),
        P.scope(OUTSIDE),
        {"title": "How to read this report", "blocks": [P.meaning_table()]},
        {"title": "Measurement method", "blocks": [{"type": "bullets", "items": [
            "BluForge acts as the phone. Results are taken from the Bluetooth traffic recorded at its radio, not from what a person reported.",
            "Response times are measured at BluForge's radio, so they also include the time on air. That makes the timing checks slightly stricter than "
            "the specification.",
            "Conformance: the checks cover %d of the %d AVRCP test cases of the Bluetooth SIG (test case list of package 105p1). This is a pre-check, not a "
            "Bluetooth SIG qualification. The result of every test case is in testcases.csv." % (count["covered"], count["total"])]}]},
        P.traceability(run),
    ]
    stamp = run.get("stamp") or str(run.get("started") or "")[:10]
    return {"kind": "avrcp-conformance", "title": REPORT_TITLE, "subtitle": "Device under test: " + who, "verdict": verdict,
            "plain": {"headline": verdict["label"], "checks": P.observations(procs, FUNCTIONS, _plain_name), "advice": ""},
            "cards": _cards(procs, count, times), "findings": _findings(verdict, prof, procs, times, count),
            "filename": "BluForge_AVRCP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | %s | %s | Candela Technologies" % (ver, REPORT_TITLE, who),
            "facts": [("Functions", "%d of %d" % (len(ran), len(procs))),
                      ("AVRCP version", prof.get("tg_version") or prof.get("ct_version") or "not recorded"), ("Started", P.utc(run.get("started")))],
            "sections": sections}
