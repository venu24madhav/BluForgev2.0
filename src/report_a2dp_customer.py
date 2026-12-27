#!/usr/bin/env python3
"""The A2DP report for a customer's engineer: KPI tables for each test with their average, then the graphs.

    model, html_bytes, pdf_bytes, pages = make(series_json_bytes, checks, trace_path)

checks = report.json of the profile checks (dict, may be empty); trace_path = the packet capture of those checks (btsnoop) or None: it
gives the ACL packet table when the runs did not store packet counts themselves (runs made before BluForge did that).
Averages only, no median or percentile, and no overall grade. A value that was not recorded says so. A problem that was found is under
"Key Observations"; what BluForge itself did not test is not listed there.
"""
import a2dp_kpis
import base64
import hashlib
import html
import json
import os
import re

import conf_runner as cr
import conf_trace
import pdf_writer
import report_a2dp_conf as C
import report_a2dp_series as S
import report_series_viz as V
import report_theme as T
from report_a2dp import ReportError, _safe_name

TITLE = "A2DP Audio Performance Report"
INK, MUTED, NAVY, LIGHT, AMBER, GREEN = "#10223f", "#526782", T.NAVY, T.LIGHT, T.AMBER, T.GREEN
SIDE = {"left": "on the left", "right": "on the right", "both": "on both sides", "none": "on neither side"}
DIP = 0.90                       # a second below 90 % of the run's average speed counts as a slowdown
FACE = "century-gothic"          # the PDF carries the font when the machine that writes it has it; the HTML names it
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "candela_logo.png"), "rb") as _fh:
    LOGO_PNG = _fh.read()
LINK_TYPES = {0: "SCO", 1: "ACL (BR/EDR)", 2: "eSCO"}
CIPHERS = {1: "E0", 2: "AES-CCM"}
NREC = "not recorded"


class NoRuns(ReportError):
    """No run of the test produced data."""


def as_series(json_bytes, csv_bytes=None):
    """A single A2DP run, as a test series of one run."""
    doc = json.loads(json_bytes)
    sm, samples = doc["summary"], doc.get("samples") or []
    k = a2dp_kpis.run_kpis(sm, [s for s in samples if isinstance(s, dict)])
    keep = {x: sm.get(x) for x in ("addr", "hci", "dut", "radio", "dut_firmware", "distance_m", "setup_note", "thresholds", "started_at",
                                   "finished_at", "tool_version", "saved_as", "fail_reasons")}
    if csv_bytes is not None and sm.get("csv_sha256") and hashlib.sha256(csv_bytes).hexdigest() != sm["csv_sha256"]:
        keep["damaged"] = "the samples file does not match the checksum stored in the result"
    keep.update(test="a2dp_series", runs_requested=1, run_duration_s=sm.get("requested_duration_s"), runs=[{"index": 1, "kpis": k}])
    return json.dumps({"summary": keep, "runs": [{"index": 1, "summary": sm, "samples": samples}]}).encode()


def _e(s):
    return html.escape(str(s), quote=True)


def _mean(v):
    v = [x for x in v if isinstance(x, (int, float))]
    return sum(v) / len(v) if v else None


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _f(v, dec=0):
    return NREC if v is None else "{:,.{d}f}".format(v, d=dec)


