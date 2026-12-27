#!/usr/bin/env python3
"""The A2DP KPIs a customer gets, in one place: what each one is, how it is taken from a run, and how runs are combined and
compared. Used by the test (bluforge_classic.job_a2dp_series, to store them) and by the report (report_a2dp_series, which
works them out again from the stored run data and checks they agree). Standard library only.

Six KPIs, each something the device's firmware influences:
  1. Connection and setup  - how fast the device connects and is ready to play
  2. Stream start          - how fast the device follows "start" and the first audio gets through
  3. Codec                 - what the device agreed to (codec and its quality setting)
  4. Throughput            - the audio data the device's link accepted, and its worst dip
  5. Delivery time, jitter - how long each audio packet took to be accepted, and how steady that was
  6. Stability             - disconnects, pauses the device asked for, audio the radio had to drop

Everything is measured from BluForge's side of the link (kernel timestamps and exact byte counts from the HCI monitor). The audio
delay a listener hears and the sound quality are not measured; nothing here estimates them.
"""
import math
import statistics

KPI_VERSION = 1
START_SKIP_INTERVALS = 1        # the first interval holds the stream start-up; the throughput dip KPI starts after it
MIN_INTERVALS = 3               # fewer usable intervals than this: the throughput dip is not measured

# key, group, name, unit, decimals, better ("low" / "high"), comparison floor (a change smaller than this is never "clear":
# the measurement is accurate to about 1 ms, and counts are whole numbers)
KPIS = [
    ("connect_ms", 1, "Connection time", "ms", 0, "low", 20.0),
    ("ready_ms", 1, "Time to streaming-ready (connection + A2DP set-up)", "ms", 0, "low", 50.0),
    ("start_answer_ms", 2, "Stream start: DUT response to AVDTP START", "ms", 1, "low", 2.0),
    ("first_audio_ms", 2, "Stream start: first audio packet acknowledged", "ms", 1, "low", 2.0),
    ("delivered_pct", 4, "Sustained data rate vs negotiated codec rate", "%", 1, "high", 1.0),
    ("delivered_kbps", 4, "Average audio data rate", "kbit/s", 1, "high", 2.0),
    ("worst_interval_pct", 4, "Minimum one-second throughput (% of typical)", "%", 1, "high", 2.0),
    ("delivery_p50_ms", 5, "Packet delivery time, median", "ms", 1, "low", 1.0),
    ("delivery_p99_ms", 5, "Packet delivery time, 99th percentile", "ms", 1, "low", 1.0),
    ("jitter_ms", 5, "Jitter (mean change between packets)", "ms", 2, "low", 0.5),
    ("disconnects", 6, "Disconnects", "", 0, "low", 0.5),
    ("device_suspends", 6, "Stream suspensions requested by the DUT", "", 0, "low", 0.5),
    ("radio_drops", 6, "Flushed audio packets (controller flush events)", "", 0, "low", 0.5),
    ("active_pct", 6, "Stream active", "%", 1, "high", 1.0),
]
KPI_BY_KEY = {k[0]: k for k in KPIS}
GROUPS = {1: "Connection and setup", 2: "Stream start", 3: "Codec", 4: "Throughput", 5: "Delivery time and jitter", 6: "Stability"}


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    return None


def _d(v):
    return v if isinstance(v, dict) else {}


def throughput_dip(samples):
    """(normal rate kbit/s, worst interval kbit/s, worst as % of normal) over the intervals where audio was flowing, after the
    start-up interval; None when there are too few such intervals."""
    rates = [_num(s.get("done_kbps")) for s in samples if isinstance(s, dict)
             and s.get("state") == "active" and (_num(s.get("delay_n")) or 0) > 0]
    rates = [r for r in rates[START_SKIP_INTERVALS:] if r is not None]
    if len(rates) < MIN_INTERVALS:
        return None
    normal = statistics.median(rates)
    if normal <= 0:
        return None
    worst = min(rates)
    return round(normal, 1), round(worst, 1), round(100.0 * worst / normal, 1)


