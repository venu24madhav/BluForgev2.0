#!/usr/bin/env python3
"""The AVRCP report for a customer's engineer, in the layout of the A2DP report (report_a2dp_customer.py): KPI tables, then graphs.

    model, html_bytes, pdf_bytes, pages = make(report, trace_path)

report = the run's report.json (dict); trace_path = its packet capture (btsnoop). Every time and count is read from the capture: from the
moment a command left the radio to the moment the answer arrived. Averages only, no median or percentile, and no overall grade. A problem
of the device is under "Key Observations"; a step that was not done has no row.
"""
import re

import avrcp_checks
import avrcp_conf as av
import conf_trace as tr
import report_a2dp_customer as A
import report_conf_parts as P
import report_avrcp_conf as R
from report_a2dp import ReportError, _safe_name
from report_theme import AMBER, BLUE, LIGHT, NAVY

TITLE = "AVRCP Remote Control Performance Report"
EVENTS = {"VOLUME_CHANGED": "volume", "BATT_STATUS_CHANGED": "battery status", "PLAYBACK_STATUS_CHANGED": "play status", "TRACK_CHANGED": "track"}
NAMES = {"GetPlayStatus": "Read play status", "GetElementAttributes": "Read track information"}
CATEGORY = {1: " (play, pause and track keys)", 2: " (volume)"}
KEY_LIMIT, VOL_LIMIT, INFO_LIMIT = av.T_RCP_MS, av.T_MTC_MS, av.T_MTP_MS


class NoData(ReportError):
    """The capture holds no AVRCP exchange."""


# ------------------------------------------------------------------ the packet capture
def read_capture(path, addr):
    """{links, tx, msgs, acl}: links = each connection to `addr` with its phases; tx = every AVRCP command with its answers."""
    want, frames = bytes.fromhex(addr.replace(":", ""))[::-1], list(tr.read_btsnoop(path))
    dec, links, asked, cur = tr.decode_file(path), [], None, None
    for t, op, _i, d in frames:
        if op == 2 and d[:2] == b"\x05\x04" and d[3:9] == want:                        # HCI Create Connection
            asked = (t, "tester")
        elif op == 3 and d[0] == 0x04 and d[2:8] == want:                              # Connection Request
            asked = (t, "dut")
        elif op == 3 and d[0] == 0x03 and d[5:11] == want:                             # Connection Complete
            if d[2] == 0 and asked:
                cur = {"by": asked[1], "asked": asked[0], "up": t, "handle": int.from_bytes(d[3:5], "little") & 0xFFF, "type": d[11], "enc": None,
                       "cipher": None, "bits": None, "ctl": None, "end": None}
                links.append(cur)
            asked = None
        elif cur and op == 3 and d[0] == 0x08 and d[2] == 0 and int.from_bytes(d[3:5], "little") & 0xFFF == cur["handle"] and d[5] and not cur["enc"]:
            cur.update(enc=t, cipher=A.CIPHERS.get(d[5]))
        elif cur and op == 3 and d[0] == 0x0E and d[3:5] == b"\x08\x14" and d[5] == 0 and int.from_bytes(d[6:8], "little") & 0xFFF == cur["handle"]:
            cur["bits"] = cur["bits"] or d[8] * 8
        elif cur and op == 3 and d[0] == 0x05 and int.from_bytes(d[3:5], "little") & 0xFFF == cur["handle"]:
            cur["end"], cur = t, None
    hs = av.dut_handles(dec, addr)
    ctl = [c for c in dec.avctp_channels() if c["handle"] in hs and c["opened_t"]]
    for k in links:
        c = next((c for c in ctl if c["opened_t"] >= k["up"] and (k["end"] is None or c["opened_t"] <= k["end"])), None)
        k["ctl"], k["ctl_by"] = (c["opened_t"], c["initiator"]) if c else (None, None)
    msgs = [m for m in dec.avrcp if m["handle"] in hs]
    txs, ends = av.transactions(msgs), sorted([c["closed_t"] for c in ctl if c.get("closed_t")] + [k["end"] for k in links if k["end"]] + [f[0] for f in frames[-1:]])
    for x in txs:                                                                      # the channel or the recording ended before the answer was due
        t = x["cmd"]["t"]
        x["cut"] = not x["rsps"] and any(t <= e <= t + INFO_LIMIT / 1000 for e in ends)
    size = []
    ids = {("tester", c["dut_cid"]) for c in ctl} | {("dut", c["tester_cid"]) for c in ctl}
    for t, op, _i, d in frames:                                                        # ACL packets that carry an AVRCP message
        if op in (4, 5) and int.from_bytes(d[:2], "little") & 0xFFF in hs and (d[1] >> 4) & 3 != 1 and len(d) >= 14:
            side = "tester" if op == 4 else "dut"
            if (side, int.from_bytes(d[6:8], "little")) in ids and tr.looks_like_avctp(d[8:]):
                size.append((side, int.from_bytes(d[2:4], "little")))
    return {"links": links, "tx": txs, "sizes": size, "channels": len(ctl)}


