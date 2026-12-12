#!/usr/bin/env python3
"""
conf_catalog.py - the test-case catalogue behind BluForge's A2DP Sink / AVDTP conformance runner.

What this file is
-----------------
In a Bluetooth SIG qualification test of a headset, a tester plays the phone (the "Lower Tester") and the headset is the
Implementation Under Test (IUT). A BluForge unit stands in exactly the same place: it is the A2DP Source and AVDTP peer, and the
earbud or speaker is the IUT. So the SIG test cases that apply are the SINK-side ones:

    A2DP/SNK/...        Advanced Audio Distribution Profile, IUT = Sink        (test suite A2DP.TS)
    AVDTP/SNK/ACP/...   AVDTP signalling, IUT = Sink, IUT accepts             (test suite AVDTP.TS)
    AVDTP/SNK/INT/...   AVDTP signalling, IUT = Sink, IUT initiates           (test suite AVDTP.TS)
    IOPT/A2DP/SNK/...   Interoperability checks, IUT = Sink                   (IOPT.TCRL)

Where the list comes from
-------------------------
Rebuilt on 2026-12-06 from the SIG documents themselves: the Test Case Reference List package 105p1 (Traditional.TCRL.p50 and
IOPT.TCRL.p14), cross-checked against A2DP.TS.p23 and AVDTP.TS.p23. The catalogue lists every case the TCRL marks active for the
Sink role (157 + 2 IOPT). Earlier versions used identifiers from public third-party lists; the interoperability forms
(A2DP/SNK/SET|SUS|REL|AS|CC/BV-nn-I) are not current and are gone. Only identifiers are kept here: the SIG's titles and
procedures are SIG text, and conf_ts_import.py loads titles from the user's own copy of the test suites for local display.

What BluForge does and does not claim
-------------------------------------
BluForge runs ITS OWN test procedures (PROCEDURES below, written by us) and reports which SIG test cases each procedure exercises.
It is a pre-compliance / interoperability tool: a BluForge result is not a qualification result and is not a Bluetooth SIG
validated test-system result. Whether a member's own tester may be used for a given case is stated by the TCRL ("Member Defined"
for these cases) and the Qualification Program Reference Document; that has to be confirmed with the SIG before anything is claimed.

Two fields say how far each case is covered
-------------------------------------------
`mapping`  - how the link between the SIG ID and our procedure was established:
    exact    the test's own procedure and expected outcome were read in the test suite and match what the procedures do
    derived  the test's title and role were checked against the AVDTP signal the procedure exercises
    group    only the test group was matched
    none     no BluForge procedure covers this ID (`reason` says why)
`coverage` - how much of the test BluForge actually performs:
    full     the procedure is performed and its expected outcome judged, as far as it is observable from the air
    partial  part of it only (`note` says which part); a PASS here is not a PASS of the whole test case
    none     not covered
"""
import json
import re

CATALOG_VERSION = "2026.12-2"

ID_RE = re.compile(r"^[A-Z0-9]+(/[A-Z0-9]+)+/B[VI]-\d{2}-[CI]$")

DISCLAIMER = ("BluForge is a pre-compliance and interoperability test tool. It is not a Bluetooth SIG Validated Test "
              "System and its results are not Bluetooth qualification results. Test-case identifiers refer to the "
              "public Bluetooth SIG test suites; the test procedures, verdict rules and wording are BluForge's own. "
              "Bluetooth® is a registered trademark of Bluetooth SIG, Inc.")

# Test-suite revisions that were current when this catalogue was made (titles/IDs may move between revisions).
TEST_SUITES = {
    "A2DP": {"title": "Advanced Audio Distribution Profile", "ts": "A2DP.TS", "rev_seen": "A2DP.TS.p23 (2025-11-04)",
             "ics": "A2DP.ICS.p19", "tcrl": "Traditional.TCRL.p50"},
    "AVDTP": {"title": "Audio/Video Distribution Transport Protocol", "ts": "AVDTP.TS", "rev_seen": "AVDTP.TS.p23 (2025-07-08)",
              "ics": "AVDTP.ICS.p14", "tcrl": "Traditional.TCRL.p50"},
    "IOPT": {"title": "Interoperable Product Testing", "ts": "IOPT.TCRL", "rev_seen": "IOPT.TCRL.p14", "ics": None,
             "tcrl": "IOPT.TCRL.p14"},
}
TCRL_PACKAGE = "pkg105p1 (Nov 2026)"

