#!/usr/bin/env python3
"""The HFP report for a customer's engineer, in the layout of the A2DP report (report_a2dp_customer.py): KPI tables, then graphs.

    model, html_bytes, pdf_bytes, pages = make(report, trace_path)

report = the run's report.json (dict); trace_path = its packet capture (btsnoop). Times, commands and voice packets are read from the
capture, over the whole length of every voice link; the signal level, the voice quality estimate and what a person heard come from the
run (the signal level from the capture when it has readings). Averages only, no median or percentile, and no overall grade. A problem of the device is under "Key Observations"; a step that was
not done has no row.
"""
import re

import conf_trace as tr
import report_a2dp_customer as A
import report_conf_parts as P
import report_hfp_conf as H
from report_a2dp import ReportError, _safe_name
from report_theme import AMBER, LIGHT, NAVY

TITLE = "HFP Voice Call Performance Report"
CODECS = (("audio_cvsd", "CVSD", "Normal voice (CVSD)"), ("audio_msbc", "mSBC", "HD voice (mSBC)"))
BCS = {1: "CVSD", 2: "mSBC", 3: "LC3-SWB"}
SLC = ("AT+BRSF", "AT+BAC", "AT+CIND", "AT+CMER", "AT+CHLD=?")
WEAK_DB = H.WEAK_DB
FLAGGED = "RX packets the radio marked as damaged, incomplete or lost"
# part of a stored check name -> (call, who acts, command the device sends)
CALLS = (("ringing call rejected on the phone", "Incoming call, rejected", "Phone", ""), ("call answered on the phone", "Incoming call, answered", "Phone", ""),
         ("end of the call by the phone", "Call ended", "Phone", ""), ("call dialled on the phone", "Outgoing call", "Phone", ""),
         ("answers the call with ATA", "Incoming call, answered", "Device", "ATA"), ("ends the call with AT+CHUP", "Call ended", "Device", "AT+CHUP"),
         ("rejects the alerting call", "Incoming call, rejected", "Device", "AT+CHUP"), ("AT+BLDN", "Last number redial", "Device", "AT+BLDN"))


class NoData(ReportError):
    """The capture holds no hands-free connection."""


# ------------------------------------------------------------------ the packet capture
def _rfcomm(p):
    """(control byte, dlci, data) of an RFCOMM frame, or None."""
    if len(p) < 4 or not p[0] & 1:
        return None
    long_ = not p[2] & 1
    n, h = (int.from_bytes(p[2:4], "little") >> 1, 4) if long_ else (p[2] >> 1, 3)
    if p[1] == 0xFF:                                                                   # UIH with a credit byte
        h += 1
    return p[1] & 0xEF, p[0] >> 2, bytes(p[h:h + n])


