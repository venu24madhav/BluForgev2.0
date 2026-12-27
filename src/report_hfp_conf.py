#!/usr/bin/env python3
"""Customer report (HTML and PDF) of an HFP profile validation run, in the style of the A2DP performance report
(report_a2dp_series.py): the result, key observations, headline cards, key findings, charts, call functions, test set-up, the
KPI table with target and source, test conditions, what was not measured, the method and where the data is.

    model = build(report)          # report = the run's report.json as a dict (conf_report.build(..., "hfp"))

The report never re-grades: verdicts and KPIs are the ones hfp_conf.py gave when the run ended. A KPI that was not measured is
shown as not measured, never as zero. The result of every SIG test case is in testcases.csv, not here.
"""
import re

import conf_runner as cr
import hfp_conf as hf
from report_a2dp import _cell, _safe_name
from report_theme import AMBER, BLUE, GREEN, LIGHT, NAVY

REPORT_TITLE = "HFP Voice Call Performance Report"
CODECS = (("audio_cvsd", "Normal voice (CVSD)", "CVSD"), ("audio_msbc", "HD voice (mSBC)", "mSBC"))

WEAK_DB = -10                  # Read RSSI is 0 inside the ideal range; this far below it, voice packets get lost
CODEC_NO = {"CVSD": 1, "mSBC": 2}
# tests that a weak signal alone can make fail; a failure anywhere else (a button, a command) stays a failure of the DUT
RADIO_TESTS = ("audio_cvsd", "audio_msbc", "audio_lc3swb", "slc_tester", "slc_dut_connect", "other_phones", "call_by_ag")

FUNCTIONS = [   # (procedure, function as the customer knows it, what was verified)
    ("slc_tester", "Hands-free connection, set up by the phone", "The DUT completed the hands-free set-up sequence."),
    ("slc_dut_connect", "Reconnection, initiated by the DUT", "The DUT reconnected to the phone by itself."),
    ("slc_release_tester", "Disconnection by the phone", "The DUT followed the disconnection."),
    ("slc_dut_release", "Disconnection by the DUT", "The DUT closed the connection when requested by the user."),
    ("audio_cvsd", "Call audio, normal voice (CVSD)", "Two-way call audio was established and released."),
    ("audio_msbc", "Call audio, HD voice (mSBC)", "Two-way call audio was established and released."),
    ("audio_lc3swb", "Call audio, super wide band (LC3-SWB)", "The call audio link was established and released."),
    ("incoming_answer", "Incoming call answered and ended on the DUT", "The DUT answered and ended the call."),
    ("incoming_reject", "Incoming call rejected on the DUT", "The DUT rejected the call."),
    ("outgoing_redial", "Last-number redial from the DUT", "The DUT requested the redial."),
    ("call_by_ag", "Call handled on the phone", "The DUT followed calls rejected, answered and ended on the phone."),
    ("volume", "Volume synchronisation", "Speaker and microphone gain were exchanged with the phone."),
    ("indicators", "Phone status updates", "Network, signal and battery updates were accepted."),
    ("other_phones", "Compatibility with other phones", "The DUT connected to a phone with an older or newer feature set."),
    ("sdp_record", "Hands-free service description", "The DUT publishes a valid hands-free service record."),
    ("at_syntax", "Command format", "All commands sent by the DUT were correctly formatted."),
]
KPI_STATUS = {cr.PASS: "pass", cr.FAIL: "fail", hf.BELOW: "warn", hf.NOT_CHECKED: "nm", cr.NA: "na", cr.ERROR: "invalid",
              cr.INCONC: "warn", cr.NOT_RUN: "nm"}
