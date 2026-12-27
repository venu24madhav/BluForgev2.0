# BluForge: A2DP Sink / AVDTP conformance runner

## 1. What it is

When the Bluetooth SIG's Profile Tuning Suite (PTS) tests a headset, PTS plays the phone and the headset is the
Implementation Under Test (IUT). A BluForge unit takes exactly the same position: it is the A2DP Source and the AVDTP
peer, and the earbud or speaker is the device under test (DUT).

```
   PTS qualification run                       BluForge conformance run
   ---------------------                       ------------------------
   PTS + PTS dongle  = phone side              LANforge unit + BE200 radio = phone side
   headset           = IUT (Sink)              headset         = DUT (Sink)
   test cases        = A2DP/SNK/..., AVDTP/SNK/...   (same IDs, BluForge's own procedures)
```

The runner executes **BluForge's own test procedures**. It records the HCI traffic and decodes the AVDTP exchange,
gives each procedure a verdict, and then reports a verdict for each **Bluetooth SIG test-case ID** of the Sink role:
`A2DP/SNK/...`, `AVDTP/SNK/ACP/...`, `AVDTP/SNK/INT/...` and `IOPT/A2DP/SNK/...`.

## 2. What it claims and what it does not

| BluForge says | BluForge never says |
|---|---|
| Pre-compliance and interoperability test for A2DP Sinks | "Bluetooth qualified", "qualification test", "certified" |
| Test procedures linked to Bluetooth SIG test-case IDs | "PTS", "PTS-equivalent", "replaces PTS" |
| Results backed by an HCI trace (Wireshark-readable) | That a PASS means the DUT will pass qualification |

* **Not a Validated Test System.** Only SIG-validated systems (PTS, and test equipment validated under the SIG's Test
  System Validation Process, TSVPD) produce results that a member can submit for qualification. Validation involves
  the Test Equipment Trademark License Agreement and an annual fee per test system. If Candela wants that later, the
  architecture here (catalogue, evidence, verdict rules) is the right starting point. The procedures would then have
  to follow the official test suites step by step.
* **Wording.** Every report, the GUI and the catalogue carry the disclaimer in `conf_catalog.DISCLAIMER`. Keep it in
  any datasheet text. Test-case IDs are factual references and are fine to show. The SIG's own test-case titles and
  procedure text are SIG text, so BluForge does not ship them (see section 6).
* **The unit itself.** A product that contains a Bluetooth radio and is sold as such must go through the Bluetooth
  Qualification Process under the seller's SIG membership. The BE200 brings Intel's qualified design, but the
  LANforge product still needs its own product listing. Check this with Candela's SIG contact before selling.
* **BlueZ** (GPL) is used as a separate program over D-Bus and sockets, not linked. That is the same arrangement as
  the existing Classic tests.

## 3. Running it

**Before you start:** reserve a radio for Classic, then pair the DUT on that radio (Classic tab → Pair).
BlueZ caches a DUT's endpoints when it pairs and may skip AVDTP Discover and Get Capabilities on later connections.
To test those exchanges, *Forget* and re-pair the DUT just before the run.

**GUI:** Classic tab → *Conformance: A2DP Sink / AVDTP*. Pick the procedures (all are selected by default), say
whether someone is at the bench, optionally declare what the DUT can do, and press *Start conformance run*. Prompts
appear in the panel ("Where do you hear the tone?", "Make the DUT connect now"). When the run ends, *Open the full
report* shows the HTML report. The Saved results table also links it.

**Command line** (as root, on the reserved radio):

```
python3 src/bluforge_classic.py --hci 2 conformance 5C:35:89:B4:55:93 --operator tty
python3 src/bluforge_classic.py --hci 2 conformance 5C:35:89:B4:55:93 --operator none \
        --procedures sdp_record,avdtp_tester_setup,sbc_capabilities --declare mono=yes
```

