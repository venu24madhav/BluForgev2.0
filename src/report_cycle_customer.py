#!/usr/bin/env python3
"""The connection reliability report for a customer's engineer, in the layout of the A2DP report (report_a2dp_customer.py): KPI tables, then
graphs.

    model = build(json_bytes)

The device is connected and disconnected again and again. Every time is read from the packet capture of the test (cycle_packets.py) and is
stored with the result. A test made before the captures existed has only the time on BluForge's own clock, and the report says so. Averages
with the lowest and highest value; no median, percentile or grade.
"""
import json

import cycle_packets as cp
import report_a2dp_customer as A
import report_a2dp_series as S
from report_a2dp import ReportError, _safe_name
from report_theme import AMBER, LIGHT, NAVY

TITLE = "Connection Reliability Report"
ROWS = 60                             # a longer test lists only the connections that need a look; the CSV file has them all
PHASES = (("Connection (paging)", "paging_ms", "Create Connection - Connection Complete"), ("Security exchange", "security_ms", "Connection Complete - Encryption Change"),
          ("Profile set-up", "profile_ms", "Encryption on - audio stream opened (AVDTP OPEN accepted)"))
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
_many = lambda n, one, more=None: "%d %s" % (n, one if n == 1 else more or one + "s")  # noqa: E731


def _nums(ns):
    return ("connection " if len(ns) == 1 else "connections ") + A._join([str(n) for n in ns[:12]] + (["%d more" % (len(ns) - 12)] if len(ns) > 12 else []))


def reason(r):
    """Why this connection did not work, in words."""
    if r.get("hci_status"):
        return cp.why(r["hci_status"])
    return A.plain_error(r.get("error") or "no reason recorded")


def notes(sm, rows, good, timed, packets):
    out, bad = [], [r for r in rows if not r.get("ok")]
    n, asked = len(rows), sm.get("cycles_requested")
    drops = [r for r in rows if r.get("dropped")]
    if not bad:
        out.append("The device connected every time (%d of %d)%s." % (n, n, ", and no connection dropped by itself" if packets and not drops else ""))
    why = {}
    for r in bad:
        why.setdefault(reason(r), []).append(r["n"])
    for text, ns in why.items():
        out.append("%s failed: %s." % (_nums(ns)[0].upper() + _nums(ns)[1:], text))
    for r in drops[:6]:
        out.append("Connection %d dropped by itself %s after it came up: %s." % (r["n"], "%.1f s" % r["held_s"] if num(r.get("held_s")) else "", cp.why(r["end_reason"])))
    if len(drops) > 6:
        out.append("%d more connections dropped by themselves." % (len(drops) - 6))
    if asked and n < asked:
        out.append("The test was stopped after %d of %d connections." % (n, asked))
    own = [r["n"] for r in rows if r.get("by_device")]
    if own:
        out.append("The device connected by itself before BluForge asked in %s. These are not part of the times." % _nums(own))
    again = [r["n"] for r in good if (r.get("requests") or 0) > 1]
    if again:
        out.append("BluForge had to ask more than once in %s. The times include the extra requests." % _nums(again))
    vals = [r["total"] for r in timed]
    if len(vals) > 2:
        slow = max(timed, key=lambda r: r["total"])
        rest = [r["total"] for r in timed if r is not slow]
        if slow["total"] > 2 * A._mean(rest):
            part = max(PHASES, key=lambda p: slow.get(p[1]) or 0) if packets else None
            out.append("Connection %d was the slowest at %s ms. The others took %s ms on average.%s" % (slow["n"], A._f(slow["total"]), A._f(A._mean(rest)),
                       " Most of its time was the %s." % {"paging_ms": "connection step (paging)", "security_ms": "security exchange", "profile_ms": "profile set-up"}[part[1]] if part else ""))
    if sm.get("pcap") and not sm["pcap"].get("complete"):
        out.append("The packet capture is not complete, so later connections may lack times.")
    if not packets:
        out.append("This test has no packet capture, so the times come from BluForge's own clock and cannot be split into steps.")
    return out