KPI_LABEL = {hf.NOT_CHECKED: "NOT MEASURED", cr.INCONC: "NOT DECIDED"}
LOSS_KPIS = ("Voice packets damaged", "HD voice frames lost")
WHAT = [        # start of the KPI name -> what it means
    ("Hands-Free connection", "Time from the BluForge connection request to the DUT's hands-free channel until the DUT is ready for calls."),
    ("Unexpected disconnections", "Number of times the DUT closed the hands-free connection without being asked to."),
    ("HD voice agreed", "The phone and the DUT agreed on the HD voice codec for the call."),
    ("Codec agreement time", "Time taken by the DUT to confirm the voice codec proposed by the phone."),
    ("Call audio link set-up", "Time to open the voice link after the codec is agreed. The caller hears nothing during this time."),
    ("Audio link type", "Type and radio settings of the voice link. They determine whether lost voice packets can be repeated."),
    ("Microphone audio reaches", "Audio arrives from the DUT's microphone while the phone sends audio to its speaker."),
    ("Microphone audio dropouts", "Interruptions in the microphone audio that are long enough to be audible to the caller."),
    ("Voice packets damaged", "Share of the DUT's voice packets that arrived damaged or not at all. High values are heard as clicks or gaps."),
    ("HD voice frames lost", "Share of the DUT's HD voice frames that arrived damaged or not at all. High values are heard as clicks or gaps."),
    ("Audio delay", "Time the DUT adds to the conversation, speaker and microphone path together. High values make callers talk over each other."),
    ("Voice quality estimate", "Predicted listening quality of speech from the DUT to the phone, on a scale from 1 (bad) to 5 (excellent), after the "
                               "voice codec and the losses on the radio link. It does not include the DUT's microphone or speaker."),
    ("Call audio", "Call audio over the voice link with this codec."),
    ("Calls handled", "The DUT follows the state of calls that are handled on the phone."),
    ("Incoming call answered", "The user can answer and end a call with the DUT's own controls."),
    ("Incoming call rejected", "The user can reject a call with the DUT's own controls."),
    ("Last number redial", "The user can redial the last number with the DUT's own controls."),
    ("Volume", "The call volume shown on the phone and the volume of the DUT stay the same."),
    ("Network", "The DUT accepts the phone's status information without disturbing the connection."),
    ("Device reconnects", "The DUT returns to the phone without user action on the phone."),
    ("Commands", "Share of the DUT's commands that follow the format defined by the specification."),
]
GROUPS = {"Connection": "Connection and stability", "Calls": "Call control and phone functions", "Volume": "Call control and phone functions",
          "Phone status": "Call control and phone functions", "Reconnection": "Call control and phone functions",
          "Commands": "Call control and phone functions"}
SHORT = {"Device reconnects to the phone by itself": "The DUT reconnects to the phone by itself",
         "Hands-Free connection ready (link + set-up commands)": "Time to call-ready",
         "HD voice agreed for the call (codec negotiation)": "HD voice agreed for the call",
         "Voice packets damaged or lost on the radio link (reported by the radio)": "Voice packets lost or damaged",
         "Voice quality estimate, microphone direction (codec and radio link only)": "Voice quality estimate, DUT to phone (codec and radio link only)"}
NOT_MEASURED = [
    ("Sound of the DUT's speaker and microphone", "The voice quality estimate covers the codec and the radio link only. The acoustic quality "
                                                  "requires a measurement microphone at the DUT's speaker and a sound source at its microphone."),
    ("Voice quality towards the DUT", "The audio received by the DUT cannot be observed over the Bluetooth link; it requires a recording of the DUT's "
                                      "speaker."),
    ("Noise reduction and echo cancellation", "Requires defined background noise and an acoustic test set-up."),
    ("Over-the-air retransmissions", "Not reported by the controller to the host; their effect is visible in the voice packet loss."),
]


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


def _dut(text):
    """The wording of the KPI list ("the device", a raw command) in the wording of this report ("the DUT")."""
    text = re.sub(r"\b(?:the |The )?device('s)?\b", lambda m: "the DUT" + (m.group(1) or ""), str(text))
    return re.sub(r" \(AT\+BCS=\d\)", "", text)


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _ms(x):
    return "not measured" if x is None else "%.1f s" % (x / 1000.0) if x >= 10000 else "%.0f ms" % x


def _title(p):
    return next((t for k, t, _w in FUNCTIONS if k == p["procedure"]), p.get("title") or p["procedure"])


def _why(p):
    """The reason for a result that is not a pass, in one line."""
    want = False if p["verdict"] == cr.FAIL else None
    c = next((c for c in p.get("checks") or [] if c["ok"] is want), None)
    if c:
        nm, sp = _spec_of(c["name"], hf.PROCEDURES.get(p["procedure"], {}).get("spec", "").split(", ")[0])
        return "%s: %s (%s)" % (nm, c.get("detail"), sp)
    return p.get("reason") or "no detail recorded"


