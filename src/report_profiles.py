#!/usr/bin/env python3
"""Customer reports (Candela style, HTML and PDF) of the HFP call test and the two AVRCP tests.

    model = build_hfp(json_bytes, csv_bytes)            # test "hfp"
    model = build_avrcp_volume(json_bytes)              # test "avrcp-volume" (BluForge sets the earbud's volume)
    model = build_avrcp_watch(json_bytes)               # test "avrcp-watch"  (someone presses the earbud's buttons)

Each returns the same kind of model as report_a2dp_series.build(), drawn by report_theme (HTML) and report_render (PDF).

The verdict of these reports is the verdict of the Bluetooth SIG test cases the test checked (their IDs are in the report), as
decided by hfp_checks.py / avrcp_checks.py when the test ran. The report never re-grades: it shows each test case with its
evidence and how much of the SIG test case BluForge covers. Everything else (radio figures, timings) is information.
"""
import datetime
import hashlib
import json

from report_a2dp import ReportError, _cell, _dict as _dd, _fmt, _list, _num, _safe_name, _stamp, _utc  # noqa: F401

REPORT_VERSION = 1
CODEC_NAMES = {1: "CVSD", 2: "mSBC"}                 # HFP v1.10 appendix B
VERDICT_STATUS = {"PASS": "pass", "FAIL": "fail", "INCONCLUSIVE": "warn", "NOT RUN": "na"}
BLUE, ROSE, TEAL = "#1a4fa0", "#d6456b", "#16897a"


# ------------------------------------------------------------------ shared
def _load(json_bytes, tests):
    try:
        doc = json.loads(json_bytes)
    except (ValueError, TypeError) as e:
        raise ReportError("the result file is not valid JSON (%s)" % e)
    S = doc.get("summary") if isinstance(doc, dict) else None
    if not isinstance(S, dict):
        raise ReportError("this is not a BluForge result file (no summary)")
    if S.get("test") not in tests:
        raise ReportError("this is not a %s result (test %r)" % (" / ".join(tests), S.get("test")))
    return doc, S


def _who(S):
    name, addr = (_dd(S.get("dut")).get("name") or ""), S.get("addr") or "unknown address"
    return name, addr, ("%s (%s)" % (name, addr)) if name else addr


def _epoch(iso):
    try:
        d = datetime.datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def _tc_chip(v):
    v = str(v or "").upper()
    return _cell(VERDICT_STATUS.get(v, "info"), v or "?")


def _tc_table(cases):
    rows = []
    for tc in cases:
        cov = str(tc.get("coverage") or "")
        rows.append([{"text": tc.get("id", "?"), "bold": True, "mono": True}, {"text": tc.get("title", "")}, _tc_chip(tc.get("verdict")),
                     {"text": tc.get("evidence", "")}, {"text": "full" if cov == "full" else cov or "not stated"}])
    return {"type": "table", "columns": [("SIG test case", 2.5, "l"), ("Title", 2.6, "l"), ("Verdict", 1.5, "c"),
                                         ("Evidence from this run", 4.3, "l"), ("Coverage by BluForge", 3.3, "l")],
            "rows": rows or [["", "no test case was evaluated", "", "", ""]], "size": 7.4}


def _tc_verdict(cases, other_fails, what, trust=()):
    """Overall verdict from the SIG test-case verdicts (FAIL beats INCONCLUSIVE beats PASS); NOT RUN is listed, never graded.
    `trust` = problems with the measurement itself (trace missing, files that do not match): then nothing about the device is claimed."""
    by = {}
    for tc in cases:
        by.setdefault(str(tc.get("verdict") or "").upper(), []).append(tc)
    ran = [tc for tc in cases if str(tc.get("verdict") or "").upper() != "NOT RUN"]
    nr = by.get("NOT RUN", [])
    sub = ("%d check%s could not be run by this tool (a limit of the test equipment, not a fault of the device); see the "
           "test-case table below." % (len(nr), "" if len(nr) == 1 else "s")) if nr else ""
    if trust:
        return {"level": "invalid", "label": "RESULT NOT VALID", "detail": "This result must not be used: " + "; ".join(trust) + ".", "sub": sub}
    if by.get("FAIL") or other_fails:
        det = ["%s: %s" % (tc["id"], tc.get("evidence", "")) for tc in by.get("FAIL", [])] + list(other_fails)
        return {"level": "fail", "label": "FAIL", "detail": "; ".join(det[:4]) + ".", "sub": sub}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No test case could be run: see the table.", "sub": sub}
    if by.get("INCONCLUSIVE"):
        return {"level": "warn", "label": "INCOMPLETE",
                "detail": "%d of %d test cases passed; not decided: %s." % (len(by.get("PASS", [])), len(ran), "; ".join(
                    "%s (%s)" % (tc["id"], tc.get("evidence", "")) for tc in by["INCONCLUSIVE"])), "sub": sub}
    return {"level": "pass", "label": "PASS",
            "detail": "All %d %s test case%s that were run passed." % (len(ran), what, "" if len(ran) == 1 else "s"), "sub": sub}