# ------------------------------------------------------------------ the packet capture
def read_capture(path, addr):
    """What the capture says about the first audio stream to `addr`: link details, then every ACL packet from the first audio packet to
    the last one. Sizes are the ACL data length (L2CAP header and payload)."""
    want = bytes.fromhex(addr.replace(":", ""))[::-1]
    pk = [(t, op, d) for t, op, _i, d in conf_trace.read_btsnoop(path)]
    out, page, h, up, end = {}, None, None, None, None
    for t, op, d in pk:
        if op == 2 and d[:2] == b"\x05\x04" and d[3:9] == want and h is None:
            page = t
        elif op == 3 and d[0] == 0x03 and d[2] == 0 and d[5:11] == want and h is None:
            h, up = int.from_bytes(d[3:5], "little") & 0xFFF, t
            out.update(handle=h, link=LINK_TYPES.get(d[11], "type %d" % d[11]), page_ms=(t - page) * 1000 if page else None)
        elif h is not None and op == 3 and d[0] == 0x08 and d[2] == 0 and int.from_bytes(d[3:5], "little") & 0xFFF == h and "security_ms" not in out:
            out.update(cipher=CIPHERS.get(d[5]), security_ms=(t - up) * 1000)
        elif h is not None and op == 3 and d[0] == 0x0E and d[3:5] == b"\x08\x14" and d[5] == 0 and int.from_bytes(d[6:8], "little") & 0xFFF == h:
            out.setdefault("key_bits", d[8] * 8)
        elif h is not None and op == 3 and d[0] == 0x05 and int.from_bytes(d[3:5], "little") & 0xFFF == h:
            end = t
            break
    if h is None:
        return {}
    acl = [(t, op, int.from_bytes(d[2:4], "little"), d) for t, op, d in pk if op in (4, 5) and int.from_bytes(d[:2], "little") & 0xFFF == h and t >= up and (end is None or t <= end)]
    # audio = RTP frames on a dynamic channel
    audio = [(t, n) for t, op, n, d in acl if op == 4 and (d[1] >> 4) & 3 != 1 and len(d) >= 20 and int.from_bytes(d[6:8], "little") >= 0x40
             and d[8] & 0xC0 == 0x80 and d[9] & 0x7F >= 96]
    if len(audio) < 2:
        return out
    a, b = audio[0][0], audio[-1][0]
    tx, rx = ([n for t, op, n, _d in acl if op == o and a <= t <= b] for o in (4, 5))
    out.update(seconds=b - a, tx=len(tx), rx=len(rx), tx_bytes=sum(tx), rx_bytes=sum(rx), min=min(tx), max=max(tx), avg=sum(tx) / len(tx), audio=len(audio),
               audio_min=min(n for _t, n in audio), audio_max=max(n for _t, n in audio), kbps=sum(tx) * 8 / (b - a) / 1000)
    return out


def _codec_text(codec, detail):
    """AAC and SBC in words; the AAC bytes are the A2DP Media Codec Specific Information Elements."""
    if isinstance(detail, dict) and detail.get("freq"):                 # SBC, as the run decoded it
        mode = {"joint": "joint stereo", "dual": "dual channel"}.get(detail.get("mode"), detail.get("mode"))
        return ", ".join([str(codec), "%g kHz" % (detail["freq"] / 1000)] + ([mode] if mode else []) +
                         (["bitpool up to %s" % detail["bitpool_max"]] if detail.get("bitpool_max") else []) +
                         (["up to %.0f kbps" % detail["bitrate_kbps_max"]] if detail.get("bitrate_kbps_max") else []))
    try:
        b = bytes.fromhex(detail or "")
    except (ValueError, TypeError):
        b = b""
    if codec == "AAC" and len(b) == 6:
        rate = {0x800: 8000, 0x400: 11025, 0x200: 12000, 0x100: 16000, 0x080: 22050, 0x040: 24000, 0x020: 32000, 0x010: 44100, 0x008: 48000,
                0x004: 64000, 0x002: 88200, 0x001: 96000}.get(b[1] << 4 | b[2] >> 4)
        ch = {8: "mono", 4: "stereo"}.get(b[2] & 0x0C)
        kbps = ((b[3] & 0x7F) << 16 | b[4] << 8 | b[5]) / 1000
        if rate and ch:
            return "AAC, %g kHz, %s, up to %.0f kbps, %s bit rate" % (rate / 1000, ch, kbps, "variable" if b[3] & 0x80 else "constant")
    return codec


# ------------------------------------------------------------------ things to note
LIMIT_REASON = re.compile(r"transport active only|\d+ audio xruns|\d+ disconnect|link lost|RSSI offset dipped|link delay p99|link jitter|.*exceeds the limit")


PLAIN = ((r"page-timeout|Page Timeout", "the device did not answer the connection request (page timeout)"),
         (r"is not paired on", "the device is not paired with the test radio"),
         (r"offers no A2DP profile for codec '(\w+)'", "the codec chosen for the test (%s) is not available between BluForge and this device"),
         (r"created no audio card .*within (\d+) s", "the device connected, but its audio connection was not ready within %s s"),
         (r"no A2DP transport within (\d+) ?s", "the device connected, but its audio connection was not ready within %s s"),
         (r"^audio stream stopped unexpectedly", "the audio stream stopped before the end of the test"),
         (r"^(Failed: )?(Failed|br-connection-unknown)$", "the connection failed, and no reason was given"))


def plain_error(text):
    """A stored error of the Bluetooth stack in words a customer can use; an unknown one as it is."""
    for pat, say in PLAIN:
        m = re.search(pat, str(text), re.S)
        if m:
            return say % m.group(1).upper() if "%s" in say else say
    return str(text).rstrip(". ").replace("the DUT", "the device")


