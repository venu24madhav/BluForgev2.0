# BluForge and the Bluetooth SIG PTS test cases

> **Correction, 6 Dec 2026 (after reading the SIG documents the user supplied: A2DP.TS.p23, AVDTP.TS.p23, ICS, and TCRL package 105p1).**
> 1. Sections 2 to 3 were built from Android's PTS-bot list, which still uses the old interoperability test IDs `A2DP/SNK/SET|SUS|REL|AS|CC/BV-nn-I`.
>    The current A2DP.TS.p23 and TCRL list these as **`-C` test cases** (for example `A2DP/SNK/SET/BV-01-C`); the `-I` forms are retired or absent.
>    The current official A2DP sink set is 62 active cases and the AVDTP sink set is 95 active (TCRL p50). The old IDs must not be used in customer material.
> 2. Section 1 and 5 said only PTS or a validated test system can produce qualification evidence. For the A2DP and AVDTP sink cases the TCRL lists
>    **"Member Defined"** as the test system and category B, and its action table says to proceed with a *member-defined test setup that meets the
>    test requirements in the Test Suites* (evidence rules: Appendix A of the Qualification Program Reference Document, which has not been read yet).
>    So a member's own tester may be acceptable for these cases. This is **unconfirmed** until the QPRD is read and the SIG confirms it.
> 3. The SIG documents themselves are proprietary and live in `../sigdocs/` (outside this repository). Do not commit or ship them.


Research note, 6 Dec 2026. It answers one question: when a BluForge unit (Intel BE200 + BlueZ) plays the phone and an earbud or
headset is the device under test (DUT), which official Bluetooth SIG test cases apply, which can BluForge run today, and what must
change before the product can honestly be sold as a test solution.

## 1. How the SIG's own testing works (and where BluForge fits)

| Term | Meaning |
|---|---|
| **TS** (Test Suite), for example `A2DP.TS` | The SIG document that defines every test case for one profile or protocol. It is SIG-proprietary and needs a member login. |
| **TCRL** (Test Case Reference List) | Says which test cases are active for each spec version and which test tool may run them. |
| **ICS** (Implementation Conformance Statement), entries `TSPC_*` | The yes/no feature list the vendor fills in. It decides which test cases apply to the DUT. |
| **IXIT** (`TSPX_*`) | DUT-specific parameters, such as its address, PIN and timeouts. |
| **PTS** (Profile Tuning Suite) | The SIG's Windows tester with its own USB dongle. It plays the *other* side of the link (the "Lower Tester") against the DUT, which the SIG calls the IUT. |
| Test case ID, for example `A2DP/SNK/SET/BV-01-I` | Profile / IUT role / group / **BV** (valid behaviour) or **BI** (invalid input; the tester sends bad data on purpose) - number - **C** (conformance, judged from protocol messages) or **I** (interoperability, judged partly by observation, for example "audio is heard"). |

For an earbud, the IUT roles are **A2DP Sink (SNK)**, **AVDTP SNK** (as acceptor and as initiator), **AVRCP CT** (the buds send
play/pause) plus **AVRCP TG** for the absolute-volume category, **HFP HF**, the **SDP server**, and the **GAP** pairing and security tests.
PTS plays the phone. **That is the same position BluForge is in.** The architecture is right: a test box that plays the
central/phone side against an earbud is exactly how the SIG tests earbuds.

What differs is the **purpose**:

* PTS (or a SIG-validated test system) produces **qualification evidence**. No other tool can stand in for it in Launch Studio.
* BluForge measures **behaviour and performance with a real-world stack**: throughput, link delay and jitter, underruns,
  reconnect behaviour, button events and call flows, all under 2.4 GHz interference. PTS does not measure any of that.

So the legitimate product is **"pre-qualification, interoperability and performance testing, traceable to SIG test case IDs"**,
not "PTS replacement" and not "Bluetooth qualification". Section 5 lists the concrete wording and licensing rules.

## 2. Source of the test case lists below

