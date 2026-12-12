# HFP and AVRCP tests: decisions traced to the SIG documents

Status: **draft for approval** (9 Dec 2026). Nothing below is coded yet unless marked "today".

Sources (kept in `sigdocs/`, proprietary, never committed or shipped):
HFP v1.10, HFP.TS.p33, HFP.ICS.p27, HFP.IXIT.p5; AVRCP v1.6.3, AVRCP.TS.p23, AVRCP.ICS.p20,
AVRCP.IXIT 1.6.0; test-case IDs from TCRL pkg105p1. **Missing: the AVCTP spec and AVCTP.TS** (AVRCP runs over AVCTP).

Roles: BluForge is the **AG** (the phone) for HFP and the **AVRCP CT** (sends volume) / **TG** (receives
buttons) for AVRCP. The earbud is the IUT: **HFP HF**, **AVRCP TG category 2** for volume and **CT category 1** for buttons.

Every check below is one of:
- **SIG**: the verdict rule comes from the cited TS test case. BluForge plays the TS "Lower Tester".
- **SIG, operator**: the TS needs a human (the "Upper Tester"), e.g. "the HF alerts" or "press the button".
- **BluForge-defined**: a measurement with no SIG rule, such as a delay or a percentage. Always labelled as such.

## HFP (earbud = HF)

| Check | Test case | Pass rule (from the TS) | Today's run on HTWS006 | Gap in BluForge |
|---|---|---|---|---|
| AG connects, SLC set up | HFP/HF/SLC/BV-02-C or BV-04-C (AG initiates, with/without 3-way) | From AT+BRSF on, the HF sends only the messages of TS fig. 4.1, correctly formatted; BRSF bits match the HF's ICS; AT+CMER has `<ind>`=3 | SLC up | We do not check the message sequence, the CMER `<ind>` value, or BRSF vs ICS. Need the earbud's ICS claims (operator-entered) |
| SLC with codec negotiation | HFP/HF/SLC/BV-06-C | as above plus AT+BAC with the HF's codec list | **Not tested.** Our AG does not set the codec-negotiation bit, so the earbud never sent AT+BAC. HTWS006 BRSF=671 does claim codec negotiation (bit 7) and eSCO S4 (bit 9) | AG must offer codec negotiation; then the mSBC tests apply |
| Codec connection | HFP/HF/ACC/BV-08-C (CVSD), BV-09-C (mSBC) | +BCS / AT+BCS exchange, then audio on the agreed codec | not tested | implement +BCS flow and mSBC SCO |
| Wide-band speech | HFP/HF/WBS/BV-02..04-C | SDP record shows mSBC; codec re-negotiation works | not tested | as above |
| Audio link, AG initiated | HFP/HF/ACS/BV-03-C (SCO), BV-07-C (eSCO) | full-duplex audio available | SCO up in 33 ms, audio both ways | Record the link type and parameters from the HCI Synchronous Connection Complete event |
| Audio link with S4 | HFP/HF/ACS/BV-15-C | full-duplex audio **using S4** (2-EV3 only); verify from interval + window in the Sync Conn Complete event | not tested | request S4 explicitly. Spec 5.7.3: an HF **shall accept** S4 when asked. (Correction: the AG is only *recommended* to use S4, not required) |
| Ring, answered on the earbud | HFP/HF/ICA/BV-04-C (no in-band ring) | HF alerts locally (operator hears it); after the HF action the call is answered, bidirectional audio routed to HF; AG sends +CIEV only for indicators that changed | answered at 12.0 s, audio both ways | "HF alerts" needs an operator yes/no. Mic audio: bytes received, content not checked |
| Call ended by the AG | HFP/HF/TCA/BV-02-C | HF accepts the +CIEV call=0 | ended cleanly | **Our AG sent `callsetup=0` again although it was already 0.** The TS lists that as an AG fault (no +CIEV for unchanged indicators). Fix in `hfp_ag.set_ind` |
| Call ended on the earbud | HFP/HF/TCA/BV-01-C | HF sends AT+CHUP | not tested | operator prompt "end the call on the earbud" |
| Speaker / mic volume | HFP/HF/RSV/BV-01..03-C, RMV/BV-01..03-C | +VGS/+VGM handled; HF reports local changes with AT+VGS/AT+VGM | HF sent VGS=15, VGM=15 | send +VGS from the AG and check the earbud's echo when the operator changes volume |