def _source(json_bytes, S, source_name, now, label, csv_bytes=None):
    jhash = hashlib.sha256(json_bytes if isinstance(json_bytes, (bytes, bytearray)) else str(json_bytes).encode()).hexdigest()
    rows = [("Result file", source_name or ((S.get("saved_as") or "").rsplit("/", 1)[-1] + ".json")), ("Result file SHA-256", jhash)]
    trust = []
    if S.get("csv_sha256"):
        if csv_bytes is None:
            rows.append(("Samples file", "not supplied to the report (stored SHA-256 %s)" % S["csv_sha256"]))
        else:
            ok = hashlib.sha256(csv_bytes).hexdigest() == S["csv_sha256"]
            rows.append(("Samples file", "SHA-256 %s" % ("matches the result" if ok else "DOES NOT MATCH the result")))
            if not ok:
                trust.append("the samples file does not match its result file")
    if S.get("trace_file"):
        rows.append(("Bluetooth trace", S["trace_file"].rsplit("/", 1)[-1] + " (btsnoop, opens in Wireshark)"))
    rows.append(("Report generated", now.strftime("%Y-%m-%d %H:%M:%S UTC") + " (BluForge %s report %d)" % (label, REPORT_VERSION)))
    return {"title": "Source files", "open": False, "blocks": [{"type": "kv", "rows": rows}]}, trust


def _setup(S, extra):
    name, addr, who = _who(S)
    radio = _dd(S.get("radio"))
    rows = [("Device under test", who)] + extra + [
        ("Test radio", "hci%s%s" % (S.get("hci", "?"), (" (%s)" % radio["addr"]) if radio.get("addr") else "")),
        ("BluForge unit", "%s, BluForge %s, Linux %s" % (S.get("host", "not recorded"), S.get("tool_version", "?"), S.get("kernel", "?"))),
        ("Started", _utc(S.get("started_at"))), ("Finished", _utc(S.get("finished_at")))]
    return {"title": "Test set-up", "blocks": [{"type": "kv", "rows": rows}]}


def _operator(S):
    op = _dd(S.get("operator"))
    if not op.get("present"):
        return None
    rows = [[{"text": p.get("text", "")}, {"text": p.get("answer") if p.get("answer") is not None else "not clicked (the test closed the question)"}]
            for p in sorted(_list(op.get("prompts")), key=lambda p: str(p.get("id")))]
    return {"title": "What the person at the earbud answered", "blocks": [
        {"type": "para", "text": "Some test cases need a human: whether the earbud rang, whether the tone could be heard. BluForge asked on "
                                 "its web page during the test; these are the answers as given. A question left unanswered makes its "
                                 "test case INCONCLUSIVE, never PASS."},
        {"type": "table", "columns": [("Question", 9.0, "l"), ("Answer", 3.0, "l")], "rows": rows or [["no question was asked", ""]], "size": 7.8}]}


def _model(kind, title, S, verdict, facts, cards, findings, sections, short):
    name, addr, who = _who(S)
    return {"kind": kind, "title": title, "subtitle": who, "verdict": verdict,
            "filename": "BluForge_%s_%s_%s" % (short, _safe_name(name or addr), _stamp(S.get("started_at"))),
            "footer": "BluForge %s | %s | %s" % (S.get("tool_version", "?"), title, who),
            "facts": facts, "cards": cards, "findings": findings, "sections": sections}


# ------------------------------------------------------------------ HFP
EVENT_TEXT = {"slc_up": "Service level connection complete", "answered": "Earbud answered the call (ATA)",
              "hf_hangup": "Earbud ended the call (AT+CHUP)", "ring": "RING sent"}


def _event_text(e):
    if e in EVENT_TEXT:
        return EVENT_TEXT[e]
    k, _, v = e.partition("=")
    if e.startswith("bac="):
        return "Earbud listed its codecs (AT+BAC): " + ", ".join(CODEC_NAMES.get(int(x), x) if x.isdigit() else x for x in v.split(","))
    if e.startswith("codec="):
        return "Earbud confirmed the codec (AT+BCS=%s, %s)" % (v, CODEC_NAMES.get(int(v), "?") if v.isdigit() else "?")
    if e.startswith("bcs "):
        c = e[4:]
        return "BluForge selected the codec (+BCS: %s, %s)" % (c, CODEC_NAMES.get(int(c), "?") if c.isdigit() else "?")
    if e.startswith("ciev "):
        return "Indicator sent (+CIEV %s)" % e[5:]
    if k == "vgs":
        return "Earbud reported its speaker volume (AT+VGS=%s of 15)" % v
    if k == "vgm":
        return "Earbud reported its microphone gain (AT+VGM=%s of 15)" % v
    if e.startswith("unsupported:"):
        return "Earbud sent %s; BluForge answered ERROR (not supported by the test AG)" % e.split(":", 1)[1]
    return e


