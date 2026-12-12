#!/usr/bin/env python3
"""The A2DP report: turns one saved A2DP result (test "a2dp", or "load" for the realistic interference stream) into a report
MODEL, a plain dict that report_render.py draws as HTML or PDF.

Nothing here is invented. Every figure comes from the result file (its summary, its interval samples, its events); a value
the run could not observe is shown as "not measured" with the reason, never as zero and never as a pass. The report adds
three things on top of the numbers:

* KPI validation: each KPI is compared with the limit the operator set for the run (or reported without one when none was
  set), so the status column says what was judged and what was only reported.
* Measurement quality checks: is the measurement itself trustworthy (capture integrity, timestamps, other use of the radio,
  run length, sample count), and is the file intact (CSV checksum, summary against its own interval samples, verdict against
  the limits).
* A reference table: the same codec on an idle pair of our own radios, for context only (never a limit).

Result files of any BluForge 1.3.x version work; fields a version did not write are shown as "not recorded".
"""
import datetime
import hashlib
import json
import re

REPORT_VERSION = 1
MIN_RUN_S = 30.0                 # a shorter run is flagged: p99 and the worst packet then rest on few packets
MIN_PACKETS = 500                # fewer delay samples than this are flagged for the same reason
AFH_MIN_CHANNELS = 20            # the Bluetooth specification keeps at least 20 of the 79 channels in the hop set
THROUGHPUT_TOLERANCE = 0.05      # completed vs sent kbit/s: more than 5 % apart is flagged
SAMPLE_MATCH_TOLERANCE = 0.011   # summary vs interval samples (the summary average is rounded to 2 decimals)
SCHEMAS_KNOWN = (2,)
STARTUP_S = 3.0                  # the first seconds of a stream: the transport starts and the controller adapts, so slow packets there say little about the link
STARTUP_RATIO = 0.75             # a start-up spike is flagged when the slowest packet after it is under this share of the start-up's slowest packet

# Link delay and jitter of an idle pair of our own BE200 radios with the same codec (docs/A2DP_DELAY.md, 2026-11-22). Context for
# reading a result; the delay depends on the codec, so a device is judged against a baseline of the same codec, never against zero.
REFERENCE = {
    "SBC": {"avg": 12.3, "p50": 11.6, "p95": 16.8, "p99": 17.6, "max": 33.2, "jitter": 5.3,
            "basis": "SBC from PulseAudio, our own two radios, 734 packets"},
    "AAC": {"avg": 13.13, "p50": 13.15, "p95": 17.75, "p99": 18.15, "max": 19.19, "jitter": 2.34,
            "basis": "AAC, idle link between our own two radios, 1,417 packets"},
}

STATUS_LABEL = {"pass": "PASS", "fail": "FAIL", "warn": "WARNING", "info": "INFO", "nm": "NOT MEASURED", "na": "N/A"}


class ReportError(Exception):
    """The file cannot be turned into a report (not an A2DP result, unreadable, unknown layout)."""


# ------------------------------------------------------------------ small helpers
def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _dict(v):
    """`v` when it is a dict, else {}: a result from another version, or a damaged one, must not crash the report."""
    return v if isinstance(v, dict) else {}


def _list(v):
    return v if isinstance(v, list) else []


def _g(d, *path, default=None):
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d if d is not None else default


def _fmt(v, nd=1, unit="", na="n/a"):
    f = _num(v)
    if f is None:
        return na
    s = ("%.*f" % (nd, f)) if nd else "%d" % round(f)
    return s + (" " + unit if unit else "")


def _ms(v):
    """Link delay is quoted to the millisecond: it is accurate to about 1 ms (USB polling phase of the controller)."""
    return _fmt(v, 0, "ms")


def _utc(iso):
    try:
        d = datetime.datetime.fromisoformat(str(iso))
    except ValueError:
        return str(iso) if iso else "not recorded"
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _low(name):
    """First letter lower-cased for use inside a sentence; acronyms such as AFH inside the name stay as they are."""
    return name[:1].lower() + name[1:]


def _cell(status, label=None):
    return {"text": label or STATUS_LABEL[status], "status": status}


def _stamp(iso):
    """'2026-11-25T10:33:49+00:00' -> '20261125T103349Z' (for a file name)."""
    try:
        d = datetime.datetime.fromisoformat(str(iso))
    except ValueError:
        return "run"
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s)).strip("_") or "device"


def _stats_of(vals):
    """Same figures as bluforge_classic.stats(), recomputed here so the report can check the summary against the samples."""
    v = sorted(x for x in (_num(i) for i in vals) if x is not None)
    if not v:
        return None
    return {"min": v[0], "avg": round(sum(v) / len(v), 2), "max": v[-1], "n": len(v)}


def _codec_text(S):
    c = S.get("codec") or "unknown codec"
    d = _dict(S.get("codec_detail"))
    if _num(d.get("freq")):
        bits = ["%s kHz" % ("%g" % (_num(d["freq"]) / 1000.0)), str(d.get("mode", "")).strip()]
        if d.get("bitpool_min") is not None:
            bits.append("bitpool %s to %s" % (d["bitpool_min"], d.get("bitpool_max")))
        if d.get("bitrate_kbps_max"):
            bits.append("up to %s kbit/s" % d["bitrate_kbps_max"])
        return "%s (%s)" % (c, ", ".join(b for b in bits if b))
    return str(c)


def _limit_text(T, is_load):
    if is_load:
        return "stream active at least %s %% of the run (flag only; an interference source does not judge the receiver)" % (
            _fmt(T.get("min_active_pct"), 0))
    parts = []
    for key, text in (("min_active_pct", "active at least %s %%"), ("max_xruns", "at most %s underruns"),
                      ("max_disconnects", "at most %s disconnects"), ("min_rssi", "RSSI offset at least %s dB"),
                      ("max_delay_ms", "link delay p99 at most %s ms"), ("max_jitter_ms", "mean jitter at most %s ms")):
        v = _num(T.get(key))
        if v is not None:
            parts.append(text % ("%g" % v))
    return "; ".join(parts) or "none set"