def run_kpis(S, samples):
    """The KPIs of one A2DP run, from its summary `S` and interval `samples`. A KPI the run could not observe is None, and the
    reason is in `not_measured`; `trust` says whether the measurement itself can be relied on."""
    S = _d(S)
    ld = _d(S.get("link_delay"))
    dm, jm = _d(ld.get("delay_ms")), _d(ld.get("jitter_ms"))
    st = _d(S.get("stream_start"))
    sc = _d(S.get("stream_control"))
    integ = _d(S.get("acl_integrity"))
    k = {key[0]: None for key in KPIS}
    nm = {}
    k["connect_ms"] = _num(S.get("connect_ms"))
    if k["connect_ms"] is None:
        nm["connect_ms"] = "the device was already connected when the run began"
    k["ready_ms"] = _num(S.get("setup_ms"))
    if st:
        k["start_answer_ms"] = _num(st.get("answer_ms"))
        k["first_audio_ms"] = _num(st.get("first_audio_ms"))
        if k["start_answer_ms"] is None:
            nm["start_answer_ms"] = "the device did not answer START" if st.get("unanswered") else "no answer to START was seen"
        if k["first_audio_ms"] is None:
            nm["first_audio_ms"] = "the device refused START" if st.get("accepted") is False else "no audio packet was accepted after START"
    else:
        nm["start_answer_ms"] = nm["first_audio_ms"] = "no START from BluForge was seen by the meter"
    tot = _d(S.get("acl_total"))
    k["delivered_kbps"] = _num(tot.get("avg_done_kbps"))
    cd = _d(S.get("codec_detail"))
    expected = _num(cd.get("bitrate_kbps_max"))
    if k["delivered_kbps"] is None:
        nm["delivered_pct"] = "no delivered-data figure for this run"
    elif not expected or expected <= 0:
        nm["delivered_pct"] = "the codec's rate is not known for this codec (only SBC settings are decoded)"
    else:
        k["delivered_pct"] = round(100.0 * k["delivered_kbps"] / expected, 1)
    dip = throughput_dip(samples or [])
    if dip:
        k["worst_interval_pct"] = dip[2]
    else:
        nm["worst_interval_pct"] = "fewer than %d intervals with audio after the start-up" % MIN_INTERVALS
    if ld.get("available") and ld.get("valid"):
        k["delivery_p50_ms"], k["delivery_p99_ms"] = _num(dm.get("p50")), _num(dm.get("p99"))
        k["jitter_ms"] = _num(jm.get("avg"))
    else:
        why = ld.get("reason") or "; ".join(ld.get("notes") or []) or "the delay measurement is not trustworthy"
        nm["delivery_p50_ms"] = nm["delivery_p99_ms"] = nm["jitter_ms"] = why
    k["disconnects"] = _num(S.get("disconnects"))
    if ld.get("available"):                     # the HCI meter ran: what it did not see did not happen
        k["device_suspends"] = _num(_d(sc.get("counts")).get("remote_suspend", 0))
        k["radio_drops"] = _num(ld.get("flush_events")) if ld.get("flush_events") is not None else 0.0
    else:
        nm["device_suspends"] = nm["radio_drops"] = "the HCI monitor did not run"
    k["active_pct"] = _num(S.get("active_pct"))
    rssi = _d(S.get("rssi"))
    afh = _d(S.get("afh"))
    coex = _d(ld.get("coexistence"))
    trust = []
    if integ and not integ.get("ok", True):
        trust.append("the radio capture was incomplete")
    if ld.get("available") and not ld.get("valid"):
        trust.append("the delay measurement is not trustworthy")
    return {
        "kpis": k, "not_measured": nm,
        "codec": S.get("codec"), "codec_detail": S.get("codec_detail"), "expected_kbps": expected,
        "conditions": {"rssi_min": _num(rssi.get("min")), "rssi_avg": _num(rssi.get("avg")),
                       "afh_channels_min": _num(afh.get("channels_min")),
                       "other_radio_use": list(coex.get("warnings") or []),
                       "duration_s": _num(S.get("duration_s"))},
        "trust_problems": trust,
        "pass": S.get("pass"), "fail_reasons": list(S.get("fail_reasons") or []),
    }


def _round(v, nd):
    return None if v is None else round(v, nd)


def aggregate(runs):
    """Median, lowest and highest of each KPI over `runs` (a list of run_kpis results; failed runs are None and skipped).
    `n` is how many runs measured the KPI."""
    ok = [r for r in runs if r]
    out = {}
    for key, _g, _name, _unit, nd, _better, _floor in KPIS:
        vals = [r["kpis"][key] for r in ok if r["kpis"].get(key) is not None]
        if not vals:
            out[key] = {"n": 0, "median": None, "min": None, "max": None, "values": []}
            continue
        out[key] = {"n": len(vals), "median": _round(statistics.median(vals), nd), "min": _round(min(vals), nd),
                    "max": _round(max(vals), nd), "values": [_round(v, nd) for v in vals]}
    return out


def chance_by_luck(na, nb):
    """Chance that every run of one series lands on one side of every run of the other by luck alone (no real difference,
    no ties), in either direction: 2 / C(na + nb, na)."""
    if na < 1 or nb < 1:
        return 1.0
    return min(1.0, 2.0 / math.comb(na + nb, na))


def compare(agg_a, agg_b):
    """Before (a) / after (b), per KPI. A change is called only when the ranges do not overlap (every run of one is better than
    every run of the other) and the difference of the medians is larger than the KPI's floor. Otherwise "no clear change", or
    "cannot tell" when either side has fewer than 2 runs of it."""
    rows = {}
    for key, _g, _name, _unit, nd, better, floor in KPIS:
        a, b = agg_a.get(key) or {}, agg_b.get(key) or {}
        na, nb = a.get("n", 0), b.get("n", 0)
        if not na or not nb:
            rows[key] = {"result": "not measured", "diff": None}
            continue
        diff = _round(b["median"] - a["median"], nd)
        if na < 2 or nb < 2:
            rows[key] = {"result": "cannot tell", "diff": diff, "why": "needs at least 2 runs on each side"}
            continue
        apart = b["min"] > a["max"] or b["max"] < a["min"]
        if not apart or abs(diff) <= floor:
            rows[key] = {"result": "no clear change", "diff": diff}
            continue
        improved = (diff < 0) if better == "low" else (diff > 0)
        rows[key] = {"result": "better" if improved else "worse", "diff": diff, "chance_by_luck": round(chance_by_luck(na, nb), 3)}
    return rows


def fmt(key, v):
    if v is None:
        return "not measured"
    _k, _g, _n, unit, nd, _b, _f = KPI_BY_KEY[key]
    s = ("%." + str(nd) + "f") % v
    return s + ((" " + unit) if unit and unit != "%" else unit)