The SIG's TS PDFs could not be downloaded here (files.bluetooth.com is behind a Cloudflare block and needs a member login). The
lists below come from the **Android Bluetooth project's PTS-bot configuration**
(`packages/modules/Bluetooth/android/pandora/server/configs/pts_bot_tests_config.json`, main branch, fetched 6 Dec 2026). Google
runs these test cases against Android with PTS in CI, so the IDs match current PTS releases. Two caveats:

1. It is the subset that **Android's ICS** selects. A DUT with other features (AAC, LDAC/vendor codecs, AVRCP browsing, HFP
   super-wideband) selects test cases that are not listed here. The authoritative full list is the current TS and TCRL, which you
   can download with a SIG member account. Use those before you print any test case ID in customer-facing material.
2. The group meanings in the tables are inferred from the IDs and the profile specs, not copied from the TS text.

Older reference: BlueZ's PTS result sheets (`android/pts-a2dp.txt`, `pts-avdtp.txt`, ..., BlueZ 5.50, PTS 6.1, 2015) list the
same groups with older numbering.

## 3. Test cases that apply when an earbud or headset is the DUT

Status key: **Have** = BluForge already does the equivalent behaviour; **Partial** = it does the procedure but cannot set the
inputs or check the result the way the test case requires; **Gap** = not possible with the current design.

### 3.1 A2DP Sink (35 test cases in the Android set)

| Group | Test cases | What it exercises | BluForge today |
|---|---|---|---|
| SDP | `SDP/BV-02-I` | DUT advertises an A2DP Sink service record | **Have**: `interrogate` reads SDP |
| SET | `SET/BV-01..06-I` | Stream establishment, initiated by either side; connect again after loss | **Have** (tester-initiated), **Partial** (DUT-initiated, out-of-range cases) |
| SUS | `SUS/BV-01..02-I` | Suspend and resume streaming | **Partial**: happens implicitly when the stream stops, but is not a scripted step with its own verdict |
| REL | `REL/BV-01..02-I` | Stream release from each side | **Partial**: `disconnect`/`cycle` releases, without checking the AVDTP CLOSE exchange |
| CC | `CC/BV-01,02,05..08-I` | Codec configuration: each SBC sampling rate, channel mode, block length, subbands, allocation and bitpool the DUT claims | **Gap**: PulseAudio/PipeWire chooses the configuration; BluForge cannot force each one |
| AS | `AS/BV-01,03,04-I` | Audio streaming works (heard) with the chosen configuration | **Have**, and measured far more deeply (throughput, delay, jitter, underruns) |
| SYN | `SYN/BV-01-C` | Delay Reporting: the sink reports its delay | **Partial**: the transport `Delay` value is read, but not checked against the AVDTP DELAYREPORT signal |
| AVP | `AVP/BI-01..03,06..08,10..16,20-C` | The DUT rejects invalid codec parameters with the right error code | **Gap**: needs our own AVDTP signalling (section 4) |

### 3.2 AVDTP, SNK role (45)

* **Acceptor** (the tester initiates and the DUT answers): `ACP/SIG/SMG/BV-06,08,10,12,14,16,18,20,22,24,26,34-C`,
  `ACP/SIG/SMG/BI-05,08,11,14,17,20,23,26,33,38-C`, `ACP/SIG/SMG/ESR05/BV-14-C`, `ACP/SIG/SYN/BV-01,03-C`,
  `ACP/TRA/BTR/BV-02-C`, `ACP/TRA/BTR/BI-01-C`
* **Initiator** (the DUT initiates): `INT/SIG/SMG/BV-05,07,09,11,13,15,19,23,25,28,31,33-C`, `INT/SIG/SMG/BI-30,35,36-C`,
  `INT/SIG/SMG/ESR05/BV-13-C`, `INT/SIG/SYN/BV-02,04-C`

SIG/SMG covers each signalling command: DISCOVER, GET_CAPABILITIES, GET_ALL_CAPABILITIES, SET_CONFIGURATION, GET_CONFIGURATION,
RECONFIGURE, OPEN, START, SUSPEND, CLOSE, ABORT and DELAYREPORT. The BI cases send bad SEIDs, wrong states and malformed
capabilities. TRA/BTR covers the media transport packets.
**BluForge today: Gap.** BlueZ runs AVDTP internally, so BluForge cannot send chosen or invalid signals. It can only *observe*
the valid exchange in `btmon`. The observe-only BV cases could become **Partial** by parsing the btmon capture.