# ------------------------------------------------------------------ what the interval samples show about the run
def _interval_s(samples):
    """Length of one sampling interval: the usual gap between sample times (the first sample's time when there is only one)."""
    ts = sorted(t for t in (_num(s.get("t")) for s in samples) if t is not None)
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)
    return gaps[len(gaps) // 2] if gaps else (ts[0] if ts else 1.0)


def _delay_intervals(samples):
    """[(start s, end s, slowest packet ms)] of the intervals that carried audio packets."""
    iv = _interval_s(samples)
    out = []
    for s in samples:
        t, mx, n = _num(s.get("t")), _num(s.get("delay_max_ms")), _num(s.get("delay_n"))
        if t is not None and mx is not None and (n or 0) > 0:
            out.append((max(0.0, t - iv), t, mx))
    return out


def _startup_spike(samples):
    """How the first STARTUP_S seconds compare with the rest: {"seconds", "worst_ms", "after_ms", "flagged"}, or None when the run is too
    short to tell. Flagged when the slowest packet of the run is in the first seconds and clearly slower than any later one."""
    rows = _delay_intervals(samples)
    early = [r for r in rows if r[0] < STARTUP_S]
    later = [r for r in rows if r[0] >= STARTUP_S]
    if not early or not later:
        return None
    worst, after = max(r[2] for r in early), max(r[2] for r in later)
    return {"seconds": early[-1][1], "worst_ms": worst, "after_ms": after, "flagged": worst > after and after < STARTUP_RATIO * worst}


def _weak_signal(samples):
    """(intervals with an RSSI offset below 0, intervals with a reading, longest stretch (start s, end s, lowest dB) or None)."""
    iv = _interval_s(samples)
    low = total = 0
    best = cur = None
    for s in samples:
        t, r = _num(s.get("t")), _num(s.get("rssi"))
        if t is None or r is None:
            continue
        total += 1
        if r < 0:
            low += 1
            cur = [cur[0], t, min(cur[2], r), cur[3] + 1] if cur else [max(0.0, t - iv), t, r, 1]
            if best is None or cur[3] > best[3]:
                best = list(cur)
        else:
            cur = None
    return low, total, (tuple(best[:3]) if best else None)


# ------------------------------------------------------------------ KPI table
class _Kpis:
    def __init__(self):
        self.rows = []
        self.group = None
        self.counts = {"pass": 0, "fail": 0, "warn": 0, "info": 0, "nm": 0, "na": 0}
        self.judged = []          # names of KPIs compared with a limit
        self.judged_status = []   # and how each came out
        self.reported = []        # names of KPIs reported without a limit
        self.not_measured = []    # KPIs this run could have measured but did not
        self.by_design = []       # KPIs BluForge cannot observe in this setup
        self.warned = []          # KPIs that are reported with a warning (not judged against a limit)

    def add(self, group, name, value, crit, status, note="", label=None, judged=False, by_design=False):
        if group != self.group:
            self.rows.append({"group": group})
            self.group = group
        self.rows.append([{"text": name, "bold": True}, {"text": value}, {"text": crit}, _cell(status, label), {"text": note}])
        self.counts[status] += 1
        if status == "nm":
            (self.by_design if by_design else self.not_measured).append(name)
        elif judged:
            self.judged.append(name)
            self.judged_status.append(status)
        elif status in ("info", "warn"):
            self.reported.append(name)
            if status == "warn":
                self.warned.append(name)


def _kpi_rows(S, samples, is_load):
    T = _dict(S.get("thresholds"))
    k = _Kpis()
    sc = _dict(S.get("stream_control"))
    ld = _dict(S.get("link_delay"))
    ld_ok = bool(ld.get("available"))
    ld_valid = bool(ld.get("valid"))

    # ---- stream and link stability
    G = "Stream and link stability"
    ap, lim = _num(S.get("active_pct")), _num(T.get("min_active_pct"))
    note = "Share of the run in which audio was flowing (transport active)."
    sampled, susp = _num(S.get("active_pct_sampled")), _num(sc.get("suspended_pct"))
    if sampled is not None and ap is not None and abs(sampled - ap) > 0.05:
        note += " The transport state sampled during the run says %s %%; the stream signalling on the air shows the other end held it suspended %s %% of the time, and the worse figure is used." % (
            _fmt(sampled, 1), _fmt(susp, 1))
    if ap is None:
        k.add(G, "Stream active share", "not recorded", "", "nm", note)
    elif lim is None:
        k.add(G, "Stream active share", _fmt(ap, 1, "%"), "no limit set", "info", note)
    elif ap >= lim:
        k.add(G, "Stream active share", _fmt(ap, 1, "%"), "at least %g %%" % lim, "pass", note, judged=True)
    else:
        k.add(G, "Stream active share", _fmt(ap, 1, "%"), "at least %g %%" % lim, "warn" if is_load else "fail", note,
              "FLAGGED" if is_load else None, judged=True)
    dc, dlim = _num(S.get("disconnects")), _num(T.get("max_disconnects"))
    if dc is None:
        k.add(G, "Disconnects", "not recorded", "", "nm")
    elif is_load or dlim is None:
        k.add(G, "Disconnects", "%d" % dc, "no limit set" if not is_load else "not judged (interference source)", "info",
              "The link dropped and the stream reconnected." if dc else "")
    else:
        k.add(G, "Disconnects", "%d" % dc, "at most %g" % dlim, "pass" if dc <= dlim else "fail", judged=True)
    rec = [r for r in (_num(x) for x in _list(S.get("reconnect_ms"))) if r is not None]
    if rec or _num(S.get("reconnect_failures")):
        k.add(G, "Reconnects", "%d (%s ms)%s" % (len(rec), " / ".join("%g" % r for r in rec[:6]) or "-",
                                                 ", %d failed" % _num(S["reconnect_failures"]) if _num(S.get("reconnect_failures")) else ""),
              "", "info", "Time from the drop until the stream was back.")
    if not sc or "counts" not in sc:
        k.add(G, "Stream suspended by the receiver", "not captured", "", "nm", "The stream signalling (AVDTP) was not captured.")
    else:
        n = int((sc.get("counts") or {}).get("remote_suspend", 0))
        k.add(G, "Stream suspended by the receiver", ("%d time(s), %s %% of the run" % (n, _fmt(susp, 1))) if n else "never",
              "none expected", "warn" if n else "pass",
              "The receiving device sent AVDTP SUSPEND, which stops the audio." if n else "No AVDTP SUSPEND from the receiver.")
    if _num(S.get("setup_ms")) is not None:
        k.add(G, "A2DP setup time", _fmt(S.get("setup_ms"), 0, "ms"), "no limit set", "info",
              "From the start of the test to the A2DP sink being ready (includes connecting when the link was down).")

    # ---- audio delivery
    G = "Audio delivery: link delay and jitter"
    measured = S.get("xruns_measured", S.get("sound_server") != "pulse")
    xr, xlim = _num(S.get("xruns")), _num(T.get("max_xruns"))
    if not measured:
        k.add(G, "Audio underruns (xruns)", "not measured", ("at most %g" % xlim) if (xlim is not None and not is_load) else "",
              "nm", "This unit's Bluetooth audio runs on PulseAudio, which cannot report underruns. The check was skipped, not passed.")
    elif xr is None:
        k.add(G, "Audio underruns (xruns)", "not recorded", "", "nm")
    elif is_load or xlim is None:
        k.add(G, "Audio underruns (xruns)", "%d" % xr, "no limit set" if not is_load else "not judged (interference source)", "info")
    else:
        k.add(G, "Audio underruns (xruns)", "%d" % xr, "at most %g" % xlim, "pass" if xr <= xlim else "fail", judged=True,
              note="Times the host's audio stream ran dry.")
    if not ld_ok:
        k.add(G, "Link delay", "not measured", "", "nm", ld.get("reason") or "no link delay data in this result")
        k.add(G, "Link jitter", "not measured", "", "nm", ld.get("reason") or "no link delay data in this result")
    else:
        d, j = _dict(ld.get("delay_ms")), _dict(ld.get("jitter_ms"))
        dlim, jlim = _num(T.get("max_delay_ms")), _num(T.get("max_jitter_ms"))
        untrusted = "" if ld_valid else "Not trustworthy: " + ("; ".join(str(n) for n in _list(ld.get("notes"))) or "the capture failed its own checks") + ". "
        su = _startup_spike(samples)
        su_note = ("Came in the first %g s, while the stream was starting; after that the slowest packet is %s. " % (round(su["seconds"], 1), _ms(su["after_ms"]))
                   if su and su["flagged"] else "")
        for key, name in (("avg", "Link delay, average"), ("p50", "Link delay, median"), ("p95", "Link delay, 95th percentile"),
                          ("p99", "Link delay, 99th percentile"), ("max", "Link delay, worst packet")):
            v = _num(d.get(key))
            if v is None:
                continue
            if key == "p99" and dlim is not None and not is_load:
                if not ld_valid:
                    k.add(G, name, _ms(v), "at most %g ms" % dlim, "fail", untrusted, "NOT TRUSTWORTHY", judged=True)
                else:
                    k.add(G, name, _ms(v), "at most %g ms" % dlim, "pass" if v <= dlim else "fail", judged=True,
                          note="Judged value of the run." + (" It includes the slow start-up of the stream (see the quality checks)." if su and su["flagged"] else ""))
            else:
                k.add(G, name, _ms(v), "no limit set" if not is_load else "not judged", "info" if ld_valid else "warn",
                      (untrusted + "Time for one audio packet to cross the link as this unit's host sees it. Not the audio latency "
                                   "a listener hears. Accurate to about 1 ms.") if key == "avg" else
                      ((untrusted + su_note).strip() if key == "max" else untrusted.strip()),
                      None if ld_valid else "NOT TRUSTWORTHY")
        if j:
            jm = _num(j.get("avg"))
            if jm is not None and jlim is not None and not is_load:
                k.add(G, "Link jitter, mean", _fmt(jm, 2, "ms"), "at most %g ms" % jlim,
                      ("pass" if jm <= jlim else "fail") if ld_valid else "fail", judged=True,
                      label=None if ld_valid else "NOT TRUSTWORTHY",
                      note="Mean absolute difference in delay between consecutive packets.")
            elif jm is not None:
                k.add(G, "Link jitter, mean", _fmt(jm, 2, "ms"), "no limit set" if not is_load else "not judged", "info",
                      "Mean absolute difference in delay between consecutive packets. A perfect link still has jitter; it depends on the codec.")
            for key, name in (("p95", "Link jitter, 95th percentile"), ("max", "Link jitter, worst"), ("rfc3550", "Link jitter, RFC 3550 estimator")):
                if _num(j.get(key)) is not None:
                    k.add(G, name, _fmt(j[key], 2, "ms"), "", "info")
        elif jlim is not None and not is_load:
            k.add(G, "Link jitter, mean", "not measured", "at most %g ms" % jlim, "fail", "Too few packets to compute jitter.", judged=True)
        late = _dict(ld.get("late"))
        if _num(late.get("n")) is not None:
            k.add(G, "Packets over the delay limit", "%d of %d" % (_num(late["n"]), int(_num(d.get("n")) or 0)),
                  "over %g ms" % (_num(late.get("limit_ms")) or 0), "info")
        fl = _num(ld.get("flush_events"))
        if fl is not None:
            k.add(G, "Controller flush events", "%d" % fl, "none expected", "warn" if fl else "pass",
                  "The controller dropped queued audio data." if fl else "The controller dropped no audio data.")
    lb = _dict(S.get("loopback"))
    if _num(lb.get("matched")) is not None:
        lost = _num(lb.get("lost")) or 0
        k.add(G, "Packet loss (internal receiver)", "%d of %d (%s %%)" % (lost, _num(lb["matched"]) + lost, _fmt(lb.get("loss_pct"), 2)), "", "info",
              "Both ends are radios of this unit, so loss can be counted.")
    else:
        k.add(G, "Packet loss to the receiver", "not measured", "", "nm",
              "With a real receiver the host cannot see what the receiver got; only the sending side is visible.", by_design=True)
    sd = _dict(S.get("sink_reported_delay_ms"))
    if _num(sd.get("last")) is not None:
        k.add(G, "Delay reported by the sink", _fmt(sd["last"], 0, "ms"), "", "info", "Reported by the receiver itself, not measured by BluForge.")
    else:
        k.add(G, "Delay reported by the sink", "not reported", "", "info", "The receiver does not offer AVDTP delay reporting.")

    # ---- throughput
    G = "Throughput"
    tx, dn, rx = S.get("tx_kbps"), S.get("done_kbps"), S.get("rx_kbps")
    src = S.get("throughput_src") or "unknown source"
    if isinstance(tx, dict):
        k.add(G, "ACL data sent to the controller", "avg %s, min %s, max %s kbit/s" % (_fmt(tx.get("avg"), 1), _fmt(tx.get("min"), 1), _fmt(tx.get("max"), 1)),
              "", "info", "Source: %s." % src)
    if isinstance(dn, dict):
        k.add(G, "ACL data completed by the controller", "avg %s kbit/s" % _fmt(dn.get("avg"), 1), "", "info",
              "What the controller reported as done; the radio-side retransmissions are not visible.")
    at = _dict(S.get("acl_total"))
    if at:
        k.add(G, "Totals over the run", "%s bytes sent, %s completed, %s received" % (
            "{:,}".format(int(_num(at.get("tx_bytes")) or 0)), "{:,}".format(int(_num(at.get("done_bytes")) or 0)),
            "{:,}".format(int(_num(at.get("rx_bytes")) or 0))),
              "", "info", "Exact byte counts from the kernel's HCI monitor over %s s." % _fmt(at.get("seconds"), 1))
    cd = _dict(S.get("codec_detail"))
    if _num(cd.get("bitrate_kbps_max")):
        k.add(G, "Codec's maximum bit rate", _fmt(cd["bitrate_kbps_max"], 1, "kbit/s"), "", "info", "The most the negotiated codec settings allow.")

    # ---- radio link
    G = "Radio link"
    rs, mr = S.get("rssi"), _num(T.get("min_rssi"))
    runit = "dB offset; 0 = inside the controller's golden receive range, negative = below it. Not dBm."
    if not isinstance(rs, dict):
        k.add(G, "RSSI (offset)", "not measured", "", "nm", "No RSSI readings in this result.")
    else:
        val = "min %s, avg %s, max %s dB" % (_fmt(rs.get("min"), 0), _fmt(rs.get("avg"), 1), _fmt(rs.get("max"), 0))
        low, total, stretch = _weak_signal(samples)
        if low and stretch:
            runit += " Below the normal range in %d of %d intervals; the longest stretch ran from about %g s to %g s (lowest %g dB)." % (
                low, total, round(stretch[0]), round(stretch[1]), stretch[2])
        if mr is not None and not is_load and _num(rs.get("min")) is not None:
            k.add(G, "RSSI (offset)", val, "at least %g dB" % mr, "pass" if _num(rs.get("min")) >= mr else "fail", runit, judged=True)
        else:
            k.add(G, "RSSI (offset)", val, "no limit set" if not is_load else "not judged", "info", runit)
    lq = S.get("link_quality")
    if isinstance(lq, dict):
        k.add(G, "Link quality", "min %s, avg %s, max %s of 255" % (_fmt(lq.get("min"), 0), _fmt(lq.get("avg"), 1), _fmt(lq.get("max"), 0)), "",
              "info", "The controller's own figure (higher is better). Not validated against a reference.")
    tp = S.get("tx_power")
    if isinstance(tp, dict):
        k.add(G, "Transmit power", "%s dBm" % (_fmt(tp.get("min"), 0) if tp.get("min") == tp.get("max") else "%s to %s" % (_fmt(tp.get("min"), 0), _fmt(tp.get("max"), 0))),
              "", "info", "As reported by the controller.")
    afh = _dict(S.get("afh"))
    if afh:
        if not afh.get("enabled", True):
            k.add(G, "Hop channels in use (AFH)", "AFH off: all 79", "", "info", "Adaptive hopping was off for this link.")
        else:
            lo, hi = afh.get("channels_min"), afh.get("channels_max")
            at_floor = _num(hi) is not None and _num(hi) <= AFH_MIN_CHANNELS
            k.add(G, "Hop channels in use (AFH)", ("%s of 79" % lo) if lo == hi else "%s to %s of 79" % (lo, hi), "at least %d (Bluetooth minimum)" % AFH_MIN_CHANNELS,
                  "warn" if at_floor else "info",
                  ("The controller cut the hop set to the minimum the specification allows: the 2.4 GHz band was heavily occupied (Wi-Fi, other Bluetooth). "
                   if at_floor else "Fewer channels mean the controller avoided busy ones. ") + "Read %s time(s)." % afh.get("reads", "?"))
    return k


def _not_measured_rows():
    return [
        [{"text": "Audio latency a listener hears", "bold": True},
         {"text": "Needs a recording of the receiver's output (a capture input) and a marker signal; link delay is only one part of it."}],
        [{"text": "What the receiver did with the audio", "bold": True},
         {"text": "The receiver's buffer, decoder and any audible dropouts are not visible from the host."}],
        [{"text": "Over-the-air retransmissions", "bold": True},
         {"text": "Hidden inside the controller; their effect shows up in the link delay and jitter, not as a list of retransmitted packets."}],
    ]


# ------------------------------------------------------------------ measurement quality
def _derive_failures(S, samples, is_load):
    """The reasons the limits in this result were violated, worked out again from its own figures (a subset of what the run
    itself reported: failures such as a lost link are only known to the run)."""
    T = _dict(S.get("thresholds"))
    out = []
    ap, lim = _num(S.get("active_pct")), _num(T.get("min_active_pct"))
    if samples and ap is not None and lim is not None and ap < lim:
        out.append("active share below the limit")
    if not samples:
        out.append("no samples collected")
    if not is_load:
        measured = S.get("xruns_measured", S.get("sound_server") != "pulse")
        if measured and _num(T.get("max_xruns")) is not None and (_num(S.get("xruns")) or 0) > _num(T["max_xruns"]):
            out.append("underruns above the limit")
        if _num(T.get("max_disconnects")) is not None and (_num(S.get("disconnects")) or 0) > _num(T["max_disconnects"]):
            out.append("disconnects above the limit")
        rs = _dict(S.get("rssi"))
        if _num(T.get("min_rssi")) is not None and _num(rs.get("min")) is not None and _num(rs["min"]) < _num(T["min_rssi"]):
            out.append("RSSI offset below the limit")
        dl, jl = _num(T.get("max_delay_ms")), _num(T.get("max_jitter_ms"))
        if dl is not None or jl is not None:
            ld = _dict(S.get("link_delay"))
            if not ld.get("available") or not ld.get("valid"):
                out.append("a delay or jitter limit was set but the delay could not be trusted")
            else:
                if dl is not None and (_num(_g(ld, "delay_ms", "p99")) or 0) > dl:
                    out.append("link delay above the limit")
                if jl is not None:
                    jm = _num(_g(ld, "jitter_ms", "avg"))
                    if jm is None or jm > jl:
                        out.append("jitter above the limit")
    return out


def _quality_rows(S, samples, is_load, csv_bytes):
    """[(name, details, status)] plus the names of the hard failures (those make the result not valid)."""
    q, hard = [], []

    def add(name, detail, status, is_hard=False):
        q.append([{"text": name, "bold": True}, {"text": detail}, _cell(status)])
        if status == "fail" and is_hard:
            hard.append(name)

    ai = _dict(S.get("acl_integrity"))
    if not ai:
        add("HCI capture complete", "The kernel's HCI monitor was not available, so throughput came from the less exact hciconfig counters and no link delay was measured.", "warn")
    elif ai.get("ok"):
        add("HCI capture complete", "%s frames, %s truncated, %s unmatched completions, longest backlog %s packets." % (
            ai.get("frames", "?"), ai.get("truncated", "?"), ai.get("unmatched_completions", "?"), ai.get("max_backlog_pkts", "?")), "pass")
    else:
        add("HCI capture complete", "; ".join(str(n) for n in _list(ai.get("notes"))) or "the capture failed its integrity check", "fail", True)
    tm = _dict(ai.get("timing"))
    if tm:
        if tm.get("ok"):
            add("Timestamps trustworthy", "Clock: %s. %s frames stamped by the kernel, %s by the process, %s impossible delays, %s orphan fragments." % (
                tm.get("clock", "?"), tm.get("kernel_stamped", "?"), tm.get("process_stamped", "?"), tm.get("impossible_delays", "?"),
                tm.get("orphan_fragments", "?")), "pass")
        else:
            add("Timestamps trustworthy", "; ".join(str(n) for n in _list(tm.get("notes"))) or "timing checks failed", "fail", True)
    ld = _dict(S.get("link_delay"))
    if ld.get("available") and ld.get("valid"):
        add("Link delay measurement valid", "The meter marked the delay figures trustworthy.", "pass")
    elif ld.get("available"):
        add("Link delay measurement valid", "Not trustworthy: " + ("; ".join(str(n) for n in _list(ld.get("notes"))) or "no reason recorded"), "fail", True)
    else:
        add("Link delay measurement valid", "No link delay was measured (%s)." % (ld.get("reason") or "no data"), "warn")
    cx = _dict(ld.get("coexistence"))
    if cx:
        warns = [str(w) for w in _list(cx.get("warnings"))]
        share = ", ".join("%s %s %%" % (lab, _fmt(_g(cx, key, "enabled_pct"), 1)) for key, lab in
                          (("le_scan", "LE scan"), ("le_adv", "LE advertising"), ("le_connect", "LE connection attempt"), ("inquiry", "inquiry"))
                          if isinstance(cx.get(key), dict))
        add("No other use of the radio", ("Share of the run: " + share + ".") if not warns else " ".join(warns), "warn" if warns else "pass")
    dur = _num(S.get("duration_s"))
    if dur is not None:
        add("Run long enough", "%s s (at least %g s recommended: shorter runs rest the 99th percentile and the worst packet on few packets)." % (
            _fmt(dur, 1), MIN_RUN_S), "pass" if dur >= MIN_RUN_S else "warn")
    n = _num(_g(ld, "delay_ms", "n"))
    if n is not None:
        add("Enough audio packets measured", "%d packets (at least %d recommended)." % (n, MIN_PACKETS), "pass" if n >= MIN_PACKETS else "warn")
    su = _startup_spike(samples)
    if su:
        if su["flagged"]:
            add("Start-up transient", "The slowest packet of the run (%s) came in the first %g s, while the stream was starting; after that the slowest packet is %s. "
                "The worst packet, and to a lesser degree the 99th percentile, include the start-up." % (_ms(su["worst_ms"]), round(su["seconds"], 1), _ms(su["after_ms"])), "warn")
        else:
            add("Start-up transient", "The first %g s are not clearly slower than the rest (slowest packet %s there, %s after)." % (
                round(su["seconds"], 1), _ms(su["worst_ms"]), _ms(su["after_ms"])), "pass")
    if samples:
        miss = sum(1 for s in samples if _num(s.get("rssi")) is None or _num(s.get("lq")) is None)
        add("Radio readings present", "RSSI and link quality are present in %d of %d intervals." % (len(samples) - miss, len(samples)),
            "pass" if miss <= 0.1 * len(samples) else "warn")
    src = str(S.get("throughput_src") or "")
    add("Throughput counted exactly", src or "source not recorded", "pass" if src.startswith("hci-monitor (exact") else "warn")
    at = _dict(S.get("acl_total"))
    if _num(at.get("avg_tx_kbps")) and _num(at.get("avg_done_kbps")) is not None:
        gap = abs(_num(at["avg_tx_kbps"]) - _num(at["avg_done_kbps"])) / _num(at["avg_tx_kbps"])
        add("Controller completed what was sent", "Sent %s and completed %s kbit/s on average (%.1f %% apart)." % (
            _fmt(at["avg_tx_kbps"], 1), _fmt(at["avg_done_kbps"], 1), gap * 100), "pass" if gap <= THROUGHPUT_TOLERANCE else "warn")
    # ---- file integrity
    sch = S.get("schema")
    add("Result file layout known", "Result schema %s, BluForge %s." % (sch if sch is not None else "not recorded", S.get("tool_version", "not recorded")),
        "pass" if sch in SCHEMAS_KNOWN else "warn")
    want = S.get("csv_sha256")
    if csv_bytes is None:
        add("Samples file checksum", "The samples file (.csv) was not supplied, so its SHA-256 was not checked.", "na")
    elif not want:
        add("Samples file checksum", "The result carries no checksum to compare with.", "warn")
    else:
        got = hashlib.sha256(csv_bytes).hexdigest()
        add("Samples file checksum", "SHA-256 %s." % ("matches the one stored in the result" if got == want else "DOES NOT match: stored %s, file %s" % (want[:16], got[:16])),
            "pass" if got == want else "fail", True)
    if samples:
        bad = []
        for key, field in (("rssi", "rssi"), ("link_quality", "lq"), ("tx_power", "tx_power"), ("tx_kbps", "tx_kbps"),
                           ("done_kbps", "done_kbps"), ("rx_kbps", "rx_kbps")):
            mine, theirs = _stats_of(s.get(field) for s in samples), S.get(key)
            if mine is None and theirs is None:
                continue
            if mine is None or not isinstance(theirs, dict) or any(
                    _num(theirs.get(f)) is None or abs(_num(theirs[f]) - mine[f]) > SAMPLE_MATCH_TOLERANCE for f in ("min", "avg", "max", "n")):
                bad.append(key)
        add("Summary agrees with the interval samples", "The summary statistics were recomputed from the %d interval rows." % len(samples)
            + (" They differ for: " + ", ".join(bad) + "." if bad else " They agree."), "fail" if bad else "pass", True)
    derived = _derive_failures(S, samples, is_load)
    claimed = S.get("pass")
    if claimed is True and derived:
        add("Verdict agrees with the limits", "The result says PASS but the limits were violated: " + "; ".join(derived) + ".", "fail", True)
    elif claimed is False and not _list(S.get("fail_reasons")):
        add("Verdict agrees with the limits", "The result says FAIL but records no reason.", "warn")
    else:
        add("Verdict agrees with the limits", "The verdict was worked out again from the limits and the figures in the result.", "pass")
    req = _num(S.get("requested_duration_s"))
    if req is None:
        add("Run completed as requested", "The requested duration was not recorded by this version.", "na")
    elif req == 0:
        add("Run completed as requested", "Run until stopped.", "na")
    elif dur is not None:
        add("Run completed as requested", "%s s of the %s s requested." % (_fmt(dur, 1), _fmt(req, 0)), "pass" if dur >= req - 2 else "warn")
    return q, hard


# ------------------------------------------------------------------ charts
def _series(samples, field, name, color, dash=None, need=None):
    pts = []
    for s in samples:
        t, v = _num(s.get("t")), _num(s.get(field))
        if t is None or v is None:
            continue
        if need and not (_num(s.get(need)) or 0) > 0:
            continue
        pts.append((t, v))
    return {"name": name, "color": color, "points": pts, "dash": dash} if pts else None


def _charts(samples):
    def spec(title, y_label, series, **hints):
        series = [s for s in series if s]
        sp = {"title": title, "x_label": "time into the run (s)", "y_label": y_label, "series": series, "x_min": 0}
        sp.update(hints)
        return {"type": "chart", "spec": sp, "height": 150}
    return [
        spec("Link delay per interval", "ms (host-observed link delay, not audio latency)", [
            _series(samples, "delay_avg_ms", "average", "#0969da", need="delay_n"),
            _series(samples, "delay_p95_ms", "95th percentile", "#bf8700", need="delay_n"),
            _series(samples, "delay_max_ms", "worst packet", "#cf222e", need="delay_n")]),
        spec("Link jitter per interval", "ms (mean difference between consecutive packets)", [
            _series(samples, "jitter_ms", "mean jitter", "#8250df", need="delay_n")]),
        spec("ACL throughput per interval", "kbit/s", [
            _series(samples, "tx_kbps", "sent", "#0969da"), _series(samples, "done_kbps", "completed by the controller", "#1a7f37", dash=[4, 2])]),
        spec("RSSI offset per interval", "dB (0 = inside the golden receive range, not dBm)", [_series(samples, "rssi", "RSSI offset", "#0969da")],
             y_min=-5, y_max=5),
        spec("Link quality per interval", "0 to 255, controller's own figure", [_series(samples, "lq", "link quality", "#1a7f37")], y_min=0, y_max=255),
    ]


# ------------------------------------------------------------------ the model
def build(json_bytes, csv_bytes=None, now=None, source_name=None):
    """Report model for one result file. `json_bytes` is the .json result exactly as saved; `csv_bytes` the matching .csv (optional)."""
    try:
        doc = json.loads(json_bytes)
    except (ValueError, TypeError) as e:
        raise ReportError("the result file is not valid JSON (%s)" % e)
    S = doc.get("summary") if isinstance(doc, dict) else None
    if not isinstance(S, dict):
        raise ReportError("this is not a BluForge result file (no summary)")
    test = S.get("test")
    if test not in ("a2dp", "load"):
        raise ReportError("there is no report for %r results yet: only the A2DP stream test and the interference stream have one" % (test,))
    is_load = test == "load"
    samples = [s for s in _list(doc.get("samples")) if isinstance(s, dict)]
    events = [e for e in _list(doc.get("events")) if isinstance(e, dict)]
    now = now or datetime.datetime.now(datetime.timezone.utc)
    kpis = _kpi_rows(S, samples, is_load)
    quality, hard = _quality_rows(S, samples, is_load, csv_bytes)
    soft = [r[0]["text"] for r in quality if r[2]["status"] == "warn"]
    dut = _dict(S.get("dut"))
    name = dut.get("name") or ""
    addr = S.get("addr") or "unknown address"
    title = "A2DP interference-stream report" if is_load else "A2DP test report"

    # ---- verdict
    fail_reasons = [str(r) for r in _list(S.get("fail_reasons"))]
    notes = []
    if kpis.not_measured:
        notes.append("not measured: " + ", ".join(_low(n) for n in kpis.not_measured))
    if kpis.warned:
        notes.append("warning: " + ", ".join(_low(n) for n in kpis.warned))
    if soft:
        notes.append("%d quality warning(s): %s" % (len(soft), "; ".join(s.lower() for s in soft)))
    T = _dict(S.get("thresholds"))
    unjudged = []
    if not is_load and _num(T.get("max_delay_ms")) is None:
        unjudged.append("link delay")
    if not is_load and _num(T.get("max_jitter_ms")) is None:
        unjudged.append("jitter")
    if not is_load and _num(T.get("min_rssi")) is None:
        unjudged.append("RSSI")
    if unjudged:
        notes.append("%s reported but not judged (no limit set)" % ", ".join(unjudged))
    if hard:
        verdict = {"level": "invalid", "label": "RESULT NOT VALID",
                   "detail": "The measurement or the result file failed an integrity check, so these figures must not be used: " + "; ".join(hard) + ".",
                   "sub": ""}
    elif S.get("pass") is False:
        verdict = {"level": "warn" if is_load else "fail", "label": "FLAGGED" if is_load else "FAIL",
                   "detail": "; ".join(fail_reasons[:3]) or "The run reported a failure without a reason.", "sub": "; ".join(notes)}
    elif S.get("pass") is True:
        verdict = {"level": "pass", "label": "OK" if is_load else "PASS",
                   "detail": ("The interference stream ran as asked. It does not judge the receiver." if is_load else
                              "Every KPI that has a limit is within it (%d judged)." % len(kpis.judged)),
                   "sub": "; ".join(notes)}
    else:
        verdict = {"level": "warn", "label": "NO VERDICT", "detail": "The result file does not say whether the run passed.", "sub": "; ".join(notes)}

    # ---- sections
    codec = _codec_text(S)
    radio = _dict(S.get("radio"))
    setup = [
        ("Test", "Realistic interference: A2DP stream (an interference source, it does not judge the receiver)" if is_load
         else "A2DP stream test (judges the receiver against the limits below)"),
        ("Device under test", "%s (%s)" % (name, addr) if name else addr),
    ]
    if dut.get("class") or dut.get("profiles"):
        setup.append(("Device details", "; ".join(x for x in (("class %s" % dut["class"]) if dut.get("class") else "",
                                                               ", ".join(str(p) for p in _list(dut.get("profiles")))) if x)))
    setup += [
        ("Receiver", "another radio of this unit (internal receiver)" if S.get("internal_receiver") else "a real device"),
        ("Test radio", ("hci%s" % S.get("hci", "?")) + (" (%s)" % radio["addr"] if radio.get("addr") else "")),
        ("Unit", "%s, kernel %s" % (S.get("host", "not recorded"), S.get("kernel", "not recorded"))),
        ("Started", _utc(S.get("started_at"))),
        ("Finished", _utc(S.get("finished_at"))),
        ("Duration", _fmt(S.get("duration_s"), 1, "s") + ((", requested %s" % _fmt(S.get("requested_duration_s"), 0, "s")) if _num(S.get("requested_duration_s")) else "")),
        ("Test signal", str(S.get("source") or "not recorded") + ((" (%s)" % _dict(S.get("media"))["codec"]) if _dict(S.get("media")).get("codec") else "")),
        ("Codec", codec),
        ("Profile and sound server", "%s on %s" % (S.get("profile", "not recorded"), {"pulse": "PulseAudio", "pipewire": "PipeWire"}.get(S.get("sound_server"), S.get("sound_server") or "unknown"))),
        ("Host audio buffer (requested)", _fmt(S.get("stream_latency_setting_ms"), 0, "ms")),
        ("Limits for this run", _limit_text(T, is_load)),
    ]
    sections = [{"title": "Test setup", "blocks": [{"type": "kv", "rows": setup}]}]

    summary_line = ("KPI validation: %d judged against a limit (%d pass, %d fail); %d reported without a limit; %d not measured in this run."
                    % (len(kpis.judged), kpis.judged_status.count("pass"), len(kpis.judged_status) - kpis.judged_status.count("pass"),
                       len(kpis.reported), len(kpis.not_measured)))
    kcols = [("KPI", 3.0, "l"), ("Result", 3.0, "l"), ("Criterion", 2.4, "l"), ("Status", 2.1, "c"), ("What it means", 5.2, "l")]
    sections.append({"title": "KPI validation", "blocks": [
        {"type": "para", "text": summary_line},
        {"type": "table", "columns": kcols, "rows": kpis.rows, "size": 7.6},
        {"type": "para", "text": "Not measured by BluForge, by design:", "style": "label"},
        {"type": "table", "columns": [("Item", 3.0, "l"), ("Why", 9.0, "l")], "rows": _not_measured_rows(), "size": 7.6}]})
    sections.append({"title": "Measurement quality checks", "blocks": [
        {"type": "para", "text": "These checks say whether the measurement itself, and the result file, can be trusted. A failed hard check "
                                 "(capture, timestamps, delay validity, checksum, summary against samples, verdict) makes the whole result not valid."},
        {"type": "table", "columns": [("Check", 3.2, "l"), ("Detail", 9.0, "l"), ("Status", 2.1, "c")], "rows": quality, "size": 7.6}]})

    ldm = _dict(_g(S, "link_delay", "delay_ms"))
    ref = REFERENCE.get(str(S.get("codec") or "").upper())
    if ref and _dict(S.get("link_delay")).get("available") and ldm:
        j = _dict(_g(S, "link_delay", "jitter_ms"))
        rows = []
        for lab, mine, theirs in (("Link delay, average", ldm.get("avg"), ref["avg"]), ("Link delay, median", ldm.get("p50"), ref["p50"]),
                                  ("Link delay, 95th percentile", ldm.get("p95"), ref["p95"]), ("Link delay, 99th percentile", ldm.get("p99"), ref["p99"]),
                                  ("Link delay, worst packet", ldm.get("max"), ref["max"]), ("Jitter, mean", j.get("avg"), ref["jitter"])):
            m = _num(mine)
            rows.append([{"text": lab, "bold": True}, {"text": _fmt(m, 2 if lab.startswith("Jitter") else 0, "ms")},
                         {"text": _fmt(theirs, 2 if lab.startswith("Jitter") else 0, "ms")},
                         {"text": ("%.1fx" % (m / theirs)) if (m is not None and theirs) else "n/a"}])
        sections.append({"title": "Context: the same codec on an idle pair of our own radios", "blocks": [
            {"type": "para", "text": "For context only, never a limit. Reference: %s (docs/A2DP_DELAY.md). The two radios sit centimetres apart, so a real device "
                                     "at distance, or in a busy 2.4 GHz band, is expected to show longer slow-packet tails. Keep this result as the baseline "
                                     "for this device and compare later runs against it." % ref["basis"]},
            {"type": "table", "columns": [("KPI", 4.0, "l"), ("This run", 2.5, "l"), ("Reference", 2.5, "l"), ("Ratio", 1.5, "l")], "rows": rows, "size": 7.6}]})
    elif _dict(S.get("link_delay")).get("available"):
        sections.append({"title": "Context: reference", "blocks": [
            {"type": "para", "text": "There is no idle-pair reference for the %s codec yet, so this result has nothing to be compared with. "
                                     "Keep it as the baseline for this device." % (S.get("codec") or "unknown")}]})
    sections.append({"title": "Charts", "blocks": _charts(samples)})

    ev_rows = []
    for e in events[:60]:
        detail = ", ".join("%s=%s" % (k, v) for k, v in e.items() if k not in ("t", "event"))
        ev_rows.append([{"text": _fmt(e.get("t"), 2)}, {"text": str(e.get("event", ""))}, {"text": detail}])
    more = ["%d more event(s) are in the result file." % (len(events) - 60)] if len(events) > 60 else []
    sections.append({"title": "Events during the run", "blocks": [
        {"type": "table", "columns": [("t (s)", 1.2, "l"), ("Event", 2.6, "l"), ("Detail", 8.0, "l")], "rows": ev_rows or [["", "none", ""]], "size": 7.6}] +
        [{"type": "para", "text": m} for m in more]})

    srows = []
    for s in samples[:80]:
        srows.append([_fmt(s.get("t"), 1), str(s.get("state", "")), _fmt(s.get("delay_avg_ms"), 1), _fmt(s.get("delay_p95_ms"), 1),
                      _fmt(s.get("delay_max_ms"), 1), _fmt(s.get("jitter_ms"), 2), _fmt(s.get("delay_n"), 0), _fmt(s.get("tx_kbps"), 1),
                      _fmt(s.get("done_kbps"), 1), _fmt(s.get("rssi"), 0), _fmt(s.get("lq"), 0), _fmt(s.get("xruns"), 0) if S.get("xruns_measured", True) else "n/m"])
    scols = [("t (s)", 1, "r"), ("State", 1.3, "l"), ("Delay avg", 1.2, "r"), ("p95", 1, "r"), ("max", 1, "r"), ("Jitter", 1, "r"), ("Packets", 1.1, "r"),
             ("Sent kbit/s", 1.3, "r"), ("Done kbit/s", 1.3, "r"), ("RSSI", 0.9, "r"), ("LQ", 0.8, "r"), ("Xruns", 0.9, "r")]
    blocks = [{"type": "para", "text": "One row per sampling interval. Delay and jitter in ms. n/m = not measured."},
              {"type": "table", "columns": scols, "rows": srows or [["", "no samples"] + [""] * 10], "size": 7.2}]
    if len(samples) > 80:
        blocks.append({"type": "para", "text": "The first 80 of %d rows are shown; all of them are in the .csv file." % len(samples)})
    sections.append({"title": "Interval samples", "blocks": blocks})

    notes_text = [
        "Link delay is the time one audio packet needs to cross the Bluetooth link as this unit's host sees it: from the first fragment handed to the "
        "controller until the controller reports the last fragment done (kernel timestamps). It is not the audio latency a listener hears: the host's audio "
        "buffer (%s requested here) and the receiver's own buffer and decoder are not included. It is accurate to about 1 ms." % _fmt(S.get("stream_latency_setting_ms"), 0, "ms"),
        "Jitter is the mean absolute difference in delay between consecutive packets; the RFC 3550 smoothed estimator is shown as well. A perfect Bluetooth link "
        "still has jitter and it depends on the codec, so judge a device against a known-good baseline of the same codec, not against zero.",
        "RSSI on a Bluetooth Classic link is an offset: 0 means the received power is inside the controller's golden receive range, a negative value is below it. "
        "It is not dBm. Link quality and transmit power are the controller's own figures; none of them has been validated against a reference instrument.",
        "AFH (adaptive frequency hopping) removes busy channels from the hop set. The specification keeps at least 20 of the 79 channels, so a count of 20 means "
        "the band was as occupied as the controller can handle.",
        "Everything is seen from the host side of the radio. BluForge never estimates a value it cannot observe: such a KPI is shown as not measured, never as zero or as a pass.",
    ]
    sections.append({"title": "How to read this report", "blocks": [{"type": "bullets", "items": notes_text}]})

    jhash = hashlib.sha256(json_bytes if isinstance(json_bytes, (bytes, bytearray)) else str(json_bytes).encode()).hexdigest()
    sections.append({"title": "Source and integrity", "blocks": [{"type": "kv", "rows": [
        ("Result file", source_name or ((S.get("saved_as") or "").rsplit("/", 1)[-1] + ".json") or "not recorded"),
        ("Result file SHA-256", jhash),
        ("Samples file SHA-256 (stored in the result)", S.get("csv_sha256") or "not recorded"),
        ("Interval rows", str(S.get("csv_rows", len(samples)))),
        ("Created by", "BluForge %s, result schema %s" % (S.get("tool_version", "?"), S.get("schema", "?"))),
        ("Report generated", now.strftime("%Y-%m-%d %H:%M:%S UTC") + " (report layout %d)" % REPORT_VERSION)]}]})

    stamp = _stamp(S.get("started_at"))
    return {
        "kind": "a2dp", "title": title,
        "subtitle": ("%s (%s)" % (name, addr)) if name else addr,
        "verdict": verdict,
        "filename": "BluForge_%s_%s_%s" % ("A2DP-load" if is_load else "A2DP", _safe_name(name or addr), stamp),
        "footer": "BluForge %s | %s | %s" % (S.get("tool_version", "?"), title, (name or addr)),
        "facts": [("Test", "interference stream" if is_load else "A2DP stream test"), ("Duration", _fmt(S.get("duration_s"), 1, "s")),
                  ("Codec", str(S.get("codec") or "n/a")), ("Started", _utc(S.get("started_at")))],
        "sections": sections,
    }
