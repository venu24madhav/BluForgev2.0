#!/usr/bin/env python3
"""The customer-facing summary of an A2DP test series: the four headline cards, the key findings and the charts (bar charts per run,
the delivery time over the run). Built only from numbers the report already worked out from the stored run data (a2dp_kpis), so
it can say nothing the KPI table does not. A KPI that was not measured is shown as not measured, never as zero."""
import a2dp_kpis as K
from report_theme import AMBER, BLUE, GREEN, LIGHT, NAVY, ROSE, RUN_COLORS


def _v(k, key):
    x = k["kpis"].get(key)
    return x if isinstance(x, (int, float)) else None


def _ms(x):
    if x is None:
        return "n/a"
    return ("%.1f s" % (x / 1000.0)) if x >= 10000 else ("%.0f ms" % x if x >= 100 else "%.1f ms" % x)


def _med(agg, key):
    return (agg.get(key) or {}).get("median") if (agg.get(key) or {}).get("n") else None


def _rng(agg, key, fmt):
    a = agg.get(key) or {}
    if not a.get("n"):
        return "not measured"
    return fmt(a["min"]) if a["min"] == a["max"] else "%s to %s" % (fmt(a["min"]), fmt(a["max"]))


def cards(verdict, agg, runs, n_done, n_req):
    c = []
    lim = "disconnects and stream availability" if verdict["level"] in ("pass", "fail") else "see the result bar"
    c.append({"kicker": "Test runs completed", "metric": "%d of %d" % (n_done, n_req), "level": "pass" if n_done == n_req and n_done else "warn",
              "support": "Each run comprises connection from a disconnected state, audio streaming and measurement. Assessed criteria: %s." % lim})
    ready = _med(agg, "ready_ms")
    c.append({"kicker": "Time to streaming-ready", "metric": _ms(ready) if ready is not None else "not measured",
              "support": ("From connection request until the DUT accepts audio. Range: " + _rng(agg, "ready_ms", _ms) + ".") if ready is not None else
                         "Connection time was not measured in these runs."})
    p99 = _med(agg, "delivery_p99_ms")
    c.append({"kicker": "Packet delivery time (99th percentile)", "metric": _ms(p99) if p99 is not None else "not measured",
              "support": ("Median %s; mean jitter %s." % (_ms(_med(agg, "delivery_p50_ms")),
                          ("%.2f ms" % _med(agg, "jitter_ms")) if _med(agg, "jitter_ms") is not None else "n/a")) if p99 is not None else
                         "Packet delivery time was not measured."})
    act = _med(agg, "active_pct")
    tot = [sum((k["kpis"].get(x) or 0) for k in runs) for x in ("disconnects", "device_suspends", "radio_drops")]
    c.append({"kicker": "Stream availability", "metric": ("%.1f %% active" % act) if act is not None else "not measured",
              "support": "%d disconnect(s), %d suspension(s) requested by the DUT, %d flushed packet(s) across all runs." % tuple(tot) if runs else
                         "No run produced data."})
    return c