def problems(sm, rs):
    """What went wrong in the tests, as facts. The test has no limits: a stored reason that only says that one was exceeded is left out,
    and what it was about is stated from the measurement. rs = (test number, its summary)."""
    out = []
    for r in sm.get("fail_reasons") or []:
        m = re.match(r"run (\d+) could not be completed: (.*)", str(r), re.S)
        if m:
            out.append("Test %s could not be completed: %s." % (m.group(1), plain_error(m.group(2))))
    act = [(x["active_pct"], i) for i, x in rs if isinstance(x.get("active_pct"), (int, float)) and x["active_pct"] < 95]
    if act:
        out.append("The audio was streaming only %.1f %% of the time in test %s." % min(act))
    dry = [(i, x["xruns"]) for i, x in rs if x.get("xruns_measured") is not False and isinstance(x.get("xruns"), int) and x["xruns"] > 5]
    if dry:
        out.append("BluForge's own audio supply ran short in %s. This can cause short gaps in the sound that do not come from the device." % (
            _join(["test %s (%d times)" % x for x in dry])))
    for i, x in rs:
        out += ["Test %s: %s." % (i, plain_error(r)) for r in x.get("fail_reasons") or [] if not LIMIT_REASON.match(str(r))]
    return out


def notes(sm, kp, conds, speeds, checks, verdict, rs=()):
    by, out = {p["procedure"]: p for p in checks.get("procedures") or []}, []
    if sm.get("damaged"):
        out.append("These results must not be used: %s." % sm["damaged"])
    if verdict["level"] == "invalid":
        out.append(verdict["detail"])
    out += [x[0].upper() + x[1:] + "." for x in verdict["sub"].split("; ") if x.startswith(("other activity", "not all runs"))]
    first = len(out)
    done, asked = len(kp), sm["runs_requested"]
    if done < asked:
        out.append("%d of %d tests did not complete. The averages cover only the completed ones." % (asked - done, asked))
    for key, text in (("disconnects", "The connection dropped %d time(s) while audio was playing."), ("device_suspends", "The device paused the audio by itself %d time(s)."),
                      ("radio_drops", "%d audio packet(s) were discarded because they could not be delivered in time.")):
        n = sum(int(k.get(key) or 0) for k in kp)
        if n:
            out.append(text % n)
    out += problems(sm, rs)
    ear = by.get("audio_listening") or {}
    for c in ear.get("checks") or []:
        d = str(c.get("detail") or "")
        ans = d.split(": ", 1)[1] if ": " in d else ""
        side = "left" if "left channel" in c["name"] else "right" if "right channel" in c["name"] else None
        if c["ok"] is False:
            out.insert(first, "The %s-channel test tone was heard %s. Please check the left and right sound of the device." % (side, SIDE.get(ans, "as: " + ans)) if side else
                       "The listener heard gaps, clicks or distortion in the steady test tone.")
    unanswered = C._unanswered(checks) if by else []
    for k, p in by.items():
        if p["verdict"] == cr.FAIL and k == "dut_initiated_setup" and unanswered and not (p.get("evidence") or {}).get("dut_signals"):
            continue                                                   # nobody answered the step: it shows nothing about the device
        if p["verdict"] == cr.FAIL and k != "audio_listening":
            bad = ["%s%s" % (c["name"], " (%s)" % c["detail"] if c.get("detail") else "") for c in p.get("checks") or [] if c.get("ok") is False]
            out.append(("%s: %s." % (C._name(p), "; ".join(bad[:3]) or "a problem was seen")).replace("the DUT", "the device"))
    slow = [(i, min(v), v[-1] >= DIP * _mean(v)) for i, v in speeds if v and min(v) < DIP * _mean(v)]
    if slow:
        out.append("The throughput dropped for short moments in %s, to %.0f kbps at the lowest%s." % (
            _join(["test %s" % x[0] for x in slow]), min(x[1] for x in slow), ", and then recovered" if all(x[2] for x in slow) else ""))
    afh = [c["afh_channels_min"] for c in conds if c.get("afh_channels_min") is not None]
    weak = [c["rssi_avg"] for c in conds if c.get("rssi_avg") is not None and c["rssi_avg"] <= -1]
    if weak:
        out.append("The signal was on average %.0f dB below the ideal range in the weakest test. A weak signal can cause short slowdowns." % -min(weak))
    if afh and min(afh) < 40:
        out.append("The radio used as few as %d of the 79 Bluetooth channels, which usually means that other 2.4 GHz devices were active nearby. This can cause short slowdowns." % min(afh))
    return out