def _weak(by):
    """The lowest signal reading of the call audio tests when it is too low for a fair test, else None."""
    v = [_num((p.get("evidence") or {}).get("rssi")) for p in by.values()]
    v = [x for x in v if x is not None]
    return min(v) if v and min(v) <= WEAK_DB else None


def _by_signal(p, drops):
    """True when a weak signal can explain why this test failed: a radio test, or the connection was lost during it."""
    return p["procedure"] in RADIO_TESTS or p["procedure"] in drops or any(
        c["ok"] is False and "connection lost" in str(c.get("detail")) for c in p.get("checks") or [])


def _missed(kp):
    """'2 KPIs missed an industry target: ...' or ''."""
    below = [k for k in kp if k["verdict"] == hf.BELOW]
    if not below:
        return ""
    return " %d KPI%s missed an industry target: %s." % (len(below), "" if len(below) == 1 else "s", ", ".join(
        "%s (%s)" % (_dut(SHORT.get(k["kpi"], k["kpi"])).split(" (")[0].lower().replace("dut", "DUT"), k["area"]) for k in below[:4]))


def _verdict(procs, kp, drops=()):
    by, by_name = {}, {p["procedure"]: p for p in procs}
    for p in procs:
        by.setdefault(p["verdict"], []).append(p)
    ran = [p for p in procs if p["verdict"] not in (cr.NOT_RUN, cr.NA)]
    n = len(by.get(cr.NOT_RUN, []))
    sub = ("%d test%s not run (user action at the DUT required, or not selected). They are not covered by this result." % (
        n, " was" if n == 1 else "s were")) if n else ""
    if by.get(cr.ERROR):
        return {"level": "invalid", "label": "RESULT NOT VALID", "sub": sub,
                "detail": "The test equipment had a problem in: %s. Repeat the test." % ", ".join(_title(p) for p in by[cr.ERROR])}
    weak = _weak(by_name)
    own = [p for p in by.get(cr.FAIL, []) if weak is None or not _by_signal(p, drops)]
    if by.get(cr.FAIL) and not own:
        return {"level": "invalid", "label": "RESULT NOT VALID", "sub": sub,
                "detail": "The signal of the DUT was too weak (%d dB from the ideal range), so failed tests cannot be attributed to the DUT. Place the "
                          "DUT closer and repeat the test. Failed: %s." % (weak, ", ".join(_title(p) for p in by[cr.FAIL]))}
    if by.get(cr.FAIL):
        return {"level": "fail", "label": "FAIL", "sub": sub,
                "detail": "; ".join("%s: %s" % (_title(p), _why(p)) for p in own[:3]) + "." + _missed(kp) + (
                    " The signal was weak (%d dB from the ideal range): repeat the audio tests with the DUT closer." % weak if weak is not None else "")}
    if not ran:
        return {"level": "warn", "label": "NOT RUN", "detail": "No test could be run on this DUT.", "sub": sub}
    if by.get(cr.INCONC):
        return {"level": "warn", "label": "INCOMPLETE", "sub": sub, "detail": "%d of %d tests passed; no decision for: %s.%s" % (
            len(by.get(cr.PASS, [])), len(ran), ", ".join(_title(p) for p in by[cr.INCONC]), _missed(kp))}
    d = "All %d completed tests passed their %s checks." % (len(ran), hf.SPEC)
    if _missed(kp):
        d += _missed(kp)
    elif any(k["verdict"] == cr.PASS for k in kp):
        d += " Every measured KPI is within its target."
    return {"level": "pass", "label": "PASS", "detail": d, "sub": sub}


def _loss(e, codec):
    v = hf.voice_loss(codec, e.get("audio"))
    return v[0] if v else None


def _audio(by):
    """[(area, short name, evidence)] of the codecs whose call audio ran."""
    return [(area, short, by[p].get("evidence") or {}) for p, area, short in CODECS
            if p in by and by[p]["verdict"] not in (cr.NOT_RUN, cr.NA, cr.ERROR)]


def _delay_ms(e):
    """(lowest, highest) delay of the DUT in ms; lowest is None when only an upper bound is known, (None, None) = not measured."""
    d = e.get("delay") or {}
    if _num(d.get("ms")) is None:
        return None, None
    own = d.get("own_ms")
    return (max(0.0, d["ms"] - own[1]), max(0.0, d["ms"] - own[0])) if own else (None, d["ms"])


