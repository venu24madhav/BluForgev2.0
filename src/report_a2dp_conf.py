#!/usr/bin/env python3
"""Customer report (HTML and PDF) of an A2DP profile validation run (the A2DP Sink / AVDTP checks), in the style of the A2DP
performance report (report_a2dp_series.py).

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "a2dp"))

The report never re-grades: every verdict is the one conf_runner.py gave when the run ended. The result of every SIG test case is
in testcases.csv.
"""
import re

import conf_runner as cr
import report_conf_parts as P
from report_a2dp import _cell, _safe_name
from report_theme import NAVY

REPORT_TITLE = "A2DP Profile Validation Report"

# procedure -> (function as the customer knows it, observation when it passed)
FUNCTIONS = {
    "sdp_record": ("Audio service description", "The DUT publishes a valid A2DP audio service record."),
    "avdtp_tester_setup": ("Audio stream set up by the phone", "The DUT accepted every step of the stream set-up."),
    "sbc_capabilities": ("SBC codec settings", "The DUT offers every SBC setting that is mandatory for headphones and speakers."),
    "negotiated_config": ("Codec configuration in use", "The codec configuration in use is valid and within the DUT's capabilities."),
    "delay_reporting": ("Audio delay report", "The DUT reported its audio delay to the phone."),
    "avdtp_tester_start_suspend": ("Audio started and paused by the phone", "The DUT accepted the start and the pause of the audio, and the audio resumed."),
    "media_transport": ("Audio data channel", "The audio data channel was opened correctly and stayed open during streaming."),
    "audio_listening": ("Audio heard at the DUT", "The person at the DUT heard the left and right test tones on the correct side and a clean steady tone."),
    "avdtp_tester_release": ("Audio stream closed by the phone", "The DUT closed the audio stream when the phone asked for it."),
    "dut_initiated_setup": ("Audio stream set up by the DUT", "The DUT connected to the phone and the audio stream was set up."),
    "dut_initiated_release": ("Disconnection by the DUT", "The DUT ended the connection cleanly."),
}
# AVDTP command -> label in the chart
COMMANDS = {"DISCOVER": "Discover", "GET_CAPABILITIES": "Capabilities", "GET_ALL_CAPABILITIES": "Capabilities", "SET_CONFIGURATION": "Configure",
            "OPEN": "Open", "START": "Start", "SUSPEND": "Suspend", "CLOSE": "Close"}
OUTSIDE = [
    ("Audio delay and sound quality", "The delay and the sound quality at the DUT's output cannot be observed over the Bluetooth link. They require a "
                                      "measurement microphone. The listening check is the judgement of one person."),
    ("Codecs other than SBC", "The checks use SBC, the codec that every A2DP device must support. Other codecs are listed as offered by the DUT, not checked."),
    ("Streaming performance", "Connection time, throughput and delivery time are assessed in the A2DP Audio Streaming Performance Report."),
]


def _unanswered(report):
    """What the person at the DUT was asked and did not answer."""
    return [str(x.get("text") or "").split(". ")[0].rstrip(".") for x in report.get("prompts") or [] if x.get("answer") is None]


def _with_doubt(procs, unanswered):
    """Runs graded before December 2026 could count a connect step that nobody answered as a failure. The stored verdict stays, but
    every place that shows it says so."""
    out = []
    for p in procs:
        if p["procedure"] == "dut_initiated_setup" and p["verdict"] == cr.FAIL and unanswered and not (p.get("evidence") or {}).get("dut_signals"):
            p = dict(p, checks=[dict(c, detail="%s; nobody answered this step at the DUT, so this does not show a fault of the DUT" % (
                c.get("detail") or "not seen")) if c["ok"] is False else c for c in p.get("checks") or []])
        out.append(p)
    return out


def _name(p):
    return FUNCTIONS.get(p["procedure"], (p.get("title") or p["procedure"],))[0]


def _codec(procs):
    """"SBC" when the run confirmed it, else a plain statement that it did not."""
    ev = next((p.get("evidence") or {} for p in procs if p["procedure"] == "negotiated_config"), {})
    return "SBC" if ev.get("configuration") else "not confirmed"