# ------------------------------------------------------------------ the model
def build_failed(series):
    """The report of a test in which no run gave data: what was tried and why it did not work, without empty tables and graphs."""
    _doc, sm = S._load(series)
    name, asked = (sm.get("dut") or {}).get("name") or sm.get("addr"), sm.get("runs_requested") or len(sm.get("runs") or []) or 1
    why = [str(r).split(": ", 1) for r in sm.get("fail_reasons") or [] if re.match(r"run \d+ could not be completed: ", str(r))]
    same = {plain_error(x[1]) for x in why}
    said = ["In every attempt, %s." % same.pop()] if len(same) == 1 and len(why) > 1 else ["Test %s could not be completed: %s." % (x[0].split()[1], plain_error(x[1])) for x in why]
    return {"title": TITLE, "name": name, "sub": "%s  |  %s  |  BluForge %s" % (name, S._utc(sm.get("started_at")), sm.get("tool_version", "?")),
            "kpis": [("Tests completed", "0 of %d" % asked)], "kpi_note": "",
            "notes": ["No audio was streamed, so there are no measurements to report."] + (said or problems(sm, [])),
            "tables": [{"title": "1. Test details", "kv": [("Device", name), ("Bluetooth address", sm.get("addr")),
                        ("Test radio", "%s (hci%s)" % ((sm.get("radio") or {}).get("addr") or NREC, sm.get("hci"))),
                        ("Tests asked for", "%d%s" % (asked, " of %s s" % sm["run_duration_s"] if sm.get("run_duration_s") else "")), ("Tests tried", str(len(sm.get("runs") or []) or len(why)))]}],
            "bars": [], "lines": [], "footer": "%s | %s | Candela Technologies" % (TITLE, name), "filename": "BluForge_A2DP_KPI_%s" % _safe_name(name)}


