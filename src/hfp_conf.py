#!/usr/bin/env python3
"""
hfp_conf.py - HFP profile validation: BluForge's own procedures, checked against the Hands-Free Profile specification and
reported against the Bluetooth SIG HFP test-case IDs. Same framework, verdict rules and report as the AVRCP validation
(avrcp_conf.py); see docs/HFP_CONFORMANCE.md.

Roles. BluForge plays the phone: it is the Audio Gateway (AG). The DUT (headset, earbud, speaker with a microphone, car
kit) is the Hands-Free unit (HF). BluForge runs the AG itself (hfp_ag.py) over its own RFCOMM socket, so it sees every AT
command the HF sends, byte for byte, with a time stamp; it never goes through the system's HFP stack (PipeWire / oFono),
which is released from the DUT for the run. The voice link (SCO / eSCO) is opened with the kernel's SCO socket and its
parameters are read from the HCI events (sco_watch.py).

Where each rule comes from: the HFP specification (SPEC below) - every check names its section - and the HFP test suite
(HFP.TS) / TCRL for the test-case IDs. The SIG's test-case titles and procedures are SIG text and are not copied here:
only the IDs.
"""
import conf_catalog as a2dp_cat
import conf_runner as cr
import conf_sdp
import hfp_ag
import hfp_at

PASS, FAIL, INCONC, NA, NOT_RUN, ERROR = cr.PASS, cr.FAIL, cr.INCONC, cr.NA, cr.NOT_RUN, cr.ERROR
chk, verdict_of, Skip, StationError, Operator = cr.chk, cr.verdict_of, cr.Skip, cr.StationError, cr.Operator

CATALOG_VERSION = "2026.12-hfp-1"
DISCLAIMER = a2dp_cat.DISCLAIMER
SPEC = "HFP v1.10"
TEST_SUITES = {"HFP": {"title": "Hands-Free Profile", "ts": "HFP.TS", "rev_seen": "HFP.TS.p33", "ics": "HFP.ICS.p27",
                       "tcrl": "TCRL package 105p1", "spec": SPEC}}
TCRL_PACKAGE = "pkg105p1 (Nov 2026)"

# ---- numbers from the specification -----------------------------------------------------------------------------------
UUID_HF, UUID_AG, UUID_GENERIC_AUDIO = 0x111E, 0x111F, 0x1203
L2CAP, RFCOMM = 0x0100, 0x0003
CODEC_NAMES = hfp_ag.CODEC_NAMES                      # 1 CVSD, 2 mSBC, 3 LC3-SWB
# HF SupportedFeatures in SDP (attribute 0x0311): bit -> name
SDP_FEATURES = {0: "EC/NR", 1: "three-way calling", 2: "caller ID", 3: "voice recognition", 4: "remote volume",
                5: "wide band speech", 6: "enhanced voice recognition status", 7: "voice recognition text",
                8: "super wide band speech"}
SDP_RESERVED = 0xFE00
# SDP bit -> AT+BRSF bit of the same feature (the spec says both carry the same value)
SDP_TO_BRSF = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 6: 10, 7: 11}
HF_INDICATOR_IDS = {1: "enhanced safety", 2: "battery level"}

S_SLC = SPEC + " section 4.2"
S_BRSF = SPEC + " section 4.2.1.1"
S_BAC = SPEC + " section 4.2.1.2"
S_CIND = SPEC + " section 4.2.1.3"
S_BIND = SPEC + " section 4.2.1.4"
S_SLC_REL = SPEC + " section 4.3"
S_REG = SPEC + " section 4.4"
S_SIGNAL = SPEC + " section 4.5"
S_BATT = SPEC + " section 4.7"
S_CALLSTAT = SPEC + " section 4.10"
S_AUDIO = SPEC + " section 4.11.1"
S_CODEC = SPEC + " section 4.11.3"
S_AUDIO_REL = SPEC + " section 4.12"
S_ANSWER = SPEC + " section 4.13.2"
S_ANSWER_AG = SPEC + " section 4.13.3"
S_REJECT = SPEC + " section 4.14"
S_TERMINATE = SPEC + " section 4.15"
S_REDIAL = SPEC + " section 4.20"
S_CLIP = SPEC + " section 4.23"
S_VOLUME = SPEC + " section 4.29"
S_HF_IND = SPEC + " section 4.35"
S_AT = SPEC + " sections 5.2 and 5.3"
S_SDP = SPEC + " section 6.3"
S_SYNC = SPEC + " Table 6.14"

SLC_WAIT_S = 10            # BluForge's wait for the SLC (the spec sets no limit)
BCS_WAIT_S = 3             # ... for AT+BCS after +BCS
AUDIO_S = 3                # seconds of audio on each voice link


def version_str(v):
    return conf_sdp.version_str(v)


# ======================================================================================================== procedures
PROCEDURES = {
    "sdp_record": {
        "title": "Hands-Free SDP record", "automation": "auto", "spec": S_SDP,
        "summary": "Reads the DUT's SDP records and checks its Hands-Free record: service classes Hands-Free (0x111E) and "
                   "Generic Audio, an RFCOMM channel, the Hands-Free profile descriptor with a version, and the Supported "
                   "Features attribute (present, no reserved bits)."},
    "slc_tester": {
        "title": "Service level connection set up by the tester", "automation": "auto", "spec": S_SLC,
        "summary": "BluForge (the phone) opens RFCOMM to the DUT's Hands-Free channel and answers as the Audio Gateway. "
                   "Checks the HF's set-up: AT+BRSF first; AT+BAC with CVSD (and mSBC / LC3-SWB when its SDP record "
                   "claims wide / super wide band speech) when both sides support codec negotiation; AT+CIND=?, AT+CIND?, "
                   "AT+CMER=3,0,0,1; AT+CHLD=? when both support three-way calling; AT+BIND=, AT+BIND=?, AT+BIND? when "
                   "both support HF indicators; in that order; and the SDP features match AT+BRSF."},
    "audio_cvsd": {
        "title": "Audio connection, CVSD (narrow band)", "automation": "auto", "spec": S_CODEC + ", " + S_AUDIO,
        "summary": "Codec connection for CVSD (+BCS: 1, answered by AT+BCS=1) when codec negotiation is used, then the "
                   "voice link: set up, CVSD air coding, a test tone sent and the microphone audio received; then released "
                   "by the tester, with the service level connection staying up."},
    "audio_msbc": {
        "title": "Audio connection, mSBC (wide band speech)", "automation": "auto", "spec": S_CODEC + ", " + S_AUDIO,
        "summary": "When the HF lists mSBC: codec connection (+BCS: 2 / AT+BCS=2), an eSCO link with transparent air "
                   "coding, the test tone as mSBC frames, the microphone frames checked for the H2 header, and the release."},
    "audio_lc3swb": {
        "title": "Audio connection, LC3-SWB (super wide band speech)", "automation": "auto",
        "spec": S_CODEC + ", " + S_AUDIO,
        "summary": "When the HF lists LC3-SWB: codec connection (+BCS: 3 / AT+BCS=3), an eSCO link with transparent air "
                   "coding and the release. BluForge has no LC3 encoder: it sends no audio and only counts what comes back."},
    "volume": {
        "title": "Volume synchronisation", "automation": "auto", "spec": S_VOLUME,
        "summary": "When the HF claims remote volume control: the HF reports its speaker and microphone gains (AT+VGS, "
                   "AT+VGM, 0-15); BluForge sets them (+VGS, +VGM) and the HF keeps the connection. With a person at the "
                   "device: a volume change on the DUT during audio must arrive as AT+VGS."},
    "indicators": {
        "title": "Network and battery indicators", "automation": "auto", "spec": S_REG + ", " + S_SIGNAL + ", " + S_BATT,
        "summary": "The phone reports changes of network service, signal strength, roaming and battery level (+CIEV) "
                   "for the indicators the HF keeps active; the HF must accept them and keep the connection. When both "
                   "sides support HF indicators, any value the HF reports (AT+BIEV) must be for an indicator it enabled "
                   "and in range."},
    "call_by_ag": {
        "title": "Call handled by the phone", "automation": "auto", "spec": S_ANSWER + ", " + S_TERMINATE,
        "summary": "Two incoming calls handled on the phone: the first is rejected on the phone while it rings, the second "
                   "is answered on the phone (+CIEV callsetup, RING, +CLIP when the HF enabled caller ID, call active with "
                   "audio) and later ended by the phone. The HF must accept every change and keep the connection."},
    "incoming_answer": {
        "title": "Incoming call answered and ended on the device", "automation": "assisted",
        "spec": S_ANSWER + ", " + S_TERMINATE,
        "summary": "A person answers a ringing call on the DUT (it must send ATA), and ends it on the DUT (it must send "
                   "AT+CHUP)."},
    "incoming_reject": {
        "title": "Incoming call rejected on the device", "automation": "assisted", "spec": S_REJECT,
        "summary": "A person rejects a ringing call on the DUT: it must send AT+CHUP while the call is alerting."},
    "outgoing_redial": {
        "title": "Last number redial from the device", "automation": "assisted", "spec": S_REDIAL,
        "summary": "A person makes the DUT redial the last number (usually a double press of the call button): it must send "
                   "AT+BLDN. BluForge reports the call (dialling, alerting, active) and ends it."},
    "slc_release_tester": {
        "title": "Service level connection released by the tester", "automation": "auto", "spec": S_SLC_REL,
        "summary": "BluForge closes the RFCOMM channel; the release must complete cleanly."},
    "slc_dut_connect": {
        "title": "Service level connection set up by the device", "automation": "assisted", "spec": S_SLC,
        "summary": "BluForge offers its own Audio Gateway service; a person makes the DUT connect. The DUT must open RFCOMM "
                   "itself and run the same SLC set-up as above."},
    "slc_dut_release": {
        "title": "Service level connection released by the device", "automation": "assisted", "spec": S_SLC_REL,
        "summary": "A person makes the DUT disconnect; it must close the RFCOMM channel (or the link) itself."},
    "at_syntax": {
        "title": "AT commands the device sent", "automation": "auto", "spec": S_AT,
        "summary": "Every AT command the HF sent during the whole run is checked against its syntax (values in range, "
                   "required terminators). Vendor-specific commands are listed, not judged."},
}
ORDER = ["sdp_record", "slc_tester", "audio_cvsd", "audio_msbc", "audio_lc3swb", "volume", "indicators", "call_by_ag",
         "incoming_answer", "incoming_reject", "outgoing_redial", "slc_release_tester", "slc_dut_connect",
         "slc_dut_release", "at_syntax"]
