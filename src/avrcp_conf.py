#!/usr/bin/env python3
"""
avrcp_conf.py - AVRCP profile validation: BluForge's own procedures, checked against the AVRCP specification and reported
against the Bluetooth SIG AVRCP test-case IDs. Same framework, verdict rules and report as the A2DP Sink runner
(conf_runner.py); see docs/AVRCP_CONFORMANCE.md.

Roles. BluForge plays the phone: it is the AVRCP Controller (CT) towards the DUT's Target (TG) - it sends PASS THROUGH
volume/play commands, asks for capabilities, registers for notifications and sets the absolute volume - and the Target
towards the DUT's Controller (the DUT's buttons). A headset or speaker usually publishes both records: TG category 2
(volume) and CT category 1 (play/pause/next/previous buttons).

Where each rule comes from (documents read for this file, kept out of the repository):
    AVRCP v1.6.3 (the profile specification)        "spec" below
    AVRCP.TS.p23 (test suite), AVRCP.ICS.p20, Traditional.TCRL.p50 (TCRL package 105p1)
Every check names its spec section. The SIG's test-case titles and procedures are SIG text and are not copied here: only
the IDs (conf_ts_import.py can show the titles from the user's own copy of the test suite).

What BluForge can and cannot drive. BlueZ is the AVRCP stack on the tester side, so BluForge can make it connect and
release the control channel, send PASS THROUGH commands (MediaControl1), set the absolute volume (MediaTransport1.Volume)
and watch what BlueZ itself sends on connection (GetCapabilities(EVENTS_SUPPORTED), RegisterNotification). What BlueZ never
sends (UNIT INFO, SUBUNIT INFO, GetCapabilities(COMPANY_ID), invalid commands) BluForge sends over its own control channel
(avctp_raw.py, procedure protocol_commands). Every verdict rests on the HCI trace (what the DUT actually sent), never on BlueZ's state.
"""
import conf_catalog as a2dp_cat
import conf_runner as cr
import conf_sdp
import conf_trace as tr
import avctp_raw
import avrcp_checks

PASS, FAIL, INCONC, NA, NOT_RUN, ERROR = cr.PASS, cr.FAIL, cr.INCONC, cr.NA, cr.NOT_RUN, cr.ERROR
chk, verdict_of, Skip, StationError, Operator = cr.chk, cr.verdict_of, cr.Skip, cr.StationError, cr.Operator

CATALOG_VERSION = "2026.12-avrcp-1"
DISCLAIMER = a2dp_cat.DISCLAIMER
SPEC = "AVRCP v1.6.3"
TEST_SUITES = {"AVRCP": {"title": "Audio/Video Remote Control Profile", "ts": "AVRCP.TS", "rev_seen": "AVRCP.TS.p23",
                         "ics": "AVRCP.ICS.p20", "tcrl": "Traditional.TCRL.p50", "spec": SPEC}}
TCRL_PACKAGE = "pkg105p1 (Nov 2026)"

# ---- numbers from the specification -----------------------------------------------------------------------------------
UUID_TG, UUID_CT, UUID_CT_CONTROLLER = 0x110C, 0x110E, 0x110F    # spec 8 (service classes); profile ID = 0x110E
L2CAP, AVCTP, OBEX = 0x0100, 0x0017, 0x0008
PSM_AVCTP, PSM_AVCTP_BROWSING = 0x0017, 0x001B
T_RCP_MS, T_MTC_MS, T_MTP_MS = 100, 200, 1000                    # spec 6.2 Timers
SUBUNIT_PANEL = 0x48                                              # PANEL subunit (type 9), ID 0: spec 4.4
SUBUNIT_UNIT = 0xFF
# spec 4.6.1 Table 4.7: operation_ids mandatory in a TG for each category (that BlueZ can send through MediaControl1)
TG_MANDATORY = {1: ("PLAY", "STOP"), 2: ("VOLUME_UP", "VOLUME_DOWN")}
TG_MANDATORY_ALL = {1: ("PLAY", "STOP"), 2: ("VOLUME_UP", "VOLUME_DOWN"), 3: ("CHANNEL_UP", "CHANNEL_DOWN"),
                    4: ("SELECT", "UP", "DOWN", "LEFT", "RIGHT", "ROOT_MENU")}
# spec 4.6.2 Table 4.8: a CT supports at least one operation_id of each category it supports
CT_CATEGORY_OPS = {1: avrcp_checks.CATEGORY_1, 2: avrcp_checks.CATEGORY_2}
OP_IDS = {v: k for k, v in avrcp_checks.OP_NAMES.items()}

S_SDP = SPEC + " section 8, Tables 8.1 and 8.2"
S_CAT = SPEC + " section 4.6"
S_TIMERS = SPEC + " section 6.2 (Timers)"
S_GETCAP = SPEC + " section 6.4.1"
S_NOTIFY = SPEC + " section 6.7.2"
S_VOL = SPEC + " sections 6.13.2 and 6.13.3"
S_VENDOR = SPEC + " section 4.3.1"
S_INFO = SPEC + " section 4.2"
S_INVALID = SPEC + " section 6.15"
S_CONN = SPEC + " sections 4.1.1 and 4.1.2"


def version_tuple(v):
    return None if v is None else (v >> 8, v & 0xFF)


# ======================================================================================================== procedures
PROCEDURES = {
    "sdp_records": {
        "title": "AVRCP SDP records", "automation": "auto", "spec": S_SDP,
        "summary": "Reads every SDP record of the DUT and checks its AVRCP Target and Controller records against the "
                   "specification: service classes, L2CAP PSM 23 with AVCTP and its version, the A/V Remote Control "
                   "profile descriptor with a version, the Supported Features attribute (present, at least one category, "
                   "no reserved bits), and the browsing / cover-art protocol descriptors when the features say so."},
    "control_connect_tester": {
        "title": "Control channel set up by the tester", "automation": "auto", "spec": S_CONN,
        "summary": "Releases the link, connects again and, if the DUT opened AVCTP itself, releases and reconnects just "
                   "AVRCP so that the tester opens the AVCTP control channel. Checks that the DUT accepts it."},
    "get_capabilities": {
        "title": "GetCapabilities answered by the DUT (TG)", "automation": "auto", "spec": S_GETCAP,
        "summary": "Judges the DUT's answer to the GetCapabilities(EVENTS_SUPPORTED) that BlueZ sends on connection: "
                   "a STABLE response within TMTP (1000 ms), the capability ID echoed, a count that matches the list, "
                   "only defined event IDs, and EVENT_VOLUME_CHANGED for a category 2 Target (v1.4 or later)."},
    "register_notification": {
        "title": "Notifications answered by the DUT (TG)", "automation": "auto", "spec": S_NOTIFY,
        "summary": "Judges the DUT's answers to the RegisterNotification commands BlueZ sends: the first answer is an "
                   "INTERIM with the current value (or REJECTED / NOT IMPLEMENTED) within TMTP, never a CHANGED first, "
                   "with the same event ID; the volume value is 7 bits with the top bit clear."},
    "passthrough_tg": {
        "title": "PASS THROUGH commands to the DUT (TG)", "automation": "auto", "spec": S_CAT + " and " + S_TIMERS,
        "summary": "For each category the DUT's Target claims, sends the operation_ids that Table 4.7 makes mandatory "
                   "(category 1: play and stop; category 2: volume up and volume down) as press and release. Each must be "
                   "ACCEPTED, echo the same operation_id and state, and come back within TRCP (100 ms). A volume "
                   "notification after volume up shows the Target reacted."},
    "absolute_volume": {
        "title": "Absolute volume set by the tester", "automation": "auto", "spec": S_VOL,
        "summary": "Sets the absolute volume (SetAbsoluteVolume) to a new value and back, five times. Each response must be "
                   "ACCEPTED with one parameter, top bit clear, within TMTC (200 ms); the value the DUT reports is the one "
                   "it actually set; no Volume Changed notification may follow our own command."},
    "buttons_ct": {
        "title": "Buttons on the DUT (CT)", "automation": "assisted", "spec": S_CAT + " (Table 4.8)",
        "summary": "The operator presses the DUT's media buttons. Each PASS THROUGH press must be released within 2 s "
                   "and addressed to the PANEL subunit; each category the DUT's Controller claims needs at least one of "
                   "its operation_ids. Volume changes made on the DUT must be reported as Volume Changed notifications."},
    "control_release_tester": {
        "title": "Control channel released by the tester", "automation": "auto", "spec": S_CONN,
        "summary": "Releases AVRCP from the tester and checks the AVCTP control channel is closed, then connects again."},
    "protocol_commands": {
        "title": "Information and invalid commands (TG)", "automation": "auto", "spec": S_INFO + ", " + S_INVALID,
        "summary": "Over its own control channel BluForge sends what an ordinary phone rarely sends: UNIT INFO and SUBUNIT INFO, "
                   "GetCapabilities(COMPANY_ID), and commands with an invalid capability, event, PDU ID or volume. The DUT must "
                   "answer the valid ones and reject the invalid ones with the specified error."},
    "dut_initiated_connect": {
        "title": "Control channel set up by the DUT", "automation": "assisted", "spec": S_CONN,
        "summary": "With the link released, the operator makes the DUT connect. Checks the DUT opens the AVCTP control "
                   "channel itself."},
    "dut_initiated_release": {
        "title": "Control channel released by the DUT", "automation": "assisted", "spec": S_CONN,
        "summary": "The operator makes the DUT disconnect. Checks the DUT closes the AVCTP channel (or the link) itself."},
    "dut_commands": {
        "title": "Commands the DUT sent (CT)", "automation": "auto", "spec": S_VENDOR + ", " + S_GETCAP + ", " + S_NOTIFY,
        "summary": "Looks at every AVRCP command the DUT sent during the whole run: AVRCP specific commands use the "
                   "Bluetooth SIG company ID 0x001958 and a parameter length that matches; GetCapabilities asks for a "
                   "defined capability; RegisterNotification names one defined event; SetAbsoluteVolume uses 7 bits; "
                   "UNIT INFO / SUBUNIT INFO are STATUS commands to the unit; and the DUT never answers with the "
                   "invalid-profile (IPID) bit."},
}
ORDER = ["sdp_records", "control_connect_tester", "get_capabilities", "register_notification", "passthrough_tg",
         "absolute_volume", "buttons_ct", "control_release_tester", "protocol_commands", "dut_initiated_connect",
         "dut_initiated_release", "dut_commands"]