def build(series, checks, trace_path=None):
    s = S.build(series)
    doc, sm = S._load(series)
    if not s["_runs"]:
        raise NoRuns("no run of this test produced data")
    prof = checks.get("dut_profile") or {}
    ids = [m["index"] for m in sm["runs"] if not m.get("error")]
    kp = [r["kpis"] for r in s["_runs"]]
    conds = [r["conditions"] for r in s["_runs"]]
    raw = {r["index"]: r for r in doc.get("runs") or []}
    rs = [raw.get(i, {}).get("summary") or {} for i in ids]
    name = prof.get("name") or (sm.get("dut") or {}).get("name") or sm.get("addr")
    counted = any((r.get("acl_total") or {}).get("tx_packets") for r in rs)
    cap = read_capture(trace_path, sm["addr"]) if trace_path and not counted else {}
    if not cap and rs and isinstance(rs[0].get("link"), dict):
        x = rs[0]["link"]
        cap = {"link": LINK_TYPES.get(x.get("link_type")), "cipher": CIPHERS.get(x.get("cipher")), "key_bits": x.get("key_bits"), "own": True}
    label = lambda i: "Test %s" % i  # noqa: E731
    get = lambda d, *ks: get(d.get(ks[0]) or {}, *ks[1:]) if len(ks) > 1 else (d or {}).get(ks[0])  # noqa: E731

    split = [V.connect_split(r, x.get("connect_phases")) or (None,) * 3 for r, x in zip(s["_runs"], rs)]
    ready, conn = [k.get("ready_ms") for k in kp], [k.get("connect_ms") for k in kp]
    answer, first = [k.get("start_answer_ms") for k in kp], [k.get("first_audio_ms") for k in kp]
    secs = [get(x, "acl_total", "seconds") for x in rs]
    tx_b = [get(x, "acl_total", "done_bytes") for x in rs]
    kbps = [k.get("delivered_kbps") for k in kp]
    ok = [k.get("delivery_p50_ms") is not None for k in kp]
    n_au = [get(x, "link_delay", "delay_ms", "n") if g else None for x, g in zip(rs, ok)]
    size = [get(x, "link_delay", "bytes") / n if n else None for x, n in zip(rs, n_au)]
    dly = [get(x, "link_delay", "delay_ms", "avg") if g else None for x, g in zip(rs, ok)]

    many = len(ids) > 1                                              # one test alone has no average
    wide = max(0.9, min(1.2, 4.8 / len(ids)))
    cols = lambda w: [("", 4.0, "l")] + [(label(i), wide, "r") for i in ids] + ([("Average", 1.3, "r")] if many else []) + [(w, 5.5, "l")]  # noqa: E731

    def row(nm, vals, dec, how):
        return [{"text": nm, "bold": True}] + [_f(v, dec) for v in vals] + ([{"text": _f(_mean(vals), dec), "bold": True}] if many else []) + [how]

    def spread(vals):
        return NREC if _mean(vals) is None else "%s ms average (%s)" % (_f(_mean(vals)), " / ".join(_f(v) for v in vals)) if many else "%s ms" % _f(vals[0])
    acl = lambda key: [get(x, "acl_total", key) for x in rs]  # noqa: E731
    n_tx, n_rx = acl("tx_packets"), acl("rx_packets")
    n_all = [a + b if a is not None and b is not None else None for a, b in zip(n_tx, n_rx)]
    t1 = {"title": "1. Connection timing (ms)", "columns": cols("From - to"), "rows": [
        row("Connection (paging)", [x[0] for x in split], 0, "Create Connection - Connection Complete"),
        row("Security exchange", [x[1] for x in split], 0, "Connection Complete - Encryption Change"),
        row("Profile set-up", [x[2] for x in split], 0, "Encryption on - A2DP ready for audio"),
        row("Set-up latency (total)", ready, 0, "Connection request - A2DP ready for audio")]}
    handles = sorted({c["handle"] for x in rs for c in (get(x, "link_delay", "channels") or []) if c.get("handle") is not None})
    enc = all(x[1] for x in split) and bool(split)
    det = [("Device", "%s" % name), ("Bluetooth address", sm.get("addr")), ("Test radio", "%s (%s)" % (get(sm, "radio", "addr") or NREC, "hci%s" % sm.get("hci"))),
           ("Link type", cap.get("link") or NREC), ("Connection handle", _join(["0x%04X" % h for h in handles]) if handles else NREC),
           ("Connection time", spread(conn)),
           ("Set-up latency", spread(ready)),
           ("Encryption", ("On in every test" if enc else NREC) + (", %s%s%s" % (cap["cipher"], ", %d-bit key" % cap["key_bits"] if cap.get("key_bits") else "", "" if cap.get("own") else " (cipher and key size from the packet capture)") if enc and cap.get("cipher") else "")),
           ("Codec", "; ".join(dict.fromkeys(_codec_text(x.get("codec") or NREC, x.get("codec_detail")) for x in rs))),
           ("Disconnections", "%d in %d tests" % (sum(int(k.get("disconnects") or 0) for k in kp), len(kp)))]
    t3 = {"title": "3. Stream and throughput", "columns": cols("What it is"), "rows": [
        row("Stream start latency (ms)", first, 1, "START request - first audio packet acknowledged"),
        row("Device response to START (ms)", answer, 1, "START request - START accepted"),
        row("Stream duration (s)", secs, 1, "Time the audio stream was measured"),
        row("Average throughput (kbps)", kbps, 1, "Acknowledged data, packet headers included"),
        row("Total data sent (kB)", [v / 1000 if v is not None else None for v in tx_b], 1, "ACL data acknowledged, 1 kB = 1000 bytes"),
        row("Audio packets sent (TX)", n_au, 0, "Audio (media) packets delivered"),
        ] + ([
        row("Total ACL packets", n_all, 0, "Sent and received"),
        row("ACL TX packets", n_tx, 0, "BluForge to device"),
        row("ACL RX packets", n_rx, 0, "Device to BluForge"),
        row("Minimum packet size (bytes)", acl("tx_min_bytes"), 0, "Smallest ACL TX packet"),
        row("Maximum packet size (bytes)", acl("tx_max_bytes"), 0, "Largest ACL TX packet"),
        row("Average packet size (bytes)", [b / n if b and n else None for b, n in zip(acl("tx_bytes"), n_tx)], 0, "All ACL TX packets"),
        ] if counted else [row("Average audio packet size (bytes)", size, 0, "L2CAP header and payload")]) + [
        row("Packet delivery time (ms)", dly, 1, "Packet sent - acknowledged; not the sound delay")]}
    t4 = None
    if cap.get("tx"):
        capture = dict(C.build(checks)["facts"])["Codec"]
        t4 = {"title": "4. ACL packets (packet capture, %s stream)" % capture, "columns": [("", 3.3, "l"), ("Value", 2.0, "r"), ("What it is", 7.0, "l")], "rows": [
            [{"text": a, "bold": True}, b, c] for a, b, c in (
                ("Stream duration (s)", _f(cap["seconds"], 1), "First audio packet - last audio packet"),
                ("Average throughput (kbps)", _f(cap["kbps"], 1), "ACL data sent during the stream"),
                ("Total data sent (kB)", _f(cap["tx_bytes"] / 1000, 1), "1 kB = 1000 bytes"),
                ("Total ACL packets", _f(cap["tx"] + cap["rx"]), "Sent and received during the stream"),
                ("ACL TX packets", _f(cap["tx"]), "BluForge to device, %s of them audio" % _f(cap["audio"])),
                ("ACL RX packets", _f(cap["rx"]), "Device to BluForge (control messages)"),
                ("Minimum packet size (bytes)", _f(cap["min"]), "Smallest ACL TX packet, a control message; smallest audio packet: %d" % cap["audio_min"] if cap["min"] < cap["audio_min"] else "Smallest ACL TX packet"),
                ("Maximum packet size (bytes)", _f(cap["max"]), "Largest ACL TX packet"),
                ("Average packet size (bytes)", _f(cap["avg"]), "All ACL TX packets"))]}
    lines, waits, speeds = [], [], []
    for n, i in enumerate(ids):
        sa = [x for x in raw.get(i, {}).get("samples") or [] if isinstance(x.get("done_kbps"), (int, float))][1:]   # the first interval is the start-up
        if len(sa) < 2:
            continue
        c, z = T.RUN_COLORS[n % len(T.RUN_COLORS)], sa[0]["t"]
        lines.append({"name": label(i), "color": c, "points": [(x["t"] - z, x["done_kbps"]) for x in sa]})
        waits.append({"name": label(i), "color": c, "points": [(x["t"] - z, x["delay_avg_ms"]) for x in sa if isinstance(x.get("delay_avg_ms"), (int, float)) and x.get("delay_n")]})
        speeds.append((i, [x["done_kbps"] for x in sa]))
    a = lambda v, d=0, u="": NREC if _mean(v) is None else "%s%s" % (_f(_mean(v), d), u)  # noqa: E731
    return {"title": TITLE, "name": name,
            "sub": "%s  |  %s  |  %d test%s of %s s  |  BluForge %s" % (name, dict(s["facts"])["Started"], len(kp), "s" if many else "", sm.get("run_duration_s", "?"), sm.get("tool_version", "?")),
            "kpis": [("Set-up latency", a(ready, 0, " ms")), ("Stream start latency", a(first, 0, " ms")), ("Stream duration", a(secs, 1, " s")),
                     ("Average throughput", a(kbps, 1, " kbps")), ("Total data", a([v / 1000 for v in tx_b if v is not None], 0, " kB")), ("Total ACL packets", a(n_all)) if counted else ("Audio packets sent", a(n_au))],
            "kpi_note": "Average per test" if many else "",
            "notes": notes(sm, kp, conds, speeds, checks, s["verdict"], list(zip(ids, rs))),
            "tables": [t1, {"title": "2. Connection details", "kv": det}, t3] + ([t4] if t4 else []),
            "bars": [{"title": "Connection phases", "note": "ms", "stacked": True, "names": [("Connection (paging)", NAVY), ("Security", AMBER), ("Profile set-up", LIGHT)],
                      "rows": [(label(i), list(x)) for i, x in zip(ids, split)]},
                     {"title": "Stream start", "note": "ms after the START request", "stacked": False, "names": [("Device response", LIGHT), ("First audio packet", NAVY)],
                      "rows": [(label(i), [x, y]) for i, x, y in zip(ids, answer, first)]}],
            "lines": [{"title": "Throughput", "y_label": "kbps, each second", "x_label": "stream time (s)", "series": lines, "y_min": 0},
                      {"title": "Packet delivery time", "y_label": "ms, average of each second", "x_label": "stream time (s)", "series": waits, "y_min": 0}],
            "footer": "%s | %s | Candela Technologies" % (TITLE, name), "filename": "BluForge_A2DP_KPI_%s" % _safe_name(name)}