def read_capture(path, addr, channel):
    """{links, slc, voice, lines, sizes}: connections, hands-free set-ups, voice links with their packets, and every AT line."""
    want = bytes.fromhex(addr.replace(":", ""))[::-1]
    links, slcs, voice, lines, sizes = [], [], [], [], {"tx": [], "rx": []}
    asked = link = sco = req = bcs = sabm = None
    known, psm3, pend = set(), set(), {}
    for t, op, _i, d in tr.read_btsnoop(path):
        if op == 2 and d[:2] == b"\x05\x04" and d[3:9] == want:
            asked = (t, "tester")
        elif op == 2 and d[:2] in (b"\x28\x04", b"\x3d\x04", b"\x29\x04", b"\x43\x04"):    # Set-up / Accept Synchronous Connection
            req = t
        elif op == 3 and d[0] == 0x04 and d[2:8] == want and d[11] == 1:
            asked = (t, "dut")
        elif op == 3 and d[0] == 0x03 and d[5:11] == want:
            if d[2] == 0:
                link = {"by": asked[1] if asked else None, "asked": asked[0] if asked else None, "up": t, "enc": None, "handle": int.from_bytes(d[3:5], "little") & 0xFFF,
                        "cipher": None, "bits": None, "type": d[11]}
                links.append(link)
                sabm = None
            asked = None
        elif op == 3 and d[0] == 0x08 and link and d[2] == 0 and d[5] and not link["enc"]:
            link.update(enc=t, cipher=A.CIPHERS.get(d[5]))
        elif op == 3 and d[0] == 0x0E and d[3:5] == b"\x08\x14" and d[5] == 0 and link:
            link["bits"] = link["bits"] or d[8] * 8
        elif op == 3 and d[0] == 0x0E and d[3:5] == b"\x05\x14" and d[5] == 0 and sco:     # Read RSSI
            sco["rssi"].append(int.from_bytes(d[8:9], "little", signed=True))
        elif op == 3 and d[0] == 0x2C and d[5:11] == want:                             # Synchronous Connection Complete
            if d[2] == 0:
                sco = {"rssi": [], "up": t, "handle": int.from_bytes(d[3:5], "little") & 0xFFF, "setup_ms": (t - req) * 1000 if req else None, "end": None, "tx": [], "rx": [],
                       "agree_ms": bcs["ms"] if bcs else None, "codec": BCS.get(bcs["id"]) if bcs else "CVSD",
                       "type": A.LINK_TYPES.get(d[11]), "interval": d[12], "window": d[13], "rx_len": int.from_bytes(d[14:16], "little"), "tx_len": int.from_bytes(d[16:18], "little")}
                voice.append(sco)
            req = bcs = None
        elif op == 3 and d[0] == 0x05:
            h = int.from_bytes(d[3:5], "little") & 0xFFF
            if sco and h == sco["handle"]:
                sco["end"], sco = t, None
            elif link and h == link["handle"]:
                link["end"], link = t, None
        elif op in (6, 7) and sco and int.from_bytes(d[:2], "little") & 0xFFF == sco["handle"]:
            sco["tx" if op == 6 else "rx"].append((t, (d[1] >> 4) & 3, len(d) - 3))
        elif op in (4, 5) and (d[1] >> 4) & 3 != 1 and len(d) > 11:
            side, cid, p = "tx" if op == 4 else "rx", int.from_bytes(d[6:8], "little"), d[8:]
            if cid == 1:
                if p[0] == 2 and p[4:6] == b"\x03\x00":                                # an RFCOMM channel is asked for: both ends of it are kept
                    pend[p[1]] = (side, int.from_bytes(p[6:8], "little"))
                elif p[0] == 3 and p[1] in pend and p[8:10] == b"\0\0":
                    s, scid = pend.pop(p[1])
                    psm3 |= {({"tx": "rx", "rx": "tx"}[s], scid), (s, int.from_bytes(p[4:6], "little"))}
                continue
            f = _rfcomm(p) if cid >= 0x40 else None
            if not f or (psm3 and (side, cid) not in psm3 and (side, cid) not in known):
                continue
            ctl, dlci, data = f
            if ctl == 0x2F and dlci and dlci >> 1 == channel or ctl == 0x2F and dlci and side == "rx":
                sabm = t
            text = data.decode("latin-1") if ctl == 0xEF and dlci else ""
            if not (text.startswith("AT") or text.startswith("\r\n")):
                continue
            known.add((side, cid))
            sizes[side].append(int.from_bytes(d[2:4], "little"))
            for ln in [x for x in re.split(r"[\r\n]+", text) if x]:
                lines.append((t, side, ln))
                if side == "tx" and ln.startswith("+BCS:"):
                    bcs = {"t": t, "id": int(ln[5:]), "ms": None}
                elif side == "rx" and ln.startswith("AT+BCS=") and bcs:
                    bcs["ms"] = (t - bcs["t"]) * 1000
                elif side == "rx" and ln.startswith("AT+BRSF"):
                    own = link if link and link["by"] == "dut" and not link.get("used") else None
                    if link:
                        link["used"] = True
                    slcs.append({"first": t, "last": None, "link": own, "sabm": sabm, "cmds": [], "own": 0.0})
                    sabm = None
                if side == "rx" and slcs and ln.startswith(SLC):
                    slcs[-1]["cmds"].append(ln)
                    slcs[-1].update(wait=True, asked=t)
                elif side == "tx" and slcs and ln in ("OK", "ERROR") and slcs[-1].get("wait"):
                    slcs[-1].update(last=t, wait=False, own=slcs[-1]["own"] + (t - slcs[-1]["asked"]) * 1000)
    return {"links": links, "slc": [s for s in slcs if s["last"]], "voice": voice, "lines": lines, "sizes": sizes}