# Our own one-line description of each test group (the SIG's own scope text is in the test suite).
GROUPS = {
    "A2DP/SNK/SGSIT": "SDP service record and attributes of the Sink (generic SDP integrated tests)",
    "A2DP/SNK/CGSIT/SFC": "SDP future compatibility: the Sink as an SDP client reading a newer Source record",
    "A2DP/SNK/SET": "audio stream establishment, start and restart",
    "A2DP/SNK/SUS": "audio stream suspend",
    "A2DP/SNK/REL": "audio stream release",
    "A2DP/SNK/AS": "audio streaming: SBC, and the optional codecs",
    "A2DP/SNK/CC": "SBC configurations the Sink must accept",
    "A2DP/SNK/SC": "SBC decoder conformance (audio output of the Sink)",
    "A2DP/SNK/SYN": "delay reporting and audio/video synchronisation",
    "A2DP/SNK/AVP": "AVDTP robustness: tester proposes invalid or unsupported codec settings",
    "AVDTP/SNK/ACP/SIG/SMG": "stream-management signalling: the tester sends, the IUT accepts or rejects",
    "AVDTP/SNK/INT/SIG/SMG": "stream-management signalling: the IUT sends, the tester answers",
    "AVDTP/SNK/ACP/SIG/SYN": "delay-report signalling, tester initiates",
    "AVDTP/SNK/INT/SIG/SYN": "delay-report signalling, IUT initiates",
    "AVDTP/SNK/ACP/SIG/FRA": "fragmentation of large signalling messages, tester sends",
    "AVDTP/SNK/INT/SIG/FRA": "reassembly of large signalling messages, IUT sends",
    "AVDTP/SNK/ACP/SIG/SEC": "content-protection signalling, tester initiates",
    "AVDTP/SNK/INT/SIG/SEC": "content-protection signalling, IUT initiates",
    "AVDTP/SNK/ACP/L2C/BM": "L2CAP basic mode for signalling and media, tester initiates",
    "AVDTP/SNK/INT/L2C/BM": "L2CAP basic mode for signalling and media, IUT initiates",
    "AVDTP/SNK/ACP/L2C/EM": "L2CAP enhanced modes for signalling and media, tester initiates",
    "AVDTP/SNK/INT/L2C/EM": "L2CAP enhanced modes for signalling and media, IUT initiates",
    "AVDTP/SNK/ACP/TRA/BTR": "basic media transport (the Sink receives media packets)",
    "AVDTP/SNK/ACP/TRA/MUX": "optional multiplexing transport service",
    "AVDTP/SNK/ACP/TRA/REC": "optional recovery service",
    "AVDTP/SNK/ACP/TRA/REP": "optional reporting service",
    "AVDTP/SNK/INT/TRA/REP": "optional reporting service, IUT initiates",
    "AVDTP/SNK/ACP/TRA/RHC": "optional robust header compression service",
    "IOPT/A2DP/SNK/SDPR": "interoperability: the Sink's SDP record",
    "IOPT/A2DP/SNK/CGSIT/SFC": "interoperability: SDP future compatibility of the Sink",
}

# ------------------------------------------------------------------------------------------------ our procedures
# automation: auto      - runs without a person
#             assisted  - needs the operator to do something to the DUT or to confirm what they heard
PROCEDURES = {
    "sdp_record": {
        "title": "A2DP Sink SDP record",
        "automation": "auto",
        "summary": "Reads the DUT's SDP records and checks that an A2DP Sink record exists with the Audio Sink service "
                   "class, an L2CAP protocol descriptor on PSM 25 (AVDTP) with an AVDTP version, and an Advanced Audio "
                   "Distribution profile descriptor with a version. Optional attributes (service name, supported "
                   "features) are reported."},
    "avdtp_tester_setup": {
        "title": "Stream set-up started by the tester",
        "automation": "auto",
        "summary": "With the DUT disconnected, the tester connects A2DP. From the HCI trace it checks that the DUT "
                   "answered each AVDTP command the tester sent (Discover, Get (All) Capabilities, Set Configuration, "
                   "Open) with an accept, listed at least one audio Sink endpoint, and that a media transport appeared."},
    "avdtp_tester_start_suspend": {
        "title": "Start and suspend started by the tester",
        "automation": "auto",
        "summary": "Starts audio (AVDTP Start), checks the DUT accepts and media packets flow, stops audio and waits "
                   "for AVDTP Suspend to be accepted, then starts again to prove the stream resumes."},
    "avdtp_tester_release": {
        "title": "Stream release started by the tester",
        "automation": "auto",
        "summary": "Disconnects the A2DP profile from the tester and checks the DUT accepts AVDTP Close and that the "
                   "media transport is removed."},
    "dut_initiated_setup": {
        "title": "Stream set-up started by the DUT",
        "automation": "assisted",
        "summary": "With the link down, the operator makes the DUT connect (for example takes the earbuds out of the "
                   "case). Records which AVDTP commands the DUT sends and checks each one the tester accepted led to a "
                   "working media transport."},
    "dut_initiated_release": {
        "title": "Stream release started by the DUT",
        "automation": "assisted",
        "summary": "The operator makes the DUT disconnect (for example puts the earbuds in the case). Checks the DUT "
                   "closes the stream or the link and that the tester's transport is removed cleanly."},
    "sbc_capabilities": {
        "title": "SBC capabilities of the Sink endpoint",
        "automation": "auto",
        "extra": True,                    # an additional BluForge check: no SIG test case is judged by it
        "extra_note": "Not tied to a SIG test case. The SIG's SBC configuration cases (A2DP/SNK/CC) need each setting configured "
                      "and streamed, which BluForge cannot do yet; this check shows which settings the DUT offers.",
        "summary": "Decodes the SBC capabilities the DUT reports for its Sink endpoint and checks every setting the "
                   "A2DP specification makes mandatory for a Sink (44.1 and 48 kHz; mono, dual-channel, stereo and "
                   "joint-stereo; block lengths 4/8/12/16; 4 and 8 subbands; SNR and Loudness allocation; a bitpool "
                   "range inside 2-250)."},
    "negotiated_config": {
        "title": "Negotiated codec configuration",
        "automation": "auto",
        "summary": "Checks the configuration actually in use selects exactly one value per SBC field, lies within the "
                   "DUT's own capabilities, and is the configuration the transport reports."},
    "audio_listening": {
        "title": "Audio output check by ear",
        "automation": "assisted",
        "summary": "Plays a tone in the left channel, then the right, then both, and asks the operator what they "
                   "heard. Confirms the DUT renders the stream on the right channels without drop-outs."},
    "delay_reporting": {
        "title": "Delay reporting",
        "automation": "auto",
        "summary": "If the DUT offers the Delay Reporting capability, checks it is configured and that the DUT sends "
                   "AVDTP Delay Report commands the tester accepts. Not applicable if the DUT does not offer it."},
    "media_transport": {
        "title": "Media transport channel",
        "automation": "auto",
        "summary": "Checks a separate L2CAP media channel is opened after the signalling channel, carries the tester's "
                   "media packets while streaming, and is not dropped by the DUT."},
}