# ------------------------------------------------------------------ drawing
class Svg:
    """The drawing calls of pdf_writer.Pdf that draw_bars needs, as inline SVG."""
    def __init__(self, w, h, label):
        self.w, self.h, self.label, self.o = w, h, label, []

    def _tw(self, s, size=10.0, bold=False):
        return pdf_writer.text_width(s, size, bold, face=FACE)

    def text(self, x, y, s, size=9.0, bold=False, color="#1f2328"):
        self.o.append('<text x="%.1f" y="%.1f" font-size="%.1f"%s fill="%s">%s</text>' % (x, y, size, ' font-weight="700"' if bold else "", color, _e(s)))

    def rect(self, x, y, w, h, fill=None):
        self.o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (x, y, w, h, fill))

    def out(self):
        return '<svg viewBox="0 0 %g %g" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="%s">%s</svg>' % (self.w, self.h, _e(self.label), "".join(self.o))


BARS_H = 142.0


def draw_bars(d, x, top, w, ch):
    d.text(x, top + 10, ch["title"], size=9.5, bold=True, color="#0b2545")
    d.text(x, top + 21, ch["note"], size=7.5, color="#57606a")
    lx = x
    for n, c in ch["names"]:
        d.rect(lx, top + 29, 8, 5, fill=c)
        d.text(lx + 11, top + 34.5, n, size=7.5, color="#32383f")
        lx += d._tw(n, 7.5) + 21
    left = ch.get("left", 32.0)
    span, high = w - left - 48.0, ch.get("h", BARS_H)
    tot = lambda vs: sum(vs) if ch["stacked"] else max(vs)  # noqa: E731
    top_v = max([tot([v or 0 for v in vs]) for _l, vs in ch["rows"]] or [1.0]) or 1.0
    rh = (high - 44) / max(1, len(ch["rows"]))
    for n, (lab, vs) in enumerate(ch["rows"]):
        y, k = top + 42 + n * rh, 1 if ch["stacked"] else len(vs)
        bh = min(15.0 if ch["stacked"] else 11.0, (rh - 5) / k)
        y1 = y + (rh - bh * k) / 2
        d.text(x, y + rh / 2 + 3, lab, size=8, bold=True)
        bx = x + left
        for v, (_n, c) in zip(vs, ch["names"]):
            bw = span * (v or 0) / top_v
            if v is not None:
                d.rect(bx, y1 + (0 if ch["stacked"] else 0.5), bw, bh - (0 if ch["stacked"] else 1), fill=c)
            if not ch["stacked"]:
                d.text(bx + bw + 5, y1 + bh / 2 + 3, NREC if v is None else "%.1f" % v, size=8)
                y1 += bh
            else:
                if bw > 24:
                    d.text(bx + bw / 2 - d._tw("%.0f" % v, 7.5) / 2, y1 + bh / 2 + 2.7, "%.0f" % v, size=7.5, color="#10223f" if c == LIGHT else "#ffffff")
                bx += bw
        if ch["stacked"]:
            d.text(bx + 5, y1 + bh / 2 + 3, NREC if None in vs else "%s" % _f(sum(vs)), size=8, bold=True)