### 3.3 AVRCP and AVCTP

The earbud is usually the **Controller** (its buttons send play/pause) and, for absolute volume, the **Target** of
SetAbsoluteVolume. The full TG list (media browsing, player selection, now-playing, settings) applies to phones, not buds.

| Group | Test cases | Applies to earbuds? | BluForge today |
|---|---|---|---|
| CT CRC / CEC | `AVRCP/CT/CRC/BV-01,02-I`, `CT/CEC/BV-01,02-I` | Yes: control channel set-up and release | **Have** (implicit in connect) |
| CT PTT / PTH | `AVRCP/CT/PTT/BV-01-I`, `CT/PTH/BV-01-C` | Yes: pass-through keys (play, pause, next, previous, volume) | **Have**: `avrcp-watch` captures every key the DUT sends |
| TG volume (VLH; RegisterNotification VOLUME_CHANGED) | VLH and NFY groups in the TS (not in Android's TG list) | Yes, if the DUT supports absolute volume | **Partial**: `avrcp-volume` proves the command path only; it cannot confirm that the DUT applied the level (the code says so) |
| TG CA / MCN / MDI / MPS / PAS / NFY (other events) | `AVRCP/TG/...` (82 cases) | Rarely (phone and car-kit features) | Out of scope for earbuds |
| AVCTP CT / TG | `AVCTP/CT/CCM,FRA,NFR/...`, `AVCTP/TG/...` (17) | Transport-level framing | **Gap** (needs raw AVCTP on PSM 0x17) |

### 3.4 HFP Hands-Free (73)

`HFP/HF/` groups: SLC (service-level connection), ACS/ACR (audio connection set-up and release), ACC (codec connection, CVSD
and mSBC), ICA/ICR (incoming call accept and reject), OCN/OCM/OCL (outgoing call by number, memory and last-number redial),
ATA/ATH (answer and hang up), TWC (three-way calling), ECS/ECC (enhanced call status and control), CLI (caller ID), VRA/VRD
(voice recognition), NUM, ENO (noise reduction off), RSV (volume sync), WBS (wideband speech), TDC, OOR (out of range), SDP.

**BluForge today:** `hfp_ag.py` is a real AG state machine that BluForge controls fully over RFCOMM. **Have**: SLC, codec
negotiation, incoming call/answer/hang-up, caller ID, volume sync. **Gap**: three-way calling, voice recognition, enhanced call
control, ENO. Because BluForge owns this AG, HFP is the profile where it can follow PTS test procedures most closely, including
the BI cases (send a malformed or unexpected AT command and check the reply).

### 3.5 SDP server (34), GAP (bonding, security, connection), L2CAP, RFCOMM

`SDP/SR/SS,SA,SSA,BRW/...` are pure request/response tests against the DUT's SDP server. **Partial today** (`sdptool` browse).
They are cheap to implement fully with our own SDP requests on a raw L2CAP socket (PSM 1), including the BI cases (bad
continuation state, bad handles).
GAP/SEC/SEM (77) and the L2CAP and RFCOMM tests need control of pairing modes, encryption and link timing below what BlueZ
exposes. **Out of scope**: these belong to the chip and stack vendors' qualification, not to an earbud functional test.

## 4. What the prototype must change to follow PTS procedures

1. **A dedicated "tester" adapter mode.** On the radio under test, turn off BlueZ's `a2dp`/`avrcp` plugins (or claim the PSMs
   before BlueZ does), so BluForge can run its **own AVDTP signalling on L2CAP PSM 0x19** and its own AVCTP on 0x17. This is the
   single change that unlocks the CC, AVP-BI and AVDTP groups (about 80 test cases) and lets BluForge pick each SBC/AAC
   configuration itself. Media packets are then encoded by BluForge (libsbc via ctypes, or pre-encoded frames). This replaces the
   PulseAudio path, which also removes the PulseAudio traps already noted in `QA_REPORT.md`. Keep the current BlueZ+PulseAudio
   path as a separate **"real-world stack"** mode: it is what customers' phones actually do.