def build(json_bytes):
    try:
        doc = json.loads(json_bytes)
        sm, rows = doc["summary"], [dict(r) for r in doc.get("samples") or [] if isinstance(r, dict) and num(r.get("n"))]
    except (ValueError, KeyError, TypeError):
        raise ReportError("this file is not a connection reliability result")
    if not rows:
        raise ReportError("this test was stopped before the first connection, so there is nothing to report")
    packets, link = bool(sm.get("link")), sm.get("link") or {}
    for r in rows:
        r["total"] = r.get("setup_ms") if packets else r.get("transport_ms")
    good = [r for r in rows if r.get("ok")]
    timed = [r for r in good if num(r["total"]) and not r.get("by_device")]
    name = (sm.get("dut") or {}).get("name") or sm.get("addr")
    n, ok, vals = len(rows), len(good), [r["total"] for r in timed]
    drops = [r for r in rows if r.get("dropped")]
    rel, own = [[r["release_ms"] for r in rows if num(r.get("release_ms")) and bool(r.get("release_by_device")) == d] for d in (False, True)]
    ended = [r for r in rows if r.get("held_s") is not None]
    mean, f = A._mean, A._f
    rate = "%s %%" % f(100.0 * ok / n, 0 if ok in (0, n) else 1)
    run = best = 0
    for r in rows:
        run = run + 1 if r.get("ok") else 0
        best = max(best, run)

    def stat(nm, vs, how, dec=0):
        vs = [v for v in vs if num(v)]
        return [{"text": nm, "bold": True}] + [{"text": f(x(vs), dec) if vs else A.NREC, "bold": x is mean} for x in (mean, min, max)] + [how]
    res = [("Connections tried", "%d" % n), ("Successful", "%d (%s)" % (ok, rate)), ("Failed", str(n - ok)),
           ("Most successful in a row", str(best))]
    if packets:
        res += [("Dropped by themselves", "%d of %d" % (len(drops), ok)),
                ("Connection requests sent", "%d for %s" % (sum(r.get("requests") or 0 for r in rows), _many(n, "connection")))]
    t2 = [stat("Set-up latency (total)", vals, "Connection request - audio stream opened" if packets else "Connection request - audio connection ready, on BluForge's clock")]
    if packets:
        t2 = [stat(a, [r.get(k) for r in timed], how) for a, k, how in PHASES] + t2 + ([stat("Disconnection", rel, "Disconnect - Disconnection Complete")] if rel else []) + (
            [stat("Disconnection (link ended by the device)", own, "Audio stream closed by BluForge (AVDTP CLOSE) - Disconnection Complete")] if own else [])
    det = [("Device", name), ("Bluetooth address", sm.get("addr")), ("Test radio", "%s (hci%s)" % ((sm.get("radio") or {}).get("addr") or A.NREC, sm.get("hci")))]
    if link.get("connections"):
        enc = "%s in %d of %d connections" % ("On", link.get("encrypted") or 0, link.get("connections") or 0) if link.get("encrypted") else "Off"
        det += [("Link type", A.LINK_TYPES.get(link.get("link_type")) or A.NREC),
                ("Encryption", enc + (", %s" % link["cipher"] if link.get("cipher") else "") + (", %d-bit key" % link["key_bits"] if link.get("key_bits") else ""))]
    if num(sm.get("gap_s")):
        det.append(("Each cycle", "Connect, wait %g s, disconnect, wait %g s; the last connection stays up" % (sm["gap_s"], sm["gap_s"])))
    det.append(("Test duration", "%s s" % f(sm.get("duration_s"))))
    show = rows if n <= ROWS else [r for r in rows if not r.get("ok") or r.get("dropped") or r.get("by_device") or (r.get("requests") or 0) > 1][:ROWS]
    tell = lambda r: "Failed" if not r.get("ok") else "Dropped" if r.get("dropped") else "By the device" if r.get("by_device") else "Connected"  # noqa: E731
    cell = lambda r, k: f(r[k]) if num(r.get(k)) and r.get("ok") and not (r.get("by_device") and k != "release_ms") else "-"  # noqa: E731
    keys = [("Paging", "paging_ms"), ("Security", "security_ms"), ("Profile", "profile_ms"), ("Total", "total")] + ([("Disconnection", "release_ms")] if rel or own else []) if packets else [("Set-up latency", "total")]
    tables = [{"title": "1. Connection results", "kv": res},
              {"title": "2. Connection timing (ms)", "columns": [("", 3.2, "l"), ("Average", 1.3, "r"), ("Lowest", 1.3, "r"), ("Highest", 1.3, "r"), ("From - to", 5.4, "l")], "rows": t2},
              {"title": "3. Connection details", "kv": det}]
    if show:
        tables.append({"title": "4. Every connection (ms)" if n <= ROWS else "4. Connections with a problem (ms)",
                       "columns": [("Connection", 1.6, "l"), ("Result", 2.4, "l")] + [(a, 1.7, "r") for a, _k in keys],
                       "rows": [[{"text": str(r["n"]), "bold": True}, tell(r)] + [cell(r, k) for _a, k in keys] for r in show]})
    bars, lines = [], []
    if packets and timed:
        by = sorted(timed, key=lambda r: r["total"])
        parts = lambda r: [r.get(k) for _a, k, _h in PHASES]  # noqa: E731
        avg = [mean([r.get(k) for r in timed if num(r.get(k))]) for _a, k, _h in PHASES]
        three = [("Fastest", parts(by[0])), ("Average", avg), ("Slowest", parts(by[-1]))] if len(by) > 1 else [("Connection %d" % by[0]["n"], parts(by[0]))]
        names = [(a, c) for (a, _k, _h), c in zip(PHASES, (NAVY, AMBER, LIGHT))]
        bars.append({"title": "Set-up latency by step", "note": "ms", "stacked": True, "left": 52.0 if len(by) > 1 else 72.0, "names": names, "rows": three})
        if len(by) > 1:
            col = lambda k: [r[k] for r in timed if num(r.get(k))]  # noqa: E731
            bars.append({"title": "Range of each step", "note": "ms", "stacked": False, "left": 52.0, "names": [("Lowest", LIGHT), ("Average", NAVY), ("Highest", AMBER)],
                         "rows": [(lab, [min(col(k)), mean(col(k)), max(col(k))]) for lab, k in (("Paging", "paging_ms"), ("Security", "security_ms"), ("Profile", "profile_ms")) if col(k)]})
    if len(timed) > 1:
        s = [{"name": "Set-up latency (total)", "color": NAVY, "points": [(r["n"], r["total"]) for r in timed]}]
        if packets:
            s.append({"name": "Connection (paging)", "color": AMBER, "points": [(r["n"], r["paging_ms"]) for r in timed if num(r.get("paging_ms"))]})
        lines.append({"title": "Set-up latency of each connection", "y_label": "ms", "x_label": "connection number", "x_whole": True, "series": s, "y_min": 0})
        off = [(r["n"], r["release_ms"]) for r in rows if num(r.get("release_ms"))]
        if len(off) > 1 and not (rel and own):               # two kinds are not one line
            lines.append({"title": "Disconnection time", "y_label": "ms", "x_label": "connection number", "x_whole": True, "series": [{"name": "Disconnection", "color": NAVY, "points": off}], "y_min": 0})
    ms = lambda v: "%s ms" % f(v) if vals else A.NREC  # noqa: E731
    return {"title": TITLE, "name": name, "sub": "%s  |  %s  |  %s  |  BluForge %s" % (name, S._utc(sm.get("started_at")), _many(n, "connection"), sm.get("tool_version", "?")),
            "kpis": [("Successful", "%d of %d" % (ok, n)), ("Success rate", rate),
                     ("Set-up latency", ms(mean(vals))), ("Fastest", ms(min(vals, default=None))), ("Slowest", ms(max(vals, default=None))),
                     ("Dropped", str(len(drops)) if packets else A.NREC)],
            "kpi_note": "Set-up latency is the average of all timed connections" if len(vals) > 1 else "", "notes": notes(sm, rows, good, timed, packets), "tables": tables, "bars": bars, "lines": lines,
            "footer": "%s | %s | Candela Technologies" % (TITLE, name), "filename": "BluForge_Connection_Reliability_%s" % _safe_name(name)}