# Official sink-side test cases: every ACTIVE A2DP/SNK and AVDTP/SNK case of Traditional.TCRL.p50 (TCRL package 105p1,
# Nov 2026), all of which are in A2DP.TS.p23 / AVDTP.TS.p23. Identifiers only: titles are SIG text and stay out of the product
# (conf_ts_import.py loads them from the user's own copy of the test suites).
_OFFICIAL = {
    "A2DP/SNK/AS": ["BI-01-C", "BV-01-C", "BV-03-C", "BV-04-C", "BV-05-C", "BV-06-C", "BV-07-C", "BV-08-C", "BV-09-C",
        "BV-10-C", "BV-11-C", "BV-12-C", "BV-13-C", "BV-14-C", "BV-15-C", "BV-16-C"],
    "A2DP/SNK/AVP": ["BI-01-C", "BI-02-C", "BI-03-C", "BI-04-C", "BI-06-C", "BI-07-C", "BI-08-C", "BI-09-C",
        "BI-10-C", "BI-11-C", "BI-12-C", "BI-13-C", "BI-14-C", "BI-15-C", "BI-16-C", "BI-20-C"],
    "A2DP/SNK/CC": ["BV-01-C", "BV-02-C", "BV-03-C", "BV-04-C", "BV-05-C", "BV-06-C", "BV-07-C", "BV-08-C"],
    "A2DP/SNK/CGSIT/SFC": ["BV-02-C"],
    "A2DP/SNK/REL": ["BV-01-C", "BV-02-C"],
    "A2DP/SNK/SC": ["BV-01-C"],
    "A2DP/SNK/SET": ["BV-01-C", "BV-02-C", "BV-03-C", "BV-04-C", "BV-05-C", "BV-06-C"],
    "A2DP/SNK/SGSIT/ATTR": ["BV-01-C", "BV-02-C", "BV-03-C", "BV-04-C", "BV-05-C"],
    "A2DP/SNK/SGSIT/OFFS": ["BV-03-C", "BV-04-C"],
    "A2DP/SNK/SGSIT/SERR": ["BV-01-C"],
    "A2DP/SNK/SUS": ["BV-01-C", "BV-02-C"],
    "A2DP/SNK/SYN": ["BV-01-C", "BV-02-C"],
    "AVDTP/SNK/ACP/L2C/BM": ["BV-01-C", "BV-04-C"],
    "AVDTP/SNK/ACP/L2C/EM": ["BV-02-C", "BV-04-C"],
    "AVDTP/SNK/ACP/SIG/FRA": ["BV-01-C"],
    "AVDTP/SNK/ACP/SIG/SEC": ["BI-01-C", "BV-02-C"],
    "AVDTP/SNK/ACP/SIG/SMG": ["BI-02-C", "BI-03-C", "BI-05-C", "BI-06-C", "BI-08-C", "BI-09-C", "BI-11-C", "BI-12-C",
        "BI-14-C", "BI-15-C", "BI-17-C", "BI-18-C", "BI-20-C", "BI-21-C", "BI-23-C", "BI-24-C", "BI-26-C", "BI-27-C",
        "BI-28-C", "BI-29-C", "BI-33-C", "BI-34-C", "BI-38-C", "BI-45-C", "BV-06-C", "BV-08-C", "BV-10-C", "BV-12-C",
        "BV-14-C", "BV-16-C", "BV-18-C", "BV-20-C", "BV-22-C", "BV-24-C", "BV-26-C", "BV-34-C"],
    "AVDTP/SNK/ACP/SIG/SYN": ["BV-01-C", "BV-03-C"],
    "AVDTP/SNK/ACP/TRA/BTR": ["BI-01-C", "BV-02-C"],
    "AVDTP/SNK/ACP/TRA/MUX": ["BI-01-C", "BV-02-C", "BV-04-C", "BV-05-C", "BV-06-C"],
    "AVDTP/SNK/ACP/TRA/REC": ["BI-01-C", "BV-01-C", "BV-02-C"],
    "AVDTP/SNK/ACP/TRA/REP": ["BI-02-C", "BV-01-C"],
    "AVDTP/SNK/ACP/TRA/RHC": ["BI-01-C", "BV-01-C", "BV-02-C"],
    "AVDTP/SNK/INT/L2C/BM": ["BV-02-C", "BV-03-C", "BV-05-C", "BV-06-C"],
    "AVDTP/SNK/INT/L2C/EM": ["BV-01-C", "BV-03-C"],
    "AVDTP/SNK/INT/SIG/FRA": ["BV-02-C"],
    "AVDTP/SNK/INT/SIG/SEC": ["BV-01-C"],
    "AVDTP/SNK/INT/SIG/SMG": ["BI-01-C", "BI-04-C", "BI-07-C", "BI-10-C", "BI-13-C", "BI-16-C", "BI-22-C", "BI-30-C",
        "BI-32-C", "BI-36-C", "BI-43-C", "BV-05-C", "BV-07-C", "BV-09-C", "BV-11-C", "BV-13-C", "BV-15-C", "BV-19-C",
        "BV-23-C", "BV-25-C", "BV-28-C", "BV-31-C", "BV-33-C", "BV-35-C"],
    "AVDTP/SNK/INT/SIG/SYN": ["BV-02-C", "BV-04-C"],
    "AVDTP/SNK/INT/TRA/REP": ["BV-02-C"],
}