def _delay_text(lo, hi):
    return "at most %.0f ms" % hi if lo is None else "%.0f to %.0f ms" % (lo, hi)


def _facts(by, prof, kp):
    rf, slc = _num(prof.get("rfcomm_ms")), _num(((by.get("slc_tester") or {}).get("evidence") or {}).get("slc_ms"))
    calls = [p for p in ("incoming_answer", "incoming_reject", "outgoing_redial", "call_by_ag") if p in by
             and by[p]["verdict"] not in (cr.NOT_RUN, cr.NA)]
    return {"rf": rf, "slc": slc, "ready": rf + slc if rf is not None and slc is not None else None, "audio": _audio(by), "calls": calls,
            "calls_ok": [p for p in calls if by[p]["verdict"] == cr.PASS], "drops": prof.get("link_drops") or []}


def _signal(f):
    v = [e["rssi"] for _a, _s, e in f["audio"] if _num(e.get("rssi")) is not None]
    if not v:
        return [{"text": "Signal strength", "bold": True}, {"text": "Not measured."}, _cell("nm")]
    weak = min(v) <= WEAK_DB
    return [{"text": "Signal strength", "bold": True}, {"text": "%s, %d dB from the ideal range of the test radio.%s" % (
        "Weak" if weak else "Good", min(v), " Packet loss and voice quality can improve with the DUT closer; repeat the test before judging them."
        if weak else "")}, _cell("warn" if weak else "pass")]


def _cards(f, kp):
    ready = next((KPI_STATUS.get(k["verdict"]) for k in kp if k["kpi"].startswith("Hands-Free connection")), None)
    c = [{"kicker": "Time to call-ready", "metric": _ms(f["ready"]), "level": ready,
          "support": "From the connection request until the DUT is ready for calls."}]
    q = [(s, e["quality"]) for _a, s, e in f["audio"] if _num((e.get("quality") or {}).get("mos")) is not None]
    c.append({"kicker": "Voice quality estimate", "metric": ("%.1f of 5" % q[-1][1]["mos"]) if q else "not measured",
              "support": ("%s, from the DUT to the phone: codec and radio link only.%s" % (
                  {"mSBC": "HD voice", "CVSD": "Normal voice"}[q[-1][0]], " Normal voice: %.1f." % q[0][1]["mos"] if len(q) > 1 else ""))
              if q else "The estimate could not be made in this test."})
    ls = [(s, _loss(e, CODEC_NO[s])) for _a, s, e in f["audio"] if _loss(e, CODEC_NO[s]) is not None]
    c.append({"kicker": "Voice packet loss", "metric": "%.1f %%" % max(x for _s, x in ls) if ls else "not measured",
              "level": "warn" if any(k["verdict"] == hf.BELOW and k["kpi"].startswith(LOSS_KPIS) for k in kp) else None,
              "support": "Highest value of all voice codecs. Target: at most %s %%. " % hf.KPI_PKT_ERR_PCT + ", ".join("%s: %.1f %%" % x for x in ls) + "." if ls else
              "Not reported by the test radio."})
    c.append({"kicker": "Call functions", "metric": "%d of %d" % (len(f["calls_ok"]), len(f["calls"])) if f["calls"] else "not run",
              "level": ("pass" if len(f["calls_ok"]) == len(f["calls"]) else "fail") if f["calls"] else None,
              "support": "Call functions tested with the expected result. Unexpected disconnections: %d." % len(f["drops"])})
    return [{k: v for k, v in x.items() if v is not None} for x in c]


