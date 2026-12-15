# BluForge: HFP profile validation

## 1. What it is

The HFP test checks how a Bluetooth device (headset, earbud, speakerphone, car kit) behaves as a **Hands-Free unit (HF)**.
The BluForge unit plays the phone: it is the **Audio Gateway (AG)**.

It is built like the AVRCP validation ([AVRCP_CONFORMANCE.md](AVRCP_CONFORMANCE.md)): BluForge runs its own procedures,
judges what the device does against the HFP specification, and gives a verdict for each Bluetooth SIG HFP test-case ID.

How the tester works:

* BluForge runs the AG itself (`src/hfp_ag.py`) over its **own RFCOMM socket**, so it sees every AT command the device
  sends, with a time stamp. It does not use the unit's HFP stack (PipeWire / oFono through BlueZ): for the run, BlueZ is
  asked to release the device's Hands-Free connection (`DisconnectProfile`), and A2DP / AVRCP are left alone.
* The voice link (SCO / eSCO) is opened with the kernel's SCO socket. Its parameters (air coding, link type, eSCO
  parameter set) come from the HCI events (`src/sco_watch.py`).
* For "the device connects by itself", BluForge offers its own Audio Gateway service for the length of that procedure
  (`org.bluez.ProfileManager1.RegisterProfile`, UUID 0x111F). If the unit's sound server already offers one, BlueZ refuses
  and the procedure is NOT RUN with that reason.
* The HCI trace is recorded as for AVRCP (`trace.btsnoop`, opens in Wireshark).

The same limits apply as for A2DP and AVRCP: **BluForge is a pre-compliance tool, not a Validated Test System**, and a PASS
is not a qualification result. Only the SIG test-case IDs and section numbers are used; the procedures and wording are
BluForge's own.

### Sources

| Document | Used for |
|---|---|
| HFP specification v1.10 | every check (the section is in each check's name and in the report) |
| HFP Test Suite (TS) p33 | what each test case is about |
| HFP ICS p27, IXIT p5 | role and feature conditions |
| TCRL package 105p1 (Traditional.TCRL.p50) | the list of 144 active HFP Hands-Free (HFP/HF/...) test-case IDs |

The SIG documents are not in this repository.

## 2. How to run it

1. Pair the device on the Classic tab and reserve the radio for Classic. The device must have a Hands-Free (HFP) service.
2. Open **C. HFP profile validation**, pick the procedures (all by default) and the operator mode.
3. Press Start. With operator **I am at the bench**, BluForge asks you to answer, end, reject and redial calls on the
   device, to press its volume buttons, and to make it connect and disconnect. With **Unattended**, those procedures are
   NOT RUN; everything else runs on its own.
4. When it is done, open the report (HTML) or download the PDF.

Results are saved in `logs/conformance/<time>_<ADDRESS>_hfp/` (report.json, report.html, report.pdf, testcases.csv,
trace.btsnoop). Command line: `bluforge_classic.py --hci 0 hfp-conformance <ADDRESS> [--procedures ...]
[--operator none|tty|gui]`.

Note: the device rings briefly during the unattended run ("Call handled by the phone").

## 3. Procedures

| Procedure | Who acts | What is checked | HFP v1.10 |
|---|---|---|---|
| Hands-Free SDP record | auto | service classes 0x111E + Generic Audio, L2CAP + RFCOMM channel, profile descriptor with version, Service Name, Supported Features present, no reserved bits | 6.3 |
| SLC set up by the tester | auto | AT+BRSF first; SDP features = BRSF features; AT+BAC with CVSD (+ mSBC / LC3-SWB when SDP claims wide / super wide band) when both support codec negotiation; AT+CIND=?, AT+CIND?, AT+CMER=3,0,0,1; AT+CHLD=? when both support three-way calling; AT+BIND=, =?, ? when both support HF indicators; in this order; SLC complete | 4.2.1.1-4.2.1.5 |
| Audio connection, CVSD | auto | +BCS: 1 answered with AT+BCS=1 (with codec negotiation); voice link set up; CVSD air coding; tone sent; microphone audio received; released by the tester with the SLC still up | 4.11.1, 4.11.3, 4.12, Table 6.14 |
| Audio connection, mSBC | auto | as above for mSBC: eSCO with transparent air coding; microphone frames with the H2 header | 4.11.3, Table 6.14, Appendix A |
| Audio connection, LC3-SWB | auto | codec connection and eSCO link for LC3-SWB; BluForge has no LC3 encoder, so no audio is sent | 4.11.3, Table 6.14 |
| Volume synchronisation | auto + operator | HF reports its gains (AT+VGS / AT+VGM, 0-15); accepts +VGS / +VGM; a volume button press arrives as AT+VGS | 4.29 |
| Network and battery indicators | auto | +CIEV service, signal, roam, battery accepted (indicators turned off with AT+BIA are not sent); AT+BIEV values for enabled HF indicators, in range | 4.4, 4.5, 4.7, 4.35 |
| Call handled by the phone | auto | a ringing call rejected on the phone; a call answered on the phone with audio, then ended by the phone; HF keeps the connection | 4.13.3, 4.14, 4.15 |
| Incoming call answered and ended on the device | operator | ATA, then AT+CHUP | 4.13.2, 4.15 |
| Incoming call rejected on the device | operator | AT+CHUP while ringing | 4.14 |
| Last number redial from the device | operator | AT+BLDN | 4.20 |
| SLC released by the tester | auto | RFCOMM closed cleanly | 4.3 |
| SLC set up by the device | operator | the device opens RFCOMM to BluForge's AG and runs the same SLC set-up | 4.2 |
| SLC released by the device | operator | the device closes the RFCOMM channel | 4.3 |
| AT commands the device sent | auto | every AT command of the whole run against its syntax; vendor commands (AT+XAPL, ...) listed, not judged | 5.2, 5.3 |

HFP sets no time limits for these steps. Times are shown for information only, measured at BluForge's radio.

## 4. Test-case coverage

Of the 144 HFP Hands-Free test cases in the TCRL, 27 are fully covered, 18 partly, and 99 are listed as **not supported**,
each with a reason. The report's test-case table says which procedure and which check decided each one.

Main reasons for the gaps:

* **BluForge's AG only sends valid messages.** Test cases that need reserved bits, unknown codes or future fields
  (SLC/BI-01, HFI/BI-01, CFD/BI-01, ...) need a deliberately wrong AG, which is a later step.
* **eSCO parameters.** The Linux SCO socket chooses the eSCO settings itself (S3 for CVSD, T2 / T1 for mSBC), so the
  tests for S4, 18 ms latency or invalid bandwidth cannot be run.
* **The device starts the action itself** (audio transfer, codec change from the device, voice recognition, dialling a
  number, DTMF): not run yet.
* **Network features** (three-way calling, response and hold, call forwarding, call duration): not simulated yet.

A test case is **NOT APPLICABLE** when it is about a variant the device does not have (for example the three-way calling
SLC test on a device without three-way calling, or the HFP 1.8 profile-descriptor test on an HFP 1.9 device).

## 5. Report

The customer report has the same trimmed format as the AVRCP report: header (device, date, BluForge version, radio,
PASS / FAIL and the official test-case counts), "In plain words" (one line per check and what to do next), one results
table (check, result, measured value, HFP section, SIG test case), a short legend, a one-sentence scope note, and the
set-up. No charts. Century Gothic in HTML and PDF.