# Interoperability (IOPT) cases for the Sink role, from IOPT.TCRL.p14.
_IOPT_IDS = ("IOPT/A2DP/SNK/SDPR/BV-01-I", "IOPT/A2DP/SNK/CGSIT/SFC/BV-02-I")

_NO_BI = ("needs the tester to send invalid or out-of-sequence signalling, or to reject the IUT's commands; BluForge "
          "drives AVDTP through BlueZ, which only sends valid signalling (planned: BluForge's own AVDTP engine)")
_NO_GETCONF = "BlueZ never sends Get Configuration on request, so the tester cannot start this exchange"
_NO_RECONF = "BlueZ cannot be asked to send Reconfigure on an open or suspended stream"
_NO_ABORT = "BlueZ sends Abort only when its own procedure fails; it cannot be triggered on request"
_NO_L2C = "the L2CAP mode of the signalling and media channels is chosen by the host stack; the tester cannot force it"
_NO_OPT = ("optional AVDTP service that BlueZ does not offer, so the tester cannot set it up; applies only if the DUT's ICS "
           "claims it (most earbuds do not)")
_NO_SIGSEC = ("content protection (SCMS-T) needs a content-protection exchange BluForge does not run; applies only if the "
              "DUT's ICS claims it")
_NO_FRA = "needs signalling messages large enough to be fragmented; BlueZ does not send or answer such messages on request"
_NO_RFD = "needs the tester to answer Get (All) Capabilities with specific content; BlueZ answers with its own"
_NO_CODEC = ("needs the exact optional-codec setting streamed (AAC, HE-AAC, USAC ...); BluForge streams through BlueZ and "
             "cannot choose it; applies only if the DUT's ICS claims that codec")
_NO_SBCCFG = ("needs the tester to configure and stream exactly this SBC setting; BlueZ chooses the setting. The SBC "
              "capabilities procedure shows which settings the DUT offers, which is evidence for applicability only")
_NO_SFC = ("needs the tester to expose a custom SDP Source record (newer version, every feature bit set) for the DUT, "
           "acting as SDP client, to read; BluForge does not run an SDP server record like that yet")
_NO_SC = ("needs the SIG's SBC test bitstreams streamed and the DUT's decoded audio captured and compared; BluForge "
          "cannot capture the DUT's audio output")