def _timeline(events):
    rows, i = [], 0
    ev = [(_num(t), str(e)) for t, e in (x for x in _list(events) if isinstance(x, (list, tuple)) and len(x) == 2)]
    while i < len(ev):
        t, e = ev[i]
        if e == "ring":
            j = i
            while j + 1 < len(ev) and ev[j + 1][1] == "ring":
                j += 1
            n = j - i + 1
            rows.append([{"text": _fmt(t, 2, "s")}, {"text": "RING sent%s" % ((" %d times, until %s s" % (n, _fmt(ev[j][0], 2))) if n > 1 else "")}])
            i = j + 1
            continue
        rows.append([{"text": _fmt(t, 2, "s")}, {"text": _event_text(e)}])
        i += 1
    return rows


def build_hfp(json_bytes, csv_bytes=None, now=None, source_name=None):
    doc, S = _load(json_bytes, ("hfp",))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cases = [tc for tc in _list(S.get("test_cases")) if isinstance(tc, dict)]
    tc_ids = {tc.get("id") for tc in cases}
    other = [str(f) for f in _list(S.get("fail_reasons")) if str(f).split(":", 1)[0] not in tc_ids]
    src, trust = _source(json_bytes, S, source_name, now, "HFP", csv_bytes)
    verdict = _tc_verdict(cases, other, "HFP", trust)

    codec = S.get("codec") or "none"
    offered = ", ".join(CODEC_NAMES.get(c, str(c)) for c in _list(S.get("hf_codecs"))) or "not listed (no codec negotiation)"
    req, res = _dd(S.get("voice_link_request")), _dd(S.get("voice_link_result"))
    settings = S.get("voice_link_settings_requested") or "not recorded"
    link_ok = S.get("sco_ms") is not None
    rx_pct = None
    if codec == "mSBC" and _num(S.get("sco_rx_bytes")):
        rx_pct = 100.0 * (_num(S.get("mic_msbc_bytes_outside_frames")) or 0) / _num(S.get("sco_rx_bytes"))
    mic = ("%s dBFS (CVSD, level of the earbud's microphone audio)" % _fmt(S.get("mic_rms_dbfs"), 1)) if codec == "CVSD" else (
        "%s valid mSBC frames; %s of the received bytes were outside valid frames" % (_fmt(S.get("mic_msbc_frames_ok"), 0),
                                                                                    _fmt(rx_pct, 1, "%")) if codec == "mSBC" else "not measured")
    ran = [tc for tc in cases if str(tc.get("verdict")).upper() != "NOT RUN"]
    npass = len([tc for tc in ran if str(tc.get("verdict")).upper() == "PASS"])
    cards = [
        {"kicker": "SIG test cases", "metric": "%d of %d passed" % (npass, len(ran)), "level": verdict["level"] if verdict["level"] != "invalid" else "fail",
         "support": "%d not run (tester limitation or not applicable); see the table." % (len(cases) - len(ran))},
        {"kicker": "Voice codec", "metric": codec, "support": "The earbud offers %s. Codec negotiation: %s." % (
            offered, "yes" if S.get("codec_negotiation") else "no")},
        {"kicker": "Voice link", "metric": ("%s, up in %d ms" % (res.get("link_type") or "up", S["sco_ms"])) if link_ok else "not set up",
         "support": "Requested settings %s (%s); %s." % (settings, ", ".join(_list(req.get("packet_types"))) or "?",
                                                       ("interval %s slots, retransmission window %s slots" % (res.get("tx_interval_slots"), res.get("retrans_window_slots")))
                                                       if res else "no result recorded")},
        {"kicker": "Call control on the earbud", "metric": "%s / %s" % ("answered" if S.get("dut_answered") else "not answered",
                                                                     "ended" if S.get("dut_hangup") else "not ended"),
         "support": "Answer (ATA) and hang-up (AT+CHUP) sent from the earbud's own button during the call."},
    ]
    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    if S.get("slc_ok"):
        findings.append(("Connection:", "The earbud set up the HFP service level connection (RFCOMM channel %s, %s ms). It declares: %s." % (
            S.get("rfcomm_channel"), S.get("rfcomm_ms"), ", ".join(_list(S.get("hf_feature_names"))) or "no optional features")))
    if link_ok:
        findings.append(("Audio:", "The %s voice link carried %s of the expected audio to the earbud; microphone audio back: %s." % (
            codec, _fmt(S.get("sco_tx_pct_of_expected"), 1, "%"), mic)))
    if rx_pct is not None and rx_pct > 5:
        findings.append(("Observation (not graded):", "%.1f %% of the microphone data was not valid mSBC frames. No SIG test case grades "
                                                      "this; watch it over several runs and distances." % rx_pct))
    lq = _dd(S.get("link_quality"))
    if lq.get("n"):
        findings.append(("Radio:", "Link quality (0-255, reported by the test radio) averaged %s, lowest %s; RSSI offset %s to %s dB." % (
            _fmt(lq.get("avg"), 0), _fmt(lq.get("min"), 0), _fmt(_dd(S.get("rssi")).get("min"), 0), _fmt(_dd(S.get("rssi")).get("max"), 0))))

    link_rows = [("Codec plan", "requested: %s; tried: %s" % (S.get("codec_requested") or "auto", "; ".join(
                     "%s (codec handshake %s, link %s)" % (x.get("codec"), x.get("bcs"), x.get("sco")) for x in _list(S.get("codec_attempts"))) or "none")),
                 ("Settings requested by BluForge", "%s: %s, max latency %s ms, retransmission %s, air coding %s" % (
                     settings, ", ".join(_list(req.get("packet_types"))) or "?", req.get("max_latency_ms", "?"), req.get("retrans_effort", "?"),
                     req.get("air_coding", "?")) if req else "not recorded"),
                 ("Link set up by the controller", "%s, interval %s slots, retransmission window %s slots, packets %s/%s bytes" % (
                     res.get("link_type"), res.get("tx_interval_slots"), res.get("retrans_window_slots"), res.get("tx_packet_len"), res.get("rx_packet_len"))
                  if res else "not recorded"),
                 ("Audio to the earbud", "%s bytes (%s of the expected %s B/s), written %s bytes at a time" % (
                     _fmt(S.get("sco_tx_bytes"), 0), _fmt(S.get("sco_tx_pct_of_expected"), 1, "%"), S.get("sco_bytes_per_s", "?"), S.get("sco_write_size") or "?")),
                 ("Audio from the earbud", "%s bytes; packet sizes %s" % (_fmt(S.get("sco_rx_bytes"), 0), ", ".join(
                     "%s B x %s" % (k, v) for k, v in sorted(_dd(S.get("sco_rx_packet_sizes")).items())) or "not recorded")),
                 ("Microphone audio", mic),
                 ("Volume reported by the earbud", "speaker %s of 15, microphone %s of 15" % (S.get("speaker_gain", "?"), S.get("mic_gain", "?")))]

    samples = [s for s in _list(doc.get("samples")) if isinstance(s, dict) and _num(s.get("t")) is not None]
    charts = []
    if samples:
        pts = lambda key: [(_num(s["t"]), _num(s.get(key))) for s in samples if _num(s.get(key)) is not None]  # noqa: E731
        charts.append({"type": "chart", "height": 130, "spec": {"title": "Link quality during the call", "y_label": "0-255, from the test radio",
                                                                 "y_min": 0, "series": [{"name": "link quality", "color": BLUE, "points": pts("lq")}]}})
        charts.append({"type": "chart", "height": 130, "spec": {"title": "Signal (RSSI offset)", "y_label": "dB; 0 = inside the radio's normal receive range, not dBm",
                                                                 "series": [{"name": "RSSI offset", "color": TEAL, "points": pts("rssi")}]}})
        charts.append({"type": "chart", "height": 130, "spec": {"title": "Voice audio rate", "y_label": "bytes per second", "y_min": 0,
                                                                 "series": [{"name": "to the earbud", "color": BLUE, "points": pts("sco_tx_Bps")},
                                                                            {"name": "from the earbud", "color": ROSE, "points": pts("sco_rx_Bps")}]}})

    sections = [
        {"title": "Bluetooth SIG test cases (HFP v1.10, Hands-Free role)", "blocks": [
            {"type": "para", "text": "BluForge plays the Audio Gateway (the phone); the earbud is the Hands-Free unit. Each verdict is decided from "
                                     "the rules of the HFP v1.10 specification and its test suite, using the AT commands and the radio's own "
                                     "voice-link events recorded during the call. The last column says honestly how much of the SIG test "
                                     "case BluForge checks; 'partial' means a qualification lab checks more."},
            _tc_table(cases)]},
    ]
    op = _operator(S)
    if op:
        sections.append(op)
    sections += [
        {"title": "Call sequence", "blocks": [
            {"type": "para", "text": "Time from the start of the HFP connection. AT commands come from the earbud; +CIEV, RING and +BCS from BluForge."},
            {"type": "table", "columns": [("Time", 1.4, "r"), ("What happened", 11.0, "l")], "rows": _timeline(S.get("protocol_timeline")) or [["", "not recorded"]], "size": 7.8}]},
        {"title": "Voice link", "blocks": [{"type": "kv", "rows": link_rows}]},
    ]
    if charts:
        sections.append({"title": "Radio during the call", "blocks": [
            {"type": "para", "text": "One sample per second from the test radio, in seconds from the start of the test. Information only: no SIG test case grades these figures."}] + charts})
    sections += [
        _setup(S, [("Scenario", "%s, %s s of call audio" % (S.get("scenario", "?"), _fmt(S.get("duration_s"), 0))),
                   ("Test tone", "steady tone, scaled to the level set on the test page")]),
        {"title": "What this test does not cover", "open": False, "blocks": [{"type": "bullets", "items": [
            "Audio quality (distortion, noise, echo cancelling) is not measured. 'Heard the tone' is a person's judgement; the microphone "
            "check only proves that valid audio came back.",
            "HFP/HF/ACS/BV-15-C (S4 link settings): the Linux kernel's voice socket never requests S4, so BluForge cannot run it.",
            "Three-way calling, voice recognition, caller-ID display, battery and signal indicators are not tested yet.",
            "This is a pre-qualification check, not a Bluetooth SIG qualification: a listed product still needs an authorised test lab.",
        ]}]},
        src,
    ]
    fac = [("Codec", codec), ("Settings", settings), ("Test cases", "%d of %d passed" % (npass, len(ran))), ("Started", _utc(S.get("started_at")))]
    m = _model("hfp", "Phone call test report (HFP)", S, verdict, fac, cards, findings, sections, "HFP")
    m["plain"] = plain_hfp(S, verdict)
    return m