def _sentences(f, procs, verdict, kp):
    """(key observations, key findings)"""
    obs, fin = [], [("Result: %s." % verdict["label"], verdict["detail"])]
    for p in procs:
        if p["verdict"] in (cr.FAIL, cr.INCONC, cr.ERROR):
            obs.append(("fail" if p["verdict"] == cr.FAIL else "warn", "%s: %s." % (_title(p), _why(p))))
    if f["ready"] is not None:
        obs.append(("info", "The DUT was ready for calls %s after the connection request." % _ms(f["ready"])))
        fin.append(("Connection:", "Time to call-ready: %s, of which %s for the hands-free channel and %s for the hands-free set-up sequence." % (
            _ms(f["ready"]), _ms(f["rf"]), _ms(f["slc"]))))
    if f["audio"]:
        names = " and ".join(a[0].lower() + a[1:] if a.startswith("Normal") else a for a, _s, _e in f["audio"])
        obs.append(("info", "Call audio was tested with %s." % names))
        fin.append(("Call audio:", " ".join("%s: codec agreed in %s, voice link open in %s." % (
            a, _ms(_num(e.get("bcs_ms"))), _ms(_num(e.get("sco_ms")))) if _num(e.get("bcs_ms")) is not None else
            "%s: voice link open in %s." % (a, _ms(_num(e.get("sco_ms")))) for a, _s, e in f["audio"])))
    ls = [(a, _loss(e, CODEC_NO[s]), (e.get("audio") or {}).get("dropouts")) for a, s, e in f["audio"]]
    if any(x[1] is not None for x in ls):
        t = "; ".join("%s %.1f %%" % (a, x) for a, x, _d in ls if x is not None)
        dr = [d for _a, _x, d in ls if d is not None]
        over = any(x > hf.KPI_PKT_ERR_PCT for _a, x, _d in ls if x is not None)
        goal = "%s the target of at most %s %%" % ("above" if over else "within", hf.KPI_PKT_ERR_PCT)
        obs.append(("warn" if over else "info", "Voice packet loss: %s, %s.%s" % (
            t, goal, " No pause in the microphone audio was longer than %d ms." % hf.KPI_DROPOUT_MS if dr and not any(dr) else
            " %d pause(s) longer than %d ms were recorded." % (sum(dr), hf.KPI_DROPOUT_MS) if dr else "")))
        fin.append(("Voice packet loss:", "%s of the DUT's voice packets arrived damaged or not at all, %s.%s" % (t, goal, _sample(f))))
    q = [(a, e["quality"]) for a, _s, e in f["audio"] if _num((e.get("quality") or {}).get("mos")) is not None]
    if q:
        t = "; ".join("%s %.1f" % (a, x["mos"]) for a, x in q)
        obs.append(("info", "Voice quality estimate on a scale of 1 to 5: %s (codec and radio link only)." % t))
        fin.append(("Voice quality:", "%s. Without packet loss the codecs reach %s. Calculated from a separate recording of the call, which lost %s of the voice. "
                    "The DUT's microphone and speaker are not included." % (t, " and ".join("%.1f" % x["mos_no_loss"] for _a, x in q),
                                                                            " and ".join("%s %%" % x.get("lost_pct") for _a, x in q))))
    d = [(a, _delay_ms(e), e.get("delay")) for a, _s, e in f["audio"] if e.get("delay")]
    if d:
        good = ["%s %s" % (a, _delay_text(lo, hi)) for a, (lo, hi), _r in d if hi is not None]
        miss = [(a, _dut(r.get("reason"))) for a, (_lo, v), r in d if v is None]
        t = "Audio delay of the DUT: %s." % "; ".join(good) if good else "Audio delay of the DUT: not measured."
        obs.append(("info", t))
        fin.append(("Audio delay:", ("; ".join(good) + ", speaker and microphone path together." if good else "") + "".join(
            " %s: not measured, %s." % x for x in miss)))
    if f["calls"]:
        ok = len(f["calls_ok"]) == len(f["calls"])
        obs.append(("pass" if ok else "fail", "%d of %d tested call functions gave the expected result." % (len(f["calls_ok"]), len(f["calls"]))))
    obs.append(("warn", "The DUT closed the connection unexpectedly %d time(s)." % len(f["drops"])) if f["drops"] else
               ("pass", "No unexpected disconnections were recorded."))
    fin.append(("Stability:", "%d unexpected disconnection(s) during the test." % len(f["drops"])))
    nr = [_title(p) for p in procs if p["verdict"] == cr.NOT_RUN]
    if nr:
        obs.append(("na", "Not tested in this run: %s." % "; ".join(nr)))
    return obs, [x for x in fin if x[1].strip()]


def _sample(f):
    s = sorted({_num((e.get("audio") or {}).get("seconds")) for _a, _s, e in f["audio"]} - {None})
    return " Measured over %s s of call audio per codec." % " / ".join("%g" % x for x in s) if s else ""


def _bars(title, desc, unit, dec, groups):
    return {"type": "bars", "spec": {"title": title, "desc": desc, "unit": unit, "decimals": dec, "groups": groups}}