def findings(verdict, agg, runs, codecs, run_ids, n_done, n_req, fresh):
    f = []
    f.append(("Result: %s." % verdict["label"], verdict["detail"]))
    if not runs:
        return f
    cm, rm = _med(agg, "connect_ms"), _med(agg, "ready_ms")
    if rm is not None:
        txt = "Median time to streaming-ready: %s across %d run(s) (range %s)." % (_ms(rm), len(runs), _rng(agg, "ready_ms", _ms))
        slow = [(i, _v(k, "ready_ms")) for i, k in zip(run_ids, runs) if _v(k, "ready_ms") is not None]
        if len(slow) > 2:
            worst = max(slow, key=lambda x: x[1])
            if worst[1] > 3 * rm:
                txt += " Run %s was considerably slower (%s); the median represents typical behaviour." % (worst[0], _ms(worst[1]))
        txt += " Each run started from a disconnected state." if fresh else " Not every run started from a disconnected state."
        f.append(("Connection:", txt))
    sa, fa = _med(agg, "start_answer_ms"), _med(agg, "first_audio_ms")
    if sa is not None or fa is not None:
        f.append(("Stream start:", "The DUT responded to the AVDTP START request in %s; the first audio packet was acknowledged %s after the request." % (_ms(sa), _ms(fa))))
    p50, p99, jit = _med(agg, "delivery_p50_ms"), _med(agg, "delivery_p99_ms"), _med(agg, "jitter_ms")
    if p50 is not None:
        f.append(("Audio delivery:", "Median packet delivery time %s, 99th percentile %s, mean jitter %s. Values refer to delivery to the DUT's radio "
                  "and exclude the DUT's internal audio latency." % (_ms(p50), _ms(p99), ("%.2f ms" % jit) if jit is not None else "n/a")))
    dp, dk = _med(agg, "delivered_pct"), _med(agg, "delivered_kbps")
    if dp is not None:
        f.append(("Throughput:", "Audio data acknowledged by the DUT's link: %.1f %% of the maximum rate of the negotiated %s configuration "
                  "(a fully sustained stream measures 100 to 104 %%)." % (dp, ", ".join(codecs))))
    elif dk is not None:
        f.append(("Throughput:", "Audio data acknowledged by the DUT's link: %.1f kbit/s. No percentage is given because the nominal rate of "
                  "this codec configuration (%s) is not decoded by BluForge." % (dk, ", ".join(codecs))))
    wk = _med(agg, "worst_interval_pct")
    if wk is not None:
        f.append(("Minimum throughput:", "The lowest one-second interval reached %.1f %% of the run's typical rate." % wk))
    tot = [sum((k["kpis"].get(x) or 0) for k in runs) for x in ("disconnects", "device_suspends", "radio_drops")]
    f.append(("Stability:", "%d disconnect(s), %d suspension(s) requested by the DUT and %d flushed packet(s) across %d run(s); the stream was active %s of the time." % (
        tot[0], tot[1], tot[2], len(runs), ("%.1f %%" % _med(agg, "active_pct")) if _med(agg, "active_pct") is not None else "n/a")
        + (" A run ends at a disconnection; its active time covers only the period before the disconnection."
           if tot[0] else "")))
    if n_done < n_req:
        f.append(("Incomplete:", "only %d of %d test runs completed." % (n_done, n_req)))
    return f


def _groups(run_ids, runs, spec):
    return [{"label": "Run %s" % i, "bars": [{"name": n, "color": c, "value": _v(k, key)} for n, key, c in spec]} for i, k in zip(run_ids, runs)]


def connect_split(k, ph):
    """(answer, security, rest) in ms of one run's time to ready-to-play, or None when the phases were not recorded."""
    ready = _v(k, "ready_ms")
    if not isinstance(ph, dict) or ph.get("answer_ms") is None or ready is None:
        return None
    ans, sec = ph["answer_ms"], ph.get("security_ms") or 0.0
    return ans, sec, max(0.0, ready - ans - sec)


CONNECT_DESC = ("Time to streaming-ready, divided into three phases using the controller's HCI events (kernel timestamps). "
                "1) Paging: from HCI Create Connection until HCI Connection Complete. The DUT listens for connection requests only "
                "during its page-scan windows, once per page-scan interval (up to 1.28 s in page-scan repetition mode R1, up to 2.56 s "
                "in R2); this phase is therefore governed by the DUT and varies between runs. 2) Security: link-key authentication "
                "and encryption, until HCI Encryption Change. 3) Profile set-up: AVDTP stream configuration and audio pipeline "
                "preparation. Lower values are better.")