| Option | Meaning |
|---|---|
| `--operator gui/tty/none` | who answers prompts; `none` = unattended, assisted procedures are NOT RUN |
| `--procedures a,b,...` | subset of the procedures (default all) |
| `--declare key=yes/no` | DUT profile facts: `dut_can_connect`, `dut_can_disconnect`, `listener`, `mono` |
| `--ics file.json` | the same facts from a file: `{"declared": {"mono": true}}` |
| `--overrides file.json` | reviewer's mapping file (section 6) |
| `--no-trace` | do not record HCI (protocol checks become INCONCLUSIVE) |

**Output** (`logs/conformance/<stamp>_<ADDR>/`): `report.html` and `report.pdf` (opened from the page, they also show the streaming runs of the same device from the same day), `report.json`, `testcases.csv`, `trace.btsnoop`
(open with Wireshark or `btmon -r`). A summary also goes to `logs/classic/` so the run appears in the results list.

## 4. Procedures

| Procedure | Who | What it checks |
|---|---|---|
| A2DP Sink SDP record | auto | Audio Sink record; L2CAP PSM 25; AVDTP version; A2DP profile descriptor + version |
| Stream set-up started by the tester | auto | from a clean disconnect: Discover, Get (All) Capabilities, Set Configuration, Open accepted; a Sink endpoint listed; transport created |
| SBC capabilities of the Sink endpoint | auto | every SBC value the A2DP spec makes mandatory for a Sink (44.1/48 kHz, all channel modes, blocks 4/8/12/16, subbands 4/8, SNR+Loudness, bitpool 2-250) |
| Negotiated codec configuration | auto | one value per SBC field, inside the DUT's caps, equal to the accepted Set Configuration |
| Delay reporting | auto | if offered: DUT sends Delay Reports, values plausible. NOT APPLICABLE if not offered |
| Start and suspend started by the tester | auto | Start accepted, media flows (≥10 packets/s), Suspend accepted, restart works |
| Media transport channel | auto | separate L2CAP media channel, opened after signalling, carries media, not dropped by the DUT |
| Audio output check by ear | operator | left-only tone heard left, right-only heard right, steady tone clean |
| Stream release started by the tester | auto | Close accepted, transport and media channel removed |
| Stream set-up started by the DUT | operator | the DUT connects by itself: which AVDTP commands it sends, its SBC configuration is valid |
| Stream release started by the DUT | operator | the DUT disconnects by itself: Close / L2CAP / ACL disconnect, tester cleans up |

## 5. Verdicts

* A check is **met**, **not met**, or **undetermined** (e.g. no trace evidence, the stack did not send the command).
* A procedure **FAILS** if any check is not met. It is **INCONCLUSIVE** if any check is undetermined. It **PASSES**
  only if every check is met.
* **NOT APPLICABLE**: the DUT profile says the feature is absent. **NOT RUN**: not selected, needs an operator, or
  not supported. **ERROR**: a problem on the tester side (missing tool, PipeWire down). Tester errors never count as
  DUT failures.
* A SIG test case gets the combined verdict of its linked procedures. `partial` means some linked procedures did not
  run.

## 6. How exact the SIG links are, and how to tighten them

| mapping | meaning |
|---|---|
| `group` | the procedure exercises the test group (SET = stream establishment …). Which numbered case inside the group it matches has not been reviewed |
| `derived` | AVDTP signalling cases linked by the test suite's numbering (odd = IUT initiates, even = IUT accepts, in pairs per signal), anchored on the published title of AVDTP/SRC/INT/SIG/SMG/BV-17-C "Start a Streaming procedure – INT". Each one gets a **signal-specific** verdict |
| `exact` | reviewed by a person against the test suite |
| `none` | not covered in this release (reason given) |

**Import the official titles (recommended on every unit).** Download the free test-suite PDFs from bluetooth.com
(A2DP.TS, AVDTP.TS, IOPT.TS) and run:

```
python3 src/conf_ts_import.py A2DP.TS.p23.pdf AVDTP.TS.p22.pdf IOPT.TS.p15.pdf
```

This stores the titles locally (`conformance/ts_import.json`; never redistributed). Reports and the GUI then show each
official title. Every Sink-side test case in the PDFs that the catalogue doesn't list yet is added as "not covered",
and each `derived` link is checked against its title. A mismatch is printed for review.