assert set(ORDER) == set(PROCEDURES)

GROUPS = {
    "AVRCP/TG/CEC": "control connection establishment, DUT = Target", "AVRCP/CT/CEC": "control connection establishment, DUT = Controller",
    "AVRCP/TG/CRC": "control connection release, DUT = Target", "AVRCP/CT/CRC": "control connection release, DUT = Controller",
    "AVRCP/TG/ICC": "UNIT INFO / SUBUNIT INFO answered by the Target", "AVRCP/CT/ICC": "UNIT INFO / SUBUNIT INFO sent by the Controller",
    "AVRCP/TG/PTT": "PASS THROUGH commands received by the Target", "AVRCP/CT/PTT": "PASS THROUGH commands sent by the Controller",
    "AVRCP/CT/PTH": "press and release / hold timing of the Controller",
    "AVRCP/TG/CFG": "GetCapabilities answered by the Target", "AVRCP/CT/CFG": "GetCapabilities sent by the Controller",
    "AVRCP/TG/NFY": "notifications from the Target", "AVRCP/CT/NFY": "notification registration by the Controller",
    "AVRCP/TG/VLH": "absolute volume, Target side", "AVRCP/CT/VLH": "absolute volume, Controller side",
    "AVRCP/TG/INV": "invalid commands sent to the Target",
    "AVRCP/TG/MDI": "media information (play status, metadata) of the Target", "AVRCP/CT/MDI": "media information requests",
    "AVRCP/TG/PAS": "player application settings of the Target", "AVRCP/CT/PAS": "player application settings",
    "AVRCP/TG/MPS": "media player selection / browsing", "AVRCP/CT/MPS": "media player selection / browsing",
    "AVRCP/TG/CON": "browsing channel", "AVRCP/CT/CON": "browsing channel",
    "AVRCP/TG/RCR": "continuation (long responses)", "AVRCP/CT/RCR": "continuation (long responses)",
    "AVRCP/TG/BGN": "group navigation", "AVRCP/CT/BGN": "group navigation",
    "AVRCP/TG/CA": "cover art", "AVRCP/CT/CA": "cover art",
}

# Every AVRCP test case of Traditional.TCRL.p50 (package 105p1), by group.
TCRL_IDS = {
    "AVRCP/CT/BGN": "BV-01-C BV-02-C",
    "AVRCP/CT/CA": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C BV-09-C BV-11-C BV-13-C BV-15-C BV-17-C BV-18-C",
    "AVRCP/CT/CEC": "BV-01-C BV-02-C", "AVRCP/CT/CFG": "BV-01-C", "AVRCP/CT/CON": "BV-01-C BV-03-C",
    "AVRCP/CT/CRC": "BV-01-C BV-02-C", "AVRCP/CT/ICC": "BV-01-C BV-02-C", "AVRCP/CT/MDI": "BV-01-C BV-03-C BV-06-C",
    "AVRCP/CT/MPS": "BV-01-C BV-03-C BV-04-C BV-05-C BV-06-C BV-08-C BV-11-C", "AVRCP/CT/NFY": "BV-01-C",
    "AVRCP/CT/PAS": "BV-01-C BV-03-C BV-05-C BV-07-C BV-09-C BV-11-C", "AVRCP/CT/PTH": "BV-01-C BV-02-C",
    "AVRCP/CT/PTT": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C", "AVRCP/CT/RCR": "BV-01-C BV-03-C",
    "AVRCP/CT/VLH": "BI-03-C BI-04-C BV-01-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C",
    "AVRCP/TG/BGN": "BV-01-C BV-02-C",
    "AVRCP/TG/CA": "BI-01-C BI-04-C BI-05-C BI-06-C BI-07-C BI-08-C BI-09-C BI-10-C BV-01-C BV-02-C BV-03-C BV-04-C "
                   "BV-05-C BV-06-C BV-08-C BV-10-C BV-12-C BV-14-C BV-16-C",
    "AVRCP/TG/CEC": "BV-01-C BV-02-C", "AVRCP/TG/CFG": "BI-01-C BV-02-C", "AVRCP/TG/CON": "BV-02-C BV-04-C BV-05-C",
    "AVRCP/TG/CRC": "BV-01-C BV-02-C", "AVRCP/TG/ICC": "BV-01-C BV-02-C", "AVRCP/TG/INV": "BI-01-C BI-02-C",
    "AVRCP/TG/MDI": "BV-02-C BV-04-C BV-05-C",
    "AVRCP/TG/MPS": "BI-01-C BI-02-C BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C BV-08-C BV-09-C BV-10-C BV-12-C",
    "AVRCP/TG/NFY": "BI-01-C BV-02-C BV-03-C BV-04-C BV-05-C BV-06-C BV-07-C BV-08-C",
    "AVRCP/TG/PAS": "BI-01-C BI-02-C BI-03-C BI-04-C BI-05-C BV-02-C BV-04-C BV-06-C BV-08-C BV-10-C",
    "AVRCP/TG/PTT": "BV-01-C BV-02-C BV-03-C BV-04-C BV-05-C", "AVRCP/TG/RCR": "BV-02-C BV-04-C",
    "AVRCP/TG/VLH": "BI-01-C BI-02-C BV-01-C BV-02-C BV-03-C BV-04-C",
}

# id -> (procedure, evidence tag, mapping, coverage, note). The tag names the checks a procedure tags for this case.
_COVERED = {
    "AVRCP/TG/CEC/BV-01-C": ("control_connect_tester", ("tester", "CONNECT"), "exact", "full", ""),
    "AVRCP/CT/CEC/BV-02-C": ("control_connect_tester", ("tester", "CONNECT"), "exact", "full", ""),
    "AVRCP/CT/CEC/BV-01-C": ("dut_initiated_connect", ("dut", "CONNECT"), "exact", "full", ""),
    "AVRCP/TG/CEC/BV-02-C": ("dut_initiated_connect", ("dut", "CONNECT"), "exact", "full", ""),
    "AVRCP/TG/CRC/BV-01-C": ("control_release_tester", ("tester", "RELEASE"), "exact", "full", ""),
    "AVRCP/CT/CRC/BV-02-C": ("control_release_tester", ("tester", "RELEASE"), "exact", "full", ""),
    "AVRCP/CT/CRC/BV-01-C": ("dut_initiated_release", ("dut", "RELEASE"), "exact", "full", ""),
    "AVRCP/TG/CRC/BV-02-C": ("dut_initiated_release", ("dut", "RELEASE"), "exact", "full", ""),
    "AVRCP/TG/CFG/BV-02-C": ("protocol_commands", ("tester", "CAP:company"), "exact", "full", ""),
    "AVRCP/TG/CFG/BI-01-C": ("protocol_commands", ("tester", "CAP:invalid"), "exact", "full", ""),
    "AVRCP/TG/ICC/BV-01-C": ("protocol_commands", ("tester", "UNIT INFO"), "exact", "full", ""),
    "AVRCP/TG/ICC/BV-02-C": ("protocol_commands", ("tester", "SUBUNIT INFO"), "exact", "full", ""),
    "AVRCP/TG/NFY/BI-01-C": ("protocol_commands", ("tester", "EVENT:invalid"), "exact", "full", ""),
    "AVRCP/TG/INV/BI-01-C": ("protocol_commands", ("tester", "PDU:invalid"), "exact", "full", ""),
    "AVRCP/TG/VLH/BI-01-C": ("protocol_commands", ("tester", "VOL:short"), "exact", "full", ""),
    "AVRCP/TG/VLH/BI-02-C": ("protocol_commands", ("tester", "VOL:topbit"), "exact", "full", ""),
    "AVRCP/TG/NFY/BV-02-C": ("register_notification", ("tester", "RegisterNotification"), "group", "partial",
                             "the test registers EVENT_TRACK_CHANGED; BluForge judges the INTERIM / CHANGED answers to "
                             "the events BlueZ registers (on a headset: VOLUME_CHANGED)"),
    "AVRCP/TG/VLH/BV-04-C": ("register_notification", ("tester", "RegisterNotification:VOLUME_CHANGED"), "exact", "partial",
                             "the INTERIM is judged here; the CHANGED after a volume change on the DUT is judged in the "
                             "PASS THROUGH and button procedures"),
    "AVRCP/TG/VLH/BV-01-C": ("buttons_ct", ("dut", "VolumeChanged"), "exact", "full", ""),
    "AVRCP/TG/VLH/BV-02-C": ("absolute_volume", ("tester", "SetAbsoluteVolume"), "exact", "full", ""),
    "AVRCP/TG/VLH/BV-03-C": ("absolute_volume", ("tester", "SetAbsoluteVolume"), "exact", "partial",
                             "the volume the DUT reports is checked; the acoustic change is not"),
    "AVRCP/TG/PTT/BV-01-C": ("passthrough_tg", ("tester", "PTT:1"), "exact", "partial",
                             "the mandatory operation_ids (play, stop) are sent and their responses judged; the Target's "
                             "reaction is not judged"),
    "AVRCP/TG/PTT/BV-02-C": ("passthrough_tg", ("tester", "PTT:2"), "exact", "partial",
                             "volume up and volume down are sent and their responses judged; the reaction shows only "
                             "through volume notifications"),
    "AVRCP/CT/PTH/BV-01-C": ("buttons_ct", ("dut", "PTH"), "exact", "full", ""),
    "AVRCP/CT/PTT/BV-01-C": ("buttons_ct", ("dut", "PTT:1"), "exact", "partial",
                             "the test needs every key the DUT's ICS claims; BluForge checks that at least one category 1 "
                             "operation_id arrives (spec 4.6.2)"),
    "AVRCP/CT/PTT/BV-02-C": ("buttons_ct", ("dut", "PTT:2"), "exact", "partial",
                             "as for category 1: at least one category 2 operation_id"),
    "AVRCP/CT/CFG/BV-01-C": ("dut_commands", ("dut", "GetCapabilities"), "exact", "full", ""),
    "AVRCP/CT/NFY/BV-01-C": ("dut_commands", ("dut", "RegisterNotification"), "exact", "full", ""),
    "AVRCP/CT/VLH/BV-03-C": ("dut_commands", ("dut", "RegisterNotification:VOLUME_CHANGED"), "exact", "full", ""),
    "AVRCP/CT/VLH/BV-01-C": ("dut_commands", ("dut", "SetAbsoluteVolume"), "exact", "full", ""),
    "AVRCP/CT/ICC/BV-01-C": ("dut_commands", ("dut", "UNIT INFO"), "exact", "full", ""),
    "AVRCP/CT/ICC/BV-02-C": ("dut_commands", ("dut", "SUBUNIT INFO"), "exact", "full", ""),
}
# feature-dependent cases: no evidence = the DUT does not have the feature (SIG test case mapping table), so NOT APPLICABLE
_FEATURE = {("tester", "CAP:company"): "GetCapabilities", ("tester", "CAP:invalid"): "GetCapabilities",
            ("tester", "EVENT:invalid"): "notifications", ("tester", "PDU:invalid"): "track information (category 1)",
            ("tester", "VOL:short"): "absolute volume", ("tester", "VOL:topbit"): "absolute volume"}