def _kind(x):
    """(order, name, limit ms) of a command BluForge sent to the device."""
    c = x["cmd"]
    if "op_id" in c:
        key = next((k for k, v in av.OP_IDS.items() if v == c["op_id"]), "key 0x%02X" % c["op_id"])
        return 0, "%s key" % av.KEY_LABELS.get(key, key), KEY_LIMIT
    if c["opcode"] == tr.AVC_OP_UNIT_INFO or c["opcode"] == tr.AVC_OP_SUBUNIT_INFO:
        return 4, "Device information", None
    pdu = c.get("pdu")
    if pdu == 0x50 and c.get("volume") is not None and not c.get("volume_top_bit"):
        return 1, "Set volume", VOL_LIMIT
    if pdu == 0x10 and c.get("capability_id") in (tr.CAP_COMPANY_ID, tr.CAP_EVENTS_SUPPORTED):
        return 2, "Read supported features", INFO_LIMIT
    if pdu == 0x31 and c.get("event") in tr.AVRCP_EVENTS:
        return 3, "Register for %s updates" % EVENTS.get(tr.AVRCP_EVENTS[c["event"]], tr.AVRCP_EVENTS[c["event"]].lower().replace("_", " ")), INFO_LIMIT
    if pdu in (0x10, 0x31, 0x50, 0xFF):
        return 5, "Invalid commands (on purpose)", None
    return 4, NAMES.get(c.get("pdu_name")) or str(c.get("pdu_name") or c["opcode_name"]), None


def commands(txs):
    """[{name, limit, sent, ms: [...], types: {answer: n}}] of BluForge's commands, keys first."""
    out = {}
    for x in txs:
        if x["initiator"] == "tester" and not x.get("cut"):
            order, name, limit = _kind(x)
            g = out.setdefault(name, {"order": order, "name": name, "limit": limit, "sent": 0, "ms": [], "types": {}})
            g["sent"] += 1
            if x["rsps"]:
                g["ms"].append((x["rsps"][0]["t"] - x["cmd"]["t"]) * 1000)
                k = x["rsps"][0]["ctype"]
                if k == "ACCEPTED" and x["cmd"].get("volume_top_bit") and not x["rsps"][0].get("volume_top_bit"):
                    k = "CORRECTED"                                                    # took the volume without the reserved bit, as AVRCP asks
                g["types"][k] = g["types"].get(k, 0) + 1
    return sorted(out.values(), key=lambda g: g["order"])


def volumes(txs, z):
    """[(seconds, volume)]: every volume the device confirmed or reported."""
    v = []
    for x in txs:
        if x["initiator"] == "tester" and x["cmd"].get("pdu") in (0x31, 0x50):
            v += [(r["t"] - z, r["volume"]) for r in x["rsps"] if r.get("volume") is not None and r["ctype"] in ("ACCEPTED", "INTERIM", "CHANGED")]
    return sorted(v)


# ------------------------------------------------------------------ key observations
def _volume_updates_due(txs):
    """True when the device had agreed to report volume changes, and could still go louder, before BluForge sent its Volume up key."""
    up = next((x["cmd"]["t"] for x in txs if x["initiator"] == "tester" and x["cmd"].get("op_id") == av.OP_IDS["VOLUME_UP"]), None)
    seen = [r["volume"] for x in txs if x["initiator"] == "tester" and x["cmd"].get("pdu") in (0x31, 0x50) for r in x["rsps"]
            if up and r["t"] < up and r.get("volume") is not None and r["ctype"] in ("ACCEPTED", "INTERIM", "CHANGED")]
    agreed = any(x["cmd"].get("event") == tr.EVENT_VOLUME_CHANGED and any(r["ctype"] == "INTERIM" and up and r["t"] < up for r in x["rsps"]) for x in txs)
    return bool(agreed and seen and seen[-1] < 127)


