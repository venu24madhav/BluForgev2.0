#!/usr/bin/env python3
"""
hfp_checks.py - HFP.TS (p33) verdicts for the earbud as the Hands-Free unit, from one hfp job's summary.

Verdicts: PASS, FAIL, INCONCLUSIVE (ran, but something the test case requires could not be confirmed),
NOT RUN (needs an operator, or the tester cannot do it). Each entry says what was and was not checked ("coverage").
BluForge is the TS "Lower Tester" (the AG); the operator is the "Upper Tester" (the person at the earbud).
"""

PASS, FAIL, INCONC, NOT_RUN = "PASS", "FAIL", "INCONCLUSIVE", "NOT RUN"


def _tc(tid, title, verdict, evidence, coverage="full"):
    return {"id": tid, "title": title, "verdict": verdict, "evidence": evidence, "coverage": coverage}


def evaluate(s, operator):
    """s: the hfp summary dict. operator: {"present": bool, "ringing": answer, "tone": answer, "end": answer}.
    Returns the list of test-case entries."""
    out = []
    neg = s.get("codec_negotiation")
    # ---- service-level connection (AG initiates: RFCOMM opened by BluForge)
    tid, title = (("HFP/HF/SLC/BV-06-C", "Accept AG initiated SLC with Codec Negotiation") if neg else
                  ("HFP/HF/SLC/BV-04-C", "AG initiates SLC with no 3-way by HF"))
    out.append(_tc(tid, title, PASS if s.get("slc_ok") else FAIL,
                   "SLC %s; HF features %s; codecs %s" % ("up" if s.get("slc_ok") else "not completed",
                                                          s.get("hf_feature_names"), s.get("hf_codecs")),
                   "partial: SLC completion and AT+BAC checked; the exact message sequence and formats of TS "
                   "figure 4.1 and BRSF-versus-ICS are not checked yet"))
    if s.get("scenario") == "slc" or not s.get("slc_ok"):
        return out
    codec = s.get("codec")
    link = s.get("voice_link_result") or {}
    settings = s.get("voice_link_settings_requested")
    audio_tx = (s.get("sco_tx_pct_of_expected") or 0) >= 90
    if codec == "mSBC":
        mic_ok = (s.get("mic_msbc_frames_ok") or 0) > 0
    else:
        mic_ok = (s.get("sco_rx_bytes") or 0) > 0 and s.get("mic_rms_dbfs") not in (None, -120.0)
    heard = operator.get("tone")
    # ---- codec connection, AG initiated
    if neg and codec:
        tid = "HFP/HF/ACC/BV-13-C" if codec == "mSBC" else "HFP/HF/ACC/BV-12-C"
        att = [x for x in s.get("codec_attempts") or [] if x.get("codec") == codec]
        bcs_ok = bool(att) and att[-1].get("bcs") == "ok"
        if not bcs_ok:
            v = FAIL
        elif not (audio_tx and mic_ok) or heard == "no":
            v = FAIL
        elif heard == "yes":
            v = PASS
        else:
            v = INCONC
        out.append(_tc(tid, "AG Initiated Codec Connection Setup: %s" % codec, v,
                       "+BCS/AT+BCS %s; %s link %s; audio sent %s%%; mic %s; operator heard the tone: %s" % (
                           "ok" if bcs_ok else "failed", codec, "up" if s.get("sco_ms") is not None else "not up",
                           s.get("sco_tx_pct_of_expected"), "valid" if mic_ok else "missing/invalid", heard or "not asked"),
                       "full" if heard else "audio at the earbud needs the operator's confirmation"))
        if codec == "mSBC":
            ok_link = settings == "T2" and link.get("status") == 0 and link.get("air_mode") == "transparent"
            out.append(_tc("HFP/HF/ACC/BV-07-C", "AG Initiated Codec Connection Setup with T2 settings: mSBC",
                           (PASS if heard == "yes" else INCONC) if ok_link and bcs_ok and audio_tx and mic_ok and heard != "no"
                           else FAIL if settings == "T2" else NOT_RUN,
                           "requested %s, result %s, interval %s slots, window %s slots" % (
                               settings, link.get("link_type"), link.get("tx_interval_slots"), link.get("retrans_window_slots")),
                           "partial: the TS precondition that the tester uses BR/EDR Secure Connections is not verified"))
    elif s.get("sco_ms") is not None:
        out.append(_tc("HFP/HF/ACS/BV-07-C", "AG initiated audio setup, AG has eSCO",
                       (PASS if heard == "yes" else INCONC) if audio_tx and mic_ok and heard != "no" else FAIL,
                       "link %s, settings %s" % (link.get("link_type"), settings),
                       "full" if heard else "audio at the earbud needs the operator's confirmation"))
    out.append(_tc("HFP/HF/ACS/BV-15-C", "AG initiates eSCO audio setup with S4 settings", NOT_RUN,
                   "tester limitation: the Linux kernel's SCO socket requests S3 for CVSD, not S4 (seen on this unit, 9 Dec 2026)",
                   "none"))
    # ---- incoming call answered on the earbud, no in-band ring
    if s.get("scenario") == "call":
        ring = operator.get("ringing")
        if not operator.get("present"):
            v, ev = NOT_RUN, "needs an operator to confirm the earbud alerts and to answer on it"
        elif ring == "not ringing":
            v, ev = FAIL, "operator: the earbud did not ring"
        elif ring == "ringing" and s.get("dut_answered") and s.get("sco_ms") is not None:
            v, ev = PASS, "operator: ringing; earbud sent ATA; call active and audio connected"
        elif ring == "ringing":
            v, ev = INCONC, "operator: ringing, but no ATA from the earbud (was the call answered on the earbud?)"
        else:
            v, ev = INCONC, "operator did not answer the ringing question"
        out.append(_tc("HFP/HF/ICA/BV-04-C", "Answer incoming call from HF with locally generated alert", v, ev))
        # ---- call ended
        end = operator.get("end")
        if s.get("dut_hangup"):
            out.append(_tc("HFP/HF/TCA/BV-01-C", "Terminate ongoing call", PASS, "earbud sent AT+CHUP"))
        else:
            out.append(_tc("HFP/HF/TCA/BV-01-C", "Terminate ongoing call",
                           FAIL if end == "done" else NOT_RUN,
                           "operator ended the call on the earbud but no AT+CHUP arrived" if end == "done"
                           else "not tried (no operator, or the operator could not end the call on the earbud)"))
            out.append(_tc("HFP/HF/TCA/BV-02-C", "Accept termination of ongoing call by AG",
                           PASS if s.get("call_ended_by_ag_ok") else FAIL,
                           "AG sent +CIEV call=0; control link %s afterwards" % ("still up" if s.get("call_ended_by_ag_ok") else "lost"),
                           "partial: the HF side has no message to check; the link staying up is checked"))
    return out