def _damaged(v, skip=0.0):
    """Percent of the received voice packets that the radio marked as damaged or lost, from `skip` seconds after the link came up."""
    r = [x for x in v["rx"] if x[0] - v["up"] >= skip]
    return 100 * sum(1 for x in r if x[1]) / len(r) if r else None


def _step(procs, t):
    """The test step that was running at `t`: the last one that had started."""
    done = [p for p in procs.values() if p.get("started") and p["started"] <= t]
    return max(done, key=lambda p: p["started"])["procedure"] if done else None


def _voice_name(v, procs, calls):
    at = _step(procs, v["up"])
    for k, name in (("audio_cvsd", "Voice test, CVSD"), ("audio_msbc", "Voice test, mSBC"), ("audio_lc3swb", "Voice test, LC3-SWB"), ("volume", "Volume test"),
                    ("incoming_answer", "Call answered on device"), ("incoming_reject", "Incoming call"), ("outgoing_redial", "Redial"), ("other_phones", "Phone without HD voice")):
        if at == k:
            return name
    if at == "call_by_ag":
        calls.append(v)
        return "Call answered on phone" if len(calls) == 1 else "Call dialled on phone"
    return "Voice link"


# ------------------------------------------------------------------ key observations
def _name(p):
    return next((n for k, n, _w in H.FUNCTIONS if k == p["procedure"]), p.get("title") or p["procedure"]).replace("the DUT", "the device")


def _signal(v, e):
    """Average signal level while the voice link was up, in dB from the ideal range; else the reading stored by the run."""
    return A._mean(v["rssi"]) if v and v["rssi"] else e.get("rssi")


def notes(report, voice, gains, signal):
    out = P.not_completed(report.get("procedures") or [], _name)
    for p in report.get("procedures") or []:
        for c in p.get("checks") or []:
            if c.get("ok") is False:
                if "Volume change on the device" in c["name"] and c.get("detail") == "nothing received":
                    out.append("The person at the device pressed the volume button during a call, but no volume update (AT+VGS) came from the device.")
                else:
                    out.append("%s. %s" % (_name(p), P.finding(re.sub(r"\bHF\b", "device", re.sub(r"\s*\((?:HFP v|Core)[^()]*(?:\([^()]*\)[^()]*)*\)", "", c["name"])), re.sub(r"\bHF\b", "device", c.get("detail") or ""))))
    for d in (report.get("dut_profile") or {}).get("link_drops") or []:
        out.append("The device dropped the connection during the test (%s)." % (d.get("during") if isinstance(d, dict) else d))
    weak = [x for x in signal if x is not None and x <= WEAK_DB]
    a, b = (sum(1 for v in voice for x in v["rx"] if x[1] and x[0] - v["up"] < lim) for lim in (1, float("inf")))
    early = "%.0f %% of the damaged voice packets came in the first second of a voice link" % (100 * a / b) if b >= 20 and a >= 0.4 * b else ""
    if weak:
        out.append("The radio signal was weak in the voice tests (on average %s dB below the ideal range). A weak signal can damage voice packets. %s" % (" and ".join("%.0f" % -x for x in weak), early + "." if early else ""))
    elif early:
        out.append(early + ".")
    lost = [(_damaged(v), v) for v in voice]
    if lost and A._mean([x for x, _v in lost]) >= 10:
        out.append("On average the radio marked %.0f %% of the received voice packets as damaged or lost, and %.0f %% in the worst voice link." % (A._mean([x for x, _v in lost]), max(x for x, _v in lost)))
    ag = sorted(v["agree_ms"] for v in voice if v["agree_ms"] is not None)
    if len(ag) > 2 and ag[-1] > 200 and ag[-1] > 3 * A._mean(ag[:-1]):
        out.append("One codec agreement took %.0f ms, the other %d took %.0f to %.0f ms." % (ag[-1], len(ag) - 1, ag[0], ag[-2]))
    for name, _first, put, after in gains:
        if put is not None and after is not None and put != after:
            out.append("The phone set the %s gain to %d, but at the next connection the device reported %d again." % (name.lower(), put, after))
    return list(dict.fromkeys(x.strip() for x in out))