**Review the mappings once, then lock them in** with an overrides file. A reviewer with the TS reads each case and
records the exact link:

```json
{
 "_comment": "reviewed against A2DP.TS.p23 by J. Engineer, 2027-01",
 "A2DP/SNK/SET/BV-01-C": {"procedures": ["avdtp_tester_setup"], "mapping": "exact", "reviewed_by": "J. Engineer", "ts_rev": "A2DP.TS.p23"},
 "A2DP/SNK/SET/BV-02-C": {"procedures": ["dut_initiated_setup"], "mapping": "exact", "reviewed_by": "J. Engineer", "ts_rev": "A2DP.TS.p23"}
}
```

Pass it with `--overrides`. Invalid entries are refused: unknown procedures, a procedure on a BI case, malformed IDs.

## 7. Limitations and roadmap

* **BI (invalid behaviour) cases are not run.** They need the tester to send malformed or out-of-sequence AVDTP, and
  BlueZ only sends valid signalling. Next step: BluForge's own AVDTP engine on raw L2CAP PSM 25, on a radio where
  bluetoothd's A2DP plugin is disabled. `hfp_ag.py` already works this way for HFP.
* **Individual SBC configurations** (A2DP/SNK/CC) are checked as capabilities plus the configuration in use. Forcing
  each configuration in turn needs the same AVDTP engine.
* **Get Configuration, Reconfigure, Abort** cannot be triggered through BlueZ on request, so they are listed as not
  supported.
* **Link loss / out of range** cases: planned with a Candela programmable attenuator in the RF path.
* **Codec switching:** if PipeWire first negotiates AAC/LDAC, the runner switches the card to SBC. The switch shows
  in the trace as a Close + Set Configuration, outside the set-up procedure's window.
* **Next profiles** with the same framework: AVRCP CT/TG, HFP HF (`hfp_ag.py` already speaks the AT protocol).

## 8. Hardware validation checklist (do before the first customer delivery)

The runner, decoder and report were developed against a byte-accurate simulated DUT (`tests/test_conformance_*.py`,
53 tests). The items below can only be confirmed on a unit:

1. `btmon -r logs/conformance/<run>/trace.btsnoop` decodes the AVDTP exchange the report describes.
2. BlueZ exposes remote endpoints (`org.bluez.MediaEndpoint1` under the device) on the unit's BlueZ version. If not,
   SBC capabilities come only from the trace.
3. PipeWire releases an idle transport, so BlueZ sends Suspend within 25 s of stopping audio. Tune `SUSPEND_WAIT_S`
   if not.
4. Freshly paired DUT: Discover and Get All Capabilities appear in the trace. Re-connected DUT: they may not (cache).
5. Three reference DUTs (one earbud pair, one speaker, one car-kit-style sink): run twice each, and confirm the
   verdicts are stable and match a manual reading of the trace.
6. Stop in the middle of a run: the radio stays usable, a report is still written, the remaining procedures show NOT RUN.

## Appendix: catalogue (generated from `conf_catalog.py`, version 2026.12-2)

159 Sink-side test cases: 8 fully and 33 partly run by a BluForge procedure, 118 not covered (A2DP 18/62, AVDTP 22/95, IOPT 1/2 linked). The ID list is the Bluetooth SIG's Test Case Reference List, TCRL pkg105p1 (Nov 2026). *Full* = the procedure checks what the case requires. *Partial* = it checks part of it (see the note). *None* = not run, with the reason. Import the test-suite PDFs to show official titles.