assert set(ORDER) == set(PROCEDURES)
AUDIO_PROCS = {"audio_cvsd": 1, "audio_msbc": 2, "audio_lc3swb": 3}

GROUPS = {
    "HFP/HF/SGSIT": "SDP record", "HFP/HF/CGSIT": "SDP future compatibility", "HFP/HF/SDP": "SDP",
    "HFP/HF/SLC": "service level connection", "HFP/HF/DIS": "discovery", "HFP/HF/ACC": "codec connection",
    "HFP/HF/ACS": "audio connection set-up", "HFP/HF/ACR": "audio connection release", "HFP/HF/WBS": "wide band speech",
    "HFP/HF/SWB": "super wide band speech", "HFP/HF/ATA": "audio transfer to the phone",
    "HFP/HF/ATAH": "audio transfers", "HFP/HF/ATH": "audio transfer to the device", "HFP/HF/ICA": "incoming call answered",
    "HFP/HF/ICR": "incoming call rejected", "HFP/HF/CIT": "incoming call interrupted", "HFP/HF/TCA": "call terminated",
    "HFP/HF/OCA": "outgoing call from the phone", "HFP/HF/OCL": "last number redial", "HFP/HF/OCN": "dial a number",
    "HFP/HF/OCM": "memory dialling", "HFP/HF/RSV": "speaker volume", "HFP/HF/RMV": "microphone volume",
    "HFP/HF/CLI": "caller ID", "HFP/HF/HFI": "HF indicators", "HFP/HF/TRS": "registration status",
    "HFP/HF/PSI": "signal, roaming, battery, operator", "HFP/HF/ECS": "enhanced call status",
    "HFP/HF/ECC": "enhanced call control", "HFP/HF/TWC": "three-way calling", "HFP/HF/RHH": "response and hold",
    "HFP/HF/VRA": "voice recognition", "HFP/HF/VRD": "voice recognition", "HFP/HF/VRR": "enhanced voice recognition",
    "HFP/HF/VTA": "voice recognition audio", "HFP/HF/VTG": "voice tag", "HFP/HF/ENO": "EC/NR",
    "HFP/HF/NUM": "subscriber number", "HFP/HF/IIA": "indicator activation", "HFP/HF/OOR": "out of range",
    "HFP/HF/TDC": "DTMF", "HFP/HF/TDS": "transparent data", "HFP/HF/CDI": "call duration", "HFP/HF/CFD": "call forwarding",
}

# Every Hands-Free (HF) test case of Traditional.TCRL.p50 (TCRL package 105p1): 144 IDs.
TCRL_IDS = {
    "HFP/HF/ACC": "BV-03-C BV-05-C BV-06-C BV-07-C BV-08-C BV-09-C BV-10-C BV-11-C BV-12-C BV-13-C BV-14-C BV-15-C "
                  "BV-16-C BV-17-C BV-18-C",
    "HFP/HF/ACR": "BV-01-C BV-02-C",
    "HFP/HF/ACS": "BI-13-C BV-01-C BV-03-C BV-05-C BV-07-C BV-09-C BV-12-C BV-15-C BV-17-C",
    "HFP/HF/ATA": "BV-01-C BV-02-C BV-03-C", "HFP/HF/ATAH": "BV-01-C",
    "HFP/HF/ATH": "BV-03-C BV-04-C BV-05-C BV-06-C BV-09-C",
    "HFP/HF/CDI": "BV-01-C BV-02-C BV-04-C",
    "HFP/HF/CFD": "BI-01-C BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C BV-08-C",
    "HFP/HF/CIT": "BV-01-C", "HFP/HF/CGSIT/SFC": "BV-01-C", "HFP/HF/CLI": "BV-01-C", "HFP/HF/DIS": "BV-01-C BV-02-C",
    "HFP/HF/ECC": "BV-01-C BV-02-C", "HFP/HF/ECS": "BV-01-C BV-02-C BV-03-C", "HFP/HF/ENO": "BV-01-C",
    "HFP/HF/HFI": "BI-01-C BV-01-C",
    "HFP/HF/ICA": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C",
    "HFP/HF/ICR": "BV-01-C BV-02-C", "HFP/HF/IIA": "BV-04-C", "HFP/HF/NUM": "BV-01-C BV-02-C", "HFP/HF/OCA": "BV-01-C",
    "HFP/HF/OCL": "BV-01-C BV-02-C", "HFP/HF/OCM": "BV-01-C BV-02-C", "HFP/HF/OCN": "BV-01-C",
    "HFP/HF/OOR": "BV-01-C BV-02-C", "HFP/HF/PSI": "BV-01-C BV-02-C BV-03-C BV-04-C",
    "HFP/HF/RHH": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C BV-08-C",
    "HFP/HF/RMV": "BV-01-C BV-02-C BV-03-C", "HFP/HF/RSV": "BV-01-C BV-02-C BV-03-C", "HFP/HF/SDP": "BV-02-C BV-03-C",
    "HFP/HF/SGSIT/ATTR": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C", "HFP/HF/SGSIT/OFFS": "BV-01-C",
    "HFP/HF/SGSIT/SERR": "BV-01-C",
    "HFP/HF/SLC": "BI-01-C BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-08-C BV-09-C BV-10-C BV-11-C",
    "HFP/HF/SWB": "BV-01-C BV-02-C", "HFP/HF/TCA": "BV-01-C BV-02-C BV-03-C BV-04-C", "HFP/HF/TDC": "BV-01-C",
    "HFP/HF/TDS": "BV-01-C", "HFP/HF/TRS": "BV-01-C",
    "HFP/HF/TWC": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C",
    "HFP/HF/VRA": "BV-01-C BV-02-C BV-03-C", "HFP/HF/VRD": "BV-01-C", "HFP/HF/VRR": "BV-01-C", "HFP/HF/VTA": "BV-01-C",
    "HFP/HF/VTG": "BV-01-C", "HFP/HF/WBS": "BV-02-C BV-03-C BV-04-C",
}

