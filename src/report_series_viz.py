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
    lim = "disconnects and stream-active limits" if verdict["level"] in ("pass", "fail") else "see the result bar"
    c.append({"kicker": "Runs completed", "metric": "%d of %d" % (n_done, n_req), "level": "pass" if n_done == n_req and n_done else "warn",
              "support": "Each run is %s. Limits judged: %s." % ("a fresh connect, play and measure cycle", lim)})
    ready = _med(agg, "ready_ms")
    c.append({"kicker": "Ready to play", "metric": _ms(ready) if ready is not None else "not measured",
              "support": ("Connect request until the DUT can take audio. Runs: " + _rng(agg, "ready_ms", _ms)) if ready is not None else
                         "The connection time was not measured in these runs."})
    p99 = _med(agg, "delivery_p99_ms")
    c.append({"kicker": "Slowest 1 % of audio packets", "metric": _ms(p99) if p99 is not None else "not measured",
              "support": ("Typical packet %s, jitter %s." % (_ms(_med(agg, "delivery_p50_ms")),
                          ("%.2f ms" % _med(agg, "jitter_ms")) if _med(agg, "jitter_ms") is not None else "n/a")) if p99 is not None else
                         "The packet delivery time was not measured."})
    act = _med(agg, "active_pct")
    tot = [sum((k["kpis"].get(x) or 0) for k in runs) for x in ("disconnects", "device_suspends", "radio_drops")]
    c.append({"kicker": "Stream stability", "metric": ("%.1f %% active" % act) if act is not None else "not measured",
              "support": "%d disconnect(s), %d pause(s) asked for by the DUT, %d radio drop(s) over all runs." % tuple(tot)})
    return c


def findings(verdict, agg, runs, codecs, run_ids, n_done, n_req, fresh):
    f = []
    f.append(("Result: %s." % verdict["label"], verdict["detail"]))
    if not runs:
        return f
    cm, rm = _med(agg, "connect_ms"), _med(agg, "ready_ms")
    if rm is not None:
        txt = "The DUT was ready to play after %s (median of %d runs; runs %s)." % (_ms(rm), len(runs), _rng(agg, "ready_ms", _ms))
        slow = [(i, _v(k, "ready_ms")) for i, k in zip(run_ids, runs) if _v(k, "ready_ms") is not None]
        if len(slow) > 2:
            worst = max(slow, key=lambda x: x[1])
            if worst[1] > 3 * rm:
                txt += " Run %s was much slower (%s); the median is the typical figure." % (worst[0], _ms(worst[1]))
        txt += " Every run started from a disconnected DUT." if fresh else " Not every run started from a disconnected DUT."
        f.append(("Connection:", txt))
    sa, fa = _med(agg, "start_answer_ms"), _med(agg, "first_audio_ms")
    if sa is not None or fa is not None:
        f.append(("Stream start:", "The DUT answered the start request in %s and the first audio was accepted %s after it." % (_ms(sa), _ms(fa))))
    p50, p99, jit = _med(agg, "delivery_p50_ms"), _med(agg, "delivery_p99_ms"), _med(agg, "jitter_ms")
    if p50 is not None:
        f.append(("Audio delivery:", "A typical audio packet crossed the link in %s; the slowest 1 %% took %s; jitter was %s. This is the time to reach the "
                  "DUT's radio, not the delay a listener hears." % (_ms(p50), _ms(p99), ("%.2f ms" % jit) if jit is not None else "n/a")))
    dp, dk = _med(agg, "delivered_pct"), _med(agg, "delivered_kbps")
    if dp is not None:
        f.append(("Throughput:", "The DUT's link took %.1f %% of the audio rate the %s setting sends (about 100 to 104 %% is healthy)." % (dp, ", ".join(codecs))))
    elif dk is not None:
        f.append(("Throughput:", "The DUT's link accepted %.1f kbit/s. It could not be compared with the codec's rate (%s: the rate of this codec setting is "
                  "not known to BluForge), so no percentage is given." % (dk, ", ".join(codecs))))
    wk = _med(agg, "worst_interval_pct")
    if wk is not None:
        f.append(("Weakest moment:", "In the weakest second the DUT's link took %.1f %% of the normal rate of the run." % wk))
    tot = [sum((k["kpis"].get(x) or 0) for k in runs) for x in ("disconnects", "device_suspends", "radio_drops")]
    f.append(("Stability:", "%d disconnect(s), %d pause(s) asked for by the DUT and %d radio drop(s) across %d run(s); the stream was active %s of the time." % (
        tot[0], tot[1], tot[2], len(runs), ("%.1f %%" % _med(agg, "active_pct")) if _med(agg, "active_pct") is not None else "n/a")
        + (" A run in which the DUT disconnected stops there, so its active time covers only the part before the disconnection."
           if tot[0] else "")))
    if n_done < n_req:
        f.append(("Incomplete:", "only %d of %d runs finished." % (n_done, n_req)))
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


CONNECT_DESC = ("How long the DUT took to be ready to play, split into its three phases, from the Bluetooth controller's own events "
                "(kernel time stamps). 1) Paging: BluForge's radio sends a connection request (Bluetooth 'page', HCI Create Connection) "
                "and waits until the link is up (HCI Connection Complete). The DUT only listens for connection requests in short "
                "page-scan windows, once per page-scan interval: up to 1.28 s in page-scan repetition mode R1, up to 2.56 s in R2. "
                "The DUT chooses this interval, so this phase varies from run to run and is set by the DUT, not by BluForge. "
                "2) Security: link-key authentication and encryption (to HCI Encryption Change). 3) Profile set-up and the rest: "
                "the A2DP stream is configured (AVDTP) and the host's sound system gets ready. Shorter is better.")