| SIG test case | Group | Mapping | Coverage | Automation | BluForge procedures, or why not covered |
|---|---|---|---|---|---|
| `A2DP/SNK/AS/BI-01-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AS/BV-01-C` | audio streaming: SBC, and the optional codecs | exact | partial | mixed | Start and suspend started by the tester, Negotiated codec configuration, Audio output check by ear (the test also requires the DUT's audio output to meet the SBC criteria of the test suite, which needs that output captured; BluForge checks the SBC stream is accepted and an operator hears it) |
| `A2DP/SNK/AS/BV-03-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-04-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-05-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-06-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-07-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-08-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-09-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-10-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-11-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-12-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-13-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-14-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-15-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AS/BV-16-C` | audio streaming: SBC, and the optional codecs | none | none | not supported | needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and cannot choose it; applies only if the DUT's ICS claims that codec |
| `A2DP/SNK/AVP/BI-01-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-02-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-03-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-04-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-06-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-07-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-08-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-09-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-10-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-11-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-12-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-13-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-14-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-15-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-16-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/AVP/BI-20-C` | AVDTP robustness: tester proposes invalid or unsupported codec settings | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `A2DP/SNK/CC/BV-01-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-02-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-03-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-04-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-05-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-06-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-07-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CC/BV-08-C` | SBC configurations the Sink must accept | none | none | not supported | needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC capabilities procedure shows which settings the DUT offers, which is evidence for applicability only |
| `A2DP/SNK/CGSIT/SFC/BV-02-C` | SDP future compatibility: the Sink as an SDP client reading a newer Source record | none | none | not supported | needs the tester to expose a custom SDP Source record (newer version, every feature bit set) for the DUT, acting as SDP client, to read; BluForge does not run an SDP server record like that yet |
| `A2DP/SNK/REL/BV-01-C` | audio stream release | exact | full | auto | Stream release started by the tester |
| `A2DP/SNK/REL/BV-02-C` | audio stream release | exact | full | assisted | Stream release started by the DUT |
| `A2DP/SNK/SC/BV-01-C` | SBC decoder conformance (audio output of the Sink) | none | none | not supported | needs the SIG's SBC test bitstreams streamed and the DUT's decoded audio captured and compared; BluForge cannot capture the DUT's audio output |
| `A2DP/SNK/SET/BV-01-C` | audio stream establishment, start and restart | exact | full | auto | Stream set-up started by the tester, Start and suspend started by the tester |
| `A2DP/SNK/SET/BV-02-C` | audio stream establishment, start and restart | exact | full | assisted | Stream set-up started by the DUT |
| `A2DP/SNK/SET/BV-03-C` | audio stream establishment, start and restart | exact | full | auto | Start and suspend started by the tester |
| `A2DP/SNK/SET/BV-04-C` | audio stream establishment, start and restart | exact | full | assisted | Stream set-up started by the DUT (passes only if the DUT starts the stream itself; if it never does the verdict is INCONCLUSIVE) |
| `A2DP/SNK/SET/BV-05-C` | audio stream establishment, start and restart | exact | full | auto | Start and suspend started by the tester (the restart is the resume step after the suspend in the start/suspend procedure) |
| `A2DP/SNK/SET/BV-06-C` | audio stream establishment, start and restart | none | none | not supported | needs the DUT to restart a suspended stream by itself (operator action); no BluForge procedure does that yet |
| `A2DP/SNK/SGSIT/ATTR/BV-01-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `A2DP/SNK/SGSIT/ATTR/BV-02-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed; exactly one of the A2DP 1.2 / 1.3 / 1.4 cases applies, the one for the version the DUT claims) |
| `A2DP/SNK/SGSIT/ATTR/BV-03-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed; exactly one of the A2DP 1.2 / 1.3 / 1.4 cases applies, the one for the version the DUT claims) |
| `A2DP/SNK/SGSIT/ATTR/BV-04-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed; exactly one of the A2DP 1.2 / 1.3 / 1.4 cases applies, the one for the version the DUT claims) |
| `A2DP/SNK/SGSIT/ATTR/BV-05-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `A2DP/SNK/SGSIT/OFFS/BV-03-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `A2DP/SNK/SGSIT/OFFS/BV-04-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `A2DP/SNK/SGSIT/SERR/BV-01-C` | SDP service record and attributes of the Sink (generic SDP integrated tests) | exact | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `A2DP/SNK/SUS/BV-01-C` | audio stream suspend | exact | full | auto | Start and suspend started by the tester |
| `A2DP/SNK/SUS/BV-02-C` | audio stream suspend | none | none | not supported | needs the DUT to suspend the stream by itself (operator pauses playback on the DUT); no BluForge procedure does that yet |
| `A2DP/SNK/SYN/BV-01-C` | delay reporting and audio/video synchronisation | exact | partial | auto | Delay reporting (records the delay the DUT reports; the test repeats three stream cycles and compares with a manufacturer-defined range, which BluForge does not apply yet) |
| `A2DP/SNK/SYN/BV-02-C` | delay reporting and audio/video synchronisation | none | none | not supported | synchronised audio and video playback needs the SIG test video and an observer |
| `AVDTP/SNK/ACP/L2C/BM/BV-01-C` | L2CAP basic mode for signalling and media, tester initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/ACP/L2C/BM/BV-04-C` | L2CAP basic mode for signalling and media, tester initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/ACP/L2C/EM/BV-02-C` | L2CAP enhanced modes for signalling and media, tester initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/ACP/L2C/EM/BV-04-C` | L2CAP enhanced modes for signalling and media, tester initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/ACP/SIG/FRA/BV-01-C` | fragmentation of large signalling messages, tester sends | none | none | not supported | needs signalling messages large enough to be fragmented; BlueZ does not send or answer such messages on request |
| `AVDTP/SNK/ACP/SIG/SEC/BI-01-C` | content-protection signalling, tester initiates | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SEC/BV-02-C` | content-protection signalling, tester initiates | none | none | not supported | content protection (SCMS-T) needs a content-protection exchange BluForge does not run; applies only if the DUT's ICS claims it |
| `AVDTP/SNK/ACP/SIG/SMG/BI-02-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-03-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-05-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-06-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-08-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-09-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-11-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-12-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-14-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-15-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-17-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-18-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-20-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-21-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-23-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-24-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-26-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-27-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-28-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-29-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-33-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-34-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-38-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BI-45-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-06-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream set-up started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-08-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream set-up started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-10-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream set-up started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-12-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | BlueZ never sends Get Configuration on request, so the tester cannot start this exchange |
| `AVDTP/SNK/ACP/SIG/SMG/BV-14-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | BlueZ cannot be asked to send Reconfigure on an open or suspended stream |
| `AVDTP/SNK/ACP/SIG/SMG/BV-16-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream set-up started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-18-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Start and suspend started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-20-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream release started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-22-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Start and suspend started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-24-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | BlueZ sends Abort only when its own procedure fails; it cannot be triggered on request |
| `AVDTP/SNK/ACP/SIG/SMG/BV-26-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | derived | partial | auto | Stream set-up started by the tester (covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/ACP/SIG/SMG/BV-34-C` | stream-management signalling: the tester sends, the IUT accepts or rejects | none | none | not supported | BlueZ cannot be asked to send Reconfigure on an open or suspended stream |
| `AVDTP/SNK/ACP/SIG/SYN/BV-01-C` | delay-report signalling, tester initiates | group | partial | auto | Delay reporting (checks the delay-reporting capability and the DUT's delay reports; not each step of the test) |
| `AVDTP/SNK/ACP/SIG/SYN/BV-03-C` | delay-report signalling, tester initiates | group | partial | auto | Delay reporting (checks the delay-reporting capability and the DUT's delay reports; not each step of the test) |
| `AVDTP/SNK/ACP/TRA/BTR/BI-01-C` | basic media transport (the Sink receives media packets) | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/TRA/BTR/BV-02-C` | basic media transport (the Sink receives media packets) | group | partial | auto | Media transport channel (checks the media channel opens and carries the tester's packets; not what the sink does with them) |
| `AVDTP/SNK/ACP/TRA/MUX/BI-01-C` | optional multiplexing transport service | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/TRA/MUX/BV-02-C` | optional multiplexing transport service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/MUX/BV-04-C` | optional multiplexing transport service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/MUX/BV-05-C` | optional multiplexing transport service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/MUX/BV-06-C` | optional multiplexing transport service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/REC/BI-01-C` | optional recovery service | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/TRA/REC/BV-01-C` | optional recovery service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/REC/BV-02-C` | optional recovery service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/REP/BI-02-C` | optional reporting service | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/TRA/REP/BV-01-C` | optional reporting service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/RHC/BI-01-C` | optional robust header compression service | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/ACP/TRA/RHC/BV-01-C` | optional robust header compression service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/ACP/TRA/RHC/BV-02-C` | optional robust header compression service | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `AVDTP/SNK/INT/L2C/BM/BV-02-C` | L2CAP basic mode for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/L2C/BM/BV-03-C` | L2CAP basic mode for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/L2C/BM/BV-05-C` | L2CAP basic mode for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/L2C/BM/BV-06-C` | L2CAP basic mode for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/L2C/EM/BV-01-C` | L2CAP enhanced modes for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/L2C/EM/BV-03-C` | L2CAP enhanced modes for signalling and media, IUT initiates | none | none | not supported | the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it |
| `AVDTP/SNK/INT/SIG/FRA/BV-02-C` | reassembly of large signalling messages, IUT sends | none | none | not supported | needs signalling messages large enough to be fragmented; BlueZ does not send or answer such messages on request |
| `AVDTP/SNK/INT/SIG/SEC/BV-01-C` | content-protection signalling, IUT initiates | none | none | not supported | content protection (SCMS-T) needs a content-protection exchange BluForge does not run; applies only if the DUT's ICS claims it |
| `AVDTP/SNK/INT/SIG/SMG/BI-01-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-04-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-07-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-10-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-13-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-16-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-22-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-30-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-32-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-36-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BI-43-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine) |
| `AVDTP/SNK/INT/SIG/SMG/BV-05-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send DISCOVER; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-07-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send GET_CAPABILITIES; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-09-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send SET_CONFIGURATION; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-11-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send GET_CONFIGURATION; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-13-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send RECONFIGURE; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-15-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send OPEN; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-19-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream release started by the DUT (passes only if the DUT chooses to send CLOSE; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-23-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream release started by the DUT (passes only if the DUT chooses to send ABORT; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-25-C` | stream-management signalling: the IUT sends, the tester answers | derived | partial | assisted | Stream set-up started by the DUT (passes only if the DUT chooses to send GET_ALL_CAPABILITIES; if it never does the verdict is INCONCLUSIVE; covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service interface, which the test suite calls informational and a finished earbud does not expose) |
| `AVDTP/SNK/INT/SIG/SMG/BV-28-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to answer Get (All) Capabilities with specific content; BlueZ answers with its own |
| `AVDTP/SNK/INT/SIG/SMG/BV-31-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to answer Get (All) Capabilities with specific content; BlueZ answers with its own |
| `AVDTP/SNK/INT/SIG/SMG/BV-33-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | BlueZ cannot be asked to send Reconfigure on an open or suspended stream |
| `AVDTP/SNK/INT/SIG/SMG/BV-35-C` | stream-management signalling: the IUT sends, the tester answers | none | none | not supported | needs the tester to answer Get (All) Capabilities with specific content; BlueZ answers with its own |
| `AVDTP/SNK/INT/SIG/SYN/BV-02-C` | delay-report signalling, IUT initiates | group | partial | auto | Delay reporting (checks the delay-reporting capability and the DUT's delay reports; not each step of the test) |
| `AVDTP/SNK/INT/SIG/SYN/BV-04-C` | delay-report signalling, IUT initiates | group | partial | auto | Delay reporting (checks the delay-reporting capability and the DUT's delay reports; not each step of the test) |
| `AVDTP/SNK/INT/TRA/REP/BV-02-C` | optional reporting service, IUT initiates | none | none | not supported | optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS claims it (most earbuds do not) |
| `IOPT/A2DP/SNK/SDPR/BV-01-I` | interoperability: the Sink's SDP record | group | partial | auto | A2DP Sink SDP record (checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the test is run with is defined in a separate SIG document and is not performed) |
| `IOPT/A2DP/SNK/CGSIT/SFC/BV-02-I` | interoperability: SDP future compatibility of the Sink | none | none | not supported | needs the tester to expose a custom SDP Source record (newer version, every feature bit set) for the DUT, acting as SDP client, to read; BluForge does not run an SDP server record like that yet |