BluForge-defined HFP measurements (labelled as such in the report): RFCOMM connect time, SLC time, audio-link set-up time,
share of expected audio sent, mic bytes received, RSSI and link quality.

## AVRCP (earbud = TG cat. 2 for volume, CT cat. 1 for buttons)

| Check | Test case | Pass rule (from the TS / spec) | Today | Gap |
|---|---|---|---|---|
| Set absolute volume | AVRCP/TG/VLH/BV-02-C; spec 6.13.2 | earbud returns a correctly formatted response **with the volume it actually set** (it may differ from the request) | "PASS" was BlueZ's stored value, **not the earbud's response** | read the response from the HCI trace (PDU 0x50) and report requested vs actually set |
| Volume-change notification | AVRCP/TG/VLH/BV-04-C | after RegisterNotification(EVENT_VOLUME_CHANGED): interim with the volume, then final when the volume is changed on the earbud | earbud reported 96 → 88 → 80 on button presses (BlueZ registered) | capture interim and final from the trace. Spec 6.13.3: **no** final may follow our own SetAbsoluteVolume. Check that |
| Invalid volume command | AVRCP/TG/VLH/BI-01-C, BI-02-C | short parameter → rejection (0x02 expected, else warning); top bit set → response with current value and top bit 0 | not possible through BlueZ | needs a raw AVCTP sender (as `conf_*` does for AVDTP) |
| Button press and release | AVRCP/CT/PTH/BV-01-C | PASS THROUGH press, then release of the **same** op id **within 2 s** | 16 PLAY, 15 PAUSE, 1 NEXT counted | time press→release per key (evdev gives both) |
| Press and hold | AVRCP/CT/PTH/BV-02-C | (as TS) | not tested | operator prompt |
| Category 1 keys | AVRCP/CT/PTT/BV-01-C; spec 4.6.1 | earbud sends every category-1 op id **its ICS claims**; the spec only mandates at least one per supported category | "pass on any activity" | operator ticks the keys the earbud claims (ICS table 3). Verdict = all claimed keys seen with a valid press/release |

## Corrections to what I said earlier
1. "The earbud offers only CVSD" was wrong. Our AG never offered codec negotiation, so the earbud had no chance to offer mSBC.
2. "The spec requires the AG to use S4" was wrong. S4 is *recommended* for the AG. The HF *shall accept* it.

## Step 1 done (9 Dec 2026): AG fixes, run on HTWS006 at level 1
- Codec negotiation: HF sent AT+BAC=1,2; +BCS: 2 → AT+BCS=2 accepted in 36 ms (HFP/HF/SLC/BV-06-C, ACC/BV-09-C flow).
- mSBC voice link: kernel requested **T2** (2-EV3, 13 ms, quality); eSCO up in 42 ms, interval 12 slots, window 4 slots,
  60-byte packets, transparent air mode. 100 % of expected audio sent; 2636 valid mSBC frames from the mic out of about 2688
  received (about 2 % malformed, BluForge-defined).
- CVSD voice link: kernel requested **S3**, not S4 (eSCO, interval 12, window 2). Mic level -35 dBFS.
  **HFP/HF/ACS/BV-15-C (S4) cannot be run through the kernel's SCO socket: tester limitation**, to be reported as "not run".
- RING repeated every 3 s (6 times), +CIEV only on change, call ended with `call=0` only.
- The call was not answered on the earbud in this run (AG activated it after 15 s). ICA/BV-04-C needs an operator answer.