def sections(agg, runs, run_ids, samples_by_run, codecs, phases_by_run=None):
    out = []
    phases_by_run = phases_by_run or {}
    splits = [connect_split(k, phases_by_run.get(i)) for i, k in zip(run_ids, runs)]
    if any(splits):
        groups, notes = [], []
        names = ("Paging (DUT answers the connection request)", "Security", "Profile set-up and the rest", "Ready to play (total)")
        cols = (NAVY, AMBER, LIGHT, GREEN)
        for i, k, sp in zip(run_ids, runs, splits):
            ph = phases_by_run.get(i) or {}
            vals = list(sp) + [_v(k, "ready_ms")] if sp else [None, None, None, _v(k, "ready_ms")]
            groups.append({"label": "Run %s" % i, "bars": [{"name": n, "color": c, "value": v} for n, c, v in zip(names, cols, vals)]})
            if not sp and _v(k, "connect_ms") is None:
                notes.append("Run %s: the DUT connected to BluForge by itself (it paged BluForge), so BluForge sent no connection request and only the total is shown." % i)
            elif not sp:
                notes.append("Run %s: the split was not recorded." % i)
            if ph.get("failed_pages"):
                notes.append("Run %s: %d connection request(s) ended in a page timeout before the DUT answered one; their waiting time is included in the paging time." % (i, ph["failed_pages"]))
        conn_blocks = [{"type": "bars", "spec": {"title": "Time to be ready to play, by run", "unit": "ms", "decimals": 0,
                                                 "desc": CONNECT_DESC, "groups": groups}}]
        if notes:
            conn_blocks.append({"type": "bullets", "items": notes})
    else:
        conn_blocks = [{"type": "bars", "spec": {
            "title": "Time to be ready to play, by run", "unit": "ms", "decimals": 0,
            "desc": "From BluForge's connect request until the DUT is connected for audio (connection) and ready to play (connection plus "
                    "the music set-up). This test did not record the split into its parts (made with an older BluForge). Shorter is better.",
            "groups": _groups(run_ids, runs, [("Connection time", "connect_ms", NAVY), ("Ready to play", "ready_ms", LIGHT)])}}]
    out.append({"title": "Connection and stream start", "blocks": conn_blocks + [
        {"type": "bars", "spec": {
            "title": "Stream start by run", "unit": "ms", "decimals": 1,
            "desc": "From BluForge's START request until the DUT answers, and until its link has accepted the first audio packet. Lower is better.",
            "groups": _groups(run_ids, runs, [("DUT answers START", "start_answer_ms", NAVY), ("First audio accepted", "first_audio_ms", LIGHT)])}}]})
    deliv = [{"type": "bars", "spec": {
        "title": "Audio packet delivery time by run", "unit": "ms", "decimals": 1,
        "desc": "How long an audio packet took from BluForge's radio to the DUT's link accepting it. The slowest 1 % shows a weak receiver or interference first; jitter is the mean change from one packet to the next. Lower is better.",
        "groups": _groups(run_ids, runs, [("Typical packet", "delivery_p50_ms", NAVY), ("Slowest 1 %", "delivery_p99_ms", AMBER), ("Jitter", "jitter_ms", LIGHT)])}}]
    series = []
    for n, (i, k) in enumerate(zip(run_ids, runs)):
        pts = [(s["t"], s["delay_avg_ms"]) for s in samples_by_run.get(i, []) if isinstance(s.get("t"), (int, float))
               and isinstance(s.get("delay_avg_ms"), (int, float)) and (s.get("delay_n") or 0) > 0]
        if len(pts) >= 2:
            series.append({"name": "Run %s" % i, "color": RUN_COLORS[n % len(RUN_COLORS)], "points": pts})
    if series:
        deliv.append({"type": "chart", "height": 150, "spec": {
            "title": "Average packet delivery time during the run", "y_label": "ms per one-second interval (host-observed, not audio delay)",
            "x_label": "seconds since the run started", "series": series, "y_min": 0}})
    out.append({"title": "Audio delivery", "blocks": deliv})
    have_pct = any(_v(k, "delivered_pct") is not None for k in runs)
    thr = []
    if have_pct:
        thr.append({"type": "bars", "spec": {
            "title": "Audio delivered vs the codec's rate", "unit": "%", "decimals": 1, "limit": {"value": 100.0, "label": "100 % = the codec's rate"},
            "desc": "The audio the DUT's link accepted, as a share of the rate the agreed codec setting sends. A healthy link shows about 100 to 104 % "
                    "(the count includes about 3 % packet headers). Clearly lower: the link did not keep up or the stream was paused. Higher is better.",
            "groups": _groups(run_ids, runs, [("Delivered vs codec rate", "delivered_pct", NAVY)])}})
    else:
        thr.append({"type": "bars", "spec": {
            "title": "Audio data delivered by run", "unit": "kbit/s", "decimals": 1,
            "desc": "The audio the DUT's link accepted per second. It is not the radio's capacity. No percentage of the codec's rate is shown because the rate of "
                    "this codec setting (%s) is not known to BluForge; only SBC settings are decoded." % ", ".join(codecs),
            "groups": _groups(run_ids, runs, [("Delivered", "delivered_kbps", NAVY)])}})
    thr.append({"type": "bars", "spec": {
        "title": "Weakest interval by run", "unit": "%", "decimals": 1, "limit": {"value": 100.0, "label": "100 % = the run's normal rate"},
        "desc": "The lowest one-second rate as a share of the run's normal rate. A short stall that an average hides appears here. Higher is better.",
        "groups": _groups(run_ids, runs, [("Weakest interval", "worst_interval_pct", LIGHT)])}})
    out.append({"title": "Throughput", "blocks": thr})
    return out