_UT_NOTE = ("covers what happens over the air; the test's expected outcome is written in terms of the IUT's AVDTP service "
            "interface, which the test suite calls informational and a finished earbud does not expose")
_SDP_NOTE = ("checks the attribute values this test names in the Sink's SDP record; the generic SDP request procedure the "
             "test is run with is defined in a separate SIG document and is not performed")

# A2DP test cases that have their own entry (SIG ID suffix after "A2DP/SNK/"): (procedures, mapping, coverage, extra)
_A2DP_SPECIFIC = {
    "SET/BV-01-C": (["avdtp_tester_setup", "avdtp_tester_start_suspend"], "exact", "full", {}),
    "SET/BV-02-C": (["dut_initiated_setup"], "exact", "full", {}),
    "SET/BV-03-C": (["avdtp_tester_start_suspend"], "exact", "full", {}),
    "SET/BV-04-C": (["dut_initiated_setup"], "exact", "full",
                    {"note": "passes only if the DUT starts the stream itself; if it never does the verdict is INCONCLUSIVE"}),
    "SET/BV-05-C": (["avdtp_tester_start_suspend"], "exact", "full",
                    {"note": "the restart is the resume step after the suspend in the start/suspend procedure"}),
    "SET/BV-06-C": ([], "none", "none", {"reason": "needs the DUT to restart a suspended stream by itself (operator action); "
                                                   "no BluForge procedure does that yet"}),
    "SUS/BV-01-C": (["avdtp_tester_start_suspend"], "exact", "full", {}),
    "SUS/BV-02-C": ([], "none", "none", {"reason": "needs the DUT to suspend the stream by itself (operator pauses playback "
                                                   "on the DUT); no BluForge procedure does that yet"}),
    "REL/BV-01-C": (["avdtp_tester_release"], "exact", "full", {}),
    "REL/BV-02-C": (["dut_initiated_release"], "exact", "full", {}),
    "AS/BV-01-C": (["avdtp_tester_start_suspend", "negotiated_config", "audio_listening"], "exact", "partial",
                   {"note": "the test also requires the DUT's audio output to meet the SBC criteria of the test suite, which "
                            "needs that output captured; BluForge checks the SBC stream is accepted and an operator hears it"}),
    "SYN/BV-01-C": (["delay_reporting"], "exact", "partial",
                    {"note": "records the delay the DUT reports; the test repeats three stream cycles and compares with a "
                             "manufacturer-defined range, which BluForge does not apply yet"}),
    "SYN/BV-02-C": ([], "none", "none", {"reason": "synchronised audio and video playback needs the SIG test video and an observer"}),
    "SC/BV-01-C": ([], "none", "none", {"reason": _NO_SC}),
    "CGSIT/SFC/BV-02-C": ([], "none", "none", {"reason": _NO_SFC}),
}
_SDP_TESTS = {"SGSIT/SERR/BV-01-C", "SGSIT/ATTR/BV-01-C", "SGSIT/ATTR/BV-02-C", "SGSIT/ATTR/BV-03-C", "SGSIT/ATTR/BV-04-C",
              "SGSIT/ATTR/BV-05-C", "SGSIT/OFFS/BV-03-C", "SGSIT/OFFS/BV-04-C"}

# AVDTP stream-management signal for each valid-behaviour number (checked against the titles in AVDTP.TS.p23 / TCRL p50)
_ACP_SIGNAL = {6: "DISCOVER", 8: "GET_CAPABILITIES", 10: "SET_CONFIGURATION", 12: "GET_CONFIGURATION", 14: "RECONFIGURE",
               16: "OPEN", 18: "START", 20: "CLOSE", 22: "SUSPEND", 24: "ABORT", 26: "GET_ALL_CAPABILITIES", 34: "RECONFIGURE"}
_INT_SIGNAL = {5: "DISCOVER", 7: "GET_CAPABILITIES", 9: "SET_CONFIGURATION", 11: "GET_CONFIGURATION", 13: "RECONFIGURE",
               15: "OPEN", 19: "CLOSE", 23: "ABORT", 25: "GET_ALL_CAPABILITIES", 33: "RECONFIGURE"}
_ACP_PROC = {"DISCOVER": "avdtp_tester_setup", "GET_CAPABILITIES": "avdtp_tester_setup",
             "GET_ALL_CAPABILITIES": "avdtp_tester_setup", "SET_CONFIGURATION": "avdtp_tester_setup",
             "OPEN": "avdtp_tester_setup", "START": "avdtp_tester_start_suspend",
             "SUSPEND": "avdtp_tester_start_suspend", "CLOSE": "avdtp_tester_release"}