CSS = """.shell{max-width:1060px}.official-logo{width:120px;height:auto;flex:none}h1{font-size:2.2rem}.kp{display:grid;grid-template-columns:repeat(6,1fr);gap:12px}.kp div{background:#fff;border:1px solid var(--line);border-top:4px solid var(--navy);border-radius:10px;padding:12px 14px}
.kp span{display:block;font-size:12px;color:var(--muted);margin-bottom:6px;min-height:2.6em}.kp b{font-size:20px;white-space:nowrap}.avg{margin:8px 2px 0;font-size:13px;color:var(--muted)}
.two{display:grid;grid-template-columns:1fr 1fr;gap:28px}.two svg{width:100%;height:auto;display:block}.notes{margin:10px 0 0;padding-left:20px;display:grid;gap:7px;font-size:14.5px;line-height:1.5}
.panel h2{margin-bottom:10px}.data-table.kv th{width:24%}
@media (max-width:820px){.kp{grid-template-columns:repeat(2,1fr)}.two{grid-template-columns:1fr}}@media print{@page{size:A4 portrait}}"""


def render_html(m):
    def table(t):
        if "kv" in t:
            return '<table class="data-table kv"><tbody>%s</tbody></table>' % "".join("<tr><th>%s</th><td>%s</td></tr>" % (_e(k), _e(v)) for k, v in t["kv"])
        return T._table(t)
    def bars(ch):
        d = Svg(330, ch.get("h", BARS_H), ch["title"])
        draw_bars(d, 0, 0, 330, ch)
        return "<div>%s</div>" % d.out()
    panel = lambda t, b: '<section class="section"><div class="panel">%s%s</div></section>' % ("<h2>%s</h2>" % _e(t) if t else "", b)  # noqa: E731
    return "".join([
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s - %s</title><style>%s%s</style></head><body><main class="shell">' % (
            _e(m["title"]), _e(m["name"]), T.CSS, CSS + T._font_css(FACE)),
        '<section class="hero"><div class="hero-top"><div><h1>%s</h1><div class="sub">%s</div></div>%s</div></section>' % (_e(m["title"]), _e(m["sub"]), '<img class="official-logo" alt="Candela Technologies" src="data:image/png;base64,%s">' % base64.b64encode(LOGO_PNG).decode()),
        '<section class="section"><div class="kp">%s</div><p class="avg">%s</p></section>' % ("".join("<div><span>%s</span><b>%s</b></div>" % (_e(k), _e(v)) for k, v in m["kpis"]), _e(m["kpi_note"])),
        panel("Key Observations", '<ul class="notes">%s</ul>' % "".join("<li>%s</li>" % _e(x) for x in m["notes"])) if m["notes"] else "",
        "".join(panel(t["title"], table(t)) for t in m["tables"]),
        panel("%d. Graphs" % (len(m["tables"]) + 1), '<div class="two">%s</div>%s' % ("".join(bars(b) for b in m["bars"]), "".join(T._line(x, 130) for x in m["lines"]))) if m["bars"] or m["lines"] else "",
        '<div class="footer">%s</div></main></body></html>' % _e(m["footer"])])