def response_times(procs):
    """[(command, ms)] of every AVDTP command the DUT accepted, in test order, from the stored check details."""
    out = []
    for p in procs:
        for c in p.get("checks") or []:
            m = re.match(r"([A-Z_]+) accepted after (\d+(?:\.\d+)?) ms$", str(c.get("detail") or ""))
            if m and c.get("signal") and c["signal"][0] == "tester":
                out.append((m.group(1), float(m.group(2))))
    return out


def _cards(procs, tcs, times):
    ear = next((p for p in procs if p["procedure"] == "audio_listening"), None)
    cs = (ear or {}).get("checks") or []
    ok = sum(c["ok"] is True for c in cs)
    slow = max(times, key=lambda x: x[1]) if times else None
    heard = {"kicker": "Audio heard at the DUT", "metric": "%d of %d" % (ok, len(cs)) if cs else "not tested",
             "support": "Listening steps with the expected answer: left tone, right tone, steady tone." if cs else
             "The listening check needs a person at the DUT."}
    if cs:
        heard["level"] = P.STATUS[ear["verdict"]]
    return [P.functions_card(procs), heard,
            {"kicker": "Slowest command response", "metric": "%.0f ms" % slow[1] if slow else "not measured",
             "support": "Longest time the DUT took to accept a stream command that the checks judge (%s). BluForge applies no limit to it." % COMMANDS.get(slow[0], slow[0]).lower()
             if slow else "No accepted stream command was recorded."},
            P.tc_card(tcs)]


def _capabilities(prof):
    c = prof.get("sbc_caps") or {}
    rows = [("A2DP audio receiver (Sink)", P.supported(prof.get("a2dp_sink"))), ("A2DP version", prof.get("a2dp_version") or "Not recorded"),
            ("AVDTP version", prof.get("avdtp_version") or "Not recorded"), ("Codecs offered", ", ".join(prof.get("codecs") or []) or "Not recorded")]
    if c:
        lst = lambda k: ", ".join(str(x) for x in c[k])  # noqa: E731
        rows += [("SBC sampling frequencies", lst("freq") + " Hz"), ("SBC channel modes", lst("mode")), ("SBC block lengths", lst("blocks")),
                 ("SBC subbands", lst("subbands")), ("SBC allocation", lst("allocation")), ("SBC bitpool", "%d to %d" % (c["bitpool_min"], c["bitpool_max"]))]
    else:
        rows.append(("SBC settings", "Not recorded"))
    rows.append(("Audio delay report", P.supported(prof.get("delay_reporting"))))
    return rows + [("Declared before the test: " + k.replace("_", " "), "Yes" if v is True else "No" if v is False else str(v))
                   for k, v in (prof.get("declared") or {}).items() if v is not None]