# evidence that only exists if the DUT chooses to do it: no evidence = NOT RUN (not observed), not INCONCLUSIVE
_PASSIVE = {("dut", "GetCapabilities"), ("dut", "RegisterNotification"), ("dut", "RegisterNotification:VOLUME_CHANGED"),
            ("dut", "SetAbsoluteVolume"), ("dut", "UNIT INFO"), ("dut", "SUBUNIT INFO"), ("dut", "VolumeChanged")}

_RAW = "invalid command to a feature of a phone-type device (browsing, player settings, cover art) or to the tester's own Target"
_REASONS = [
    (("/BI-",), _RAW),
    (("AVRCP/TG/PTT/BV-03", "AVRCP/TG/PTT/BV-04"), "category 3 / 4 operation_ids cannot be sent through BlueZ"),
    (("AVRCP/TG/PTT/BV-05", "AVRCP/CT/PTT/BV-05", "AVRCP/CT/PTH/BV-02"), "press and hold is not run yet"),
    (("AVRCP/CT/PTT/BV-03", "AVRCP/CT/PTT/BV-04"), "category 3 / 4 Controllers (tuners, menus) are not a BluForge DUT"),
    (("AVRCP/TG/NFY/",), "needs a media player on the Target (track changes, player settings)"),
    (("/MDI/", "/PAS/", "/MPS/", "/CON/", "/RCR/", "/BGN/", "/CA/"),
     "media-player, browsing and cover-art features of a phone-type device; BluForge tests headsets and speakers"),
    (("AVRCP/CT/VLH/",), "the DUT as volume Controller of the tester needs a Target volume the tester exposes; not run"),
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
            role = tid.split("/")[1]
            cov = _COVERED.get(tid)
            e = {"id": tid, "group": group, "kind": "BI" if "/BI-" in tid else "BV", "role": role, "ts_title": None,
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
    return {"total": len(CATALOG), "coverage": cov, "source": "Traditional.TCRL.p50, TCRL package " + TCRL_PACKAGE}


def merge_imported(titles):
    """Titles from conf_ts_import (the user's own AVRCP.TS copy) -> shown beside each ID. Returns (matched, 0)."""
    n = 0
    for tid, title in (titles or {}).items():
        if tid in CATALOG and isinstance(title, str):
            CATALOG[tid]["ts_title"] = title
            n += 1
    return n, 0


# ======================================================================================================== SDP checks
def _features_text(v, role):
    names = {0: "cat 1", 1: "cat 2", 2: "cat 3", 3: "cat 4", 6: "browsing"}
    names.update({4: "player settings", 5: "group navigation", 7: "multiple players", 8: "cover art"} if role == "TG" else
                 {7: "cover art properties", 8: "cover art image", 9: "cover art thumbnail"})
    return "0x%04X (%s)" % (v, ", ".join(names[b] for b in sorted(names) if v >> b & 1) or "nothing")


def check_avrcp_record(rec, role):
    """One AVRCP record (conf_sdp.parse_raw) of `role` "TG" or "CT" -> (checks [(name, ok, detail)], facts dict).
    ok None = information only. Rules: spec section 8, Tables 8.1 (CT) and 8.2 (TG)."""
    out, facts = [], {}
    classes = conf_sdp.raw_classes(rec)
    if role == "TG":
        out.append(("Service class A/V Remote Control Target (0x110C)", UUID_TG in classes,
                    ", ".join("0x%04X" % c for c in classes)))
    else:
        out.append(("Service class A/V Remote Control (0x110E)", UUID_CT in classes,
                    ", ".join("0x%04X" % c for c in classes)))
    protos = conf_sdp.raw_protocol_list(rec.get(0x0004))
    l2 = next((p for p in protos if p["uuid"] == L2CAP), None)
    psm = (l2 or {}).get("params", [None])[0] if (l2 or {}).get("params") else None
    out.append(("Protocol descriptor: L2CAP on PSM 23 (AVCTP)", psm == PSM_AVCTP,
                "PSM %s" % psm if psm is not None else ("no L2CAP entry" if l2 is None else "no PSM")))
    av = next((p for p in protos if p["uuid"] == AVCTP), None)
    avv = av["params"][0] if av and av["params"] else None
    out.append(("Protocol descriptor: AVCTP with a version", avv is not None,
                "AVCTP %s" % conf_sdp.version_str(avv) if avv is not None else ("no AVCTP entry" if av is None else "no version")))
    facts["avctp_version"] = conf_sdp.version_str(avv)
    prof = next((p for p in conf_sdp.raw_profiles(rec) if p["uuid"] == UUID_CT), None)
    pv = prof["version"] if prof else None
    out.append(("Profile descriptor: A/V Remote Control (0x110E) with a version", pv is not None,
                "AVRCP %s" % conf_sdp.version_str(pv) if pv is not None else
                ("no 0x110E entry: %s" % ", ".join("0x%04X" % p["uuid"] for p in conf_sdp.raw_profiles(rec)) or "none")
                if prof is None else "no version"))
    facts["version"] = pv
    ver = version_tuple(pv)
    if role == "CT":
        if ver is not None and ver >= (1, 6):
            out.append(("Service class A/V Remote Control Controller (0x110F)", UUID_CT_CONTROLLER in classes,
                        "required for a v1.6 Controller record"))
        else:
            out.append(("Service class A/V Remote Control Controller (0x110F)", None,
                        "present" if UUID_CT_CONTROLLER in classes else "absent (judged only for v1.6 records)"))
    feat = rec.get(0x0311)
    if not isinstance(feat, int):
        out.append(("Supported Features (0x0311) present", False, "missing" if feat is None else "not a UINT16"))
        facts["features"] = None
        return out, facts
    facts["features"] = feat
    out.append(("Supported Features (0x0311) present", True, _features_text(feat, role)))
    cats = [b + 1 for b in range(4) if feat >> b & 1]
    facts["categories"] = cats
    out.append(("At least one category supported (%s)" % S_CAT, bool(cats),
                ", ".join("category %d" % c for c in cats) or "no category bit set"))
    rfa = 0xFE00 if role == "TG" else 0xFC30
    out.append(("Reserved feature bits are 0", not feat & rfa,
                "reserved bits set: 0x%04X" % (feat & rfa) if feat & rfa else "none set"))
    if role == "TG" and feat & 0x30 and not feat & 0x1:
        out.append(("Player settings / group navigation only with category 1", None,
                    "bit 4 or 5 set without bit 0 (the specification says bit 0 should be set)"))
    browsing = bool(feat & 0x40)
    facts["browsing"] = browsing
    adds = conf_sdp.raw_additional_protocols(rec)
    brow = [pl for pl in adds if any(p["uuid"] == L2CAP and p["params"][:1] == [PSM_AVCTP_BROWSING] for p in pl)
            and any(p["uuid"] == AVCTP for p in pl)]
    need_browse = browsing or (role == "TG" and ver is not None and ver >= (1, 6) and (1 in cats or 3 in cats))
    if need_browse:
        out.append(("Additional protocol descriptor: browsing channel (L2CAP PSM 27 + AVCTP)", bool(brow),
                    "present" if brow else "missing although %s" % (
                        "the browsing bit is set" if browsing else "a v1.6 Target with category 1 or 3 needs it")))
    elif brow:
        out.append(("Browsing channel descriptor", None, "present (browsing bit not set)"))
    if role == "TG" and feat & 0x100:
        obex = [pl for pl in adds if any(p["uuid"] == OBEX for p in pl)]
        out.append(("Cover art: OBEX protocol descriptor", bool(obex), "present" if obex else "missing although the "
                                                                                              "cover-art bit is set"))
    if avv is not None and ver is not None and ver >= (1, 4) and version_tuple(avv) < (1, 3):
        out.append(("AVCTP version for this AVRCP version", None,
                    "AVCTP %s with AVRCP %s (AVRCP 1.4 and later use AVCTP 1.3 or later)" % (
                        conf_sdp.version_str(avv), conf_sdp.version_str(pv))))
    return out, facts


# ======================================================================================================== trace helpers
def dut_handles(dec, addr):
    hs = dec.handles_of(addr)
    if hs:
        return set(hs)
    av = {m["handle"] for m in dec.avrcp}
    return av if len(av) == 1 else set()


def avrcp_msgs(ctx, t0=None, t1=None):
    dec = ctx.decode()
    if dec is None:
        return None
    hs = dut_handles(dec, ctx.st.addr)
    return [m for m in dec.avrcp if m["handle"] in hs and (t0 is None or m["t"] >= t0) and (t1 is None or m["t"] <= t1)]


def transactions(msgs):
    """Pair AVRCP commands with their responses (same transaction label, other side). NOTIFY commands may get two
    responses (INTERIM then CHANGED). -> [{initiator, cmd, rsps: [...]}] in time order."""
    out, open_ = [], {}
    for m in sorted(msgs, key=lambda x: x["t"]):
        if m["cr"] == "command":
            tx = {"initiator": m["from"], "cmd": m, "rsps": []}
            out.append(tx)
            open_[(m["from"], m["label"])] = tx
        else:
            other = "dut" if m["from"] == "tester" else "tester"
            tx = open_.get((other, m["label"]))
            if tx is not None and tx["cmd"]["opcode"] == m["opcode"]:
                tx["rsps"].append(m)
    return out


def _ms(tx):
    return round(1000 * (tx["rsps"][0]["t"] - tx["cmd"]["t"]), 1) if tx["rsps"] else None


def _vendor(txs, initiator, pdu):
    return [x for x in txs if x["initiator"] == initiator and x["cmd"].get("pdu") == pdu]


# ======================================================================================================== run context
class Ctx(cr.Ctx):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.connect_t = None              # start of the last tester-made connection (BlueZ's exchanges follow it)

    def link_up(self, timeout=30, attempts=3):
        """Connect; a DUT that misses one connection request (it listens only in short windows) is called again."""
        for n in range(attempts):
            try:
                return self.st.connect_device(timeout)
            except StationError:
                if n == attempts - 1:
                    raise
                self.st.pump(1.0)

    def steps(self):
        out = [k["label"] for k in guided_keys(self.profile)] if "buttons_ct" in self.selected and self.profile["ct_record"] else []
        dec = self.profile["declared"]
        if "dut_initiated_connect" in self.selected and dec.get("dut_can_connect") is not False:
            out.append(self.step_name(STEP_CONNECT, "Connect"))
        if "dut_initiated_release" in self.selected and dec.get("dut_can_disconnect") is not False:
            out.append(self.step_name(STEP_RELEASE, "Disconnect"))
        return out

    def ensure_avrcp(self, timeout=20):
        if self.st.avrcp_connected():
            return
        if not self.st.connected():
            self.link_up(30)
        if not self.st.wait(self.st.avrcp_connected, 8):
            self.st.connect_avrcp(timeout)
        if not self.st.wait(self.st.avrcp_connected, timeout):
            raise StationError("AVRCP did not connect")


def new_profile(addr, declared=None):
    return {"addr": addr, "name": None, "tg_record": None, "ct_record": None, "tg_version": None, "ct_version": None,
            "avctp_version": None, "tg_features": None, "ct_features": None, "tg_categories": [], "ct_categories": [],
            "browsing": None, "events_supported": None,
            "declared": {"dut_can_connect": None, "dut_can_disconnect": None, **(declared or {})}}


def _need(ctx, role):
    if not ctx.profile["%s_record" % role.lower()]:
        raise Skip(NA, "the DUT publishes no AVRCP %s record" % ("Target" if role == "TG" else "Controller"))


# ======================================================================================================== procedures
def p_sdp_records(ctx):
    ok, text = ctx.st.sdp_raw()
    if not ok:
        raise Skip(ERROR, text)
    recs = conf_sdp.parse_raw(text)
    tg = [r for r in recs if UUID_TG in conf_sdp.raw_classes(r)]
    ct = [r for r in recs if UUID_TG not in conf_sdp.raw_classes(r)
          and {UUID_CT, UUID_CT_CONTROLLER} & set(conf_sdp.raw_classes(r))]
    prof = ctx.profile
    prof["tg_record"], prof["ct_record"] = bool(tg), bool(ct)
    if not tg and not ct:
        raise Skip(NA, "the DUT publishes no AVRCP record (%d SDP record(s) read): it does not support AVRCP" % len(recs))
    checks, notes = [], []
    for role, rs in (("TG", tg), ("CT", ct)):
        if not rs:
            notes.append("no AVRCP %s record" % ("Target" if role == "TG" else "Controller"))
            continue
        if len(rs) > 1:
            notes.append("%d %s records published (the first one was checked)" % (len(rs), role))
        res, facts = check_avrcp_record(rs[0], role)
        for name, ok_, detail in res:
            if ok_ is None:
                notes.append("%s %s: %s" % (role, name, detail))
            else:
                chk(checks, "%s record: %s" % (role, name), ok_, detail)
        key = role.lower()
        prof["%s_version" % key] = conf_sdp.version_str(facts.get("version"))
        prof["%s_version_raw" % key] = facts.get("version")
        prof["%s_features" % key] = facts.get("features")
        prof["%s_categories" % key] = facts.get("categories") or []
        prof["avctp_version"] = prof["avctp_version"] or facts.get("avctp_version")
        if role == "TG":
            prof["browsing"] = facts.get("browsing")
    return checks, notes, {"records": len(recs)}


def p_control_connect_tester(ctx):
    if not (ctx.profile["tg_record"] or ctx.profile["ct_record"]):
        raise Skip(NA, "no AVRCP record")
    checks, notes = [], []
    if ctx.decode() is None:
        raise Skip(INCONC, "no HCI trace: who opened AVCTP cannot be told")
    ctx.ensure_disconnected()
    t0 = ctx.st.now()
    ctx.connect_t = t0
    try:
        ctx.link_up(30)
    except StationError as e:
        raise Skip(INCONC, "the DUT did not answer the connection request (3 attempts: %s)" % e)
    up = ctx.st.wait(ctx.st.avrcp_connected, 15)
    ctx.st.pump(1.0)
    first = [c for c in ctx.decode().avctp_channels(ctx.st.addr) if c["opened_t"] and c["opened_t"] >= t0]
    if first and first[0]["initiator"] == "dut":
        notes.append("after the link came up the DUT opened AVCTP itself; AVRCP was released and connected again "
                     "so that the tester opens it")
        t1 = ctx.st.now()
        try:
            ctx.st.disconnect_avrcp(15)
            ctx.st.wait(lambda: not ctx.st.avrcp_connected(), 10)
            ctx.st.pump(1.0)
            t0 = ctx.st.now()
            ctx.connect_t = t0
            ctx.st.connect_avrcp(20)
        except StationError as e:
            notes.append("reconnect AVRCP: %s" % e)
        up = ctx.st.wait(ctx.st.avrcp_connected, 15)
        ctx.st.pump(1.0)
        if not [c for c in ctx.decode().avctp_channels(ctx.st.addr) if c["closed_t"] and c["closed_t"] >= t1]:
            notes.append("BlueZ did not close the AVCTP channel when AVRCP was released")
    dec = ctx.decode()
    refused = [c for c in dec.avctp_channels(ctx.st.addr) if c["refused"] is not None and c["initiator"] == "tester"
               and c.get("refused_t", 0) >= t0]
    mine = [c for c in dec.avctp_channels(ctx.st.addr, ) if c["opened_t"] and c["opened_t"] >= t0]
    tag = ("tester", "CONNECT")
    if refused:
        chk(checks, "DUT accepts the AVCTP control channel opened by the tester", False,
            "L2CAP connection refused, result 0x%04x" % refused[-1]["refused"], tag)
    elif mine and mine[0]["initiator"] == "tester":
        chk(checks, "DUT accepts the AVCTP control channel opened by the tester", True, "PSM 23 channel opened", tag)
    elif mine:
        chk(checks, "DUT accepts the AVCTP control channel opened by the tester", None,
            "the DUT opened AVCTP again before the tester could", tag)
    else:
        chk(checks, "DUT accepts the AVCTP control channel opened by the tester", None,
            "no AVCTP channel set-up in the trace", tag)
    chk(checks, "AVRCP control connection established", up, "BlueZ reports AVRCP connected" if up else
        "BlueZ never reported AVRCP connected")
    return checks, notes, {}


def p_get_capabilities(ctx):
    _need(ctx, "TG")
    ver = version_tuple(ctx.profile.get("tg_version_raw"))
    if ver is not None and ver < (1, 3):
        raise Skip(NA, "AVRCP %s Target: GetCapabilities exists from v1.3" % ctx.profile["tg_version"])
    ctx.ensure_avrcp()
    ctx.st.pump(1.0)
    msgs = avrcp_msgs(ctx, ctx.connect_t)
    if msgs is None:
        raise Skip(INCONC, "no HCI trace")
    checks, notes = [], []
    tag = ("tester", "GetCapabilities")
    txs = _vendor(transactions(msgs), "tester", 0x10)
    if not txs:
        chk(checks, "DUT answers GetCapabilities", None, "BlueZ sent no GetCapabilities after the connection", tag)
        return checks, notes, {}
    cats = ctx.profile["tg_categories"]
    for x in txs[:2]:
        cmd = x["cmd"]
        cap = cmd.get("capability_id")
        what = {tr.CAP_EVENTS_SUPPORTED: "EVENTS_SUPPORTED", tr.CAP_COMPANY_ID: "COMPANY_ID"}.get(cap, "0x%02x" % (cap or 0))
        if not x["rsps"]:
            chk(checks, "DUT answers GetCapabilities(%s)" % what, False, "no response", tag)
            continue
        r = x["rsps"][0]
        ms = _ms(x)
        chk(checks, "Response within TMTP (%d ms, %s)" % (T_MTP_MS, S_TIMERS), ms <= T_MTP_MS, "%.0f ms" % ms, tag)
        if r["ctype"] in ("NOT_IMPLEMENTED", "REJECTED"):
            mandatory = 1 in cats
            chk(checks, "GetCapabilities(%s) is implemented" % what, False if mandatory else True,
                "%s; %s" % (r["ctype"], "mandatory for a category 1 Target (spec Table 4.5, C11)" if mandatory else
                            "allowed: optional for a Target without category 1 (spec Table 4.5, C11)"), tag)
            continue
        chk(checks, "Response type STABLE (answer to a STATUS command)", r["ctype"] == "STABLE", r["ctype"], tag)
        chk(checks, "Capability ID echoed", r.get("capability_id") == cap,
            "asked 0x%02x, answered %s" % (cap or 0, "0x%02x" % r["capability_id"] if r.get("capability_id") is not None
                                           else "nothing"), tag)
        chk(checks, "Capability count matches the list", bool(r.get("capabilities_len_ok")) and r.get("params_complete", False),
            "count %s, %d byte(s) of list" % (r.get("capability_count"), max(0, len(r.get("params") or b"") - 2)), tag)
        if cap == tr.CAP_EVENTS_SUPPORTED and r.get("capabilities") is not None:
            ev = [e for e in r["capabilities"] if isinstance(e, int)]
            ctx.profile["events_supported"] = [tr.AVRCP_EVENTS.get(e, "0x%02x" % e) for e in ev]
            bad = [e for e in ev if e not in tr.AVRCP_EVENTS]
            chk(checks, "Only defined event IDs (spec Appendix H)", not bad,
                ", ".join(ctx.profile["events_supported"]) or "none", tag)
            if 2 in cats and (ver is None or ver >= (1, 4)):
                chk(checks, "Category 2 Target lists EVENT_VOLUME_CHANGED (spec Table 4.5, C3)",
                    tr.EVENT_VOLUME_CHANGED in ev, "listed" if tr.EVENT_VOLUME_CHANGED in ev else "not listed", tag)
            if len(ev) < 2:
                notes.append("the DUT lists %d event(s); %s expects at least two (a recommendation, not judged)"
                             % (len(ev), S_GETCAP))
        if cap == tr.CAP_COMPANY_ID and r.get("capabilities"):
            chk(checks, "First company ID is the Bluetooth SIG 0x001958", r["capabilities"][0] == tr.BT_SIG_COMPANY.hex(),
                ", ".join(r["capabilities"]), tag)
    return checks, notes, {"events": ctx.profile["events_supported"]}


def p_register_notification(ctx):
    _need(ctx, "TG")
    ctx.ensure_avrcp()
    ctx.st.pump(1.5)
    msgs = avrcp_msgs(ctx, ctx.connect_t)
    if msgs is None:
        raise Skip(INCONC, "no HCI trace")
    txs = _vendor(transactions(msgs), "tester", 0x31)
    if not txs:
        if ctx.profile["events_supported"] == []:
            raise Skip(NA, "the DUT listed no events, so nobody registers for one")
        raise Skip(INCONC, "BlueZ registered for no event after the connection")
    checks, notes = [], []
    supported = ctx.profile["events_supported"] or []
    seen = set()
    for x in txs:
        ev = x["cmd"].get("event")
        name = tr.AVRCP_EVENTS.get(ev, "0x%02x" % (ev or 0))
        if name in seen:
            continue
        seen.add(name)
        tag = ("tester", "RegisterNotification:" + name)      # also counts for ("tester", "RegisterNotification")

        def c(label, ok, detail):
            chk(checks, "%s: %s" % (name, label), ok, detail, tag)
        if not x["rsps"]:
            c("DUT answers", False, "no response")
            continue
        r0 = x["rsps"][0]
        ms = _ms(x)
        c("first response within TMTP (%d ms)" % T_MTP_MS, ms <= T_MTP_MS, "%.0f ms" % ms)
        if r0["ctype"] in ("REJECTED", "NOT_IMPLEMENTED"):
            listed = name in supported
            c("registration accepted", False if listed else True,
              "%s although the DUT listed the event" % r0["ctype"] if listed else "%s (allowed, %s)" % (r0["ctype"], S_NOTIFY))
            continue
        c("first response is INTERIM (%s)" % S_NOTIFY, r0["ctype"] == "INTERIM", r0["ctype"])
        c("event ID echoed", r0.get("event") == ev, "asked 0x%02x, answered %s" % (ev or 0, "none" if r0.get("event") is None else "0x%02x" % r0["event"]))
        if ev == tr.EVENT_VOLUME_CHANGED and r0["ctype"] == "INTERIM":
            okv = r0.get("param_len") == 2 and r0.get("params_complete") and not r0.get("volume_top_bit")
            c("volume in the INTERIM: 7 bits, top bit clear (%s)" % S_VOL, bool(okv),
              "volume %s, %s parameter byte(s)%s" % (r0.get("volume"), r0.get("param_len"),
                                                      ", top bit set" if r0.get("volume_top_bit") else ""))
        changed = [r for r in x["rsps"][1:] if r["ctype"] == "CHANGED"]
        if changed:
            notes.append("%s: CHANGED %s" % (name, ", ".join(str(r.get("volume", "")) or "-" for r in changed)))
    return checks, notes, {"events_registered": sorted(seen)}


def _passthrough_check(checks, ctx, key, cat, t0):
    msgs = avrcp_msgs(ctx, t0) or []
    txs = [x for x in transactions(msgs) if x["initiator"] == "tester" and x["cmd"].get("op_id") == OP_IDS[key]]
    tag = ("tester", "PTT:%d" % cat)
    if not txs:
        chk(checks, "%s: tester's PASS THROUGH reached the air" % key, None, "BlueZ sent nothing", tag)
        return
    for x in txs[:2]:
        st = x["cmd"]["state"]
        label = "%s %s" % (key, st)
        if not x["rsps"]:
            chk(checks, "%s answered" % label, False, "no response", tag)
            continue
        r = x["rsps"][0]
        ms = _ms(x)
        if r["ctype"] == "NOT_IMPLEMENTED":
            chk(checks, "%s ACCEPTED" % label, False, "NOT IMPLEMENTED: mandatory for a category %d Target (%s, "
                                                       "Table 4.7)" % (cat, S_CAT), tag)
        elif r["ctype"] == "REJECTED":
            chk(checks, "%s ACCEPTED" % label, None, "REJECTED (implemented, refused in the current state)", tag)
        else:
            chk(checks, "%s ACCEPTED" % label, r["ctype"] == "ACCEPTED", r["ctype"], tag)
        chk(checks, "%s: operation_id and state echoed" % label,
            r.get("op_id") == x["cmd"]["op_id"] and r.get("state") == st,
            "answered %s %s" % (avrcp_checks.OP_NAMES.get(r.get("op_id"), r.get("op_id")), r.get("state")), tag)
        chk(checks, "%s: response within TRCP (%d ms)" % (label, T_RCP_MS), ms <= T_RCP_MS,
            "%.0f ms (measured at the tester's HCI)" % ms, tag)


def p_passthrough_tg(ctx):
    _need(ctx, "TG")
    cats = ctx.profile["tg_categories"]
    todo = [c for c in cats if c in TG_MANDATORY]
    if not todo:
        raise Skip(NA if cats else INCONC, "the Target claims %s: no operation_id BluForge can send" % (
            ", ".join("category %d" % c for c in cats) or "no category"))
    ctx.ensure_avrcp()
    checks, notes = [], []
    for c in [c for c in cats if c not in TG_MANDATORY]:
        notes.append("category %d operation_ids (%s) cannot be sent through BlueZ: not checked" % (
            c, ", ".join(TG_MANDATORY_ALL[c])))
    for cat in todo:
        for key in TG_MANDATORY[cat]:
            t0 = ctx.st.now()
            try:
                ctx.st.passthrough(key)
            except StationError as e:
                chk(checks, "%s sent" % key, None, "tester could not send it: %s" % e, ("tester", "PTT:%d" % cat))
                continue
            ctx.st.pump(1.2)
            _passthrough_check(checks, ctx, key, cat, t0)
            if key == "VOLUME_UP":
                ch = [n for n in avrcp_checks.volume_notifications(avrcp_msgs(ctx, t0) or []) if n["ctype"] == "CHANGED"]
                notes.append("after VOLUME_UP the DUT %s" % ("reported a new volume: %s" % ", ".join(
                    str(n["volume"]) for n in ch) if ch else "sent no Volume Changed notification"))
    return checks, notes, {}


VOLUME_COMMANDS = 10             # an even number; the answer time is their average


def p_absolute_volume(ctx):
    _need(ctx, "TG")
    ver = version_tuple(ctx.profile.get("tg_version_raw"))
    if 2 not in ctx.profile["tg_categories"]:
        raise Skip(NA, "the Target does not claim category 2")
    if ver is not None and ver < (1, 4):
        raise Skip(NA, "AVRCP %s Target: absolute volume exists from v1.4" % ctx.profile["tg_version"])
    ctx.ensure_avrcp()
    vol = ctx.st.transport_volume()
    if vol is None:
        try:
            ctx.st.connect_a2dp(30)
            ctx.st.wait(lambda: ctx.st.transport_volume() is not None, 10)
        except StationError:
            pass
        vol = ctx.st.transport_volume()
    if vol is None:
        raise Skip(NOT_RUN, "no A2DP transport with a Volume: BlueZ sends SetAbsoluteVolume only through it")
    checks, notes = [], []
    tag = ("tester", "SetAbsoluteVolume")
    target = vol - 16 if vol >= 16 else vol + 16
    steps = []
    for n, want in enumerate((target, vol) * (VOLUME_COMMANDS // 2)):          # the last one puts the volume back
        t0 = ctx.st.now()
        ctx.st.set_volume(want)
        ctx.st.wait(lambda: any(m["from"] == "dut" and m.get("pdu") == 0x50 and m["cr"] == "response"
                                for m in avrcp_msgs(ctx, t0) or []), 3)
        ctx.st.pump(1.5 if n < 2 else 0.5)             # room for a (forbidden) CHANGED notification
        r = avrcp_checks.set_volume_step(avrcp_msgs(ctx, t0) or [], want, t0, ctx.st.now())
        steps.append(r)
        if n > 1 and r["verdict"] == "pass" and (r.get("response_ms") or 0) <= T_MTC_MS:
            continue                                      # a repeat for the average: listed as a check only when it goes wrong
        if r["verdict"] == "not_sent":
            notes.append("volume %d: %s" % (want, r["reason"]))
            continue
        chk(checks, "SetAbsoluteVolume %d: response ACCEPTED, 1 parameter, top bit clear; no CHANGED after it (%s)"
            % (want, S_VOL), r["verdict"] == "pass", "; ".join(r["problems"]) or "DUT set %s" % r.get("actually_set"), tag)
        if r.get("response_ms") is not None:
            chk(checks, "SetAbsoluteVolume %d: response within TMTC (%d ms)" % (want, T_MTC_MS),
                r["response_ms"] <= T_MTC_MS, "%.0f ms (measured at the tester's HCI)" % r["response_ms"], tag)
        if r.get("note"):
            notes.append(r["note"])
    if not checks:
        chk(checks, "DUT answers SetAbsoluteVolume", None, "BlueZ never sent SetAbsoluteVolume", tag)
    return checks, notes, {"steps": steps, "restored_volume": vol}


STEP_CONNECT, STEP_RELEASE = cr.STEP_CONNECT, cr.STEP_RELEASE
KEY_LABELS = {"PLAY": "Play", "PAUSE": "Pause", "STOP": "Stop", "FORWARD": "Next track", "BACKWARD": "Previous track",
              "VOLUME_UP": "Volume up", "VOLUME_DOWN": "Volume down", "FAST_FORWARD": "Fast forward", "REWIND": "Rewind", "MUTE": "Mute"}
GUIDED_KEYS = [
    {"label": "Play / Pause", "action": "play", "keys": ("PLAY", "PAUSE", "STOP"), "cat": 1, "hint": "Usually the main or multi-function button, one short press."},
    {"label": "Next track", "action": "next", "keys": ("FORWARD",), "cat": 1,
     "hint": "If there is no separate button, see the device's manual: often hold volume +, or press play / pause twice."},
    {"label": "Previous track", "action": "previous", "keys": ("BACKWARD",), "cat": 1,
     "hint": "If there is no separate button, see the device's manual: often hold volume -, or press play / pause three times."},
    {"label": "Volume up", "action": "volume_up", "keys": ("VOLUME_UP",), "cat": 2, "hint": "One short press."},
    {"label": "Volume down", "action": "volume_down", "keys": ("VOLUME_DOWN",), "cat": 2, "hint": "One short press."},
]
KEY_STEP_S = 60


def guided_keys(profile):
    """The buttons to ask for: those of the categories the DUT's Controller claims, and volume when its Target has a volume."""
    cats = set(profile["ct_categories"]) | ({2} if 2 in profile["tg_categories"] else set())
    return [k for k in GUIDED_KEYS if k["cat"] in cats] or GUIDED_KEYS


def _guide_buttons(ctx):
    """Ask for one button at a time; each step ends by itself when the command arrives. -> [{button, result, received}]"""
    out, unanswered = [], 0
    for k in guided_keys(ctx.profile):
        t1 = ctx.st.now()
        seen, told = [], set()

        def detect():
            msgs = avrcp_msgs(ctx, t1) or []
            for p in avrcp_checks.button_presses(msgs):
                if p["released_after_s"] is None and ctx.st.now() - p["t"] < avrcp_checks.RELEASE_WITHIN_S + 0.5:
                    continue                                  # still held down
                if p["key"] in k["keys"]:
                    seen.append(KEY_LABELS.get(p["key"], p["key"]))
                    return True
                if p["t"] not in told:
                    told.add(p["t"])
                    ctx.op.note("Received: %s. Please press %s." % (KEY_LABELS.get(p["key"], p["key"]), k["label"]))
            if k["cat"] == 2:                                 # many devices change their own volume and report it instead
                vol = [n for n in avrcp_checks.volume_notifications(msgs) if n["ctype"] == "CHANGED"]
                if vol:
                    seen.append("volume reported as %s of 127" % vol[-1]["volume"])
                    return True
            return False
        try:
            ans = ctx.act(k["action"], k["label"], "Press %s on the device once." % k["label"], ["nothing happened", "no such button"],
                          detect, KEY_STEP_S, hint=k["hint"], labels={"nothing happened": "I pressed it, nothing happened",
                                                                      "no such button": "My device has no such button"})
        except Skip as e:                                     # this command could not be started: the next one may
            out.append({"button": k["label"], "result": "not run", "received": e.reason})
            continue
        result = {Operator.DETECTED: "received", "no such button": "not on device", "nothing happened": "pressed, not received"}.get(
            ans, "command run, nothing received" if ctx.op.control.mode == "ssh" else "no press detected")
        out.append({"button": k["label"], "result": result, "received": seen[-1] if seen else ""})
        unanswered = unanswered + 1 if ans is None and ctx.op.person else 0
        if unanswered == 2:
            ctx.operator_ready = "the operator stopped responding"
            break
        ctx.st.pump(1.2)                                      # time to read "Confirmed" on the screen
    return out


def p_buttons_ct(ctx):
    _need(ctx, "CT")
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs an operator to press the DUT's buttons")
    ctx.ensure_avrcp()
    ctx.need_operator("to press the DUT's buttons")
    if ctx.decode() is None:
        raise Skip(INCONC, "no HCI trace")
    ctx.ensure_avrcp()                                        # the DUT may have dropped the link while we waited
    t0 = ctx.st.now()
    guided = _guide_buttons(ctx)
    if guided and all(g["result"] == "not on device" for g in guided):
        raise Skip(NA, "operator: the DUT has no media buttons")
    if guided and all(g["result"] == "not run" for g in guided):
        raise Skip(NOT_RUN, guided[0]["received"])
    if all(g["result"] == "no press detected" for g in guided):
        raise Skip(NOT_RUN, "no button press was detected")
    ctx.st.pump(1.0)
    msgs = avrcp_msgs(ctx, t0)
    if msgs is None:
        raise Skip(INCONC, "no HCI trace")
    checks, notes = [], []
    presses = avrcp_checks.button_presses(msgs)
    seen = sorted({p["key"] for p in presses})
    late = [p for p in presses if p["released_after_s"] is None or p["released_after_s"] > avrcp_checks.RELEASE_WITHIN_S]
    if presses:
        chk(checks, "Every press is released within %.0f s" % avrcp_checks.RELEASE_WITHIN_S, not late,
            "%d press(es): %s" % (len(presses), ", ".join("%s %s" % (p["key"], "%.2f s" % p["released_after_s"]
                                                                       if p["released_after_s"] is not None else "never released")
                                                          for p in presses)), ("dut", "PTH"))
        cmds = [m for m in msgs if m["from"] == "dut" and m["cr"] == "command" and "op_id" in m]
        bad = [m for m in cmds if m["subunit"] != SUBUNIT_PANEL or m["ctype"] != "CONTROL"]
        chk(checks, "PASS THROUGH sent as CONTROL to the PANEL subunit (%s)" % (SPEC + " section 4.4"), not bad,
            "%d command(s)%s" % (len(cmds), "; %d wrong" % len(bad) if bad else ""), ("dut", "PTH"))
    else:
        chk(checks, "DUT sent PASS THROUGH presses", None, "no button press reached the tester", ("dut", "PTH"))
    vols = [n for n in avrcp_checks.volume_notifications(msgs) if n["ctype"] == "CHANGED"]
    for cat in [c for c in ctx.profile["ct_categories"] if c in CT_CATEGORY_OPS]:
        got = [k for k in seen if k in CT_CATEGORY_OPS[cat]]
        detail = "seen: %s" % (", ".join(got) or "none")
        if cat == 2 and not got and vols:
            detail += "; the volume buttons changed the DUT's own volume instead (%d notification(s))" % len(vols)
        chk(checks, "Category %d Controller sends at least one category %d operation_id (%s)" % (cat, cat, S_CAT),
            True if got else None, detail, ("dut", "PTT:%d" % cat))
    if ctx.profile["tg_record"]:
        if vols:
            bad = [n for n in vols if n["volume"] is None]
            chk(checks, "Volume changed on the DUT is reported (Volume Changed notification)", not bad,
                ", ".join(str(n["volume"]) for n in vols), ("dut", "VolumeChanged"))
        else:
            notes.append("no Volume Changed notification while the buttons were pressed")
    others = [k for k in seen if k not in avrcp_checks.CATEGORY_1 + avrcp_checks.CATEGORY_2]
    if others:
        notes.append("other operation_ids seen: %s" % ", ".join(others))
    vols = {g["button"]: g["received"] for g in guided if g["result"] == "received" and g["received"].startswith("volume")}
    if len(vols) == 2 and len(set(vols.values())) == 1:
        notes.append("the DUT reported the same volume after Volume up and after Volume down (%s)" % list(vols.values())[0].replace("volume reported as ", ""))
    return checks, notes, {"keys_seen": seen, "presses": presses, "guided": guided}


def p_control_release_tester(ctx):
    if not (ctx.profile["tg_record"] or ctx.profile["ct_record"]):
        raise Skip(NA, "no AVRCP record")
    ctx.ensure_avrcp()
    if ctx.decode() is None:
        raise Skip(INCONC, "no HCI trace")
    checks, notes = [], []
    t0 = ctx.st.now()
    try:
        ctx.st.disconnect_avrcp(15)
    except StationError as e:
        notes.append("release: %s" % e)
    down = ctx.st.wait(lambda: not ctx.st.avrcp_connected(), 10)
    ctx.st.pump(1.0)
    dec = ctx.decode()
    closed = [c for c in dec.avctp_channels(ctx.st.addr) if c["closed_t"] and c["closed_t"] >= t0]
    tag = ("tester", "RELEASE")
    if closed and closed[0]["closed_by"] == "tester":
        chk(checks, "AVCTP control channel released by the tester", True, "L2CAP disconnection of PSM 23", tag)
    elif closed:
        chk(checks, "AVCTP control channel released by the tester", None, "closed by %s" % closed[0]["closed_by"], tag)
    else:
        chk(checks, "AVCTP control channel released by the tester", None,
            "BlueZ kept the AVCTP channel open%s" % ("" if not down else " although it reports AVRCP disconnected"), tag)
    if ctx.st.connected():
        notes.append("the link stayed up")
    try:
        ctx.st.connect_avrcp(20)
        ctx.st.wait(ctx.st.avrcp_connected, 10)
    except StationError as e:
        notes.append("reconnect after the release: %s" % e)
    return checks, notes, {}


def p_protocol_commands(ctx):
    _need(ctx, "TG")
    ver = version_tuple(ctx.profile.get("tg_version_raw"))
    cats = ctx.profile["tg_categories"]
    link = None
    for attempt in range(2):
        ctx.ensure_avrcp()                                    # the link is up and paired; then BlueZ lets go of the channel
        ctx.st.disconnect_avrcp(15)
        ctx.st.wait(lambda: not ctx.st.avrcp_connected(), 10)
        ctx.st.pump(1.0)
        try:
            link = ctx.st.avctp_open()
            break
        except StationError as e:
            why = str(e)
    if link is None:
        raise Skip(INCONC, "BluForge could not open its own control channel (%s): the DUT or the system's Bluetooth service "
                           "holds it" % why)
    checks, notes = [], []

    def vend(ctype, pid, params):
        return link.request(ctype, SUBUNIT_PANEL, tr.AVC_OP_VENDOR, avctp_raw.pdu(pid, params))

    def seen(m):
        if m is None:
            return "no response within 2 s"
        err = m.get("params") or b""
        return m["ctype"] + (", error 0x%02x" % err[0] if m["ctype"] == "REJECTED" and err else "")

    def rejected(name, m, code, spec, tag):
        """REJECTED with exactly this error code."""
        good = m is not None and m["ctype"] == "REJECTED" and (m.get("params") or b"")[:1] == bytes([code])
        chk(checks, "%s: REJECTED with error 0x%02x (%s)" % (name, code, spec), good, seen(m), ("tester", tag))
    try:
        for name, op, operands in (("UNIT INFO", tr.AVC_OP_UNIT_INFO, b"\xff" * 5),
                                   ("SUBUNIT INFO", tr.AVC_OP_SUBUNIT_INFO, b"\x07" + b"\xff" * 4)):
            m = link.request("STATUS", SUBUNIT_UNIT, op, operands)
            chk(checks, "%s answered (STABLE, 5 operands, %s)" % (name, S_INFO),
                m is not None and m["ctype"] == "STABLE" and len(m["operands"]) == 5,
                seen(m) + (", %s" % m["operands"].hex() if m else ""), ("tester", name))
        if ver is None or ver >= (1, 3):
            m = vend("STATUS", 0x10, bytes([tr.CAP_COMPANY_ID]))
            if m is not None and m["ctype"] == "NOT_IMPLEMENTED" and 1 not in cats:
                notes.append("GetCapabilities is not implemented (allowed without category 1)")
            else:
                ids = (m or {}).get("capabilities") or []
                chk(checks, "GetCapabilities(COMPANY_ID): first ID is the Bluetooth SIG 0x001958 (%s)" % S_GETCAP,
                    m is not None and m["ctype"] == "STABLE" and ids[:1] == [tr.BT_SIG_COMPANY.hex()],
                    seen(m) + (", IDs %s" % ", ".join(ids) if ids else ""), ("tester", "CAP:company"))
                rejected("GetCapabilities with an invalid capability (0x7F)", vend("STATUS", 0x10, b"\x7f"), 0x01, S_GETCAP, "CAP:invalid")
            vol = None
            reg = vend("NOTIFY", 0x31, bytes([tr.EVENT_VOLUME_CHANGED, 0, 0, 0, 0]))
            if reg is not None and reg["ctype"] == "INTERIM":
                vol = reg.get("volume")
            if reg is None or reg["ctype"] != "NOT_IMPLEMENTED":
                rejected("RegisterNotification with an invalid event (0xFF)", vend("NOTIFY", 0x31, b"\xff\0\0\0\0"), 0x01, S_NOTIFY, "EVENT:invalid")
            m = vend("STATUS", 0xFF, b"")
            if 1 in cats:
                rejected("Unknown command (PDU ID 0xFF)", m, 0x00, S_INVALID, "PDU:invalid")
            else:
                notes.append("unknown command (PDU ID 0xFF): %s (not graded: the SIG test applies to a category 1 Target)" % seen(m))
            if 2 in cats and (ver is None or ver >= (1, 4)):
                m = vend("CONTROL", 0x50, b"")
                chk(checks, "SetAbsoluteVolume without a value: refused (%s)" % S_VOL, m is not None and m["ctype"] == "REJECTED",
                    seen(m), ("tester", "VOL:short"))
                if m is not None and m["ctype"] == "REJECTED" and (m.get("params") or b"")[:1] != b"\x02":
                    notes.append("SetAbsoluteVolume without a value: the test suite expects error 0x02 and only warns about another one")
                if vol is None:
                    chk(checks, "SetAbsoluteVolume with the reserved top bit set: answered with the top bit clear (%s)" % S_VOL, None,
                        "the DUT did not report its volume, so no safe value to send", ("tester", "VOL:topbit"))
                else:                                         # the DUT's own current volume, so nothing gets louder
                    m = vend("CONTROL", 0x50, bytes([0x80 | vol]))
                    chk(checks, "SetAbsoluteVolume with the reserved top bit set: answered with the top bit clear (%s)" % S_VOL,
                        m is not None and m["ctype"] == "ACCEPTED" and m.get("param_len") == 1 and not m.get("volume_top_bit"),
                        seen(m) + ("; sent 0x%02x, answered 0x%s" % (0x80 | vol, m["params"].hex()) if m and m.get("params") else ""), ("tester", "VOL:topbit"))
                    if m is not None and m.get("volume") not in (None, vol):
                        vend("CONTROL", 0x50, bytes([vol]))
    except OSError as e:
        chk(checks, "DUT keeps the control channel", False if checks else None, "%s" % e)
    finally:
        link.close()
        ctx.st.pump(1.5)
    try:
        ctx.ensure_avrcp()
    except StationError as e:
        notes.append("reconnect after the test: %s" % e)
    return checks, notes, {}


def p_dut_initiated_connect(ctx):
    if not (ctx.profile["tg_record"] or ctx.profile["ct_record"]):
        raise Skip(NA, "no AVRCP record")
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs an operator to make the DUT connect")
    if ctx.profile["declared"].get("dut_can_connect") is False:
        raise Skip(NA, "DUT profile: the DUT cannot initiate a connection")
    if ctx.decode() is None:
        raise Skip(INCONC, "no HCI trace")
    ctx.need_operator("to make the DUT connect")
    ctx.ensure_disconnected()
    t0 = ctx.st.now()
    ans = ctx.act("connect", ctx.step_name(STEP_CONNECT, "Connect"), cr.CONNECT_TEXT, ["cannot"], ctx.st.avrcp_connected, 120,
                  cr.CONNECT_HINT, {"cannot": "It does not connect by itself"})
    if ans == "cannot":
        ctx.profile["declared"]["dut_can_connect"] = False
        raise Skip(NA, "operator: the DUT cannot initiate a connection")
    checks, notes = [], []
    up = ctx.st.wait(ctx.st.avrcp_connected, 30)
    ctx.st.pump(1.0)
    chans = [c for c in ctx.decode().avctp_channels(ctx.st.addr) if c["opened_t"] and c["opened_t"] >= t0]
    tag = ("dut", "CONNECT")
    if chans:
        by_dut = chans[0]["initiator"] == "dut"
        chk(checks, "DUT opens the AVCTP control channel", True if by_dut else None,
            "opened by %s" % chans[0]["initiator"] + ("" if by_dut else " (the tester's stack was faster)"), tag)
    else:
        chk(checks, "DUT opens the AVCTP control channel", None,
            "no AVCTP channel opened%s" % ("" if up else "; AVRCP never connected"), tag)
    return checks, notes, {}


def p_dut_initiated_release(ctx):
    if not (ctx.profile["tg_record"] or ctx.profile["ct_record"]):
        raise Skip(NA, "no AVRCP record")
    if not ctx.op.present:
        raise Skip(NOT_RUN, "needs an operator to make the DUT disconnect")
    if ctx.profile["declared"].get("dut_can_disconnect") is False:
        raise Skip(NA, "DUT profile: the DUT cannot initiate a disconnection")
    if ctx.decode() is None:
        raise Skip(INCONC, "no HCI trace")
    ctx.need_operator("to make the DUT disconnect")
    ctx.ensure_avrcp()
    ctx.st.pump(5.0)                                          # this unit's audio server may restart the stream after a connection
    ctx.ensure_avrcp()
    t0 = ctx.st.now()

    ans = ctx.act("disconnect", ctx.step_name(STEP_RELEASE, "Disconnect"), cr.RELEASE_TEXT, ["cannot"],
                  lambda: ctx.released_by_dut(t0, lambda d: d.avctp_channels(ctx.st.addr)), 90, cr.RELEASE_HINT,
                  {"cannot": "The device cannot be switched off"})
    if ans == "cannot":
        ctx.profile["declared"]["dut_can_disconnect"] = False
        raise Skip(NA, "operator: the DUT cannot initiate a disconnection")
    checks, notes = [], []
    ctx.st.pump(1.0)
    dec = ctx.decode()
    chans = [c for c in dec.avctp_channels(ctx.st.addr) if c["closed_t"] and c["closed_t"] >= t0]
    chans = [c for c in chans if c["closed_by"] == "dut"] or chans
    hs = dut_handles(dec, ctx.st.addr)
    acl = [d for d in dec.disconnects if d["t"] >= t0 and d["handle"] in hs]
    tag = ("dut", "RELEASE")
    if chans and chans[0]["closed_by"] == "dut":
        chk(checks, "DUT releases the control channel", True, "L2CAP disconnection of AVCTP by the DUT", tag)
    elif acl and acl[0]["reason"] in (0x13, 0x14, 0x15):
        chk(checks, "DUT releases the control channel", True, "the DUT ended the link (reason 0x%02x)" % acl[0]["reason"], tag)
    elif acl and acl[0]["reason"] == 0x08:
        chk(checks, "DUT releases the control channel", None, "the link timed out (the DUT went silent)", tag)
    else:
        chk(checks, "DUT releases the control channel", None,
            "closed by %s" % chans[0]["closed_by"] if chans else "no release by the DUT seen", tag)
    return checks, notes, {}


def p_dut_commands(ctx):
    if not (ctx.profile["tg_record"] or ctx.profile["ct_record"]):
        raise Skip(NA, "no AVRCP record")
    msgs = avrcp_msgs(ctx)
    if msgs is None:
        raise Skip(INCONC, "no HCI trace")
    checks, notes = [], []
    cmds = [m for m in msgs if m["from"] == "dut" and m["cr"] == "command"]
    rsps = [m for m in msgs if m["from"] == "dut" and m["cr"] == "response"]
    if rsps:
        ip = [m for m in rsps if m["ipid"]]
        chk(checks, "DUT never answers with the invalid-profile (IPID) bit", not ip,
            "%d response(s)%s" % (len(rsps), "; %d with IPID" % len(ip) if ip else ""))
    sig = [m for m in cmds if m["opcode"] == tr.AVC_OP_VENDOR and "pdu" in m]
    if sig:
        bad = [m for m in sig if m.get("packet_type") == 0 and (not m["params_complete"] or len(m["params"]) != m["param_len"])]
        chk(checks, "AVRCP specific commands: parameter length matches (%s)" % (SPEC + " section 6.3.1"), not bad,
            "%d command(s): %s" % (len(sig), ", ".join(sorted({m["pdu_name"] for m in sig}))))
    other = [m for m in cmds if m["opcode"] == tr.AVC_OP_VENDOR and "pdu" not in m]
    if other:
        notes.append("%d vendor-dependent command(s) with another company ID (%s)" % (
            len(other), ", ".join(sorted({m.get("company", "?") for m in other}))))
    for m in [m for m in sig if m["pdu"] == 0x10][:1]:
        chk(checks, "GetCapabilities asks for COMPANY_ID or EVENTS_SUPPORTED (%s)" % S_GETCAP,
            m.get("capability_id") in (tr.CAP_COMPANY_ID, tr.CAP_EVENTS_SUPPORTED) and m["ctype"] == "STATUS",
            "capability 0x%02x, %s" % (m.get("capability_id") or 0, m["ctype"]), ("dut", "GetCapabilities"))
    regs = [m for m in sig if m["pdu"] == 0x31]
    for ev in sorted({m.get("event") for m in regs if m.get("event") is not None}):
        m = next(x for x in regs if x.get("event") == ev)
        name = tr.AVRCP_EVENTS.get(ev, "0x%02x" % ev)
        ok = ev in tr.AVRCP_EVENTS and m["ctype"] == "NOTIFY" and m["param_len"] == 5
        chk(checks, "RegisterNotification(%s): NOTIFY, one defined event, 5 parameter bytes (%s)" % (name, S_NOTIFY),
            ok, "%s, %s byte(s)" % (m["ctype"], m["param_len"]), ("dut", "RegisterNotification:" + name))
    for m in [m for m in sig if m["pdu"] == 0x50][:1]:
        chk(checks, "SetAbsoluteVolume: CONTROL, 1 parameter, top bit clear (%s)" % S_VOL,
            m["ctype"] == "CONTROL" and m["param_len"] == 1 and not m.get("volume_top_bit"),
            "volume %s" % m.get("volume"), ("dut", "SetAbsoluteVolume"))
    for op, name in ((tr.AVC_OP_UNIT_INFO, "UNIT INFO"), (tr.AVC_OP_SUBUNIT_INFO, "SUBUNIT INFO")):
        for m in [m for m in cmds if m["opcode"] == op][:1]:
            chk(checks, "%s sent as STATUS to the unit (%s)" % (name, SPEC + " section 4.2"),
                m["ctype"] == "STATUS" and m["subunit"] == SUBUNIT_UNIT, "%s, address 0x%02x" % (m["ctype"], m["subunit"]),
                ("dut", name))
    if not checks:
        raise Skip(NOT_RUN, "the DUT sent no AVRCP command and no response during the run")
    kinds = sorted({m.get("pdu_name") or m["opcode_name"] for m in cmds})
    notes.append("commands from the DUT: %s" % (", ".join(kinds) or "none"))
    return checks, notes, {"dut_commands": kinds}


PROCS = {"sdp_records": p_sdp_records, "control_connect_tester": p_control_connect_tester,
         "get_capabilities": p_get_capabilities, "register_notification": p_register_notification,
         "passthrough_tg": p_passthrough_tg, "absolute_volume": p_absolute_volume, "buttons_ct": p_buttons_ct,
         "control_release_tester": p_control_release_tester, "protocol_commands": p_protocol_commands,
         "dut_initiated_connect": p_dut_initiated_connect,
         "dut_initiated_release": p_dut_initiated_release, "dut_commands": p_dut_commands}
assert set(PROCS) == set(PROCEDURES)


# ======================================================================================================== run
def run(station, operator, procedures=None, declared=None, say=None, emit=None):
    say = say or (lambda *a: None)
    emit = emit or (lambda **k: None)
    unknown = sorted(set(procedures or []) - set(ORDER))
    if unknown:
        raise ValueError("unknown procedure(s): %s" % ", ".join(unknown))
    selected = [p for p in ORDER if procedures is None or p in procedures]
    if procedures is not None and "sdp_records" not in selected:
        selected.insert(0, "sdp_records")         # every other procedure needs the roles and categories
    profile = new_profile(station.addr, declared)
    profile["name"] = station.alias()
    ctx = Ctx(station, operator, profile, say, emit)
    ctx.selected = selected
    results = {}
    for p in ORDER:
        title = PROCEDURES[p]["title"]
        if p not in selected or station.stopped():
            why = "not selected" if p not in selected else "run stopped"
            results[p] = {"procedure": p, "verdict": NOT_RUN, "reason": why, "checks": [], "notes": [], "title": title}
            emit(m="proc_done", procedure=p, verdict=NOT_RUN, reason=why)
            continue
        if p != "sdp_records" and profile["tg_record"] is None and profile["ct_record"] is None:
            # the records were never read: nothing is known about the DUT, so nothing may be called "not applicable"
            why = "the DUT's service records could not be read"
            results[p] = {"procedure": p, "verdict": NOT_RUN, "reason": why, "checks": [], "notes": [], "title": title}
            emit(m="proc_done", procedure=p, verdict=NOT_RUN, reason=why)
            continue
        if p != "sdp_records" and profile["tg_record"] is False and profile["ct_record"] is False:
            results[p] = {"procedure": p, "verdict": NA, "reason": "the DUT has no AVRCP service", "checks": [],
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
        except Exception as e:                       # never let one procedure take the whole run down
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
    for k in ("tg_version_raw", "ct_version_raw"):
        profile.pop(k, None)
    return {"profile": profile, "procedures": results, "testcases": testcase_verdicts(results, profile),
            "prompts": operator.log}


def _tag_category(tag):
    """("tester", "PTT:1") -> 1: the pass-through test cases are per category (spec 4.6.1 / 4.6.2)."""
    name = tag[1] if isinstance(tag, tuple) else tag
    if isinstance(name, str) and name.startswith("PTT:") and name[4:].isdigit():
        return int(name[4:])
    return None


def _tag_matches(signal, tag):
    """A check tagged ("tester", "RegisterNotification:VOLUME_CHANGED") also counts as ("tester", "RegisterNotification")."""
    if signal is None or tag is None:
        return False
    if tuple(signal) == tuple(tag):
        return True
    return (isinstance(tag, tuple) and len(signal) == 2 and signal[0] == tag[0] and isinstance(signal[1], str)
            and signal[1].startswith(tag[1] + ":") and not tag[1].startswith("PTT"))


def testcase_verdicts(results, profile):
    out = []
    for e in sorted(CATALOG.values(), key=lambda x: x["id"]):
        row = {k: e[k] for k in ("id", "group", "kind", "mapping", "coverage", "note", "procedures", "ts_title", "automation")}
        if not e["procedures"]:
            row.update(verdict=NOT_RUN, basis="not supported: %s" % e["reason"])
            out.append(row)
            continue
        if profile.get("%s_record" % e["role"].lower()) is False:
            row.update(verdict=NA, basis="the DUT has no AVRCP %s record" % e["role"])
            out.append(row)
            continue
        p = e["procedures"][0]
        r = results.get(p)
        if r is None or r["verdict"] in (NOT_RUN, NA, ERROR):
            row.update(verdict=r["verdict"] if r else NOT_RUN, basis="%s: %s" % (p, (r or {}).get("reason", "not run")))
            out.append(row)
            continue
        cs = [c for c in r["checks"] if _tag_matches(c.get("signal"), e["tag"])]
        cat = _tag_category(e["tag"])
        role = e["role"].lower()
        cats = profile.get("%s_categories" % role) if profile.get("%s_record" % role) else None
        if not cs and cat and cats is not None and cat not in cats:
            row.update(verdict=NA, basis="the DUT's %s record does not claim category %d" % (e["role"], cat))
        elif not cs and e["tag"] in _FEATURE:
            row.update(verdict=NA, basis="the DUT does not have this feature: %s" % _FEATURE[e["tag"]])
        elif not cs:
            passive = e["tag"] in _PASSIVE
            row.update(verdict=NOT_RUN if passive else INCONC,
                       basis="%s: %s" % (p, "not observed (the DUT did not do this during the run)" if passive
                                         else "no evidence for this test case"))
        else:
            v = verdict_of(cs)
            worst = next((c for c in cs if c["ok"] is False), None) or next((c for c in cs if c["ok"] is None), None) or cs[0]
            row.update(verdict=v, basis="%s: %s%s" % (worst["name"], worst["detail"],
                                                       " (+%d more check(s))" % (len(cs) - 1) if len(cs) > 1 else ""))
        out.append(row)
    return out


counts = cr.counts