_ACP_NONE = {"GET_CONFIGURATION": _NO_GETCONF, "RECONFIGURE": _NO_RECONF, "ABORT": _NO_ABORT}
_INT_PROC = {"DISCOVER": "dut_initiated_setup", "GET_CAPABILITIES": "dut_initiated_setup",
             "GET_ALL_CAPABILITIES": "dut_initiated_setup", "SET_CONFIGURATION": "dut_initiated_setup",
             "OPEN": "dut_initiated_setup", "CLOSE": "dut_initiated_release",
             "GET_CONFIGURATION": "dut_initiated_setup", "RECONFIGURE": "dut_initiated_setup",
             "ABORT": "dut_initiated_release"}
_INT_NONE = {28: _NO_RFD, 31: _NO_RFD, 35: _NO_RFD}


def _classify(tid):
    """(procedures, mapping, coverage, extra) for one official sink-side SIG test case.

    mapping  exact   - the test's own procedure in the test suite was read and matches what the procedures do
             derived - the test's title and role were checked against the signal the procedure exercises
             group   - only the test group was matched
             none    - no BluForge procedure
    coverage full    - BluForge performs the test's procedure and judges its expected outcome (as far as that is observable)
             partial - BluForge performs only part of it (extra['note'] says which)
             none    - not covered (extra['reason'] says why)"""
    leaf = tid.rsplit("/", 1)[1]
    bi = leaf.startswith("BI-")
    if tid.startswith("A2DP/SNK/"):
        rest = tid[len("A2DP/SNK/"):]
        if rest.startswith("AVP/") or bi:
            return [], "none", "none", {"reason": _NO_BI}
        if rest in _A2DP_SPECIFIC:
            return _A2DP_SPECIFIC[rest]
        if rest in _SDP_TESTS:
            note = _SDP_NOTE
            if rest in ("SGSIT/ATTR/BV-02-C", "SGSIT/ATTR/BV-03-C", "SGSIT/ATTR/BV-04-C"):
                note += "; exactly one of the A2DP 1.2 / 1.3 / 1.4 cases applies, the one for the version the DUT claims"
            return ["sdp_record"], "exact", "partial", {"note": note}
        if rest.startswith("CC/"):
            return [], "none", "none", {"reason": _NO_SBCCFG}
        if rest.startswith("AS/"):
            return [], "none", "none", {"reason": _NO_CODEC}
    if tid.startswith("IOPT/"):
        if "SFC" in tid:
            return [], "none", "none", {"reason": _NO_SFC}
        return ["sdp_record"], "group", "partial", {"note": _SDP_NOTE}
    if tid.startswith("AVDTP/SNK/"):
        parts = tid.split("/")
        side, area = parts[2], "/".join(parts[3:-1])
        n = int(leaf[3:5])
        if bi:
            return [], "none", "none", {"reason": _NO_BI}
        if area == "SIG/SMG":
            if side == "ACP":
                sig = _ACP_SIGNAL.get(n)
                if sig is None:
                    return [], "none", "none", {"reason": "number not recognised in this catalogue version"}
                if sig in _ACP_NONE:
                    return [], "none", "none", {"signal": sig, "reason": _ACP_NONE[sig]}
                return [_ACP_PROC[sig]], "derived", "partial", {"signal": sig, "note": _UT_NOTE}
            if n in _INT_NONE:
                return [], "none", "none", {"reason": _INT_NONE[n]}
            sig = _INT_SIGNAL.get(n)
            if sig is None:
                return [], "none", "none", {"reason": "number not recognised in this catalogue version"}
            if sig in ("RECONFIGURE",) and n == 33:
                return [], "none", "none", {"signal": sig, "reason": _NO_RECONF}
            return [_INT_PROC[sig]], "derived", "partial", {
                "signal": sig, "note": "passes only if the DUT chooses to send %s; if it never does the verdict is "
                                       "INCONCLUSIVE; %s" % (sig, _UT_NOTE)}
        if area == "SIG/SYN":
            return ["delay_reporting"], "group", "partial", {
                "note": "checks the delay-reporting capability and the DUT's delay reports; not each step of the test"}
        if area == "SIG/FRA":
            return [], "none", "none", {"reason": _NO_FRA}
        if area == "SIG/SEC":
            return [], "none", "none", {"reason": _NO_SIGSEC}
        if area.startswith("L2C/"):
            return [], "none", "none", {"reason": _NO_L2C}
        if area == "TRA/BTR":
            return ["media_transport"], "group", "partial", {
                "note": "checks the media channel opens and carries the tester's packets; not what the sink does with them"}
        if area.startswith("TRA/"):
            return [], "none", "none", {"reason": _NO_OPT}
    return [], "none", "none", {"reason": "not classified"}


def _group_of(tid):
    head = tid.rsplit("/", 1)[0]
    if head.startswith("A2DP/SNK/SGSIT"):
        return "A2DP/SNK/SGSIT"
    return head