def sections(agg, runs, run_ids, samples_by_run, codecs, phases_by_run=None):
    out = []
    phases_by_run = phases_by_run or {}
    splits = [connect_split(k, phases_by_run.get(i)) for i, k in zip(run_ids, runs)]
    if any(splits):
        groups, notes = [], []
        names = ("Paging", "Security", "Profile set-up", "Total")
        cols = (NAVY, AMBER, LIGHT, GREEN)
        for i, k, sp in zip(run_ids, runs, splits):
            ph = phases_by_run.get(i) or {}
            vals = list(sp) + [_v(k, "ready_ms")] if sp else [None, None, None, _v(k, "ready_ms")]
            groups.append({"label": "Run %s" % i, "bars": [{"name": n, "color": c, "value": v} for n, c, v in zip(names, cols, vals)]})
            if not sp and _v(k, "connect_ms") is None:
                notes.append("Run %s: the DUT initiated the connection (it paged BluForge); no connection request was sent and only the total is shown." % i)
            elif not sp:
                notes.append("Run %s: the phase breakdown was not recorded." % i)
            if ph.get("failed_pages"):
                notes.append("Run %s: %d connection request(s) ended in a page timeout before the DUT responded; this time is included in the paging phase." % (i, ph["failed_pages"]))
        conn_blocks = [{"type": "bars", "spec": {"title": "Time to streaming-ready, by run", "unit": "ms", "decimals": 0,
                                                 "desc": CONNECT_DESC, "groups": groups}}]
        if notes:
            conn_blocks.append({"type": "bullets", "items": notes})
    else:
        conn_blocks = [{"type": "bars", "spec": {
            "title": "Time to streaming-ready, by run", "unit": "ms", "decimals": 0,
            "desc": "From the BluForge connection request until the DUT is connected for audio (connection time) and ready to receive "
                    "audio (time to streaming-ready). The phase breakdown was not recorded (earlier BluForge version). Lower values are better.",
            "groups": _groups(run_ids, runs, [("Connection time", "connect_ms", NAVY), ("Time to streaming-ready", "ready_ms", LIGHT)])}}]
    out.append({"title": "Connection and stream start", "blocks": conn_blocks + [
        {"type": "bars", "spec": {
            "title": "Stream start by run", "unit": "ms", "decimals": 1,
            "desc": "From the AVDTP START request until the DUT responds, and until its link acknowledges the first audio packet. Lower values are better.",
            "groups": _groups(run_ids, runs, [("DUT response to START", "start_answer_ms", NAVY), ("First audio acknowledged", "first_audio_ms", LIGHT)])}}]})
    deliv = [{"type": "bars", "spec": {
        "title": "Audio packet delivery time by run", "unit": "ms", "decimals": 1,
        "desc": "Time from an audio packet leaving the BluForge controller until the DUT's link acknowledged it. The 99th percentile reflects weak reception and interference first; jitter is the mean variation between consecutive packets. Lower values are better.",
        "groups": _groups(run_ids, runs, [("Median", "delivery_p50_ms", NAVY), ("99th percentile", "delivery_p99_ms", AMBER), ("Jitter", "jitter_ms", LIGHT)])}}]
    series = []
    for n, (i, k) in enumerate(zip(run_ids, runs)):
        pts = [(s["t"], s["delay_avg_ms"]) for s in samples_by_run.get(i, []) if isinstance(s.get("t"), (int, float))
               and isinstance(s.get("delay_avg_ms"), (int, float)) and (s.get("delay_n") or 0) > 0]
        if len(pts) >= 2:
            series.append({"name": "Run %s" % i, "color": RUN_COLORS[n % len(RUN_COLORS)], "points": pts})
    if series:
        deliv.append({"type": "chart", "height": 150, "spec": {
            "title": "Mean packet delivery time over the run", "y_label": "ms per one-second interval (link delivery, not acoustic latency)",
            "x_label": "time since start of run (s)", "series": series, "y_min": 0}})
    out.append({"title": "Audio delivery", "blocks": deliv})
    have_pct = any(_v(k, "delivered_pct") is not None for k in runs)
    thr = []
    if have_pct:
        thr.append({"type": "bars", "spec": {
            "title": "Sustained data rate vs negotiated codec rate", "unit": "%", "decimals": 1, "limit": {"value": 100.0, "label": "100 % = maximum codec rate"},
            "desc": "Audio data acknowledged by the DUT's link as a percentage of the maximum rate of the negotiated codec configuration. A fully "
                    "sustained stream measures 100 to 104 % (including approximately 3 % packet headers). Lower values indicate that the source "
                    "reduced its encoding rate or that the stream stalled. Higher values are better.",
            "groups": _groups(run_ids, runs, [("Sustained rate", "delivered_pct", NAVY)])}})
    else:
        thr.append({"type": "bars", "spec": {
            "title": "Audio data rate by run", "unit": "kbit/s", "decimals": 1,
            "desc": "Audio data acknowledged by the DUT's link per second; this is not the capacity of the radio link. No percentage of the codec "
                    "rate is shown because the nominal rate of this codec configuration (%s) is not decoded; only SBC configurations are." % ", ".join(codecs),
            "groups": _groups(run_ids, runs, [("Data rate", "delivered_kbps", NAVY)])}})
    thr.append({"type": "bars", "spec": {
        "title": "Minimum one-second throughput by run", "unit": "%", "decimals": 1, "limit": {"value": 100.0, "label": "100 % = typical rate of the run"},
        "desc": "Lowest one-second throughput as a percentage of the run's typical rate. Short stalls that an average conceals appear here. Higher values are better.",
        "groups": _groups(run_ids, runs, [("Minimum interval", "worst_interval_pct", LIGHT)])}})
    out.append({"title": "Throughput", "blocks": thr})
    return out