## Step 2 done (9 Dec 2026): AVRCP volume verdict from the trace
- `avrcp-volume` records the HCI trace (kept as `.btsnoop` next to the result) and judges each step on the earbud's own
  SetAbsoluteVolume response: ACCEPTED, 1 parameter, top bit clear (VLH/BV-02-C). It reports the volume the earbud
  actually set; a different value is noted, not failed (spec 6.13.2 allows it). A CHANGED Volume notification caused by
  our command fails the step (spec 6.13.3). BlueZ's stored value is shown only for information.
- HTWS006, steps 2, 6, 10, 4, 2: every response ACCEPTED with the same value, in 17-206 ms; no forbidden notification.
  Confirmed byte for byte with btmon on the saved trace.
- The earlier "earbud reported 96" was our own doing: the test restores the volume it found before it started
  (96 then, 88 this time), and that restore is what the earbud then reported.

## Step 3 done (9 Dec 2026): operator prompts, verdict per test case
- Prompts appear as a fixed box on top of every tab and stack (browser-tested headless). Answers go through the
  cluster hub to the unit that runs the job (hub routing fixed; it also fixes A2DP conformance prompts on the hub).
- **Bug found and fixed on hardware:** writing the voice link in 96-byte chunks (the socket MTU) made the earbud play
  nothing on both codecs. The link carries 60-byte packets for mSBC and 48-byte host packets for CVSD; BluForge now
  writes in the size it receives (as PipeWire does). After the fix the operator heard the tone on both codecs.
- HTWS006 final runs (level 10 for the "tone heard" check, approved by the user):
  - 19:01 mSBC: SLC/BV-06-C, ACC/BV-13-C, ACC/BV-07-C, TCA/BV-01-C PASS; ICA/BV-04-C INCONCLUSIVE (ringing prompt not clicked).
  - 19:03 CVSD: SLC/BV-06-C, ACC/BV-12-C, ICA/BV-04-C, TCA/BV-01-C PASS. ACS/BV-15-C NOT RUN (tester limitation).
  - 19:04 buttons: PTH/BV-01-C (9 presses, all released in 8-30 ms), PTT/BV-01-C (play, pause, next, previous),
    VLH/BV-04-C (10 volume notifications) PASS; PTT/BV-02-C NOT RUN (no category-2 keys declared).
- Observations, not verdicts: mSBC mic data had 7-11 % invalid frames in two runs; the earbud sent a CHANGED volume
  notification at 127 when it was already 127 (worth checking against spec 6.13.3 before calling it a fault).

## Step 4 done (9 Dec 2026): customer reports in the Candela style
- `src/report_profiles.py`: HFP call, AVRCP volume and AVRCP button reports (HTML + PDF), served by the same
  `/api/classic/report/<result>.html|pdf` route and linked from the result box. The verdict is the SIG test-case verdicts
  as decided during the run (never re-graded): FAIL > INCOMPLETE (inconclusive) > PASS; NOT RUN listed, not graded;
  a missing trace or a samples file that does not match gives RESULT NOT VALID.
- New HFP/AVRCP results also record the earbud's name and the test radio (older results show only the address).
- Tests: tests/test_report_profiles.py. Sample reports of today's runs: ../sample_reports_20261209/.

## Order of work (proposal)
1. Fix the AG: no repeated +CIEV; offer codec negotiation; +BCS flow; request S4; log the Sync Conn Complete parameters.
2. AVRCP volume: verdict from the earbud's response in the trace, not BlueZ's stored value.
3. Operator prompts in the GUI: "did the earbud ring?", "end the call on the earbud", and tick the claimed buttons.
4. Report per test-case ID, in the Candela theme, as for A2DP.
5. Raw AVCTP sender for VLH/BI-01/02 (after we get the AVCTP spec + TS).