def _bar(n, c, v):
    return {"name": n, "color": c, "value": v}


def _charts(f):
    out, conn = [], []
    if f["ready"] is not None:
        conn.append(_bars("Time to call-ready", "From the BluForge connection request until the DUT is ready for calls. 1) Channel: opening the "
                          "hands-free channel. 2) Set-up: exchange of the supported features and the phone status. Lower values are better.",
                          "ms", 0, [{"label": "DUT", "bars": [_bar("Channel", NAVY, f["rf"]), _bar("Set-up", LIGHT, f["slc"]),
                                                              _bar("Total", GREEN, f["ready"])]}]))
    au = [(a, e) for a, _s, e in f["audio"] if _num(e.get("sco_ms")) is not None]
    if au:
        conn.append(_bars("Call audio set-up by voice codec", "Codec agreement: until the DUT confirms the codec proposed by the phone. Voice link: "
                          "until the audio link is open. Lower values are better.", "ms", 0,
                          [{"label": a.replace(" voice", ""), "bars": [_bar("Codec agreement", NAVY, _num(e.get("bcs_ms"))), _bar("Voice link", BLUE, _num(e.get("sco_ms")))]}
                           for a, e in au]))
    if conn:
        out.append({"title": "Connection and call set-up", "blocks": conn})
    vq = []
    q = [(a, e["quality"]) for a, _s, e in f["audio"] if _num((e.get("quality") or {}).get("mos")) is not None]
    if q:
        vq.append(_bars("Voice quality estimate by voice codec", "Predicted listening quality of speech from the DUT to the phone, 1 (bad) to 5 "
                        "(excellent), calculated with ViSQOL. In this test: with the voice packets lost in a separate recording of the call, "
                        "so not the same packets as in the packet loss chart. Codec limit: the best this codec "
                        "can reach. The DUT's microphone and speaker are not included. Higher values are better.", "", 1,
                        [{"label": a.replace(" voice", ""), "bars": [_bar("In this test", GREEN, x["mos"]), _bar("Codec limit", LIGHT, x["mos_no_loss"])]} for a, x in q]))
    ls = [(a, _loss(e, CODEC_NO[s])) for a, s, e in f["audio"]]
    if any(x is not None for _a, x in ls):
        vq.append(_bars("Voice packet loss by voice codec", "Share of the DUT's voice packets that arrived damaged or not at all. Lower values are "
                        "better.", "%", 1, [{"label": a.replace(" voice", ""), "bars": [_bar("Lost or damaged", AMBER, x)]} for a, x in ls]))
    d = [(a, _delay_ms(e), e["delay"]) for a, _s, e in f["audio"] if e.get("delay")]
    if any(hi is not None for _a, (_lo, hi), _r in d):
        bound = any(hi is not None and lo is None for _a, (lo, hi), _r in d)
        vq.append(_bars("Audio delay of the DUT by voice codec", "Time the DUT adds to the conversation, speaker and microphone path together. The "
                        "delay of the test system varies from call to call, so the delay of the DUT lies between the lowest and the highest value.%s "
                        "Lower values are better." % (" Where only the highest value is shown, it includes the delay of the test system." if bound else ""),
                        "ms", 0, [{"label": a.replace(" voice", ""), "bars": [_bar("Lowest", LIGHT, lo), _bar("Highest", NAVY, hi)]}
                                  for a, (lo, hi), _r in d]))
    nm = ["%s: audio delay not measured; %s." % (a, _dut(r.get("reason"))) for a, (_lo, v), r in d if v is None]
    if nm:
        vq.append({"type": "bullets", "items": nm})
    if vq:
        out.append({"title": "Voice quality and delay", "blocks": vq})
    return out


def _functions(by):
    rows = []
    for p, title, ok in FUNCTIONS:
        r = by.get(p)
        if r is None:
            continue
        v = r["verdict"]
        chip = {cr.PASS: _cell("pass"), cr.FAIL: _cell("fail"), cr.INCONC: _cell("warn", "NOT DECIDED"), cr.ERROR: _cell("warn", "TEST PROBLEM"),
                cr.NA: _cell("na", "NOT SUPPORTED")}.get(v, _cell("nm", "NOT RUN"))
        text = ok if v == cr.PASS else "The DUT does not offer this function." if v == cr.NA else _why(r)
        rows.append([{"text": title, "bold": True}, {"text": text}, chip])
    return rows