2. **ICS-driven test selection.** Read the DUT's SDP records (A2DP SupportedFeatures and codec capabilities from
   GET_CAPABILITIES, the AVRCP version and features, the HFP features in `+BRSF`) and choose the applicable test cases
   automatically, the way PTS applies `TSPC_*`. Let the user override with an ICS file.
3. **One verdict model.** PASS / FAIL / INCONC / N/A per test case, as PTS reports them. Every result records the test case ID it
   traces to, the TS revision, BluForge's role, the verdict rule, and whether the case was **conformance-style** (judged from
   decoded packets) or **observation-style** (needs a human or an audio-loopback check, for example "was audio heard").
4. **Evidence per test case.** A btsnoop capture of the run (BluForge already uses btmon) attached to the report, so a customer
   or the SIG test house can see exactly what was sent and received.
5. **Close the "observation" gaps with measurement.** Use audio loopback (a reference microphone or the second radio as a
   receiver) to turn the "-I" checks (audio heard, volume really changed) into measured verdicts. This is where BluForge can do
   better than PTS.
6. **Prove the tester itself.** Before selling, run PTS in the **SRC / AG / CT** roles with BluForge as the IUT. Then BluForge's own
   source, AG and controller behaviour is shown to be conformant, and a DUT failure cannot be blamed on the tester. Publish that
   result in the datasheet.

## 5. Rules for selling it legitimately

* Do **not** say "PTS", "qualification", "certified" or "SIG-approved" about BluForge results. Say "pre-qualification /
  interoperability / performance tests, **traceable to** Bluetooth SIG test case IDs". Report a case as *aligned with* a test
  case ID, never as *equivalent to* it.
* Do **not** copy TS text (procedures, expected outcomes) into the product, docs or reports. The TS documents are SIG-proprietary.
  Test case IDs as references, with our own wording of the procedure, are the usual industry practice.
* Using the **Bluetooth® word mark** in marketing requires SIG membership and following the SIG brand guide. Check that the
  company (Candela) holds a membership; Adopter level is free.
* The **BE200 controller** is a qualified Intel component, and BlueZ is used as the host. The tester does not need its own Bluetooth
  qualification to be sold as test equipment, but any part of it **shipped as a Bluetooth product** does. Confirm with the SIG
  whether a test instrument that ships a BE200 card must be listed.
* Licences: BlueZ is GPLv2 (we call it over D-Bus, which is fine). If libsbc is linked for step 4.1, it is LGPL: link it
  dynamically.

## 6. Suggested order of work

1. Mapping and reports: add the test case ID, verdict model and btsnoop evidence (section 4, items 3 and 4) to the tests that already
   exist. Small and immediately sellable.
2. SDP-server and HFP-HF suites on BluForge's own code paths (the AG already exists). These are the most PTS-like quickly.
3. Tester-adapter mode with BluForge's own AVDTP, then the A2DP CC/AVP and AVDTP suites.
4. Self-validation against PTS (section 4, item 6), then the datasheet wording.

## Sources

* Android PTS-bot test configuration: <https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/android/pandora/server/configs/pts_bot_tests_config.json>
* BlueZ PTS result sheets (2015): <https://coral.googlesource.com/bluez-imx/+/refs/tags/5.50/android/>
* SIG test suites (member download): A2DP.TS <https://files.bluetooth.com/download/a2dp-ts-p20-pdf>, AVRCP.TS <https://files.bluetooth.com/download/avrcp-ts-p21-pdf>, AVDTP.TS <https://files.bluetooth.com/download/avdtp-ts-p21-pdf>
* Example of an earbud/speaker vendor running `A2DP/SNK/REL/BV-01-I` in PTS: <https://e2e.ti.com/support/wireless-connectivity/bluetooth-group/bluetooth/f/bluetooth-forum/906954/cc2564moda-bluetooth-listing-test-a2dp-snk-rel-bv-01-i>