def _official_ids():
    out = []
    for g, leaves in _OFFICIAL.items():
        out += ["%s/%s" % (g, x) for x in leaves]
    return out + list(_IOPT_IDS)


def _build():
    out = {}
    for tid in _official_ids():
        suite = tid.split("/")[0]
        procs, mapping, cov, extra = _classify(tid)
        e = {
            "id": tid, "suite": suite, "ts": TEST_SUITES[suite]["ts"], "group": _group_of(tid),
            "kind": "BV" if "/BV-" in tid else "BI",          # BV valid behaviour / BI invalid behaviour
            "category": tid[-1],                              # C conformance / I interoperability
            "procedures": list(procs), "mapping": mapping, "coverage": cov,
            "signal": extra.get("signal"), "note": extra.get("note"), "reason": extra.get("reason"),
            "source": "tcrl-pkg105p1",
            "ts_title": None,                                 # filled only from a locally imported test suite
            "reviewed": None,                                 # set by a mapping-overrides file
        }
        e["automation"] = automation_of(e)
        out[tid] = e
    return out


def automation_of(e):
    kinds = {PROCEDURES[p]["automation"] for p in e["procedures"]}
    if not kinds:
        return "not_supported"
    return kinds.pop() if len(kinds) == 1 else "mixed"


CATALOG = _build()


def all_tests(suite=None, include_unsupported=True):
    return [e for e in CATALOG.values()
            if (suite is None or e["suite"] == suite) and (include_unsupported or e["procedures"])]


def get(tid):
    return CATALOG.get(tid)


def tests_for_procedure(proc):
    return [e["id"] for e in CATALOG.values() if proc in e["procedures"]]


def validate(catalog=None):
    """Self-check; returns a list of problems (empty = fine). Run by the unit tests."""
    cat = CATALOG if catalog is None else catalog
    probs = []
    for tid, e in cat.items():
        if not ID_RE.match(tid):
            probs.append("%s: malformed ID" % tid)
        for p in e["procedures"]:
            if p not in PROCEDURES:
                probs.append("%s: unknown procedure %s" % (tid, p))
        if e["mapping"] not in ("group", "derived", "exact", "none"):
            probs.append("%s: bad mapping %s" % (tid, e["mapping"]))
        if not e["procedures"] and not e["reason"]:
            probs.append("%s: no procedure and no reason" % tid)
        if e["procedures"] and e["mapping"] == "none":
            probs.append("%s: has procedures but mapping none" % tid)
        if e.get("coverage") not in ("full", "partial", "none"):
            probs.append("%s: bad coverage %r" % (tid, e.get("coverage")))
        elif (e["coverage"] == "none") != (not e["procedures"]):
            probs.append("%s: coverage %s does not match its procedures" % (tid, e["coverage"]))
        if e["kind"] == "BI" and e.get("coverage") != "none":
            probs.append("%s: BI case claims coverage" % tid)
        if e["kind"] == "BI" and e["procedures"]:
            probs.append("%s: BI case claims a procedure (BlueZ cannot send invalid signalling)" % tid)
        if e["group"] not in GROUPS:
            probs.append("%s: group %s has no description" % (tid, e["group"]))
    for p, d in PROCEDURES.items():
        if d["automation"] not in ("auto", "assisted"):
            probs.append("procedure %s: bad automation" % p)
    return probs


# ------------------------------------------------------------------------------------------------ local add-ons
def merge_imported(imported):
    """Merge IDs/titles from a locally imported test suite ({id: title}). Known IDs get their title; unknown A2DP/SNK,
    AVDTP/SNK and IOPT/A2DP/SNK IDs are added as 'none' (not yet covered) so the report lists the full set.
    Returns (n_titled, n_added). Derived mappings are checked against the title: see derived_mapping_check()."""
    titled = added = 0
    for tid, title in imported.items():
        if not ID_RE.match(tid):
            continue
        if tid in CATALOG:
            CATALOG[tid]["ts_title"] = title
            titled += 1
        elif tid.startswith(("A2DP/SNK/", "AVDTP/SNK/", "IOPT/A2DP/SNK/")):
            suite = tid.split("/")[0]
            e = {"id": tid, "suite": suite, "ts": TEST_SUITES[suite]["ts"], "group": _group_of(tid),
                 "kind": "BV" if "/BV-" in tid else "BI", "category": tid[-1], "procedures": [],
                 "mapping": "none", "coverage": "none", "signal": None, "note": None,
                 "reason": _NO_BI if "/BI-" in tid else "not yet covered by a BluForge procedure",
                 "source": "local-ts-import", "ts_title": title, "reviewed": None}
            e["automation"] = automation_of(e)
            CATALOG[tid] = e
            added += 1
    return titled, added