def _gains(lines):
    """[(name, first value the device reported, value BluForge set, value the device reported at the next connection)]"""
    out = []
    for name, k in (("Speaker", "VGS"), ("Microphone", "VGM")):
        got = [(t, int(x.split("=")[1])) for t, s, x in lines if s == "rx" and re.match(r"AT\+%s=\d+$" % k, x)]
        put = [(t, int(x.split(":")[1])) for t, s, x in lines if s == "tx" and re.match(r"\+%s:\s*\d+$" % k, x)]
        if got or put:
            slc = next((t for t, s, x in lines if put and s == "rx" and x.startswith("AT+BRSF") and t > put[-1][0]), None)
            out.append((name, got[0][1] if got and (not put or got[0][0] < put[0][0]) else None, put[-1][1] if put else None,
                        next((v for t, v in got if slc and t > slc), None)))
    return out


# ------------------------------------------------------------------ the model
def build(report, trace_path):
    prof, run = report.get("dut_profile") or {}, report.get("run") or {}
    addr = prof.get("addr") or run.get("addr")
    cap = read_capture(trace_path, addr, prof.get("channel"))
    if not cap["slc"]:
        raise NoData("the capture holds no hands-free connection")
    f, mean, procs = A._f, A._mean, {p["procedure"]: p for p in report.get("procedures") or []}
    ev = lambda k: (procs.get(k) or {}).get("evidence") or {}  # noqa: E731
    checks = lambda k: (procs.get(k) or {}).get("checks") or []  # noqa: E731
    name, voice, calls = prof.get("name") or addr, [v for v in cap["voice"] if v["rx"] and v["end"]], []
    bold = lambda s: {"text": s, "bold": True}  # noqa: E731
    ms = lambda a, b: (b - a) * 1000 if a is not None and b is not None else None  # noqa: E731
    dash = lambda v, d=0: "-" if v is None else f(v, d)  # noqa: E731
    tables = []

    # 1. connection timing
    own, back = [s for s in cap["slc"] if not s["link"]], [s for s in cap["slc"] if s["link"]]
    cols = ([("BluForge connects", own)] if own else []) + ([("Device connects", back)] if back else [])
    part = {"page": lambda s: ms(s["link"]["asked"], s["link"]["up"]) if s["link"] else None, "sec": lambda s: ms(s["link"]["up"], s["link"]["enc"]) if s["link"] else None,
            "chan": lambda s: ms(s["link"]["enc"] or s["link"]["up"], s["first"]) if s["link"] else ms(s["sabm"], s["first"]), "cmd": lambda s: ms(s["first"], s["last"])}
    avg = {k: [mean([fn(s) for s in ss]) for _n, ss in cols] for k, fn in part.items()}
    total = [sum(x for x in (avg[k][i] for k in part) if x is not None) for i in range(len(cols))]
    rows = [("Connection", avg["page"], "Connection request - Connection Complete"), ("Security exchange", avg["sec"], "Connection Complete - Encryption Change"),
            ("Hands-free channel", avg["chan"], "Link ready - first AT command"),
            ("Set-up commands", avg["cmd"], "First AT command - last answer"),
            ("BluForge's own part", [mean([x["own"] for x in ss]) for _n, ss in cols], "Included in the set-up commands"), ("Set-up latency (total)", total, "Sum of the steps above")]
    tables.append({"title": "Connection timing (ms)", "columns": [("", 2.9, "l")] + [("%s (%s)" % (n, "average of %d" % len(ss) if len(ss) > 1 else "1 time"), 3.0, "r") for n, ss in cols] + [("From - to", 5.2, "l")],
                   "rows": [[bold(a)] + [dash(x) if x is not None or a not in ("Connection", "Security exchange") else "link already up" for x in v] + [how] for a, v, how in rows]})

    # 2. connection details
    link = next((k for k in cap["links"] if k["cipher"]), next(iter(cap["links"]), None))
    feats = prof.get("hf_brsf_names") or prof.get("sdp_feature_names") or []
    det = [("Device", "%s, %s" % (name, addr) if name != addr else addr)]
    if link:
        det.append(("Link", "%s, handle 0x%04X, encryption %s%s" % (A.LINK_TYPES.get(link["type"], "?"), link["handle"], link["cipher"] or A.NREC, ", %d-bit key" % link["bits"] if link["bits"] and link["cipher"] else "")))
    det += [("Hands-Free", "HFP %s, RFCOMM channel %s, codecs %s, %d unexpected disconnections" % (prof.get("version") or A.NREC, prof.get("channel") or "-", " and ".join(prof.get("codecs") or []) or A.NREC, len(prof.get("link_drops") or []))),
            ("Features", ", ".join(feats) or A.NREC)]
    tables.append({"title": "Connection details", "kv": det})

    # 3. call audio by codec, from the voice test of each codec
    names = {id(v): _voice_name(v, procs, calls) for v in voice}
    test = [(c, title, ev(k), next((v for v in voice if _step(procs, v["up"]) == k), None), k) for k, c, title in CODECS]
    test = [x for x in test if x[3]]
    lines = []
    if test:
        def row(label, fn, how):
            vals = [fn(c, e, v, k) for c, _t, e, v, k in test]
            return [[bold(label)] + ["-" if x is None else x for x in vals] + [how]] if any(x is not None for x in vals) else []
        au = lambda e: e.get("audio") or {}  # noqa: E731
        q = lambda e: e.get("quality") or {}  # noqa: E731
        heard = lambda c, e, v, k: next((str(x.get("detail")).capitalize() for x in checks(k) if "Person at the device heard" in x["name"]), None)  # noqa: E731
        num = lambda x, d=0: None if x is None else f(x, d)  # noqa: E731
        gap = lambda c, e, v, k: num(max((b[0] - a[0]) * 1000 for a, b in zip(v["rx"], v["rx"][1:])), 1)  # noqa: E731
        one = len(voice) == 1                                            # with more voice links, table 5 has these for every link
        rows = ((row("Codec agreement (ms)", lambda c, e, v, k: num(v["agree_ms"]), "+BCS sent - AT+BCS received")
                 + row("Voice link set-up (ms)", lambda c, e, v, k: num(v["setup_ms"]), "Voice link request - link complete")
                 + row("Voice link duration (s)", lambda c, e, v, k: num(v["end"] - v["up"], 1), "Link complete - link closed")
                 + row("Damaged packets (%)", lambda c, e, v, k: num(_damaged(v), 1), FLAGGED) if one else [])
                + row("Voice link", lambda c, e, v, k: "%s, every %.1f ms" % (v["type"], v["interval"] * 0.625), "Link type and packet interval")
                + row("Voice packets sent (TX)", lambda c, e, v, k: num(len(v["tx"])), "BluForge to device")
                + row("Voice packets received (RX)", lambda c, e, v, k: num(len(v["rx"])), "Device microphone, as the radio delivers it")
                + row("Voice data received (kB)", lambda c, e, v, k: num(sum(x[2] for x in v["rx"]) / 1000, 1), "1 kB = 1000 bytes")
                + row("Longest pause (ms)", gap, "Between two RX packets")
                + row("Signal level (dB)", lambda c, e, v, k: num(_signal(v, e)), "Average, 0 = ideal range, lower is weaker")
                + row("Audio delay (ms)", lambda c, e, v, k: num((e.get("delay") or {}).get("ms")), "Full round trip, with BluForge's own part in it")
                + row("Voice quality (MOS)", lambda c, e, v, k: num(q(e).get("mos"), 1), "Estimate from codec and packet loss, 1 to 5")
                + row("Test tone heard", heard, "By the person at the device"))
        tables.append({"title": "Call audio", "columns": [("", 3.4, "l")] + [(t, 2.7, "r") for _c, t, _e, _v, _k in test] + [("What it is", 5.4, "l")], "rows": rows})
        for (c, t, _e, v, _k), col in zip(test, (NAVY, AMBER)):
            pts = []
            for s in range(int(v["end"] - v["up"])):
                r = [x for x in v["rx"] if s <= x[0] - v["up"] < s + 1]
                if r:
                    pts.append((s + 1, 100 * sum(1 for x in r if x[1]) / len(r)))
            lines.append({"name": t, "color": col, "points": pts})

    # 4. calls
    did = {}
    for k in ("call_by_ag", "incoming_answer", "incoming_reject", "outgoing_redial"):
        for c in checks(k):
            hit = next((x for x in CALLS if x[0] in c["name"]), None)
            if hit and c.get("ok") is not None:
                did.setdefault(hit[1], {})[hit[2]] = (c["ok"], hit[3])
    word = lambda x: "-" if x is None else "Worked" if x[0] else "Did not work"  # noqa: E731
    ncalls, good = sum(len(x) for x in did.values()), sum(v[0] for x in did.values() for v in x.values())
    if did:
        tables.append({"title": "Calls", "columns": [("Call", 3.6, "l"), ("Done on the phone", 2.6, "l"), ("Done on the device", 2.6, "l"), ("Command from the device", 3.4, "l")],
                       "rows": [[bold(n), word(x.get("Phone")), word(x.get("Device")), x["Device"][1] if x.get("Device") and x["Device"][0] else "-"] for n, x in did.items()]})

    # 5. every voice link
    if len(voice) > 1:
        rows = [[bold(names[id(v)]), v["codec"], dash(v["agree_ms"]), dash(v["setup_ms"]), f(v["end"] - v["up"], 1), f(len(v["rx"])), f(_damaged(v), 1), dash(_damaged(v, 1), 1)] for v in voice]
        m = lambda vals, d=0: bold(dash(mean(vals), d))  # noqa: E731
        rows.append([bold("Average"), "", m([v["agree_ms"] for v in voice]), m([v["setup_ms"] for v in voice]), m([v["end"] - v["up"] for v in voice], 1), m([len(v["rx"]) for v in voice]),
                     m([_damaged(v) for v in voice], 1), m([_damaged(v, 1) for v in voice], 1)])
        tables.append({"title": "Voice links in this test", "columns": [("Voice link", 3.5, "l"), ("Codec", 1.1, "l"), ("Agreement (ms)", 1.6, "r"), ("Set-up (ms)", 1.3, "r"), ("Time (s)", 1.1, "r"),
                                                                        ("RX packets", 1.4, "r"), ("Damaged (%)", 1.5, "r"), ("After 1 s (%)", 1.5, "r")], "rows": rows})

    # 6. volume
    gains = _gains(cap["lines"])
    btn = next((c for c in checks("volume") if "Volume change on the device" in c["name"] and c.get("ok") is not None), None)
    if gains:
        of = lambda v: "-" if v is None else "%d of 15" % v  # noqa: E731
        tables.append({"title": "Volume", "columns": [("Gain", 2.4, "l"), ("Device reported", 2.4, "l"), ("Set by BluForge", 2.2, "l"), ("Reported at next connection", 3.4, "l"), ("Volume button", 2.4, "l")],
                       "rows": [[bold(n), of(a), of(b), of(c), ("Reported (AT+VGS)" if btn["ok"] else "Nothing received") if btn and n == "Speaker" else "-"] for n, a, b, c in gains]})

    # 7. commands
    tx, rx, at = cap["sizes"]["tx"], cap["sizes"]["rx"], [x for _t, s, x in cap["lines"] if s == "rx" and x.startswith("AT")]
    syn = re.match(r"(\d+) command", str(next((c["detail"] for c in checks("at_syntax") if c.get("ok")), "")))
    if tx and rx:
        tables.append({"title": "Command packets", "columns": [("", 3.6, "l"), ("Sent (TX)", 1.6, "r"), ("Received (RX)", 1.8, "r"), ("What it is", 5.2, "l")], "rows": [
            [bold("Command packets"), f(len(tx)), f(len(rx)), "ACL packets with AT commands or answers"], [bold("AT commands"), "-", f(len(at)), "Commands from the device%s" % (" (%s HFP, all well formed)" % syn.group(1) if syn else "")],
            [bold("Total data (bytes)"), f(sum(tx)), f(sum(rx)), "ACL data, with the L2CAP header"],
            [bold("Packet size (bytes)"), "%d / %d / %.0f" % (min(tx), max(tx), mean(tx)), "%d / %d / %.0f" % (min(rx), max(rx), mean(rx)), "Minimum / maximum / average"]]})
    for i, t in enumerate(tables):
        t["title"] = "%d. %s" % (i + 1, t["title"])

    # graphs
    bars = []
    if voice:
        h = max(A.BARS_H, 44.0 + 22 * len(voice))
        bars = [{"title": "Voice link set-up", "note": "ms", "stacked": True, "left": 112.0, "h": h, "names": [("Codec agreement", LIGHT), ("Voice link set-up", NAVY)],
                 "rows": [(names[id(v)], [v["agree_ms"] or 0, v["setup_ms"]]) for v in voice]},
                {"title": "Damaged voice packets", "note": "% of the received packets", "stacked": False, "left": 112.0, "h": h, "names": [("Whole link", LIGHT), ("After the first second", NAVY)],
                 "rows": [(names[id(v)], [_damaged(v), _damaged(v, 1)]) for v in voice]}]
    kpi = lambda x, u, d=0: "-" if x is None else f(x, d) + u  # noqa: E731
    hd = next((x for x in reversed(test)), None)
    kpis = [("Set-up latency", kpi(total[-1], " ms")), ("Voice link set-up", kpi(mean([v["setup_ms"] for v in voice]), " ms")), ("Codec agreement", kpi(mean([v["agree_ms"] for v in voice]), " ms")),
            ("Est. quality, %s" % hd[0] if hd else "Quality estimate", kpi(((hd[2].get("quality") or {}).get("mos")) if hd else None, " MOS", 1)), ("Damaged packets", kpi(mean([_damaged(v) for v in voice]), " %", 1)),
            ("Calls handled", "%d of %d" % (good, ncalls) if ncalls else "-")]
    note = "Set-up latency: %s. %s" % ("when the device connects" if back else "when BluForge connects, link already up",
                                       "Voice link, codec and damaged packets: average of %d voice link%s" % (len(voice), "s" if len(voice) > 1 else "") if voice else "")
    return {"title": TITLE, "name": name, "sub": "%s  |  %s  |  BluForge %s" % (name, P.utc(run.get("started")), (report.get("tool") or {}).get("version", "?")), "kpis": kpis, "kpi_note": note,
            "notes": notes(report, voice, gains, [_signal(v, e) for _c, _t, e, v, _k in test]), "tables": tables, "bars": bars,
            "lines": [{"title": "Damaged voice packets over time", "y_label": "% of each second", "x_label": "time since the voice link came up (s)", "series": lines, "y_min": 0}] if lines else [],
            "footer": "%s | %s | Candela Technologies" % (TITLE, name), "filename": "BluForge_HFP_KPI_%s" % _safe_name(name)}


def make(report, trace_path):
    m = build(report, trace_path)
    pdf, pages = A.render_pdf(m)
    return m, A.render_html(m).encode("utf-8"), pdf, pages