def notes(report, groups, volume_due=False):
    procs = report.get("procedures") or []
    out = P.not_completed(procs, R._name)
    late = []
    for g in groups:
        miss = g["sent"] - len(g["ms"])
        if miss:
            out.append("%s: the device did not answer %d of %d command(s)." % (g["name"], miss, g["sent"]))
        rest = sorted(g["ms"])
        if len(rest) > 2 and rest[-1] > 50 and rest[-1] > 3 * A._mean(rest[:-1]):
            late.append("%s: one answer took %.0f ms, the other %d took %.0f to %.0f ms%s." % (
                g["name"], rest[-1], len(rest) - 1, rest[0], rest[-2], " (AVRCP limit: %s ms)" % A._f(g["limit"]) if g["limit"] and rest[-1] <= g["limit"] else ""))
    for p in procs:
        for c in [c for c in p.get("checks") or [] if c.get("ok") is False][:3]:
            if "lists EVENT_VOLUME_CHANGED" in c["name"]:
                out.append("The device says that it supports volume control (category 2), but volume updates are not in its list of supported events.")
            else:
                out.append("%s. %s" % (R._name(p), P.finding(R._plain_name(c["name"]), c.get("detail"))))
        for g in (p.get("evidence") or {}).get("guided") or []:
            if g.get("result") == "pressed, not received":
                out.append("%s button: it was pressed, but the device sent no command." % g["button"])
        for n in p.get("notes") or []:
            if volume_due and "no Volume Changed" in n and "after VOLUME_UP" in n:
                late.append("The device accepted the Volume up key sent by BluForge but did not report a new volume after it.")
            elif "same volume after" in n:
                out.append("The device reported the same volume after its Volume up and its Volume down button%s." % (n[n.rfind(" ("):] if " (" in n else ""))
    return list(dict.fromkeys(out + late))