_SIGNAL_WORDS = {"DISCOVER": ("discover",), "GET_CAPABILITIES": ("get capabilit",),
                 "GET_ALL_CAPABILITIES": ("all capabilit",), "SET_CONFIGURATION": ("set configur",),
                 "GET_CONFIGURATION": ("get configur",), "RECONFIGURE": ("reconfigur",), "OPEN": ("open",),
                 "START": ("start",), "CLOSE": ("close", "release"), "SUSPEND": ("suspend",), "ABORT": ("abort",)}


def derived_mapping_check():
    """For every 'derived' link with an imported title: does the title name the expected AVDTP signal?
    Returns [{id, signal, title, ok}] - ok None when no title was imported."""
    out = []
    for e in CATALOG.values():
        if e["mapping"] != "derived" or not e["signal"]:
            continue
        t = (e["ts_title"] or "").lower()
        ok = None
        if t:
            words = _SIGNAL_WORDS[e["signal"]]
            ok = any(w in t for w in words)
            if e["signal"] == "GET_CAPABILITIES" and "all capabilit" in t:
                ok = False
        out.append({"id": e["id"], "signal": e["signal"], "title": e["ts_title"], "ok": ok})
    return out


def load_overrides(path):
    """Apply a reviewer's mapping file: {"<SIG ID>": {"procedures": [...], "mapping": "exact"|"group"|"none",
    "reviewed_by": "...", "ts_rev": "A2DP.TS.p23", "note": "..."}}. Unknown procedures are refused.
    Returns the number of entries applied."""
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("overrides file must be a JSON object keyed by SIG test-case ID")
    n = 0
    for tid, o in data.items():
        if tid.startswith("_"):
            continue                                  # comments
        if not ID_RE.match(tid) or not isinstance(o, dict):
            raise ValueError("bad override entry %r" % tid)
        procs = o.get("procedures", (CATALOG.get(tid) or {}).get("procedures", []))
        for p in procs:
            if p not in PROCEDURES:
                raise ValueError("%s: unknown procedure %r" % (tid, p))
        mapping = o.get("mapping", "exact" if procs else "none")
        if mapping not in ("exact", "group", "derived", "none"):
            raise ValueError("%s: bad mapping %r" % (tid, mapping))
        if "/BI-" in tid and procs:
            raise ValueError("%s: BI test cases cannot be mapped to a BlueZ-driven procedure" % tid)
        e = CATALOG.get(tid)
        if e is None:
            suite = tid.split("/")[0]
            if suite not in TEST_SUITES:
                raise ValueError("%s: suite %s is not handled by this catalogue" % (tid, suite))
            e = {"id": tid, "suite": suite, "ts": TEST_SUITES[suite]["ts"], "group": _group_of(tid),
                 "kind": "BV" if "/BV-" in tid else "BI", "category": tid[-1], "signal": None,
                 "coverage": "none", "source": "override", "ts_title": None}
            CATALOG[tid] = e
        cov = o.get("coverage", ("partial" if e.get("coverage") in (None, "none") else e.get("coverage")) if procs else "none")
        if cov not in ("full", "partial", "none"):
            raise ValueError("%s: bad coverage %r" % (tid, cov))
        e.update({"procedures": list(procs), "mapping": mapping, "coverage": cov, "note": o.get("note", e.get("note")),
                  "reason": o.get("reason", e.get("reason") or (None if procs else "excluded by reviewer")),
                  "reviewed": {"by": o.get("reviewed_by"), "ts_rev": o.get("ts_rev")}})
        e["automation"] = automation_of(e)
        n += 1
    return n


def summary():
    tot = len(CATALOG)
    covered = sum(1 for e in CATALOG.values() if e["procedures"])
    by_cov = {"full": 0, "partial": 0, "none": 0}
    by_suite = {}
    for e in CATALOG.values():
        s = by_suite.setdefault(e["suite"], {"total": 0, "covered": 0, "full": 0, "partial": 0, "auto": 0, "assisted": 0,
                                             "mixed": 0, "not_supported": 0})
        s["total"] += 1
        s["covered"] += 1 if e["procedures"] else 0
        s[e["automation"]] += 1
        c = e.get("coverage", "none")
        by_cov[c] += 1
        if c in ("full", "partial"):
            s[c] += 1
    return {"catalog_version": CATALOG_VERSION, "total": tot, "covered": covered, "coverage": by_cov, "by_suite": by_suite,
            "source": "TCRL " + TCRL_PACKAGE}


if __name__ == "__main__":
    import sys
    p = validate()
    if p:
        print("\n".join(p))
        sys.exit(1)
    print(json.dumps(summary(), indent=1))
    for e in sorted(CATALOG.values(), key=lambda x: x["id"]):
        print("%-44s %-8s %-8s %-13s %s" % (e["id"], e["mapping"], e["coverage"], e["automation"],
                                       ",".join(e["procedures"]) or "-"))