def _capabilities(prof):
    feats = set(prof.get("hf_brsf_names") or prof.get("sdp_feature_names") or [])
    yes = lambda b: "Supported" if b else "Not supported"  # noqa: E731
    return [("Hands-Free Profile version", prof.get("version") or "Not recorded"), ("Three-way calling", yes("three-way calling" in feats)),
            ("Caller ID", yes("caller ID" in feats)), ("Echo cancellation / noise reduction", yes("EC/NR" in feats)),
            ("Voice assistant", yes("voice recognition" in feats)), ("Remote volume control", yes("remote volume" in feats)),
            ("Battery level reporting", yes(bool(prof.get("hf_indicators")) or "HF indicators" in feats)),
            ("Enhanced call status and control", yes(bool(feats & {"enhanced call status", "enhanced call control"})))]


def build(report):
    run, prof = report.get("run") or {}, report.get("dut_profile") or {}
    procs = report.get("procedures") or []
    by = {p["procedure"]: p for p in procs}
    tcs = report.get("testcases") or []
    kp = report.get("kpis")
    if kp is None:                                   # a report.json written before the KPIs existed
        kp = hf.kpis(by, prof)
    ver = (report.get("tool") or {}).get("version", "?")
    name, addr = prof.get("name") or "", prof.get("addr") or run.get("addr") or "unknown address"
    who = "%s (%s)" % (name, addr) if name else addr
    utc = lambda x: str(x)[:19].replace("T", " ") + " UTC" if x else "Not recorded"  # noqa: E731
    f = _facts(by, prof, kp)
    verdict = _verdict(procs, kp, f["drops"])
    obs, findings = _sentences(f, procs, verdict, kp)
    ran = [p for p in procs if p["verdict"] not in (cr.NOT_RUN, cr.NA)]
    todo = [p for p in procs if p["verdict"] != cr.NA]
    codecs = ", ".join(s for _a, s, _e in f["audio"]) or "none tested"
    person = run.get("operator") in ("gui", "tty")
    tr = run.get("trace") or {}

    rows, area, n = [], None, 0
    for k in kp:
        if GROUPS.get(k["area"], k["area"]) != area:
            area, n = GROUPS.get(k["area"], k["area"]), n + 1
            rows.append({"group": "%d. %s" % (n, area)})
        src = k["source"] if k["basis"] == "spec" else "Industry target" + ("" if k["source"] == hf.INDUSTRY else " (%s)" % k["source"])
        rows.append([{"text": _dut(SHORT.get(k["kpi"], k["kpi"])), "bold": True}, {"text": _dut(k["measured"])}, {"text": _dut(k["target"])}, {"text": src},
                     _cell(KPI_STATUS.get(k["verdict"], "info"), KPI_LABEL.get(k["verdict"], k["verdict"])),
                     {"text": next((w for s, w in WHAT if k["kpi"].startswith(s)), "")}])
    covered = len([t for t in tcs if (t.get("coverage") or "none") != "none"])
    setup = [("Device under test (DUT)", who), ("Voice codecs tested", codecs),
             ("Tests completed", "%d of %d" % (len(ran), len(todo))),
             ("User action at the DUT", "Yes, a person operated the DUT" if person else "No; tests that need one were not run"),
             ("Test signal", "Quiet tone and frequency sweeps"),
             ("Test radio", "hci%s, acting as the phone (Audio Gateway)" % run.get("hci", "?")),
             ("Test system", "%s, BluForge %s" % (run.get("host") or "not recorded", ver)),
             ("Started", utc(run.get("started"))), ("Finished", utc(run.get("finished")))]
    cond = [[{"text": "Number of runs", "bold": True}, {"text": "One run. Times can vary between runs; repeat the test before comparing two devices "
                                                               "or firmware versions."}, _cell("info")],
            [{"text": "Test distance recorded", "bold": True}, {"text": "No. Results obtained at different distances are not comparable."}, _cell("warn")],
            _signal(f),
            [{"text": "User action available", "bold": True}, {"text": "Yes" if person else "No. Functions operated on the DUT were not tested."},
             _cell("pass" if person else "info")],
            [{"text": "Bluetooth trace", "bold": True}, {"text": ("Recorded, but incomplete: %s." % "; ".join(str(x) for x in tr["notes"]) if tr.get("notes") else
                                                              "Recorded for the complete test.") if tr.get("file") else "Not recorded."},
             _cell("pass" if tr.get("file") and not tr.get("notes") else "warn")]]
    method = ["BluForge acts as the phone. Connection and set-up times are measured on the BluForge host clock and include its own processing time; "
              "compare devices on the same BluForge unit. Voice packet loss comes from the numbering of the HD voice frames and the report of the test radio; the higher value counts.",
              "A target taken from the %s specification names its section. An industry target is applied by BluForge where the specification sets no "
              "number; missing it is not a specification failure." % hf.SPEC]
    if any(e.get("quality") for _a, _s, e in f["audio"]):
        method.append("Voice quality estimate: recorded speech is passed through the same voice codec, the packets lost in a separate recording of the same call "
                      "are removed, "
                      "and the result is compared with the original by ViSQOL. It is an estimate, not a listening test.")
    if any(e.get("delay") for _a, _s, e in f["audio"]):
        method.append("Audio delay: the DUT plays short, quiet test sounds and its microphone picks them up again. A DUT that cancels its own echo "
                      "completely cannot be measured in this way and is reported as not measured. The delay of the test system is taken out as "
                      "a range, and the target is judged only when the whole range is on one side of it.")
    method.append("Conformance: the tests cover %d of the %d Hands-Free test cases of the Bluetooth SIG. This is a pre-check, not a Bluetooth SIG "
                  "qualification. The result of every test case is in testcases.csv." % (covered, len(tcs)))
    stamp = run.get("stamp") or str(run.get("started") or "")[:10]
    sections = _charts(f) + [
        {"title": "Call functions", "blocks": [
            {"type": "table", "columns": [("Function", 4.2, "l"), ("Observation", 8.0, "l"), ("Status", 2.0, "c")], "rows": _functions(by), "size": 7.8}]},
        {"title": "Test set-up", "blocks": [{"type": "kv", "rows": setup}]},
        {"title": "Performance KPIs", "blocks": [
            {"type": "para", "text": "Each KPI is assessed against its target. NOT MEASURED and NOT DECIDED are neither a pass nor a "
                                     "failure of the DUT."},
            {"type": "table", "columns": [("KPI", 3.2, "l"), ("Measured", 3.1, "l"), ("Target", 1.9, "l"), ("Target from", 2.2, "l"),
                                          ("Status", 2.0, "c"), ("What it means", 4.6, "l")], "rows": rows, "size": 7.4}]},
        {"title": "Capabilities reported by the DUT", "blocks": [{"type": "kv", "rows": _capabilities(prof)}]},
        {"title": "Test conditions", "blocks": [
            {"type": "para", "text": "Test conditions do not grade the DUT. They indicate whether the result can be compared with another device or "
                                     "firmware version."},
            {"type": "table", "columns": [("Condition", 3.2, "l"), ("Detail", 9.2, "l"), ("Status", 1.8, "c")], "rows": cond, "size": 7.6}]},
        {"title": "Outside the scope of this test", "blocks": [
            {"type": "table", "columns": [("Item", 3.2, "l"), ("Reason", 11.0, "l")], "rows": NOT_MEASURED, "size": 7.6}]},
        {"title": "Measurement method", "blocks": [{"type": "bullets", "items": method}]},
        {"title": "Traceability", "blocks": [{"type": "kv", "rows": [
            ("Result files", "report.json, testcases.csv" + (", " + tr["file"] if tr.get("file") else "")), ("Test identifier", stamp or "Not recorded")]}]},
    ]
    return {"kind": "hfp-conformance", "title": REPORT_TITLE, "subtitle": "Device under test: " + who, "verdict": verdict,
            "plain": {"headline": verdict["label"], "checks": obs, "advice": ""}, "cards": _cards(f, kp), "findings": findings,
            "filename": "BluForge_HFP_%s_%s" % (_safe_name(name or addr), stamp),
            "footer": "BluForge %s | %s | %s | Candela Technologies" % (ver, REPORT_TITLE, who),
            "facts": [("Tests", "%d of %d" % (len(ran), len(todo))), ("Voice codecs", codecs), ("HFP version", prof.get("version") or "not recorded"),
                      ("Started", utc(run.get("started")))],
            "sections": sections}