# ------------------------------------------------------------------ the model
def build(report, trace_path):
    prof, run = report.get("dut_profile") or {}, report.get("run") or {}
    addr = prof.get("addr") or run.get("addr")
    cap = read_capture(trace_path, addr)
    if not any(x["rsps"] for x in cap["tx"] if x["initiator"] == "tester"):
        raise NoData("the capture holds no answered AVRCP command")
    f, mean, procs = A._f, A._mean, {p["procedure"]: p for p in report.get("procedures") or []}
    name, links, groups = prof.get("name") or addr, [k for k in cap["links"] if k["ctl"]], commands(cap["tx"])
    bold = lambda s: {"text": s, "bold": True}  # noqa: E731

    # 1. connection timing: one column for each connection
    who = [("BluForge" if k["by"] == "tester" else "Device") + " connects" for k in links]
    who = [w if who.count(w) == 1 else "%s (%d)" % (w, who[:i + 1].count(w)) for i, w in enumerate(who)]
    d = lambda a, b: (b - a) * 1000 if a and b else None  # noqa: E731
    ph = [(d(k["asked"], k["up"]), d(k["up"], k["enc"]), d(k["enc"] or k["up"], k["ctl"])) for k in links]
    total = [d(k["asked"], k["ctl"]) for k in links]
    own = [t for k, t in zip(links, total) if k["by"] == "tester"]
    tables = []
    if links:
        rows = [("Connection", [x[0] for x in ph], "Connection request - Connection Complete"), ("Security exchange", [x[1] for x in ph], "Connection Complete - Encryption Change"),
                ("Profile set-up", [x[2] for x in ph], "Encryption on - AVRCP channel accepted"), ("Set-up latency (total)", total, "Connection request - AVRCP channel accepted")]
        tables.append({"title": "Connection timing (ms)", "columns": [("", 3.2, "l")] + [(w, 2.2, "r") for w in who] + [("From - to", 5.2, "l")],
                       "rows": [[bold(a)] + [f(x) for x in v] + [how] for a, v, how in rows]})

    # 2. connection details
    first = next(iter(links or cap["links"]), None)
    role = lambda k: "AVRCP %s, category %s" % (prof.get(k + "_version") or A.NREC, ", ".join("%s%s" % (c, CATEGORY.get(c, "")) for c in prof.get(k + "_categories") or []) or "none") if prof.get(k + "_record") else "Not supported"  # noqa: E731
    ev = prof.get("events_supported")
    det = [("Device", name), ("Bluetooth address", addr)] + ([
        ("Link type", A.LINK_TYPES.get(first["type"], "type %d" % first["type"])), ("Connection handle", "0x%04X" % first["handle"]),
        ("Encryption", "%s%s" % (first["cipher"], ", %d-bit key" % first["bits"] if first["bits"] else "") if first["cipher"] else A.NREC)] if first else []) + [
        ("Control channel", "AVCTP %s, PSM 0x0017" % (prof.get("avctp_version") or "")),
        ("Target role", role("tg")), ("Controller role", role("ct")),
        ("Updates it can report", ", ".join(EVENTS.get(e, e.lower().replace("_", " ")) for e in ev).capitalize() if ev else A.NREC), ("Media browsing", "Supported" if prof.get("browsing") else "Not supported")]
    tables.append({"title": "Connection details", "kv": det})

    # 3. response times
    if groups:
        rows = []
        for g in groups:
            v, ans = g["ms"], ", ".join("%s%s" % (k.replace("_", " ").capitalize(), " (%d)" % n if len(g["types"]) > 1 else "") for k, n in g["types"].items())
            rows.append([bold(g["name"]), f(g["sent"]), f(len(v))] + ([f(mean(v), 1), f(min(v), 1), f(max(v), 1)] if v else ["-"] * 3) + [f(g["limit"]) if g["limit"] else "-", ans or "No answer"])
        tables.append({"title": "Response time of the device (ms)", "columns": [("Command from BluForge", 3.6, "l"), ("Sent", 0.9, "r"), ("Answered", 1.4, "r"), ("Average", 1.3, "r"), ("Min", 0.9, "r"),
                                                                                ("Max", 0.9, "r"), ("AVRCP limit", 1.6, "r"), ("Answer", 3.5, "l")], "rows": rows})

    # 4. buttons, 5. volume
    guided = ((procs.get("buttons_ct") or {}).get("evidence") or {}).get("guided") or []
    presses = list(((procs.get("buttons_ct") or {}).get("evidence") or {}).get("presses") or [])
    rows = []
    for g in guided:
        if g["result"] in ("not run", "no press detected"):
            continue
        got, ms = g.get("received") or "", None
        key = next((k for k, lab in av.KEY_LABELS.items() if lab == got), None)
        hit = next((p for p in presses if p["key"] == key), None)
        if hit:
            presses.remove(hit)
            ms = hit["released_after_s"] * 1000 if hit["released_after_s"] is not None else None
        vol = re.search(r"(\d+) of 127", got)
        rows.append([bold(g["button"]), "Yes" if g["result"] == "received" else "No", "%s (pass-through command)" % key if hit else "New volume: %s of 127" % vol.group(1) if vol else
                     {"not on device": "The device has no such button"}.get(g["result"], got or "-"), "-" if ms is None else f(ms)])
    pressed = [r for r in rows if r[2] != "The device has no such button"]
    if rows:
        tables.append({"title": "Buttons on the device", "columns": [("Button pressed", 3.0, "l"), ("Received", 1.6, "l"), ("What the device sent", 5.0, "l"), ("Press to release (ms)", 2.6, "r")], "rows": rows})
    steps = [s for s in ((procs.get("absolute_volume") or {}).get("evidence") or {}).get("steps") or [] if s.get("verdict") != "not_sent"]
    if steps:
        pc = lambda v: A.NREC if v is None else "%d of 127 (%.0f %%)" % (v, v * 100 / 127)  # noqa: E731
        same = {}
        for s in steps:
            same.setdefault((s["requested"], s.get("actually_set"), str(s.get("response") or "No answer").capitalize()), []).append(s.get("response_ms"))
        tables.append({"title": "Volume set by BluForge", "columns": [("Volume requested", 3.0, "l"), ("Volume confirmed by the device", 3.6, "l"), ("Answer", 2.4, "l"), ("Commands", 1.4, "r"), ("Average response (ms)", 2.8, "r")],
                       "rows": [[bold(pc(want)), pc(got), ans, f(len(v)), "-" if mean(v) is None else f(mean(v), 1)] for (want, got, ans), v in same.items()]})

    # 6. traffic
    tx, rx = [n for s, n in cap["sizes"] if s == "tester"], [n for s, n in cap["sizes"] if s == "dut"]
    cmd, theirs = [x for x in cap["tx"] if x["initiator"] == "tester"], [x for x in cap["tx"] if x["initiator"] == "dut"]
    answered, cut = sum(1 for x in cmd if x["rsps"]), sum(1 for x in cmd if x.get("cut"))
    if tx and rx:
        tables.append({"title": "AVRCP packets", "columns": [("", 3.6, "l"), ("Sent (TX)", 1.6, "r"), ("Received (RX)", 1.8, "r"), ("What it is", 5.2, "l")], "rows": [
            [bold("AVRCP packets"), f(len(tx)), f(len(rx)), "ACL packets that carry an AVRCP message"],
            [bold("Commands"), f(len(cmd)), f(len(theirs)), "From BluForge / from the device%s" % ("; %d cut off at the end" % cut if cut else "")],
            [bold("Total data (bytes)"), f(sum(tx)), f(sum(rx)), "ACL data, with the L2CAP header"],
            [bold("Minimum packet size (bytes)"), f(min(tx)), f(min(rx)), "Smallest AVRCP packet"],
            [bold("Maximum packet size (bytes)"), f(max(tx)), f(max(rx)), "Largest AVRCP packet"],
            [bold("Average packet size (bytes)"), f(mean(tx)), f(mean(rx)), "All AVRCP packets"]]})
    for i, t in enumerate(tables):
        t["title"] = "%d. %s" % (i + 1, t["title"])

    # graphs
    bars, lines = [], []
    if links:
        bars.append({"title": "Connection phases", "note": "ms", "stacked": True, "left": 82.0, "names": [("Connection", NAVY), ("Security", AMBER), ("Profile set-up", LIGHT)],
                     "rows": [(w, list(x)) for w, x in zip(who, ph)]})
    timed = [g for g in groups if g["ms"]]
    if timed:
        bars.append({"title": "Response time of the device", "note": "ms", "stacked": False, "left": 130.0, "h": max(A.BARS_H, 44.0 + 23 * len(timed)), "names": [("Average", NAVY), ("Slowest", LIGHT)],
                     "rows": [(g["name"], [mean(g["ms"]), max(g["ms"])]) for g in timed]})
    z = cap["tx"][0]["cmd"]["t"]
    v = volumes(cap["tx"], z)
    if len(v) > 1:
        pts = [v[0]]
        for t, x in v[1:]:
            pts += [(t, pts[-1][1]), (t, x)]
        lines.append({"title": "Volume of the device", "y_label": "0 to 127", "x_label": "time from the first AVRCP command (s)", "series": [{"name": "Volume", "color": BLUE, "points": pts}], "y_min": 0})

    ms_of = lambda n: [x for g in groups if g["order"] == n for x in g["ms"]]  # noqa: E731
    kp = lambda x, u=" ms", dec=0: "-" if mean(x) is None else "%s%s" % (f(mean(x), dec), u)  # noqa: E731
    kpis = [("Set-up latency", kp(own or [t for t in total if t is not None])), ("Key response", kp(ms_of(0), dec=1)), ("Volume response", kp(ms_of(1), dec=1)),
            ("Commands answered", "%d of %d" % (answered, len(cmd) - cut)), ("Buttons received", "%d of %d" % (sum(r[1] == "Yes" for r in pressed), len(pressed)) if pressed else "-"),
            ("AVRCP packets", f(len(cap["sizes"])))]
    when = P.utc(run.get("started"))
    return {"title": TITLE, "name": name, "sub": "%s  |  %s  |  BluForge %s" % (name, when, (report.get("tool") or {}).get("version", "?")), "kpis": kpis,
            "kpi_note": "Response times are averages, measured at BluForge's radio from the command to the device's answer (radio link included)", "notes": notes(report, groups, _volume_updates_due(cap["tx"])), "tables": tables, "bars": bars, "lines": lines,
            "footer": "%s | %s | Candela Technologies" % (TITLE, name), "filename": "BluForge_AVRCP_KPI_%s" % _safe_name(name)}


def make(report, trace_path):
    m = build(report, trace_path)
    pdf, pages = A.render_pdf(m)
    return m, A.render_html(m).encode("utf-8"), pdf, pages
