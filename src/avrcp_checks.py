#!/usr/bin/env python3
"""
avrcp_checks.py - AVRCP verdicts taken from the decoded HCI trace (conf_trace.Decoder.avrcp), not from BlueZ's state.

SetAbsoluteVolume (AVRCP v1.6.3 section 6.13.2; test case AVRCP/TG/VLH/BV-02-C):
  the earbud (TG) must answer with a correctly formatted response that carries the volume it has actually set.
  That value may differ from the one asked for (coarser steps, a volume limit, a local change) - the spec allows it,
  so a difference is reported, not failed.
Notify Volume Change (section 6.13.3): when the volume is changed by SetAbsoluteVolume, the TG shall NOT complete an
  outstanding Volume Change notification (no CHANGED response for EVENT_VOLUME_CHANGED caused by our command).
"""
import conf_trace as tr

VLH_BV_02 = "AVRCP/TG/VLH/BV-02-C"
SPEC_6_13_2 = "AVRCP v1.6.3 section 6.13.2"
SPEC_6_13_3 = "AVRCP v1.6.3 section 6.13.3"


def set_volume_step(msgs, requested, t0, t1):
    """Judge one SetAbsoluteVolume exchange inside [t0, t1]. Returns a dict with verdict "pass", "fail" or "not_sent"."""
    cmds = [m for m in msgs if m.get("from") == "tester" and m["cr"] == "command" and m.get("pdu") == 0x50
            and t0 <= m["t"] <= t1]
    r = {"requested": requested, "test_case": VLH_BV_02}
    if not cmds:
        r.update(verdict="not_sent", reason="BlueZ did not send SetAbsoluteVolume (the earbud may not have registered "
                                            "for volume notifications or does not support absolute volume)")
        return r
    cmd = cmds[-1]
    r["sent_volume"] = cmd.get("volume")
    rsps = [m for m in msgs if m.get("from") == "dut" and m["cr"] == "response" and m.get("pdu") == 0x50
            and m["label"] == cmd["label"] and cmd["t"] <= m["t"] <= t1]
    problems = []
    if not rsps:
        problems.append("no SetAbsoluteVolume response from the earbud")
    else:
        rsp = rsps[0]
        r.update(response=rsp["ctype"], actually_set=rsp.get("volume"), response_ms=round((rsp["t"] - cmd["t"]) * 1000, 1))
        if rsp["ctype"] != "ACCEPTED":
            problems.append("response was %s, not ACCEPTED" % rsp["ctype"])
        if rsp.get("param_len") != 1 or not rsp.get("params_complete"):
            problems.append("response parameter length %s (1 expected)" % rsp.get("param_len"))
        if rsp.get("volume_top_bit"):
            problems.append("response volume has the reserved top bit set")
        if rsp.get("volume") is not None and rsp["volume"] != requested:
            r["note"] = "earbud set %d when %d was asked (allowed by %s)" % (rsp["volume"], requested, SPEC_6_13_2)
    changed = [m for m in msgs if m.get("from") == "dut" and m["cr"] == "response" and m.get("pdu") == 0x31
               and m.get("event") == tr.EVENT_VOLUME_CHANGED and m["ctype"] == "CHANGED" and cmd["t"] <= m["t"] <= t1]
    if changed:
        r["volume_changed_notifications"] = [m.get("volume") for m in changed]
        problems.append("earbud completed a Volume Change notification after our SetAbsoluteVolume (%s says it shall not)"
                        % SPEC_6_13_3)
    r["problems"] = problems
    r["verdict"] = "fail" if problems else "pass"
    return r


def overall(steps):
    """pass only if every step passed; not_run if nothing was ever sent."""
    if steps and all(s["verdict"] == "not_sent" for s in steps):
        return "not_run"
    return "pass" if steps and all(s["verdict"] == "pass" for s in steps) else "fail"


# ---- buttons: PASS THROUGH from the earbud (CT) ------------------------------------------------------------------------
# AV/C panel operation_ids (AVRCP v1.6.3 section 4.6.2 table; values from the AV/C Panel Subunit specification)
OP_NAMES = {0x40: "POWER", 0x41: "VOLUME_UP", 0x42: "VOLUME_DOWN", 0x43: "MUTE", 0x44: "PLAY", 0x45: "STOP",
            0x46: "PAUSE", 0x47: "RECORD", 0x48: "REWIND", 0x49: "FAST_FORWARD", 0x4A: "EJECT", 0x4B: "FORWARD",
            0x4C: "BACKWARD"}
CATEGORY_1 = ("PLAY", "STOP", "PAUSE", "RECORD", "REWIND", "FAST_FORWARD", "EJECT", "FORWARD", "BACKWARD")
CATEGORY_2 = ("VOLUME_UP", "VOLUME_DOWN", "MUTE")
ALIASES = {"NEXT": "FORWARD", "PREVIOUS": "BACKWARD", "VOLUMEUP": "VOLUME_UP", "VOLUMEDOWN": "VOLUME_DOWN",
           "FASTFORWARD": "FAST_FORWARD", "PLAYPAUSE": "PLAY"}