def build(report):
    run, prof = report.get("run") or {}, report.get("dut_profile") or {}
    open_steps, tcs = _unanswered(report), report.get("testcases") or []
    procs = _with_doubt(report.get("procedures") or [], open_steps)
    ver = (report.get("tool") or {}).get("version", "?")
    name, addr = prof.get("name") or "", prof.get("addr") or run.get("addr") or "unknown address"
    who = "%s (%s)" % (name, addr) if name else addr
    count = P.tc_counts(tcs)
    verdict = P.verdict(procs, _name, lambda n: n, "All %d functions assessed passed their A2DP checks.")
    verdict["sub"] = " ".join(x for x in (count["text"], verdict["sub"]) if x)
    times, codec = response_times(procs), _codec(procs)
    ran = P.assessed(procs)

    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    if prof.get("codecs"):
        findings.append(("Codecs:", "The DUT offers %s. %s" % (", ".join(prof["codecs"]), "The checks were made with SBC." if codec == "SBC" else "The codec used for the checks was not confirmed.")))
    if times:
        lo, hi = min(t for _c, t in times), max(t for _c, t in times)
        findings.append(("Stream commands:", "The DUT accepted the %d stream command%s that the checks judge, %s after the command." % (
            len(times), "" if len(times) == 1 else "s", "%.0f ms" % lo if lo == hi else "%.0f to %.0f ms" % (lo, hi))))
    findings.append(("SIG test cases:", count["text"]))

    rows = []
    for p in procs:
        rows.append({"group": _name(p)})
        if not p.get("checks"):
            rows.append([{"text": P.sentence(p.get("reason") or "No check was made")}, {"text": "-"}, P.chip(p["verdict"])])
        for c in p.get("checks") or []:
            rows.append([{"text": P.own_words(c["name"]), "bold": True}, {"text": P.own_words(c.get("detail")) or "-"},
                         _cell(*{True: ("pass", "PASS"), False: ("fail", "FAIL"), None: ("warn", "NOT DECIDED")}[c["ok"]])])
    notes = ["%s: %s" % (_name(p), P.own_words(n)) for p in procs for n in p.get("notes") or []]
    detail = [{"type": "table", "columns": [("Check", 5.6, "l"), ("Observed", 5.6, "l"), ("Status", 1.8, "c")], "rows": rows, "size": 7.4}]
    if notes:
        detail += [{"type": "para", "text": "Notes", "style": "label"}, {"type": "bullets", "items": notes}]

    # here, unlike in the other reports, one result does come from the person: what was heard
    setup = [(k, v.replace("Every result is taken from the Bluetooth traffic, not from the command or the person",
                           "The listening check is the answer of a person; every other result is taken from the Bluetooth traffic and the state of the connection"))
             for k, v in P.setup_rows(run, who, ver, "audio source", [("Codec used for the checks", codec[:1].upper() + codec[1:]),
                                                                      ("Functions assessed", "%d of %d" % (len(ran), len(procs)))])]
    charts = []
    if times:
        charts.append({"title": "Response to stream commands", "blocks": [P.bars(
            "Response time by stream command", "Time from a command of the phone until the DUT accepts it, for the commands that the checks judge. BluForge applies no "
            "limit to these times; they are shown for comparison. Lower values are better.", "ms",
            [{"label": COMMANDS.get(c, c.replace("_", " ").capitalize()), "bars": [{"name": "Response", "color": NAVY, "value": t}]} for c, t in times])]})
    conditions = P.conditions(run)
    if open_steps:
        conditions["blocks"][-1]["rows"].append([{"text": "Steps without an answer", "bold": True}, {"text": "Nobody answered at the DUT: %s." % "; ".join(
            '"%s"' % x for x in open_steps)}, _cell("warn")])
    sections = charts + [
        {"title": "Functions", "blocks": [P.functions_table(procs, tcs, FUNCTIONS, lambda n: n, lambda i: i)]},
        {"title": "Test set-up", "blocks": [{"type": "kv", "rows": setup}]},
        {"title": "Detailed checks", "blocks": detail},
        P.tc_section(tcs, count, lambda i: i),
        {"title": "Capabilities reported by the DUT", "blocks": [{"type": "kv", "rows": _capabilities(prof)}]},
        conditions,
        P.scope(OUTSIDE),
        {"title": "How to read this report", "blocks": [P.meaning_table()]},
        {"title": "Measurement method", "blocks": [{"type": "bullets", "items": [
            "BluForge acts as the phone and plays the audio. Results are taken from the Bluetooth traffic recorded at its radio and from the state of its "
            "own Bluetooth connection. The listening check uses the answers of the person at the DUT.",
            "The test procedures and the rules for a pass are BluForge's own. They follow the A2DP and AVDTP specifications and are linked to the "
            "Bluetooth SIG test cases (test case list of package 105p1, Nov 2026).",
            "Conformance: the checks cover %d of the %d A2DP and AVDTP test cases for an audio receiver. This is a pre-check, not a Bluetooth SIG "
            "qualification. The result of every test case is in testcases.csv." % (count["covered"], count["total"])]}]},
        P.traceability(run),
    ]
    stamp = run.get("stamp") or str(run.get("started") or "")[:10]
    return {"kind": "a2dp-conformance", "title": REPORT_TITLE, "subtitle": "Device under test: " + who, "verdict": verdict,
            "plain": {"headline": verdict["label"], "checks": P.observations(procs, FUNCTIONS, lambda n: n), "advice": ""},
            "cards": _cards(procs, count, times), "findings": findings,
            "filename": "BluForge_A2DP_validation_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | %s | %s | Candela Technologies" % (ver, REPORT_TITLE, who),
            "facts": [("Functions", "%d of %d" % (len(ran), len(procs))), ("Codec", codec), ("A2DP version", prof.get("a2dp_version") or "not recorded"),
                      ("Started", P.utc(run.get("started")))],
            "sections": sections}

