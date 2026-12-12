#!/usr/bin/env python3
"""
conf_sdp.py - read A2DP Sink service records from `sdptool records <addr>` output.

sdptool (bluez-deprecated, already used by the HFP job) prints one block per record, for example:

    Service Name: Audio Sink
    Service RecHandle: 0x10004
    Service Class ID List:
      "Audio Sink" (0x110b)
    Protocol Descriptor List:
      "L2CAP" (0x0100)
        PSM: 25
      "AVDTP" (0x0019)
        uint16: 0x0103
    Profile Descriptor List:
      "Advanced Audio" (0x110d)
        Version: 0x0103

It does not print the Supported Features attribute (0x0311); that is reported as "not shown".
"""
import re

AUDIO_SINK, AUDIO_SOURCE, ADVANCED_AUDIO = 0x110B, 0x110A, 0x110D
L2CAP_UUID, AVDTP_UUID = 0x0100, 0x0019
PSM_AVDTP = 25

_UUID_LINE = re.compile(r'^\s*(?:"[^"]*"\s*)?\((0x[0-9a-fA-F]{4,8})\)\s*$')


def split_records(text):
    """One text block per record. A record starts at "Service Name:" or, for an unnamed record, at a
    "Service RecHandle:" line when the current block already has a handle."""
    out, cur = [], []
    for line in (text or "").splitlines():
        starts = line.startswith("Service Name:") or (
            line.startswith("Service RecHandle:") and any(l.startswith("Service RecHandle:") for l in cur))
        if starts and cur:
            out.append("\n".join(cur))
            cur = []
        if cur or line.startswith(("Service Name:", "Service RecHandle:")):
            cur.append(line)
    if cur:
        out.append("\n".join(cur))
    return [b + "\n" for b in out if "Service RecHandle:" in b]


def _section(block, name):
    m = re.search(r"^%s:\s*\n((?:[ \t]+.*\n?)*)" % re.escape(name), block, re.M)
    return m.group(1) if m else ""


def parse_record(block):
    rec = {"name": None, "handle": None, "classes": [], "protocols": [], "profiles": []}
    m = re.search(r"^Service Name:\s*(.*)$", block, re.M)
    if m:
        rec["name"] = m.group(1).strip()
    m = re.search(r"^Service RecHandle:\s*(0x[0-9a-fA-F]+)", block, re.M)
    if m:
        rec["handle"] = m.group(1)
    for line in _section(block, "Service Class ID List").splitlines():
        u = _UUID_LINE.match(line)
        if u:
            rec["classes"].append(int(u.group(1), 16))
    cur = None
    for line in _section(block, "Protocol Descriptor List").splitlines():
        u = _UUID_LINE.match(line)
        if u:
            cur = {"uuid": int(u.group(1), 16), "params": []}
            rec["protocols"].append(cur)
            continue
        if cur is None:
            continue
        p = re.match(r"^\s*(PSM|Channel|uint16|uint8|Version):\s*(0x[0-9a-fA-F]+|\d+)", line)
        if p:
            cur["params"].append((p.group(1), int(p.group(2), 0)))
    cur = None
    for line in _section(block, "Profile Descriptor List").splitlines():
        u = _UUID_LINE.match(line)
        if u:
            cur = {"uuid": int(u.group(1), 16), "version": None}
            rec["profiles"].append(cur)
            continue
        v = re.match(r"^\s*Version:\s*(0x[0-9a-fA-F]+)", line)
        if v and cur is not None:
            cur["version"] = int(v.group(1), 16)
    return rec


def version_str(v):
    return None if v is None else "%d.%d" % (v >> 8, v & 0xFF)


def a2dp_sink_records(text):
    return [r for r in (parse_record(b) for b in split_records(text)) if AUDIO_SINK in r["classes"]]


def check_sink_record(rec):
    """Checks for one A2DP Sink record -> list of (name, ok, detail). ok None = informational."""
    checks = [("Service class includes Audio Sink (0x110B)", AUDIO_SINK in rec["classes"],
               ", ".join("0x%04X" % c for c in rec["classes"]) or "none")]
    l2 = next((p for p in rec["protocols"] if p["uuid"] == L2CAP_UUID), None)
    psm = next((v for k, v in (l2 or {}).get("params", []) if k == "PSM"), None)
    checks.append(("Protocol descriptor: L2CAP on PSM 25", psm == PSM_AVDTP,
                   "PSM %s" % psm if psm is not None else ("no L2CAP entry" if l2 is None else "no PSM")))
    av = next((p for p in rec["protocols"] if p["uuid"] == AVDTP_UUID), None)
    avv = next((v for k, v in (av or {}).get("params", []) if k in ("uint16", "Version")), None)
    checks.append(("Protocol descriptor: AVDTP with a version", av is not None and avv is not None,
                   "AVDTP %s" % version_str(avv) if avv is not None else ("no AVDTP entry" if av is None
                                                                            else "no version")))
    prof = next((p for p in rec["profiles"] if p["uuid"] == ADVANCED_AUDIO), None)
    checks.append(("Profile descriptor: Advanced Audio Distribution (0x110D) with a version",
                   prof is not None and prof["version"] is not None,
                   "A2DP %s" % version_str(prof["version"]) if prof and prof["version"] is not None else
                   ("no 0x110D entry" if prof is None else "no version")))
    checks.append(("Service name", None, rec["name"] or "not present (optional)"))
    checks.append(("Supported features (0x0311)", None, "not shown by sdptool"))
    return checks