ABS_VOLUME = "ABSOLUTE_VOLUME"          # volume changed on the earbud, reported by notification (VLH/BV-04-C)
RELEASE_WITHIN_S = 2.0                  # AVRCP/CT/PTH/BV-01-C expected outcome
NOT_RUN_ = "NOT RUN"


def norm_key(k):
    k = str(k).strip().upper().replace(" ", "_")
    return ALIASES.get(k, k)


def _tc(tid, title, verdict, evidence, coverage="full"):
    return {"id": tid, "title": title, "verdict": verdict, "evidence": evidence, "coverage": coverage}


def button_presses(msgs):
    """PASS THROUGH presses from the earbud, each paired with its release: [{key, t, released_after_s}]."""
    pt = [m for m in msgs if m.get("from") == "dut" and m["cr"] == "command" and "op_id" in m]
    out = []
    for i, m in enumerate(pt):
        if m["state"] != "pressed":
            continue
        rel = next((r for r in pt[i + 1:] if r["op_id"] == m["op_id"] and r["state"] == "released"), None)
        out.append({"key": OP_NAMES.get(m["op_id"], "0x%02x" % m["op_id"]), "t": m["t"],
                    "released_after_s": round(rel["t"] - m["t"], 3) if rel else None})
    return out


def volume_notifications(msgs):
    """Volume Change notification responses from the earbud: [{ctype, volume, t}]."""
    return [{"ctype": m["ctype"], "volume": m.get("volume"), "t": m["t"]} for m in msgs
            if m.get("from") == "dut" and m["cr"] == "response" and m.get("pdu") == 0x31
            and m.get("event") == tr.EVENT_VOLUME_CHANGED and m["ctype"] in ("INTERIM", "CHANGED")]


def evaluate_buttons(msgs, claimed):
    """claimed: the keys the earbud's maker says it sends (operator ticks), normalised names; may include ABS_VOLUME."""
    claimed = [norm_key(k) for k in claimed or []]
    presses = button_presses(msgs)
    seen = sorted({p["key"] for p in presses})
    out = []
    late = [p for p in presses if p["released_after_s"] is None or p["released_after_s"] > RELEASE_WITHIN_S]
    if not presses:
        out.append(_tc("AVRCP/CT/PTH/BV-01-C", "Press and release - CT", NOT_RUN_,
                       "no button press reached BluForge"))
    else:
        out.append(_tc("AVRCP/CT/PTH/BV-01-C", "Press and release - CT", "FAIL" if late else "PASS",
                       "%d press(es); %s" % (len(presses), "every one released within %.0f s" % RELEASE_WITHIN_S if not late else
                                             "not released within %.0f s: %s" % (RELEASE_WITHIN_S, ", ".join(
                                                 "%s (%s)" % (p["key"], "no release" if p["released_after_s"] is None
                                                              else "%.2f s" % p["released_after_s"]) for p in late)))))
    for tid, title, cat in (("AVRCP/CT/PTT/BV-01-C", "PASS THROUGH command transfer - category 1", CATEGORY_1),
                            ("AVRCP/CT/PTT/BV-02-C", "PASS THROUGH command transfer - category 2", CATEGORY_2)):
        want = [k for k in claimed if k in cat]
        got = [k for k in seen if k in cat]
        if not want:
            out.append(_tc(tid, title, NOT_RUN_, "no %s keys were declared for this earbud%s" % (
                title.split(" - ")[1], " (seen anyway: %s)" % ", ".join(got) if got else ""),
                "needs the keys the earbud claims (its ICS table 3)"))
            continue
        missing = [k for k in want if k not in got]
        out.append(_tc(tid, title, "FAIL" if missing else "PASS",
                       "declared %s; seen %s%s" % (", ".join(want), ", ".join(got) or "none",
                                                   "; never seen: " + ", ".join(missing) if missing else "")))
    notes = volume_notifications(msgs)
    changed = [n for n in notes if n["ctype"] == "CHANGED"]
    if ABS_VOLUME in claimed or changed:
        bad = [n for n in changed if n["volume"] is None]
        out.append(_tc("AVRCP/TG/VLH/BV-04-C", "NotifyVolumeChange - TG",
                       "FAIL" if bad or (ABS_VOLUME in claimed and not changed) else "PASS",
                       "%d volume change(s) reported by the earbud: %s" % (len(changed), ", ".join(str(n["volume"]) for n in changed) or "none"),
                       "partial: the INTERIM after BlueZ's registration is checked only when it falls inside the capture"))
    return {"presses": presses, "keys_seen": seen, "volume_notifications": notes, "test_cases": out}