# id -> (procedure, evidence tag, mapping, coverage, note). Mapping "exact": linked by the test case's purpose in the
# TCRL / test suite. A test case whose tag no check carried is NOT APPLICABLE when it is about a feature or variant the
# device does not have (see _VARIANT), otherwise INCONCLUSIVE.
_COVERED = {
    "HFP/HF/SGSIT/SERR/BV-01-C": ("sdp_record", ("tester", "SDP"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-01-C": ("sdp_record", ("tester", "SDP:proto"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-02-C": ("sdp_record", ("tester", "SDP:v1.7"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-03-C": ("sdp_record", ("tester", "SDP:v1.8"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-04-C": ("sdp_record", ("tester", "SDP:v1.9"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-06-C": ("sdp_record", ("tester", "SDP:v1.10"), "exact", "full", ""),
    "HFP/HF/SGSIT/ATTR/BV-05-C": ("sdp_record", ("tester", "SDP:features"), "exact", "full", ""),
    "HFP/HF/SGSIT/OFFS/BV-01-C": ("sdp_record", ("tester", "SDP:name"), "exact", "partial",
                                  "the Service Name is read; its language-base offset is not checked"),
    "HFP/HF/WBS/BV-02-C": ("sdp_record", ("tester", "SDP:wbs"), "exact", "full", ""),
    "HFP/HF/SWB/BV-01-C": ("sdp_record", ("tester", "SDP:swb"), "exact", "full", ""),
    "HFP/HF/SLC/BV-02-C": ("slc_tester", ("tester", "SLC:3way"), "exact", "full", ""),
    "HFP/HF/SLC/BV-04-C": ("slc_tester", ("tester", "SLC:no3way"), "exact", "full", ""),
    "HFP/HF/SLC/BV-06-C": ("slc_tester", ("tester", "SLC:codec"), "exact", "full", ""),
    "HFP/HF/SLC/BV-09-C": ("slc_tester", ("tester", "SLC:hfind"), "exact", "full", ""),
    "HFP/HF/WBS/BV-04-C": ("slc_tester", ("tester", "BAC:2"), "exact", "full", ""),
    "HFP/HF/SWB/BV-02-C": ("slc_tester", ("tester", "BAC:3"), "exact", "full", ""),
    "HFP/HF/SLC/BV-01-C": ("slc_dut_connect", ("dut", "SLC:3way"), "exact", "full", ""),
    "HFP/HF/SLC/BV-03-C": ("slc_dut_connect", ("dut", "SLC:no3way"), "exact", "full", ""),
    "HFP/HF/SLC/BV-05-C": ("slc_dut_connect", ("dut", "SLC:codec"), "exact", "full", ""),
    "HFP/HF/ACC/BV-12-C": ("audio_cvsd", ("tester", "ACC:1"), "exact", "partial",
                           "the audio at the device is confirmed only with a person there"),
    "HFP/HF/ACS/BV-07-C": ("audio_cvsd", ("tester", "LINK:1"), "exact", "full", ""),
    "HFP/HF/ACR/BV-02-C": ("audio_cvsd", ("tester", "RELEASE:1"), "exact", "full", ""),
    "HFP/HF/ACC/BV-13-C": ("audio_msbc", ("tester", "ACC:2"), "exact", "partial",
                           "the audio at the device is confirmed only with a person there"),
    "HFP/HF/ACC/BV-06-C": ("audio_msbc", ("tester", "LINK:2:T1"), "exact", "full", ""),
    "HFP/HF/ACC/BV-07-C": ("audio_msbc", ("tester", "LINK:2:T2"), "exact", "partial",
                           "the BR/EDR Secure Connections precondition is not verified"),
    "HFP/HF/ACC/BV-16-C": ("audio_lc3swb", ("tester", "ACC:3"), "exact", "partial", "no LC3 audio is sent"),
    "HFP/HF/ACC/BV-17-C": ("audio_lc3swb", ("tester", "LINK:3:T1"), "exact", "partial", "no LC3 audio is sent"),
    "HFP/HF/ACC/BV-18-C": ("audio_lc3swb", ("tester", "LINK:3:T2"), "exact", "partial", "no LC3 audio is sent"),
    "HFP/HF/RSV/BV-02-C": ("volume", ("tester", "VGS"), "exact", "partial", "the loudness change is not measured"),
    "HFP/HF/RMV/BV-02-C": ("volume", ("tester", "VGM"), "exact", "partial", "the microphone gain change is not measured"),
    "HFP/HF/RSV/BV-01-C": ("volume", ("dut", "VGS:button"), "exact", "full", ""),
    "HFP/HF/RSV/BV-03-C": ("volume", ("dut", "VGS:report"), "exact", "partial",
                           "the HF's report after the connection is checked; that it was stored is not"),
    "HFP/HF/RMV/BV-03-C": ("volume", ("dut", "VGM:report"), "exact", "partial",
                           "the HF's report after the connection is checked; that it was stored is not"),
    "HFP/HF/TRS/BV-01-C": ("indicators", ("tester", "CIEV:service"), "exact", "partial",
                           "only that the HF accepts the indication and keeps the connection"),
    "HFP/HF/PSI/BV-01-C": ("indicators", ("tester", "CIEV:signal"), "exact", "partial",
                           "only that the HF accepts the indication and keeps the connection"),
    "HFP/HF/PSI/BV-02-C": ("indicators", ("tester", "CIEV:roam"), "exact", "partial",
                           "only that the HF accepts the indication and keeps the connection"),
    "HFP/HF/PSI/BV-03-C": ("indicators", ("tester", "CIEV:battchg"), "exact", "partial",
                           "only that the HF accepts the indication and keeps the connection"),
    "HFP/HF/HFI/BV-01-C": ("indicators", ("dut", "BIEV"), "exact", "full", ""),
    "HFP/HF/ICR/BV-02-C": ("call_by_ag", ("tester", "AG_REJECT"), "exact", "partial",
                           "only that the HF accepts it and keeps the connection"),
    "HFP/HF/ICA/BV-06-C": ("call_by_ag", ("tester", "AG_ANSWER"), "exact", "partial",
                           "the audio at the device is not confirmed"),
    "HFP/HF/TCA/BV-02-C": ("call_by_ag", ("tester", "END"), "exact", "partial",
                           "the HF side has no message to check; the connection staying up is checked"),
    "HFP/HF/ICA/BV-04-C": ("incoming_answer", ("dut", "ATA"), "exact", "full", ""),
    "HFP/HF/TCA/BV-01-C": ("incoming_answer", ("dut", "CHUP"), "exact", "full", ""),
    "HFP/HF/ICR/BV-01-C": ("incoming_reject", ("dut", "REJECT"), "exact", "full", ""),
    "HFP/HF/OCL/BV-01-C": ("outgoing_redial", ("dut", "BLDN"), "exact", "full", ""),
}
# evidence that exists only if the device chooses to do it, or a variant the device may not have
_VARIANT = {"SDP:v1.7", "SDP:v1.8", "SDP:v1.9", "SDP:v1.10", "SDP:wbs", "SDP:swb", "SLC:3way", "SLC:no3way",
            "SLC:codec", "SLC:hfind", "BAC:2", "BAC:3", "LINK:2:T1", "LINK:2:T2", "LINK:3:T1", "LINK:3:T2"}
_PASSIVE = {("dut", "BIEV"), ("dut", "VGS:report"), ("dut", "VGM:report")}
# checks that need a person at the device: without one the test case is NOT RUN, not INCONCLUSIVE
_ATTENDED = {("dut", "VGS:button")}

_REASONS = [
    (("SLC/BI-01", "SLC/BV-11", "HFI/BI-01", "CFD/BI-01", "CGSIT/SFC"),
     "needs an AG that sends reserved bits, unknown codes or future fields; BluForge's AG sends only defined values"),
    (("ACS/BI-13", "ACS/BV-15", "ACS/BV-12", "ACS/BV-17", "ACS/BV-09"),
     "needs exact control of the eSCO parameters; the Linux SCO socket picks them itself (tester limitation)"),
    (("SLC/BV-08", "SLC/BV-10", "ACC/BV-03", "ACC/BV-05", "ACS/BV-03"),
     "needs a second AG without codec negotiation / HF indicators / eSCO (a legacy phone); not run yet"),
    (("ACC/BV-08", "ACC/BV-09", "ACC/BV-10", "ACC/BV-11", "ACC/BV-14", "ACC/BV-15", "ACS/BV-01", "ACS/BV-05",
      "ACR/BV-01", "ATA/", "ATAH/", "ATH/", "WBS/BV-03"),
     "the device starts the audio or codec change itself (button or menu); not run yet"),
    (("/TWC/", "/ECC/", "/RHH/", "/CDI/", "/CFD/"), "three-way calling, response and hold, call duration and call "
                                                     "forwarding need a second simulated call or network service; not run yet"),
    (("/VRA/", "/VRD/", "/VRR/", "/VTA/", "/VTG/"), "voice recognition and voice tags: BluForge's AG does not claim them"),
    (("/OCN/", "/OCM/", "/TDC/", "/NUM/", "OCL/BV-02", "PSI/BV-04"),
     "needs the device to dial a number, a memory slot, DTMF, or to query the AG; not run yet"),
    (("ICA/BV-01", "ICA/BV-02", "ICA/BV-03", "ICA/BV-05"), "in-band ring tone / muting: BluForge's AG uses no in-band ring"),
    (("/ECS/", "/IIA/", "/ENO/", "/CLI/"), "answered by BluForge's AG but not judged yet"),
    (("/OOR/", "/DIS/", "/SDP/", "/TDS/", "/OCA/", "ICA/BV-07", "CIT/", "TCA/BV-03", "TCA/BV-04"),
     "needs link loss, discovery, a call started on the phone or SDP timing control; not run yet"),
]


def _reason(tid):
    for keys, why in _REASONS:
        if any(k in tid for k in keys):
            return why
    return "not covered in this release"


def _build_catalog():
    out = {}
    for group, ids in TCRL_IDS.items():
        for suffix in ids.split():
            tid = "%s/%s" % (group, suffix)
            cov = _COVERED.get(tid)
            e = {"id": tid, "group": group, "kind": "BI" if "/BI-" in tid else "BV", "role": "HF", "ts_title": None,
                 "procedures": [], "tag": None, "mapping": "none", "coverage": "none", "note": "", "reason": None,
                 "automation": "not_covered"}
            if cov:
                proc, tag, mapping, coverage, note = cov
                e.update(procedures=[proc], tag=tag, mapping=mapping, coverage=coverage, note=note,
                         automation=PROCEDURES[proc]["automation"])
            else:
                e["reason"] = _reason(tid)
            out[tid] = e
    assert set(_COVERED) <= set(out), sorted(set(_COVERED) - set(out))
    return out


CATALOG = _build_catalog()


def tests_for_procedure(p):
    return sorted(e["id"] for e in CATALOG.values() if p in e["procedures"])


def summary():
    cov = {"full": 0, "partial": 0, "none": 0}
    for e in CATALOG.values():
        cov[e["coverage"]] += 1
    return {"total": len(CATALOG), "coverage": cov, "source": "HFP Hands-Free test cases, TCRL package " + TCRL_PACKAGE}


def merge_imported(titles):
    n = 0
    for tid, title in (titles or {}).items():
        if tid in CATALOG and isinstance(title, str):
            CATALOG[tid]["ts_title"] = title
            n += 1
    return n, 0


# ======================================================================================================== SDP
def feature_names(bits, table=SDP_FEATURES):
    return [n for b, n in sorted(table.items()) if bits >> b & 1]


def check_hf_record(rec):
    """One Hands-Free record (conf_sdp.parse_raw) -> (checks [(name, ok, detail, tag)], facts)."""
    out, facts = [], {}
    classes = conf_sdp.raw_classes(rec)
    out.append(("Service class Hands-Free (0x111E)", UUID_HF in classes, ", ".join("0x%04X" % c for c in classes), "SDP"))
    out.append(("Service class Generic Audio (0x1203)", UUID_GENERIC_AUDIO in classes,
                "listed" if UUID_GENERIC_AUDIO in classes else "missing", "SDP"))
    protos = conf_sdp.raw_protocol_list(rec.get(0x0004))
    rf = next((p for p in protos if p["uuid"] == RFCOMM), None)
    ch = rf["params"][0] if rf and rf["params"] else None
    out.append(("Protocol descriptor: L2CAP and RFCOMM with a channel (1-30)",
                any(p["uuid"] == L2CAP for p in protos) and isinstance(ch, int) and 1 <= ch <= 30,
                "RFCOMM channel %s" % ch if ch is not None else ("no RFCOMM entry" if rf is None else "no channel"),
                "SDP:proto"))
    facts["channel"] = ch
    prof = next((p for p in conf_sdp.raw_profiles(rec) if p["uuid"] == UUID_HF), None)
    pv = prof["version"] if prof else None
    vtag = {0x0107: "SDP:v1.7", 0x0108: "SDP:v1.8", 0x0109: "SDP:v1.9", 0x010A: "SDP:v1.10"}.get(pv, "SDP")
    out.append(("Profile descriptor: Hands-Free (0x111E) with a version", pv is not None,
                "HFP %s" % version_str(pv) if pv is not None else "missing", vtag))
    facts["version"] = pv
    name = rec.get(0x0100)
    out.append(("Service Name present", isinstance(name, str) and bool(name.strip()),
                repr(name) if isinstance(name, str) else "missing (optional for some versions)", "SDP:name"))
    if not isinstance(name, str):
        out[-1] = (out[-1][0], None, out[-1][2], out[-1][3])
    feat = rec.get(0x0311)
    if not isinstance(feat, int):
        out.append(("Supported Features (0x0311) present", False, "missing" if feat is None else "not a UINT16",
                    "SDP:features"))
        facts["features"] = None
        return out, facts
    facts["features"] = feat
    out.append(("Supported Features (0x0311) present", True,
                "0x%04X (%s)" % (feat, ", ".join(feature_names(feat)) or "nothing"), "SDP:features"))
    out.append(("Reserved feature bits are 0", not feat & SDP_RESERVED,
                "reserved bits set: 0x%04X" % (feat & SDP_RESERVED) if feat & SDP_RESERVED else "none set", "SDP:features"))
    if feat >> 5 & 1:
        out.append(("Wide band speech (mSBC) claimed", True, "bit 5 set", "SDP:wbs"))
    if feat >> 8 & 1:
        out.append(("Super wide band speech (LC3-SWB) claimed", True, "bit 8 set", "SDP:swb"))
    return out, facts


def hf_records(text):
    recs = conf_sdp.parse_raw(text)
    return recs, [r for r in recs if UUID_HF in conf_sdp.raw_classes(r)]


# ======================================================================================================== SLC rules
def evaluate_slc(ag, prof, rx, ok, ms, who):
    """Checks on the HF's SLC set-up (HFP 4.2.1). rx = [(t, cmd)] from the RFCOMM channel opening until the SLC was up
    (or the wait ended). Returns the checks; also fills prof (brsf, codecs, ...)."""
    checks = []
    cmds = [c.strip().upper() for _t, c in rx]
    three = ag.threeway_both()
    hfind = ag.hf_ind_both()
    neg = bool(ag.features & hfp_ag.AG_CODEC_NEG and ag.hf_features & hfp_ag.HF_CODEC_NEG)
    tags = [(who, "SLC:3way" if ag.hf_features & hfp_ag.HF_THREEWAY else "SLC:no3way")]
    if neg:
        tags.append((who, "SLC:codec"))
    if hfind:
        tags.append((who, "SLC:hfind"))

    def c(name, okv, detail, extra=()):
        chk(checks, name, okv, detail, tags[0])
        for t in tags[1:] + [(who, x) for x in extra]:
            checks[-1].setdefault("signals", []).append(t)

    prof["brsf"] = ag.hf_features
    prof["hf_brsf_names"] = hfp_ag.hf_feature_names(ag.hf_features)
    first = cmds[0] if cmds else None
    c("The HF's first command is AT+BRSF (%s)" % S_BRSF, bool(first and first.startswith("AT+BRSF=")),
      first or "nothing received")
    if first and first.startswith("AT+BRSF=") and hfp_at.check(first)[0]:
        c("AT+BRSF carries the HF's features (%s)" % S_BRSF, True, "%d (%s)" % (ag.hf_features, ", ".join(prof["hf_brsf_names"]) or "none"))
    sdpf = prof.get("sdp_features")
    if isinstance(sdpf, int) and any(x.startswith("AT+BRSF=") for x in cmds):
        diff = [SDP_FEATURES[b] for b, bb in SDP_TO_BRSF.items() if bool(sdpf >> b & 1) != bool(ag.hf_features >> bb & 1)]
        c("SDP Supported Features match AT+BRSF (%s)" % S_SDP, not diff,
          "differ for: %s" % ", ".join(diff) if diff else "same values")
        if sdpf >> 5 & 1:
            c("Wide band speech claimed: AT+BRSF claims codec negotiation (%s)" % S_CODEC,
              bool(ag.hf_features & hfp_ag.HF_CODEC_NEG), "set" if ag.hf_features & hfp_ag.HF_CODEC_NEG else "not set")
    order = ["AT+BRSF="]
    if neg:
        bac = [x for x in cmds if x.startswith("AT+BAC=")]
        c("AT+BAC sent (both sides support codec negotiation, %s)" % S_BAC, bool(bac), bac[0] if bac else "not sent")
        if bac:
            codecs = hfp_at.codec_list(bac[0]) or []
            prof["codecs"] = [CODEC_NAMES.get(x, "0x%02x" % x) for x in codecs]
            c("AT+BAC lists CVSD (codec ID 1) (%s)" % S_BAC, 1 in codecs, ", ".join(prof["codecs"]) or "empty")
            if isinstance(sdpf, int) and sdpf >> 5 & 1:
                c("AT+BAC lists mSBC (wide band speech is claimed in SDP, %s)" % S_BAC, 2 in codecs, ", ".join(prof["codecs"]), ["BAC:2"])
            if isinstance(sdpf, int) and sdpf >> 8 & 1:
                c("AT+BAC lists LC3-SWB (super wide band speech is claimed in SDP, %s)" % S_BAC, 3 in codecs, ", ".join(prof["codecs"]),
                  ["BAC:3"])
            order.append("AT+BAC=")
    order += ["AT+CIND=?", "AT+CIND?", "AT+CMER="]
    for x in ("AT+CIND=?", "AT+CIND?"):
        c("%s sent (%s)" % (x, S_CIND), x in cmds, "sent" if x in cmds else "not sent")
    cmer = [x for x in cmds if x.startswith("AT+CMER=")]
    c("AT+CMER=3,0,0,1 turns indicator reporting on (%s)" % S_CIND, bool(cmer) and cmer[0] == "AT+CMER=3,0,0,1",
      cmer[0] if cmer else "not sent")
    if three:
        c("AT+CHLD=? sent (both sides support three-way calling, %s)" % S_SLC, "AT+CHLD=?" in cmds,
          "sent" if "AT+CHLD=?" in cmds else "not sent")
        order.append("AT+CHLD=?")
    if hfind:
        for x in ("AT+BIND=", "AT+BIND=?", "AT+BIND?"):
            got = any(y == x or (x == "AT+BIND=" and y.startswith("AT+BIND=") and y != "AT+BIND=?") for y in cmds)
            c("%s sent (both sides support HF indicators, %s)" % (x, S_BIND), got, "sent" if got else "not sent")
        order += ["AT+BIND=", "AT+BIND=?", "AT+BIND?"]
        if ag.hf_inds is not None:
            prof["hf_indicators"] = [HF_INDICATOR_IDS.get(i, str(i)) for i in ag.hf_inds]
    pos = []
    for o in order:
        i = next((k for k, x in enumerate(cmds) if (x.startswith(o) and not (o == "AT+BIND=" and x == "AT+BIND=?"))
                  or x == o), None)
        pos.append(i)
    seen = [p for p in pos if p is not None]
    c("Set-up commands in the order of the specification (%s)" % S_SLC, seen == sorted(seen),
      " > ".join(o.rstrip("=") for o, p in sorted(zip(order, pos), key=lambda z: (z[1] is None, z[1])) if p is not None))
    c("Service level connection established (%s)" % (SPEC + " section 4.2.1.5"), ok,
      "%d ms (no time limit in the specification; BluForge waits %d s)" % (ms, SLC_WAIT_S) if ok else
      "not complete after %d s; last command: %s" % (SLC_WAIT_S, cmds[-1] if cmds else "none"))
    return checks


def _all_signals(c):
    return [c.get("signal")] + list(c.get("signals") or [])


# ======================================================================================================== run context
class Ctx(cr.Ctx):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.ag = None
        self.all_rx = []              # every command of every AG of the run
        self.slc_opened_t = None
        self.cur = None               # the procedure running now
        self.drops = []               # procedures in which the HF closed the Hands-Free connection unexpectedly

    def _new_ag(self, link):
        ag = hfp_ag.AudioGateway(link, features=hfp_ag.VALIDATION_FEATURES, clock=self.st.now,
                                 log=lambda m: None)
        self.ag = ag
        return ag

    def drop_ag(self):
        if self.ag is not None:
            self.all_rx += self.ag.rx
            try:
                self.ag.link.close()
            except OSError:
                pass
        self.ag = None

    def alive(self):
        """True while the RFCOMM channel of the current AG is open (reads what the HF sent meanwhile)."""
        if self.ag is None:
            return False
        try:
            self.ag.pump(0.05)
            return True
        except hfp_ag.HfpError:
            self.lost()
            return False

    def lost(self):
        """The HF closed the connection while a procedure needed it."""
        self.drops.append(self.cur)
        self.drop_ag()

    def serve(self, seconds):
        """Answer the HF for `seconds`. Returns False if the channel closed."""
        end = self.st.now() + seconds
        while self.st.now() < end:
            try:
                self.ag.pump(0.1)
                self.ag.keep_ringing()
            except hfp_ag.HfpError:
                self.lost()
                return False
        return True

    def open_slc(self):
        """Tester-initiated SLC. Returns (ok, ms, rx) and keeps self.ag; raises StationError if RFCOMM cannot open."""
        ch = self.profile.get("channel")
        if not ch:
            raise StationError("no RFCOMM channel known for the Hands-Free service")
        self.drop_ag()
        self.st.hfp_release_system()
        t0 = self.st.now()
        try:
            link = self.st.rfcomm_connect(ch, 15)
        except OSError as e:
            raise StationError("RFCOMM channel %d: %s" % (ch, e))
        self.profile["rfcomm_ms"] = round(1000 * (self.st.now() - t0))
        ag = self._new_ag(link)
        t1 = self.st.now()
        try:
            ok = ag.establish_slc(SLC_WAIT_S)
        except hfp_ag.HfpError as e:
            self.profile.setdefault("notes", []).append(str(e))
            ok = False
        ms = round(1000 * (self.st.now() - t1))
        rx = list(ag.rx)
        if ok:
            self.serve(1.0)               # the HF's post-SLC commands (AT+CLIP=1, AT+VGS, AT+BIEV ...)
        return ok, ms, rx

    def ensure_slc(self):
        if self.alive() and self.ag.slc:
            return
        ok, _ms, _rx = self.open_slc()
        if not ok:
            raise StationError("the service level connection could not be set up again")


def new_profile(addr, declared=None):
    return {"addr": addr, "name": None, "hf_record": None, "version": None, "channel": None, "sdp_features": None,
            "sdp_feature_names": None, "brsf": None, "hf_brsf_names": None, "codecs": None, "hf_indicators": None,
            "declared": {"dut_can_connect": None, "dut_can_disconnect": None, **(declared or {})}}


def _need_slc(ctx):
    if not ctx.profile["hf_record"]:
        raise Skip(NA, "the DUT has no Hands-Free record")
    ctx.ensure_slc()


# ======================================================================================================== procedures
def p_sdp_record(ctx):
    ok, text = ctx.st.sdp_raw()
    if not ok:
        raise Skip(ERROR, text)
    recs, hf = hf_records(text)
    prof = ctx.profile
    prof["hf_record"] = bool(hf)
    if not hf:
        raise Skip(NA, "the DUT publishes no Hands-Free record (%d SDP record(s) read): it does not support HFP" % len(recs))
    checks, notes = [], []
    if len(hf) > 1:
        notes.append("%d Hands-Free records published (the first one was checked)" % len(hf))
    res, facts = check_hf_record(hf[0])
    for name, ok_, detail, tag in res:
        chk(checks, "%s (%s)" % (name, S_SDP), ok_, detail, ("tester", tag))
    prof["version"] = version_str(facts.get("version"))
    prof["channel"] = facts.get("channel")
    prof["sdp_features"] = facts.get("features")
    prof["sdp_feature_names"] = feature_names(facts["features"]) if isinstance(facts.get("features"), int) else None
    if any(UUID_AG in conf_sdp.raw_classes(r) for r in recs):
        notes.append("the DUT also publishes an Audio Gateway record")
    return checks, notes, {"records": len(recs)}


def p_slc_tester(ctx):
    if not ctx.profile["hf_record"]:
        raise Skip(NA, "no Hands-Free record")
    ok, ms, rx = ctx.open_slc()
    checks = evaluate_slc(ctx.ag or hfp_ag.AudioGateway(None), ctx.profile, rx, ok, ms, "tester")
    notes = ["RFCOMM channel %s opened in %s ms" % (ctx.profile["channel"], ctx.profile.get("rfcomm_ms"))]
    other = [c for _t, c in rx if not any(c.upper().startswith(x) for x in
                                          ("AT+BRSF", "AT+BAC", "AT+CIND", "AT+CMER", "AT+CHLD", "AT+BIND"))]
    if other:
        notes.append("other commands during the set-up: %s" % ", ".join(other[:6]))
    if ctx.ag is not None and not ok:
        ctx.drop_ag()
    return checks, notes, {"slc_ms": ms, "commands": [c for _t, c in rx]}


def _sco_link_checks(checks, codec, info, tagc):
    res = (info or {}).get("result") or {}
    req = (info or {}).get("requested") or {}
    want_air = "CVSD" if codec == 1 else "transparent"
    if codec != 1 and req.get("settings") in ("T1", "T2"):
        tagc = (tagc[0], "%s:%s" % (tagc[1], req["settings"]))     # LINK:2:T2 -> the T2 variant of the test case
    if res:
        chk(checks, "Air coding %s (%s)" % (want_air, S_SYNC), res.get("air_mode") == want_air,
            "%s, %s, interval %s slots, window %s slots" % (res.get("air_mode"), res.get("link_type"),
                                                            res.get("tx_interval_slots"), res.get("retrans_window_slots")),
            tagc)
        if codec != 1:
            chk(checks, "%s uses an eSCO link (%s)" % (CODEC_NAMES[codec], S_SYNC), res.get("link_type") == "eSCO",
                res.get("link_type"), tagc)
    return "settings requested: %s" % (req.get("settings") or "not matched to an HFP set") if req else None


def p_audio(ctx, proc):
    codec = AUDIO_PROCS[proc]
    name = CODEC_NAMES[codec]
    _need_slc(ctx)
    ag = ctx.ag
    neg = ag.codec_negotiation()
    if codec != 1:
        if not neg:
            raise Skip(NA, "codec negotiation is not used (the HF %s), so only CVSD applies" % (
                "did not claim it" if not ag.hf_features & hfp_ag.HF_CODEC_NEG else "sent no AT+BAC"))
        if codec not in ag.hf_codecs:
            raise Skip(NA, "the HF does not list %s in AT+BAC" % name)
    checks, notes = [], []
    tag_acc, tag_link, tag_rel = ("tester", "ACC:%d" % codec), ("tester", "LINK:%d" % codec), ("tester", "RELEASE:%d" % codec)
    ev = {}
    if neg:
        t0 = ctx.st.now()
        r = ag.codec_connection(codec, BCS_WAIT_S)
        ms = round(1000 * (ctx.st.now() - t0))
        if r == "ok":
            ev["bcs_ms"] = ms
        chk(checks, "HF confirms the codec with AT+BCS=%d (%s)" % (codec, S_CODEC), r == "ok",
            {"ok": "%d ms (no time limit in the specification; BluForge waits %d s)" % (ms, BCS_WAIT_S),
             "mismatch": "the HF answered another codec ID", "bac": "the HF sent AT+BAC instead (codec list changed)",
             "timeout": "no AT+BCS within %d s" % BCS_WAIT_S}.get(r, r), tag_acc)
        if r != "ok":
            return checks, notes, ev
    else:
        notes.append("no codec negotiation: CVSD without +BCS")
    t0 = ctx.st.now()
    try:
        sco, ms, mtu = ctx.st.sco_open(name, 10)
    except OSError as e:
        chk(checks, "Voice link set up by the phone (%s)" % S_AUDIO, False, "refused: %s" % e, tag_link)
        return checks, notes, ev
    ev["sco_ms"] = ms
    chk(checks, "Voice link set up by the phone (%s)" % S_AUDIO, True,
        "%d ms (no time limit in the specification)" % ms, tag_link)
    try:
        info = ctx.st.sco_info(t0)
        res = (info or {}).get("result") or {}
        ev["link"] = {k: res.get(k) for k in ("link_type", "air_mode", "tx_interval_slots", "retrans_window_slots",
                                             "rx_packet_len", "tx_packet_len")} if res else None
        ev["settings"] = ((info or {}).get("requested") or {}).get("settings")
        n = _sco_link_checks(checks, codec, info, tag_link)
        if codec != 1:
            st = ((info or {}).get("requested") or {}).get("settings")
            if st in ("T1", "T2"):
                for c in checks:
                    if c["signal"] == tag_link:
                        c.setdefault("signals", []).append((tag_link[0], "%s:%s" % (tag_link[1], st)))
        if n:
            notes.append(n)
        audio = ctx.st.sco_exchange(sco, name, AUDIO_S, service=lambda: ag.pump(0.001))
        ev["audio"] = audio
        if codec != 3:
            chk(checks, "Tester's audio sent on the link (%s)" % S_AUDIO, (audio.get("tx_pct") or 0) >= 90,
                "%s%% of %d s" % (audio.get("tx_pct"), AUDIO_S), tag_link)
        mic = audio.get("rx_bytes", 0) > 0
        if codec == 2:
            mic = audio.get("msbc_frames_ok", 0) > 0
            chk(checks, "Microphone audio from the HF: mSBC frames with the H2 header (%s)" % (SPEC + ", Appendix A"),
                mic, "%s valid frame(s), %s byte(s) outside frames" % (audio.get("msbc_frames_ok"),
                                                                     audio.get("msbc_junk")), tag_link)
        else:
            chk(checks, "Microphone audio received from the HF (full duplex, %s)" % S_AUDIO, mic,
                "%d byte(s)%s" % (audio.get("rx_bytes", 0),
                                  ", level %s dBFS" % audio["rms_dbfs"] if audio.get("rms_dbfs") is not None else ""),
                tag_link)
        if codec != 3 and ctx.op.present:
            heard = ctx.op.ask("A quiet steady tone (%s) was just played on the device. Did you hear it?" % name,
                               ["yes", "no"], timeout=60)
            if heard:
                chk(checks, "Person at the device heard the %s tone (%s)" % (name, S_AUDIO), heard == "yes", heard, tag_acc)
        elif codec != 3:
            notes.append("nobody at the device: whether the tone was heard is not checked")
        else:
            notes.append("no LC3 encoder in BluForge: no audio sent, the content is not checked")
    finally:
        t1 = ctx.st.now()
        ctx.st.sco_close(sco)
    alive = ctx.serve(1.0)
    rel = ctx.st.sco_released(t1)
    chk(checks, "Voice link released by the tester; the service level connection stays up (%s)" % S_AUDIO_REL,
        bool(rel) and alive, ("link closed" if rel else "no disconnection seen") + ("; SLC up" if alive else "; SLC lost"),
        tag_rel)
    return checks, notes, ev


def p_volume(ctx):
    _need_slc(ctx)
    ag = ctx.ag
    if not ag.hf_features & hfp_ag.HF_VOL:
        raise Skip(NA, "the HF does not claim remote volume control")
    checks, notes = [], []
    rx = [c.upper() for _t, c in ctx.all_rx + ag.rx]
    for cmd, what in (("AT+VGS=", "speaker"), ("AT+VGM=", "microphone")):
        got = [x for x in rx if x.startswith(cmd)]
        chk(checks, "HF reports its %s gain (%s, 0-15) (%s)" % (what, cmd.rstrip("="), S_VOLUME),
            (hfp_at.check(got[0])[0] or False) if got else None, got[0] if got else "not reported",
            ("dut", "%s:report" % cmd[3:6]))
    for line, tag in (("+VGS: 9", "VGS"), ("+VGM: 9", "VGM")):
        ag.send(line)
        alive = ctx.serve(1.0)
        chk(checks, "HF accepts %s from the phone (%s)" % (line, S_VOLUME), alive,
            "connection kept" if alive else "connection lost", ("tester", tag))
        if not alive:
            break
    if alive and ctx.op.present:
        n0 = len(ag.rx)
        sco = _call_audio(ctx, notes)              # most devices change the HFP volume only while audio is on
        ans = ctx.op.ask("Press the volume up or down button on the device once or twice, then press 'done' "
                         "('no buttons' if it has none).", ["done", "no buttons"], timeout=90)
        if sco is not None:
            ctx.serve(0.5)
            ctx.st.sco_close(sco)
        if ans == "done":
            ctx.serve(1.0)
            got = [c.upper() for _t, c in ag.rx[n0:] if c.upper().startswith("AT+VGS=")]
            chk(checks, "Volume change on the device reported with AT+VGS (%s)" % S_VOLUME,
                bool(got) and all(hfp_at.check(x)[0] for x in got), ", ".join(got) or "nothing sent", ("dut", "VGS:button"))
        elif ans == "no buttons":
            notes.append("the device has no volume buttons")
    return checks, notes, {"speaker_gain": ag.speaker, "mic_gain": ag.mic}


def _best_codec(ag):
    if ag.codec_negotiation() and hfp_ag.CODEC_MSBC in ag.hf_codecs:
        return 2
    return 1


def _call_audio(ctx, notes):
    """The AG sets up the voice link for an active call (HFP 4.13). Returns the socket or None."""
    codec = _best_codec(ctx.ag)
    if ctx.ag.codec_negotiation():
        if ctx.ag.codec_connection(codec, BCS_WAIT_S) != "ok":
            notes.append("codec connection for the call failed")
            return None
    try:
        sco, _ms, _mtu = ctx.st.sco_open(CODEC_NAMES[codec], 10)
        return sco
    except OSError as e:
        notes.append("voice link for the call: %s" % e)
        return None


def p_indicators(ctx):
    _need_slc(ctx)
    ag = ctx.ag
    checks, notes = [], []
    if not ag.cmer_on:
        raise Skip(INCONC, "the HF turned indicator reporting off (AT+CMER), so no indicator can be sent")
    steps = [("service", 0, "CIEV:service", S_REG), ("service", 1, "CIEV:service", S_REG),
             ("signal", 2, "CIEV:signal", S_SIGNAL), ("signal", 5, "CIEV:signal", S_SIGNAL),
             ("roam", 1, "CIEV:roam", S_REG), ("roam", 0, "CIEV:roam", S_REG),
             ("battchg", 2, "CIEV:battchg", S_BATT), ("battchg", 5, "CIEV:battchg", S_BATT)]
    done = {}
    for name, val, tag, sec in steps:
        if ag.bia_off(name):
            notes.append("%s: turned off by the HF (AT+BIA), not sent" % name)
            continue
        ag.set_ind(name, val)
        alive = ctx.serve(0.5)
        done.setdefault((tag, sec), []).append("%s=%d" % (name, val))
        if not alive:
            chk(checks, "HF accepts +CIEV %s (%s)" % (name, sec), False, "connection lost after %s=%d" % (name, val),
                ("tester", tag))
            return checks, notes, {}
    for (tag, sec), vals in done.items():
        chk(checks, "HF accepts +CIEV %s (%s)" % (tag.split(":")[1], sec), True,
            "%s; connection kept" % ", ".join(vals), ("tester", tag))
    if ag.hf_ind_both():
        enabled = ag.hf_inds or []
        biev = [c.upper() for _t, c in ctx.all_rx + ag.rx if c.upper().startswith("AT+BIEV=")]
        if biev:
            bad = []
            for x in biev:
                try:
                    ind, val = [int(v) for v in x.split("=", 1)[1].split(",")]
                except ValueError:
                    bad.append(x)
                    continue
                if ind not in enabled or (ind == 1 and val not in (0, 1)) or (ind == 2 and not 0 <= val <= 100):
                    bad.append(x)
            chk(checks, "HF indicator values (AT+BIEV) for enabled indicators, in range (%s)" % S_HF_IND, not bad,
                "; ".join(bad) or ", ".join(biev[:4]), ("dut", "BIEV"))
        else:
            notes.append("the HF reported no HF indicator value (AT+BIEV) during the run")
    return checks, notes, {}


def p_call_by_ag(ctx):
    _need_slc(ctx)
    ag = ctx.ag
    checks, notes = [], []
    # 1) a call that the phone rejects while it rings (HFP 4.14: callsetup back to 0)
    ag.ring("+15550000001")
    ok = ctx.serve(2.0)
    if ok and not (ag.answered or ag.rejected):
        ag.set_ind("callsetup", 0)
        ok = ctx.serve(1.0)
        chk(checks, "HF accepts a ringing call rejected on the phone (+CIEV callsetup=0) (%s)" % S_REJECT, ok,
            "connection kept" if ok else "connection lost", ("tester", "AG_REJECT"))
    elif ag.answered or ag.rejected:
        notes.append("the device %s the first call by itself" % ("answered" if ag.answered else "rejected"))
        ag.end_call()
        ok = ctx.serve(1.0)
    if not ok:
        return checks, notes, {}
    # 2) a call answered on the phone, with audio, then ended by the phone
    ag.answered = ag.rejected = ag.hung_up = False
    ag.ring("+15550000001")
    ok = ctx.serve(2.0)
    if ok and not ag.rejected:
        ag.activate_call()
        sco = _call_audio(ctx, notes)
        ok = ctx.serve(2.0)
        if sco is not None:
            ctx.st.sco_close(sco)
        chk(checks, "HF accepts a call answered on the phone (+CIEV call=1, callsetup=0) and its audio (%s)" % S_ANSWER_AG,
            ok, ("connection kept" if ok else "connection lost") + ("; audio link up" if sco is not None else "; no audio link"),
            ("tester", "AG_ANSWER"))
        if sco is None and ok:
            checks[-1]["ok"] = None
    if ok:
        ag.end_call()
        ok = ctx.serve(1.0)
        chk(checks, "HF accepts the end of the call by the phone (+CIEV call=0) (%s)" % S_TERMINATE, ok,
            "connection kept" if ok else "connection lost", ("tester", "END"))
    if ag.clip_on:
        notes.append("caller ID was on (AT+CLIP=1): +CLIP sent with each RING (%s)" % S_CLIP)
    elif ag.hf_features & hfp_ag.HF_CLIP:
        notes.append("the HF claims caller ID but did not turn it on (AT+CLIP=1); allowed")
    return checks, notes, {}


def _ring_until(ctx, pred, timeout):
    end = ctx.st.now() + timeout
    while ctx.st.now() < end and not pred():
        if not ctx.serve(0.3):
            return False
    return True


def p_incoming_answer(ctx):
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs a person to answer and end the call on the device")
    _need_slc(ctx)
    ag = ctx.ag
    checks, notes = [], []
    ag.answered = ag.hung_up = False
    ag.ring("+15550000002")
    ans = ctx.op.ask("The device should be ringing now (its own ring tone or a voice prompt). Answer the call ON THE "
                     "DEVICE (usually a short press of the call button), then press 'done'. Press 'cannot' if it does not "
                     "ring or cannot answer.", ["done", "cannot"], timeout=60)
    alive = _ring_until(ctx, lambda: ag.answered, 5 if ans == "done" else 0.5)
    if ans == "cannot" and not ag.answered:
        ag.end_call()
        ctx.serve(0.5)
        raise Skip(NA, "the person at the device could not answer the call on it")
    chk(checks, "HF answers the call with ATA (%s)" % S_ANSWER, ag.answered if alive else False,
        "ATA received" if ag.answered else ("connection lost" if not alive else "no ATA"), ("dut", "ATA"))
    if not ag.answered:
        ag.end_call()
        ctx.serve(0.5)
        return checks, notes, {}
    sco = _call_audio(ctx, notes)
    ans = ctx.op.ask("Now end the call ON THE DEVICE (press the call button), then press 'done'.", ["done", "cannot"],
                     timeout=60)
    _ring_until(ctx, lambda: ag.hung_up, 5 if ans == "done" else 0.5)
    if sco is not None:
        ctx.st.sco_close(sco)
    if ans == "cannot" and not ag.hung_up:
        notes.append("the person could not end the call on the device")
        ag.end_call()
    else:
        chk(checks, "HF ends the call with AT+CHUP (%s)" % S_TERMINATE, ag.hung_up,
            "AT+CHUP received" if ag.hung_up else "nothing received", ("dut", "CHUP"))
    ctx.serve(0.5)
    return checks, notes, {}


def p_incoming_reject(ctx):
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs a person to reject the call on the device")
    _need_slc(ctx)
    ag = ctx.ag
    checks = []
    ag.rejected = ag.hung_up = ag.answered = False
    ag.ring("+15550000003")
    ans = ctx.op.ask("The device should be ringing again. REJECT the call on the device (often a long press of the call "
                     "button), then press 'done'. Press 'cannot' if the device cannot reject calls.",
                     ["done", "cannot"], timeout=60)
    _ring_until(ctx, lambda: ag.rejected or ag.answered, 5 if ans == "done" else 0.5)
    if ans == "cannot" and not ag.rejected:
        ag.end_call()
        ctx.serve(0.5)
        raise Skip(NA, "the device cannot reject calls")
    chk(checks, "HF rejects the alerting call with AT+CHUP (%s)" % S_REJECT, ag.rejected,
        "AT+CHUP while ringing" if ag.rejected else ("the call was answered instead" if ag.answered else "nothing received"),
        ("dut", "REJECT"))
    ag.end_call()
    ctx.serve(0.5)
    return checks, [], {}


def p_outgoing_redial(ctx):
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs a person to start the redial on the device")
    _need_slc(ctx)
    ag = ctx.ag
    checks, notes = [], []
    ag.redial, ag.dialed = False, None
    ans = ctx.op.ask("Make the device redial the last number (usually a double press of the call button), then press "
                     "'done'. Press 'cannot' if the device has no redial.", ["done", "cannot"], timeout=90)
    _ring_until(ctx, lambda: ag.redial or ag.dialed, 5 if ans == "done" else 0.5)
    if ans == "cannot" and not (ag.redial or ag.dialed):
        raise Skip(NA, "the device has no last number redial")
    chk(checks, "HF asks for the redial with AT+BLDN (%s)" % S_REDIAL, ag.redial,
        "AT+BLDN received" if ag.redial else ("ATD%s; instead" % ag.dialed if ag.dialed else "nothing received"),
        ("dut", "BLDN"))
    if ag.redial or ag.dialed:
        sco = _call_audio(ctx, notes)
        ctx.serve(1.5)
        if sco is not None:
            ctx.st.sco_close(sco)
        ag.end_call()
        ok = ctx.serve(1.0)
        notes.append("the phone reported dialling, alerting, active, then ended the call; connection %s" %
                     ("kept" if ok else "lost"))
    return checks, notes, {}


def p_slc_release_tester(ctx):
    _need_slc(ctx)
    checks = []
    ag = ctx.ag
    ctx.all_rx += ag.rx
    t0 = ctx.st.now()
    err = None
    try:
        ag.link.close()
    except OSError as e:
        err = str(e)
    ctx.ag = None
    ctx.st.pump(1.0)
    chk(checks, "RFCOMM channel closed by the tester (%s)" % S_SLC_REL, err is None,
        "closed in %d ms" % round(1000 * (ctx.st.now() - t0 - 1.0)) if err is None else err, ("tester", "RELEASE"))
    return checks, [], {}


def p_slc_dut_connect(ctx):
    if not ctx.profile["hf_record"]:
        raise Skip(NA, "no Hands-Free record")
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs a person to make the device connect")
    if ctx.profile["declared"].get("dut_can_connect") is False:
        raise Skip(NA, "DUT profile: the device cannot connect by itself")
    ctx.drop_ag()
    try:
        ctx.st.ag_listen_start()
    except StationError as e:
        raise Skip(NOT_RUN, str(e))
    try:
        ctx.ensure_disconnected()
        ans = ctx.op.ask("Make the device connect to this unit now (for example switch it off and on, or take the earbuds "
                         "out of the case). Press 'done' once it is connected, or 'cannot' if it never connects by itself.",
                         ["done", "cannot"], timeout=180)
        link = ctx.st.ag_accept(30 if ans == "done" else 2)
        if link is None:
            if ans == "cannot":
                ctx.profile["declared"]["dut_can_connect"] = False
                raise Skip(NA, "the device cannot connect by itself")
            return [{"name": "Device opens the Hands-Free connection (RFCOMM to the phone's Audio Gateway)", "ok": None,
                     "detail": "no RFCOMM connection from the device within 30 s", "signal": ("dut", "SLC:no3way")}], [], {}
        ag = ctx._new_ag(link)
        t1 = ctx.st.now()
        try:
            ok = ag.establish_slc(SLC_WAIT_S)
        except hfp_ag.HfpError:
            ok = False
        ms = round(1000 * (ctx.st.now() - t1))
        checks = evaluate_slc(ag, ctx.profile, list(ag.rx), ok, ms, "dut")
        if ok:
            ctx.serve(1.0)
        return checks, [], {}
    finally:
        ctx.st.ag_listen_stop()


def p_slc_dut_release(ctx):
    if not ctx.profile["hf_record"]:
        raise Skip(NA, "no Hands-Free record")
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs a person to make the device disconnect")
    if ctx.profile["declared"].get("dut_can_disconnect") is False:
        raise Skip(NA, "DUT profile: the device cannot disconnect by itself")
    ctx.ensure_slc()
    ans = ctx.op.ask("Make the device disconnect now (for example switch it off, or put the earbuds in the case). Press "
                     "'done' once it has disconnected, or 'cannot'.", ["done", "cannot"], timeout=180)
    if ans == "cannot":
        raise Skip(NA, "the device cannot disconnect by itself")
    closed = not _ring_until(ctx, lambda: False, 10)
    checks = []
    chk(checks, "Device closes the Hands-Free connection (%s)" % S_SLC_REL, True if closed else None,
        "RFCOMM channel closed by the device" if closed else "the channel was still open 10 s later", ("dut", "RELEASE"))
    return checks, [], {}


def p_at_syntax(ctx):
    rx = ctx.all_rx + (ctx.ag.rx if ctx.ag else [])
    if not rx:
        raise Skip(NOT_RUN, "the device sent no AT command in this run")
    checks, notes = [], []
    seen, bad, other = {}, [], []
    for _t, c in rx:
        ok, name, why = hfp_at.check(c)
        if ok is None:
            if c.upper() not in other:
                other.append(c.upper())
            continue
        seen[name] = seen.get(name, 0) + 1
        if ok is False and c not in bad:
            bad.append("%s (%s)" % (c, why))
    chk(checks, "Every HFP AT command is well formed (%s)" % S_AT, not bad,
        "; ".join(bad[:4]) if bad else "%d command(s): %s" % (sum(seen.values()), ", ".join(sorted(seen)))
        , ("dut", "AT"))
    if other:
        notes.append("not judged (vendor or non-HFP): %s" % ", ".join(other[:8]))
    return checks, notes, {"commands": seen}


PROCS = {"sdp_record": p_sdp_record, "slc_tester": p_slc_tester,
         "audio_cvsd": lambda c: p_audio(c, "audio_cvsd"), "audio_msbc": lambda c: p_audio(c, "audio_msbc"),
         "audio_lc3swb": lambda c: p_audio(c, "audio_lc3swb"), "volume": p_volume, "indicators": p_indicators,
         "call_by_ag": p_call_by_ag,
         "incoming_answer": p_incoming_answer, "incoming_reject": p_incoming_reject, "outgoing_redial": p_outgoing_redial,
         "slc_release_tester": p_slc_release_tester, "slc_dut_connect": p_slc_dut_connect,
         "slc_dut_release": p_slc_dut_release, "at_syntax": p_at_syntax}
assert set(PROCS) == set(PROCEDURES)


# ======================================================================================================== KPIs
# What a customer reads first: a few measurable key figures, each with a target. A target is a rule of HFP v1.10 where the
# specification states one (the section is named); where it sets no number the target is an industry figure that BluForge
# applies, and the report says so plainly - it is never presented as a spec rule.
KPI_SLC_MS = 1000            # Hands-Free connection ready (RFCOMM + service level connection)
KPI_BCS_MS = 1000            # codec agreed (+BCS -> AT+BCS)
KPI_SCO_MS = 500             # call audio link up
KPI_DROPOUT_MS = 20          # a pause in the microphone audio longer than this is a dropout (an audible gap)
KPI_PKT_ERR_PCT = 1.0        # voice packets damaged or lost (common voice-quality target for packet loss)
INDUSTRY = "industry target (HFP sets no number)"
BELOW = "BELOW TARGET"
NOT_CHECKED = "NOT CHECKED"


def _slots_ms(n):
    return "%.2f ms" % (0.625 * n) if isinstance(n, int) else "?"


def kpis(results, profile):
    """The KPI table of the report, from the evidence the procedures recorded. Returns a list of rows:
    area, kpi, measured, target, source, basis ("spec" or "industry"), verdict (PASS, FAIL, BELOW TARGET, NOT CHECKED,
    NOT APPLICABLE)."""
    rows = []

    def r(area, kpi, measured, target, source, basis, verdict):
        rows.append({"area": area, "kpi": kpi, "measured": measured, "target": target, "source": source, "basis": basis,
                     "verdict": verdict})

    def res(p):
        return results.get(p) or {"verdict": NOT_RUN, "checks": [], "reason": "not run"}

    def ev(p):
        return res(p).get("evidence") or {}

    def why(p):
        x = res(p)
        return x.get("reason") or "not run"

    def skipped(p):
        v = res(p)["verdict"]
        return {NA: NA, NOT_RUN: NOT_CHECKED, ERROR: NOT_CHECKED}.get(v)

    def num(area, kpi, value, limit, unit, src, basis, p, fmt="%s"):
        if value is None:
            r(area, kpi, "not measured (%s)" % why(p) if skipped(p) else "not measured", "%s %s %s" % ("\u2264", limit, unit),
              src, basis, skipped(p) or NOT_CHECKED)
            return
        good = value <= limit
        r(area, kpi, (fmt % value) + " " + unit, "\u2264 %s %s" % (limit, unit), src, basis,
          PASS if good else (FAIL if basis == "spec" else BELOW))

    # --- connection
    slc = ev("slc_tester").get("slc_ms")
    rf = profile.get("rfcomm_ms")
    total = (slc + rf) if isinstance(slc, (int, float)) and isinstance(rf, (int, float)) else None
    if res("slc_tester")["verdict"] == FAIL:
        r("Connection", "Hands-Free connection set-up", "not completed", "completes", S_SLC, "spec", FAIL)
    else:
        num("Connection", "Hands-Free connection ready (link + set-up commands)", total, KPI_SLC_MS, "ms", INDUSTRY,
            "industry", "slc_tester")
    drops = profile.get("link_drops") or []
    ran = [p for p in results if results[p]["verdict"] not in (NOT_RUN, NA)]
    r("Connection", "Unexpected disconnections during the test", "%d" % len(drops) + (
        " (in: %s)" % ", ".join(PROCEDURES[d]["title"] for d in drops if d in PROCEDURES) if drops else ""),
      "0", INDUSTRY, "industry", (PASS if not drops else BELOW) if ran else NOT_CHECKED)

    # --- call audio, per codec
    for p, codec in (("audio_cvsd", 1), ("audio_msbc", 2)):
        name = {1: "Normal voice (CVSD)", 2: "HD voice (mSBC)"}[codec]
        e = ev(p)
        sk = skipped(p)
        if sk:
            r(name, "Call audio", "not measured (%s)" % why(p), "works", S_AUDIO, "spec", sk)
            continue
        if codec == 2:
            agreed = next((c for c in res(p)["checks"] if "AT+BCS" in c["name"]), None)
            r(name, "HD voice agreed for the call (codec negotiation)",
              "yes (AT+BCS=2)" if agreed and agreed["ok"] else ("no: %s" % agreed["detail"] if agreed else "not measured"),
              "agreed", S_CODEC, "spec", PASS if agreed and agreed["ok"] else FAIL)
        if "bcs_ms" in e or codec == 2:
            num(name, "Codec agreement time", e.get("bcs_ms"), KPI_BCS_MS, "ms", INDUSTRY, "industry", p)
        num(name, "Call audio link set-up time", e.get("sco_ms"), KPI_SCO_MS, "ms", INDUSTRY, "industry", p)
        link = e.get("link")
        lc = [c for c in res(p)["checks"] if c["name"].startswith(("Air coding", "mSBC uses an eSCO"))]
        if link:
            meas = "%s, %s air coding, %s interval, %s retransmission window" % (
                link.get("link_type"), link.get("air_mode"), _slots_ms(link.get("tx_interval_slots")),
                _slots_ms(link.get("retrans_window_slots")))
            if e.get("settings"):
                meas += " (settings %s)" % e["settings"]
            tgt = "eSCO, transparent air coding (T1 or T2 settings)" if codec == 2 else "CVSD air coding (S1-S4 or D0-D1)"
            r(name, "Audio link type and settings", meas, tgt, S_SYNC, "spec",
              PASS if lc and all(c["ok"] for c in lc) else FAIL if lc else NOT_CHECKED)
        else:
            r(name, "Audio link type and settings", "not measured (no HCI events seen)", "-", S_SYNC,
              "spec", NOT_CHECKED)
        a = e.get("audio") or {}
        mic = next((c for c in res(p)["checks"] if c["name"].startswith("Microphone audio")), None)
        r(name, "Microphone audio reaches the phone", "yes" if mic and mic["ok"] else "no" if mic else "not measured",
          "yes (two-way audio)", S_AUDIO, "spec",
          PASS if mic and mic["ok"] else FAIL if mic and mic["ok"] is False else NOT_CHECKED)
        if a.get("dropouts") is not None:
            r(name, "Microphone audio dropouts (pauses over %d ms)" % KPI_DROPOUT_MS,
              "%d in %s s (longest pause %s ms)" % (a["dropouts"], a.get("seconds", AUDIO_S), a.get("max_gap_ms")),
              "0", INDUSTRY, "industry", PASS if a["dropouts"] == 0 else BELOW)
        ps = a.get("packet_status")
        m = a.get("msbc") or {}
        if ps:
            bad = sum(ps.values()) - ps["ok"]
            tot = sum(ps.values())
            pct = round(100.0 * bad / tot, 2)
            parts = ", ".join("%d %s" % (ps[k], k.replace("_", " ")) for k in ("possibly_invalid", "partially_lost", "no_data")
                              if ps[k])
            r(name, "Voice packets damaged or lost on the radio link (reported by the radio)",
              "%s %% (%d of %d%s)" % (pct, bad, tot, ": " + parts if parts else ""), "\u2264 %s %%" % KPI_PKT_ERR_PCT,
              INDUSTRY, "industry", PASS if pct <= KPI_PKT_ERR_PCT else BELOW)
        elif codec == 2 and m.get("frame_error_pct") is not None:
            good = m["frame_error_pct"] <= KPI_PKT_ERR_PCT
            r(name, "HD voice frames lost or corrupted", "%s %% (%d lost, %d corrupted of %d)" % (
                m["frame_error_pct"], m["frames_lost"], m["frames_bad"],
                m["frames_ok"] + m["frames_lost"] + m["frames_bad"]),
              "\u2264 %s %%" % KPI_PKT_ERR_PCT, INDUSTRY, "industry", PASS if good else BELOW)
    sk = skipped("audio_lc3swb")
    r("Super wide band voice (LC3-SWB)", "Call audio",
      "not supported by the device" if sk == NA else ("not measured (%s)" % why("audio_lc3swb") if sk else
                                                      res("audio_lc3swb")["verdict"]),
      "works when the device supports it", S_CODEC, "spec",
      sk or res("audio_lc3swb")["verdict"])

    # --- calls, volume, commands
    def proc_row(area, kpi, p, measured_ok, target, sections):
        v = res(p)["verdict"]
        sk = skipped(p)
        if sk:
            r(area, kpi, ("does not apply (%s)" if sk == NA else "not measured (%s)") % why(p), target,
              sections if sections.startswith(SPEC) else "%s %s" % (SPEC, sections), "spec", sk)
            return
        cs = res(p)["checks"]
        okn = sum(1 for c in cs if c["ok"])
        r(area, kpi, measured_ok if v == PASS else "%d of %d steps correct" % (okn, len(cs)), target,
          sections if sections.startswith(SPEC) else "%s %s" % (SPEC, sections), "spec", v if v in (PASS, FAIL) else NOT_CHECKED)

    n = len(res("call_by_ag")["checks"])
    proc_row("Calls", "Calls handled on the phone (rejected, answered, ended)", "call_by_ag",
             "%d of %d handled correctly" % (n, n), "all handled", "sections 4.13.3, 4.14, 4.15")
    proc_row("Calls", "Incoming call answered and ended on the device", "incoming_answer", "works", "works",
             "sections 4.13.2, 4.15")
    proc_row("Calls", "Incoming call rejected on the device", "incoming_reject", "works", "works", S_REJECT)
    proc_row("Calls", "Last number redial from the device", "outgoing_redial", "works", "works", S_REDIAL)
    e = ev("volume")
    proc_row("Volume", "Volume kept in step between phone and device", "volume",
             "speaker %s, microphone %s reported; phone's settings accepted" % (e.get("speaker_gain"), e.get("mic_gain")),
             "gains 0-15 reported and accepted", S_VOLUME)
    proc_row("Phone status", "Network, signal and battery updates accepted", "indicators", "all accepted", "all accepted",
             "sections 4.4, 4.5, 4.7")
    proc_row("Reconnection", "Device reconnects to the phone by itself", "slc_dut_connect", "reconnected",
             "reconnects", S_SLC)
    cmds = ev("at_syntax").get("commands") or {}
    proc_row("Commands", "Commands to the phone correctly formatted", "at_syntax",
             "%d of %d" % (sum(cmds.values()), sum(cmds.values())), "100 %", S_AT)
    return rows


# ======================================================================================================== run
def run(station, operator, procedures=None, declared=None, say=None, emit=None):
    say = say or (lambda *a: None)
    emit = emit or (lambda **k: None)
    unknown = sorted(set(procedures or []) - set(ORDER))
    if unknown:
        raise ValueError("unknown procedure(s): %s" % ", ".join(unknown))
    selected = [p for p in ORDER if procedures is None or p in procedures]
    if procedures is not None and "sdp_record" not in selected:
        selected.insert(0, "sdp_record")          # every other procedure needs the channel and the features
    profile = new_profile(station.addr, declared)
    profile["name"] = station.alias()
    ctx = Ctx(station, operator, profile, say, emit)
    results = {}
    try:
        for p in ORDER:
            title = PROCEDURES[p]["title"]
            ctx.cur = p
            if p not in selected or station.stopped():
                why = "not selected" if p not in selected else "run stopped"
                results[p] = {"procedure": p, "verdict": NOT_RUN, "reason": why, "checks": [], "notes": [], "title": title}
                emit(m="proc_done", procedure=p, verdict=NOT_RUN, reason=why)
                continue
            if p != "sdp_record" and profile["hf_record"] is False:
                results[p] = {"procedure": p, "verdict": NA, "reason": "the DUT has no Hands-Free service", "checks": [],
                              "notes": [], "title": title}
                emit(m="proc_done", procedure=p, verdict=NA)
                continue
            say("*", "procedure: %s" % title)
            emit(m="proc_start", procedure=p, title=title)
            t0 = station.now()
            try:
                checks, notes, evidence = PROCS[p](ctx)
                r = {"procedure": p, "verdict": verdict_of(checks), "checks": checks, "notes": notes, "evidence": evidence}
            except Skip as s:
                r = {"procedure": p, "verdict": s.verdict, "reason": s.reason, "checks": [], "notes": []}
            except StationError as e:
                r = {"procedure": p, "verdict": ERROR, "reason": "tester problem: %s" % e, "checks": [], "notes": []}
            except hfp_ag.HfpError as e:
                ctx.lost()
                r = {"procedure": p, "verdict": FAIL, "reason": "the device closed the connection: %s" % e,
                     "checks": [{"name": "Device keeps the Hands-Free connection", "ok": False, "detail": str(e),
                                 "signal": None}], "notes": []}
            except Exception as e:                    # never let one procedure take the whole run down
                r = {"procedure": p, "verdict": ERROR, "reason": "%s: %s" % (type(e).__name__, e), "checks": [], "notes": []}
            t1 = station.now()
            ctx.windows[p] = (t0, t1)
            r.update({"title": title, "started": round(t0, 3), "duration_s": round(t1 - t0, 1)})
            results[p] = r
            for c in r["checks"]:
                emit(m="check", procedure=p, name=c["name"], ok=c["ok"], detail=c["detail"])
            say("+" if r["verdict"] == PASS else "x" if r["verdict"] == FAIL else "!",
                "%s: %s%s" % (title, r["verdict"], (" - " + r["reason"]) if r.get("reason") else ""))
            emit(m="proc_done", procedure=p, verdict=r["verdict"], reason=r.get("reason"))
    finally:
        ctx.drop_ag()
    profile["link_drops"] = [d for d in ctx.drops if d not in ("slc_release_tester", "slc_dut_release")]
    return {"profile": profile, "procedures": results, "testcases": testcase_verdicts(results, profile),
            "prompts": operator.log, "kpis": kpis(results, profile)}


def _tag_matches(check, tag):
    return tag is not None and any(s is not None and tuple(s) == tuple(tag) for s in _all_signals(check))


def testcase_verdicts(results, profile):
    out = []
    for e in sorted(CATALOG.values(), key=lambda x: x["id"]):
        row = {k: e[k] for k in ("id", "group", "kind", "mapping", "coverage", "note", "procedures", "ts_title", "automation")}
        if not e["procedures"]:
            row.update(verdict=NOT_RUN, basis="not supported: %s" % e["reason"])
            out.append(row)
            continue
        if profile.get("hf_record") is False:
            row.update(verdict=NA, basis="the DUT has no Hands-Free record")
            out.append(row)
            continue
        p = e["procedures"][0]
        r = results.get(p)
        if r is None or r["verdict"] in (NOT_RUN, NA, ERROR):
            row.update(verdict=r["verdict"] if r else NOT_RUN, basis="%s: %s" % (p, (r or {}).get("reason", "not run")))
            out.append(row)
            continue
        cs = [c for c in r["checks"] if _tag_matches(c, e["tag"])]
        if not cs:
            if e["tag"][1] in _VARIANT:
                row.update(verdict=NA, basis="%s: this variant does not apply to the device (its version, features or "
                                             "the link settings used)" % p)
            elif e["tag"] in _ATTENDED:
                row.update(verdict=NOT_RUN, basis="%s: needs a person at the device" % p)
            else:
                row.update(verdict=NOT_RUN if e["tag"] in _PASSIVE else INCONC,
                           basis="%s: no evidence for this test case" % p)
        else:
            v = verdict_of(cs)
            worst = next((c for c in cs if c["ok"] is False), None) or next((c for c in cs if c["ok"] is None), None) or cs[0]
            row.update(verdict=v, basis="%s: %s%s" % (worst["name"], worst["detail"],
                                                       " (+%d more check(s))" % (len(cs) - 1) if len(cs) > 1 else ""))
        out.append(row)
    return out


def tests_for_check(proc, check):
    return [e["id"] for e in sorted(CATALOG.values(), key=lambda x: x["id"])
            if e["procedures"] and e["procedures"][0] == proc and _tag_matches(check, e["tag"])]


counts = cr.counts