def render_pdf(m, now=None):
    d = pdf_writer.Pdf("%s - %s" % (m["title"], m["name"]), subject=m["title"], footer=m["footer"], face=FACE)
    L, W = d.LEFT, d.width
    d.image(L + W - 60, d.y - 3, 60, LOGO_PNG)
    d.text(L, d.y + 12, m["title"], size=17.5, bold=True, color="#0b2545")
    d.text(L, d.y + 27, m["sub"], size=7.8, color="#57606a")
    d.y += 42
    gap, top = 7.0, d.y
    cw = (W - 5 * gap) / 6
    for i, (k, v) in enumerate(m["kpis"]):
        x = L + i * (cw + gap)
        d.rect(x, top, cw, 44, fill="#f4f7fc")
        d.rect(x, top, cw, 2.5, fill=NAVY)
        d.text(x + 6, top + 16, k, size=7.4, color=MUTED)
        d.text(x + 6, top + 34, v, size=12.5 if len(v) < 11 else 10, bold=True, color=INK)
    d.text(L, top + 54, m["kpi_note"], size=7.5, color=MUTED)
    d.y = top + 58
    if m["notes"]:
        d.heading("Key Observations", size=11.5, rule=False)
        d.bullets(m["notes"], size=8.6)
    for t in m["tables"]:
        d.heading(t["title"], size=11.5, rule=False, keep=(len(t.get("rows") or t["kv"]) + 1) * 15.5)
        if "kv" in t:
            d.table([("", 2.6, "l"), ("", 9.4, "l")], [[{"text": k, "bold": True}, str(v)] for k, v in t["kv"]], size=8, header=False, pad_y=2.2)
        else:
            d.table(t["columns"], t["rows"], size=8, pad_y=2.4)
    if not m["bars"] and not m["lines"]:
        return d.save(now=now), len(d.pages)
    d.heading("%d. Graphs" % (len(m["tables"]) + 1), size=11.5, rule=False, keep=BARS_H + len(m["lines"]) * 170)
    half = (W - 22) / 2
    for n in range(0, len(m["bars"]), 2):
        for i, b in enumerate(m["bars"][n:n + 2]):
            draw_bars(d, L + i * (half + 22), d.y, half, b)
        d.y += max(b.get("h", BARS_H) for b in m["bars"][n:n + 2]) + 12
    for x in m["lines"]:
        room = pdf_writer.PAGE_H - d.BOTTOM - d.y - 34                  # a slightly lower graph rather than a page for it alone
        d.chart(x, height=room if 100 <= room < 130 else 130)
        d.space(4)
    return d.save(now=now), len(d.pages)


def make(series, checks, trace_path=None):
    m = build(series, checks, trace_path)
    pdf, pages = render_pdf(m)
    return m, render_html(m).encode("utf-8"), pdf, pages