# ------------------------------------------------------------------ AVRCP: absolute volume set by BluForge
def build_avrcp_volume(json_bytes, csv_bytes=None, now=None, source_name=None):
    doc, S = _load(json_bytes, ("avrcp-volume",))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    steps = [s for s in _list(S.get("steps")) if isinstance(s, dict)]
    tcid = S.get("test_case") or "AVRCP/TG/VLH/BV-02-C"
    trace = _dd(S.get("trace"))
    src, trust = _source(json_bytes, S, source_name, now, "AVRCP volume")
    if trace and not trace.get("ok"):
        trust.append("the Bluetooth trace was incomplete: " + "; ".join(_list(trace.get("notes"))))
    v = str(S.get("verdict") or "").lower()
    probs = ["volume %s: %s" % (s.get("requested"), "; ".join(_list(s.get("problems"))) or s.get("reason", "")) for s in steps if s.get("verdict") != "pass"]
    case = {"id": tcid, "title": "Set Absolute Volume - TG", "verdict": {"pass": "PASS", "fail": "FAIL", "not_run": "NOT RUN"}.get(v, "INCONCLUSIVE"),
            "evidence": ("%d of %d volume steps answered ACCEPTED with the volume actually set" % (
                len([s for s in steps if s.get("verdict") == "pass"]), len(steps))) + ((": " + "; ".join(probs)) if probs else ""),
            "coverage": "the earbud's SetAbsoluteVolume responses, read from the Bluetooth trace (AVRCP v1.6.3 section 6.13.2)"}
    verdict = _tc_verdict([case], [], "AVRCP", trust)
    ms = sorted(_num(s.get("response_ms")) for s in steps if _num(s.get("response_ms")) is not None)
    rows = []
    for s in steps:
        rows.append([{"text": str(s.get("requested"))}, {"text": str(s.get("response") or "no answer")},
                     {"text": str(s.get("actually_set")) if s.get("actually_set") is not None else "-"},
                     {"text": str(s.get("bluez_readback")) if s.get("bluez_readback") is not None else "-"},
                     {"text": _fmt(s.get("response_ms"), 1, "ms")}, _cell("pass" if s.get("verdict") == "pass" else "fail"),
                     {"text": "; ".join(_list(s.get("problems"))) or s.get("note") or s.get("reason") or ""}])
    cards = [
        {"kicker": "SIG test case", "metric": case["verdict"], "level": verdict["level"], "support": tcid},
        {"kicker": "Volume steps accepted", "metric": "%d of %d" % (len([s for s in steps if s.get("response") == "ACCEPTED"]), len(steps)),
         "support": "Each step is one SetAbsoluteVolume command (0-127)."},
        {"kicker": "Response time", "metric": ("%s median" % _fmt(ms[len(ms) // 2], 0, "ms")) if ms else "not measured",
         "support": ("Fastest %s, slowest %s." % (_fmt(ms[0], 0, "ms"), _fmt(ms[-1], 0, "ms"))) if ms else ""},
        {"kicker": "Volume left as found", "metric": str(S.get("restored_volume")) if S.get("restored_volume") is not None else "not restored",
         "support": "BluForge puts the earbud's volume back to what it was before the test."},
    ]
    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    if ms:
        findings.append(("Timing:", "The earbud answered every command in %s to %s." % (_fmt(ms[0], 0, "ms"), _fmt(ms[-1], 0, "ms"))))
    sections = [
        {"title": "Bluetooth SIG test case (AVRCP v1.6.3)", "blocks": [
            {"type": "para", "text": "BluForge is the controller (CT) and sets the volume; the earbud is the target (TG). The specification lets "
                                     "the earbud set a different volume from the one asked for, as long as its answer states the volume it "
                                     "actually set (section 6.13.2); BluForge checks exactly that, and that no volume-change notification is "
                                     "caused by its own command (section 6.13.3)."},
            _tc_table([case])]},
        {"title": "Every volume step", "blocks": [
            {"type": "table", "columns": [("Asked", 1.0, "r"), ("Earbud answered", 2.0, "l"), ("Set (per answer)", 1.6, "r"),
                                         ("Read back by BlueZ", 1.8, "r"), ("Response", 1.4, "r"), ("Step", 1.3, "c"), ("Problem", 4.6, "l")],
             "rows": rows or [["", "no step", "", "", "", "", ""]], "size": 7.8}]},
        _setup(S, [("Bluetooth trace", "%s frames recorded%s" % (trace.get("frames", "?"), "" if trace.get("ok", True) else
                                                                  " - incomplete: " + "; ".join(_list(trace.get("notes")))))]),
        {"title": "What this test does not cover", "open": False, "blocks": [{"type": "bullets", "items": [
            "Invalid volume values (AVRCP/TG/VLH/BI-01-C, BI-02-C) need a raw AVCTP sender, which BluForge does not have yet.",
            "Whether the sound level actually changes is not measured, only what the earbud answers.",
            "This is a pre-qualification check, not a Bluetooth SIG qualification."]}]},
        src,
    ]
    fac = [("Test case", tcid), ("Steps", str(len(steps))), ("Started", _utc(S.get("started_at")))]
    m = _model("avrcp-volume", "Volume control test report (AVRCP)", S, verdict, fac, cards, findings, sections, "AVRCP_volume")
    ok = len([s_ for s_ in steps if s_.get("verdict") == "pass"])
    checks = [("pass" if steps and ok == len(steps) else "fail" if steps else "na",
               "When the phone changed the volume, the earbud followed it: %d of %d times." % (ok, len(steps)))]
    if ms:
        checks.append(("info", "It reacted in %s on average (people notice delays above about 300 ms)." % _fmt(ms[len(ms) // 2], 0, "ms")))
    if S.get("restored_volume") is not None:
        checks.append(("info", "The earbud's volume was put back to where it was before the test."))
    m["plain"] = _plain(verdict, "Volume control from the phone works on this earbud.", "Volume control from the phone has a problem.",
                        checks, {"fail": "Send this report to the earbud maker: the earbud does not follow the phone's volume correctly."})
    return m


# ------------------------------------------------------------------ AVRCP: buttons pressed on the earbud
def build_avrcp_watch(json_bytes, csv_bytes=None, now=None, source_name=None):
    doc, S = _load(json_bytes, ("avrcp-watch",))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cases = [tc for tc in _list(S.get("test_cases")) if isinstance(tc, dict)]
    trace = _dd(S.get("trace"))
    src, trust = _source(json_bytes, S, source_name, now, "AVRCP buttons")
    if not cases:
        trust.append("no Bluetooth trace was recorded, so no SIG test case could be judged (older BluForge or the trace failed)")
    elif trace and not trace.get("ok"):
        trust.append("the Bluetooth trace was incomplete: " + "; ".join(_list(trace.get("notes"))))
    other = [str(f) for f in _list(S.get("fail_reasons")) if str(f).split(":", 1)[0] not in {tc.get("id") for tc in cases}]
    verdict = _tc_verdict(cases, other, "AVRCP", trust)
    t0 = _epoch(S.get("started_at")) or 0.0
    presses = [p for p in _list(S.get("presses")) if isinstance(p, dict)]
    notes = [n for n in _list(S.get("volume_notifications")) if isinstance(n, dict)]
    changed = [n for n in notes if n.get("ctype") == "CHANGED"]
    rel = sorted(_num(p.get("released_after_s")) for p in presses if _num(p.get("released_after_s")) is not None)
    ran = [tc for tc in cases if str(tc.get("verdict")).upper() != "NOT RUN"]
    npass = len([tc for tc in ran if str(tc.get("verdict")).upper() == "PASS"])
    cards = [
        {"kicker": "SIG test cases", "metric": "%d of %d passed" % (npass, len(ran)), "level": verdict["level"],
         "support": "%d not run; see the table." % (len(cases) - len(ran))},
        {"kicker": "Button presses on the air", "metric": str(len(presses)),
         "support": "Keys: %s." % (", ".join(_list(S.get("keys_seen_on_air"))) or "none")},
        {"kicker": "Press to release", "metric": ("longest %s" % _fmt(rel[-1] * 1000, 0, "ms")) if rel else "not measured",
         "support": "The specification requires the release within 2 s of the press."},
        {"kicker": "Volume changes reported", "metric": str(len(changed)),
         "support": "Volume-change notifications from the earbud (its own volume buttons)."},
    ]
    findings = [("Result: %s." % verdict["label"], verdict["detail"])]
    # an observation, not a verdict: a CHANGED notification whose value equals the previous reported value
    same, last = [], None
    for n in notes:
        if n.get("ctype") == "CHANGED" and last is not None and n.get("volume") == last:
            same.append(n.get("volume"))
        last = n.get("volume")
    if same:
        findings.append(("Observation (not graded):", "the earbud reported a volume change %d time(s) with the same value it had already "
                                                      "reported (%s). This can be the earbud's volume already being at its limit; no SIG test "
                                                      "case that BluForge runs grades it." % (len(same), ", ".join(str(x) for x in same))))
    prow = [[{"text": _fmt(_num(p.get("t")) - t0, 1, "s") if _num(p.get("t")) is not None else "-"}, {"text": str(p.get("key"))},
             {"text": _fmt(_num(p.get("released_after_s")) * 1000, 0, "ms") if _num(p.get("released_after_s")) is not None else "no release"},
             _cell("pass" if _num(p.get("released_after_s")) is not None and p["released_after_s"] <= 2.0 else "fail")] for p in presses]
    nrow = [[{"text": _fmt(_num(n.get("t")) - t0, 1, "s") if _num(n.get("t")) is not None else "-"}, {"text": str(n.get("ctype"))},
             {"text": str(n.get("volume"))}] for n in notes]
    sections = [
        {"title": "Bluetooth SIG test cases (AVRCP v1.6.3)", "blocks": [
            {"type": "para", "text": "A person presses the earbud's buttons while BluForge records the Bluetooth trace. For the buttons the "
                                     "earbud is the controller (CT); for volume reports it is the target (TG). Verdicts come from the PASS "
                                     "THROUGH commands and volume notifications in the trace, not from what the computer did with them."},
            _tc_table(cases)]},
    ]
    op = _operator(S)
    if op:
        sections.append(op)
    sections += [
        {"title": "Every button press", "blocks": [
            {"type": "para", "text": "Time from the start of the test. Release = how long after the press the earbud sent the release."},
            {"type": "table", "columns": [("Time", 1.4, "r"), ("Key", 2.4, "l"), ("Release after", 2.0, "r"), ("Within 2 s", 1.6, "c")],
             "rows": prow or [["", "no press was seen", "", ""]], "size": 7.8}]},
        {"title": "Volume notifications from the earbud", "open": False, "blocks": [
            {"type": "para", "text": "INTERIM = the earbud's answer when BluForge asks to be told of changes; CHANGED = the volume changed. Volume 0-127."},
            {"type": "table", "columns": [("Time", 1.4, "r"), ("Type", 2.0, "l"), ("Volume", 1.4, "r")],
             "rows": nrow or [["", "none", ""]], "size": 7.8}]},
        _setup(S, [("Keys the earbud is declared to have", ", ".join(_list(S.get("expected"))) or "none declared"),
                   ("Watch time", _fmt(S.get("duration_s"), 0, "s")),
                   ("Bluetooth trace", "%s frames recorded%s" % (trace.get("frames", "?"), "" if trace.get("ok", True) else
                                                                  " - incomplete: " + "; ".join(_list(trace.get("notes")))))]),
        {"title": "What this test does not cover", "open": False, "blocks": [{"type": "bullets", "items": [
            "Only the keys declared on the test page are graded; a key the earbud has but nobody pressed is listed as missing.",
            "Long presses (hold for fast-forward) are not tested.",
            "This is a pre-qualification check, not a Bluetooth SIG qualification."]}]},
        src,
    ]
    fac = [("Presses", str(len(presses))), ("Test cases", "%d of %d passed" % (npass, len(ran))), ("Started", _utc(S.get("started_at")))]
    m = _model("avrcp-watch", "Earbud buttons test report (AVRCP)", S, verdict, fac, cards, findings, sections, "AVRCP_buttons")
    m["plain"] = plain_buttons(S, verdict, presses, changed)
    return m


# ------------------------------------------------------------------ plain words (first page, for managers)
PLAIN_KEYS = {"PLAY": "Play", "PAUSE": "Pause", "STOP": "Stop", "FORWARD": "Next track", "BACKWARD": "Previous track",
              "FAST_FORWARD": "Fast forward", "REWIND": "Rewind", "VOLUME_UP": "Volume up", "VOLUME_DOWN": "Volume down"}


def _plain(verdict, good, bad, checks, advice):
    lv = verdict["level"]
    if lv == "invalid":
        head = "This test result cannot be trusted, so it says nothing about the earbud."
        adv = "Run the test again. " + verdict["detail"]
    elif lv == "fail":
        head, adv = bad, advice.get("fail", "Look at the items marked PROBLEM, then send this report to the earbud maker.")
    elif lv == "pass" and any(st == "fail" for st, _t in checks):
        head, adv = good.rstrip(".") + ", with one point to look at.", "Look at the item marked PROBLEM and run the test again."
    elif lv == "pass":
        head, adv = good, advice.get("pass", "Nothing to fix.")
    else:
        head = good.rstrip(".") + ", but some checks were not finished."
        adv = advice.get("warn", "Run the test again with someone at the earbud who answers every question on the screen.")
    return {"headline": head, "checks": checks, "advice": adv}


def _answer(S, word):
    for p in _list(_dd(S.get("operator")).get("prompts")):
        if word in str(p.get("text", "")).lower():
            return p.get("answer")
    return None


def plain_hfp(S, verdict):
    hd = "HD voice (wide-band)" if S.get("codec") == "mSBC" else "standard voice (narrow-band)" if S.get("codec") == "CVSD" else None
    checks = [("pass" if S.get("slc_ok") else "fail", "The earbud connected to the phone for calls." if S.get("slc_ok") else
               "The earbud did not connect for calls.")]
    rang = _answer(S, "ringing")
    checks.append(({"ringing": "pass", "not ringing": "fail"}.get(rang, "na"),
                   {"ringing": "It rang when a call came in.", "not ringing": "It did not ring when a call came in."}.get(
                       rang, "Ringing: nobody confirmed it on the screen.")))
    checks.append(("pass" if S.get("dut_answered") else "warn",
                   "Pressing its button answered the call." if S.get("dut_answered") else
                   "The call was not answered from the earbud's button (the test answered it by itself)."))
    heard = _answer(S, "hear")
    checks.append(({"yes": "pass", "no": "fail"}.get(heard, "na"),
                   {"yes": "The person wearing it could hear the call sound.", "no": "The person wearing it could NOT hear the call sound."}.get(
                       heard, "Call sound: nobody confirmed hearing it.")))
    mic_ok = bool(S.get("sco_rx_bytes")) and (S.get("codec") != "mSBC" or bool(S.get("mic_msbc_frames_ok")))
    if S.get("sco_ms") is not None:
        checks.append(("pass" if mic_ok else "fail", "Its microphone sent sound back to the phone." if mic_ok else
                       "Its microphone sent no usable sound back."))
    checks.append(("pass" if S.get("dut_hangup") else "na", "Pressing its button ended the call." if S.get("dut_hangup") else
                   "Ending the call from the earbud was not tried."))
    if hd:
        checks.append(("info", "Call sound quality used: %s." % hd))
    return _plain(verdict, "Phone calls work on this earbud.", "Phone calls have a problem on this earbud.", checks, {})


def plain_buttons(S, verdict, presses, changed):
    seen = set(_list(S.get("keys_seen_on_air")))
    checks = []
    for k in _list(S.get("expected")):
        if k in PLAIN_KEYS:
            checks.append(("pass" if k in seen else "fail", "%s button: %s." % (PLAIN_KEYS[k], "works" if k in seen else "no signal from the earbud")))
    for k in sorted(seen - set(_list(S.get("expected")))):
        checks.append(("pass", "%s button: works." % PLAIN_KEYS.get(k, k.title())))
    late = [p for p in presses if _num(p.get("released_after_s")) is None or p["released_after_s"] > 2.0]
    if presses:
        checks.append(("fail" if late else "pass", "Every press was clean (no button got stuck)." if not late else
                       "%d press(es) were not let go properly: the phone could see the button as stuck." % len(late)))
    checks.append(("pass" if changed else "na", "Its own volume buttons tell the phone the new volume." if changed else
                   "Volume buttons: not pressed during the test."))
    if not checks:
        checks.append(("na", "No button was pressed during the test."))
    return _plain(verdict, "The earbud's buttons work.", "Some of the earbud's buttons have a problem.", checks,
                  {"warn": "Run the test again, press every button once, and click 'done' on the screen."})
