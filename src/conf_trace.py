#!/usr/bin/env python3
"""
conf_trace.py - HCI trace capture and AVDTP decoding: the evidence behind every conformance verdict.

Why a trace: BlueZ performs the AVDTP procedures, but a verdict about the DUT has to rest on what the DUT actually
sent. The kernel mirrors every HCI packet of every controller on HCI_CHANNEL_MONITOR (the channel btmon reads), so
this module

  * records those packets for one controller while a test procedure runs (MonitorRecorder),
  * writes them as a standard BTSnoop file (datalink 2001, opens in Wireshark / btmon -r) kept with the result,
  * decodes them (Decoder): ACL fragments -> L2CAP frames -> L2CAP channel set-up/tear-down -> AVDTP signalling
    (with AVDTP fragmentation) and media-channel packet counts, and pairs each AVDTP command with its response.

Direction is always given from the test's point of view: "tester" = this unit (ACL TX), "dut" = the device under test
(ACL RX). Pure stdlib; the decoder needs no hardware and is unit-tested with synthetic frames.
"""
import os
import socket
import struct
import threading
import time

# ---- HCI monitor channel / BTSnoop -------------------------------------------------------------------------------
HCI_CHANNEL_MONITOR = 2
HCI_DEV_NONE = 0xFFFF
MON_EVENT, MON_ACL_TX, MON_ACL_RX = 3, 4, 5
BTSNOOP_MAGIC = b"btsnoop\x00"
BTSNOOP_DATALINK_MONITOR = 2001
BTSNOOP_EPOCH_OFFSET_US = 62168256000000000          # 0000-01-01 -> 1970-01-01 (same constant as btcapture.py)
EVT_CONN_COMPLETE, EVT_DISCONN_COMPLETE = 0x03, 0x05

# ---- L2CAP / AVDTP -----------------------------------------------------------------------------------------------
CID_SIGNALLING = 0x0001
L2_CONN_REQ, L2_CONN_RSP, L2_DISCONN_REQ, L2_DISCONN_RSP = 0x02, 0x03, 0x06, 0x07
PSM_AVDTP = 0x0019
PSM_AVCTP = 0x0017

# ---- AVCTP / AVRCP (AVRCP v1.6.3 sections 6.3, 6.13, 6.7.2; AV/C panel subunit) ----------------------------------------
AVRCP_PID = 0x110E
AVC_CTYPES = {0x0: "CONTROL", 0x1: "STATUS", 0x2: "SPECIFIC_INQUIRY", 0x3: "NOTIFY", 0x4: "GENERAL_INQUIRY",
              0x8: "NOT_IMPLEMENTED", 0x9: "ACCEPTED", 0xA: "REJECTED", 0xB: "IN_TRANSITION", 0xC: "STABLE",
              0xD: "CHANGED", 0xF: "INTERIM"}
AVC_OP_VENDOR, AVC_OP_UNIT_INFO, AVC_OP_SUBUNIT_INFO, AVC_OP_PASSTHROUGH = 0x00, 0x30, 0x31, 0x7C
AVC_OPCODES = {AVC_OP_VENDOR: "VENDOR DEPENDENT", AVC_OP_UNIT_INFO: "UNIT INFO", AVC_OP_SUBUNIT_INFO: "SUBUNIT INFO",
               AVC_OP_PASSTHROUGH: "PASS THROUGH"}
BT_SIG_COMPANY = b"\x00\x19\x58"
# AVRCP v1.6.3 Table 4.5 (PDU IDs of the AVRCP specific AV/C commands)
AVRCP_PDUS = {0x10: "GetCapabilities", 0x11: "ListPlayerApplicationSettingAttributes",
              0x12: "ListPlayerApplicationSettingValues", 0x13: "GetCurrentPlayerApplicationSettingValue",
              0x14: "SetPlayerApplicationSettingValue", 0x15: "GetPlayerApplicationSettingAttributeText",
              0x16: "GetPlayerApplicationSettingValueText", 0x17: "InformDisplayableCharacterSet",
              0x18: "InformBatteryStatusOfCT", 0x20: "GetElementAttributes", 0x30: "GetPlayStatus",
              0x31: "RegisterNotification", 0x40: "RequestContinuingResponse", 0x41: "AbortContinuingResponse",
              0x50: "SetAbsoluteVolume", 0x60: "SetAddressedPlayer", 0x74: "PlayItem", 0x90: "AddToNowPlaying"}
# AVRCP v1.6.3 Appendix H (event IDs)
AVRCP_EVENTS = {0x01: "PLAYBACK_STATUS_CHANGED", 0x02: "TRACK_CHANGED", 0x03: "TRACK_REACHED_END",
                0x04: "TRACK_REACHED_START", 0x05: "PLAYBACK_POS_CHANGED", 0x06: "BATT_STATUS_CHANGED",
                0x07: "SYSTEM_STATUS_CHANGED", 0x08: "PLAYER_APPLICATION_SETTING_CHANGED",
                0x09: "NOW_PLAYING_CONTENT_CHANGED", 0x0A: "AVAILABLE_PLAYERS_CHANGED",
                0x0B: "ADDRESSED_PLAYER_CHANGED", 0x0C: "UIDS_CHANGED", 0x0D: "VOLUME_CHANGED"}
CAP_COMPANY_ID, CAP_EVENTS_SUPPORTED = 0x02, 0x03
EVENT_VOLUME_CHANGED = 0x0D

SIGNALS = {0x01: "DISCOVER", 0x02: "GET_CAPABILITIES", 0x03: "SET_CONFIGURATION", 0x04: "GET_CONFIGURATION",
           0x05: "RECONFIGURE", 0x06: "OPEN", 0x07: "START", 0x08: "CLOSE", 0x09: "SUSPEND", 0x0A: "ABORT",
           0x0B: "SECURITY_CONTROL", 0x0C: "GET_ALL_CAPABILITIES", 0x0D: "DELAYREPORT"}
SIGNAL_IDS = {v: k for k, v in SIGNALS.items()}
MSG_TYPES = {0: "command", 1: "general_reject", 2: "accept", 3: "reject"}
CATEGORIES = {1: "MEDIA_TRANSPORT", 2: "REPORTING", 3: "RECOVERY", 4: "CONTENT_PROTECTION",
              5: "HEADER_COMPRESSION", 6: "MULTIPLEXING", 7: "MEDIA_CODEC", 8: "DELAY_REPORTING"}
ERRORS = {0x01: "BAD_HEADER_FORMAT", 0x11: "BAD_LENGTH", 0x12: "BAD_ACP_SEID", 0x13: "SEP_IN_USE",
          0x14: "SEP_NOT_IN_USE", 0x17: "BAD_SERV_CATEGORY", 0x18: "BAD_PAYLOAD_FORMAT",
          0x19: "NOT_SUPPORTED_COMMAND", 0x1A: "INVALID_CAPABILITIES", 0x22: "BAD_RECOVERY_TYPE",
          0x23: "BAD_MEDIA_TRANSPORT_FORMAT", 0x25: "BAD_RECOVERY_FORMAT", 0x26: "BAD_ROHC_FORMAT",
          0x27: "BAD_CP_FORMAT", 0x28: "BAD_MULTIPLEXING_FORMAT", 0x29: "UNSUPPORTED_CONFIGURATION",
          0x31: "BAD_STATE", 0xC1: "INVALID_CODEC_TYPE", 0xC2: "NOT_SUPPORTED_CODEC_TYPE",
          0xC3: "INVALID_SAMPLING_FREQUENCY", 0xC4: "NOT_SUPPORTED_SAMPLING_FREQUENCY",
          0xC5: "INVALID_CHANNEL_MODE", 0xC6: "NOT_SUPPORTED_CHANNEL_MODE", 0xC7: "INVALID_SUBBANDS",
          0xC8: "NOT_SUPPORTED_SUBBANDS", 0xC9: "INVALID_ALLOCATION_METHOD",
          0xCA: "NOT_SUPPORTED_ALLOCATION_METHOD", 0xCB: "INVALID_MINIMUM_BITPOOL_VALUE",
          0xCC: "NOT_SUPPORTED_MINIMUM_BITPOOL_VALUE", 0xCD: "INVALID_MAXIMUM_BITPOOL_VALUE",
          0xCE: "NOT_SUPPORTED_MAXIMUM_BITPOOL_VALUE"}


def _addr(b):
    return ":".join("%02X" % x for x in reversed(b[:6]))


def parse_capabilities(data):
    """AVDTP service-capability list -> [{category, name, data(hex), codec?}]; malformed tails are reported, never raised."""
    out, i = [], 0
    while i + 2 <= len(data):
        cat, losc = data[i], data[i + 1]
        body = data[i + 2:i + 2 + losc]
        if len(body) < losc:
            out.append({"category": cat, "name": CATEGORIES.get(cat, "0x%02x" % cat), "error": "truncated"})
            break
        e = {"category": cat, "name": CATEGORIES.get(cat, "0x%02x" % cat), "data": body.hex()}
        if cat == 7 and len(body) >= 2:
            e["codec"] = {"media_type": body[0] >> 4, "codec_type": body[1], "info": body[2:].hex()}
        out.append(e)
        i += 2 + losc
    return out


def decode_params(signal, mtype, params):
    """Decode the parameters of one complete AVDTP message (best effort; raw hex always kept)."""
    d = {"raw": params.hex()}
    try:
        if mtype == "reject" or mtype == "general_reject":
            if signal == "SET_CONFIGURATION" or signal == "RECONFIGURE":
                if len(params) >= 2:
                    d["category"], d["error"] = params[0], ERRORS.get(params[1], "0x%02x" % params[1])
            elif signal in ("START", "SUSPEND"):
                if len(params) >= 2:
                    d["seid"], d["error"] = params[0] >> 2, ERRORS.get(params[1], "0x%02x" % params[1])
            elif params:
                d["error"] = ERRORS.get(params[0], "0x%02x" % params[0])
            return d
        if signal == "DISCOVER" and mtype == "accept":
            d["seps"] = [{"seid": params[i] >> 2, "in_use": bool(params[i] & 0x02), "media_type": params[i + 1] >> 4,
                          "tsep": "SNK" if params[i + 1] & 0x08 else "SRC"} for i in range(0, len(params) - 1, 2)]
        elif signal in ("GET_CAPABILITIES", "GET_ALL_CAPABILITIES", "GET_CONFIGURATION") and mtype == "command":
            d["seid"] = params[0] >> 2 if params else None
        elif signal in ("GET_CAPABILITIES", "GET_ALL_CAPABILITIES", "GET_CONFIGURATION") and mtype == "accept":
            d["capabilities"] = parse_capabilities(params)
        elif signal == "SET_CONFIGURATION" and mtype == "command" and len(params) >= 2:
            d["acp_seid"], d["int_seid"] = params[0] >> 2, params[1] >> 2
            d["capabilities"] = parse_capabilities(params[2:])
        elif signal == "RECONFIGURE" and mtype == "command" and params:
            d["acp_seid"] = params[0] >> 2
            d["capabilities"] = parse_capabilities(params[1:])
        elif signal in ("OPEN", "CLOSE", "ABORT", "START", "SUSPEND") and mtype == "command":
            d["seids"] = [b >> 2 for b in params]
        elif signal == "DELAYREPORT" and mtype == "command" and len(params) >= 3:
            d["seid"] = params[0] >> 2
            d["delay_ms"] = struct.unpack(">H", params[1:3])[0] / 10.0
    except (IndexError, struct.error):
        d["decode_error"] = True
    return d


class Decoder:
    """Feed monitor frames in time order with feed(t, opcode, payload); read the results from the attributes."""

    MAX_FRAG = 65536
    MAX_MEDIA_TIMES = 500000            # per channel and direction: ~2 h of SBC at ~70 packets/s

    def __init__(self):
        self.frames = 0
        self.acl_frames = 0
        self.handles = {}           # handle -> BD_ADDR (from Connection Complete; may be missing for older links)
        self.disconnects = []       # [{t, handle, reason}]
        self.channels = []          # every L2CAP channel seen
        self._chan_by_dest = {}     # (handle, dir, dest_cid) -> channel
        self._pending = {}          # (handle, req_dir, ident) -> pending connection request
        self._acl = {}              # (handle, dir) -> [expected_len, bytearray, t0]
        self._avfrag = {}           # (id(channel), dir) -> [signal, mtype, label, bytearray, t0]
        self.messages = []          # complete AVDTP messages
        self.transactions = []      # command + response pairs
        self._open_tx = {}          # (handle, cmd_dir, label, signal) -> transaction
        self.problems = []
        self.avrcp = []             # decoded AVRCP frames (vendor-dependent PDUs and PASS THROUGH)

    # -------------------------------------------------------------------------------------------- frame layer
    def feed(self, t, opcode, payload):
        self.frames += 1
        if opcode == MON_EVENT and len(payload) >= 2:
            self._event(t, payload[0], payload[2:2 + payload[1]])
        elif opcode in (MON_ACL_TX, MON_ACL_RX) and len(payload) >= 4:
            self.acl_frames += 1
            hf, ln = struct.unpack_from("<HH", payload, 0)
            self._acl_frag(t, hf & 0x0FFF, (hf >> 12) & 0x3, "tester" if opcode == MON_ACL_TX else "dut",
                           payload[4:4 + ln])

    def _event(self, t, code, body):
        if code == EVT_CONN_COMPLETE and len(body) >= 9 and body[0] == 0:
            self.handles[struct.unpack_from("<H", body, 1)[0] & 0x0FFF] = _addr(body[3:9])
        elif code == EVT_DISCONN_COMPLETE and len(body) >= 4 and body[0] == 0:
            h = struct.unpack_from("<H", body, 1)[0] & 0x0FFF
            self.disconnects.append({"t": t, "handle": h, "reason": body[3]})
            for ch in self.channels:
                if ch["handle"] == h and ch["closed_t"] is None:
                    ch["closed_t"], ch["closed_by"] = t, "link-loss"
            for k in [k for k in self._chan_by_dest if k[0] == h]:
                del self._chan_by_dest[k]

    def _acl_frag(self, t, h, pb, d, data):
        key = (h, d)
        if pb == 0x1:                                       # continuation
            cur = self._acl.get(key)
            if cur is None:
                self.problems.append("t=%.3f: ACL continuation without a start on handle 0x%03x" % (t, h))
                return
            cur[1] += data
        else:                                               # start of an L2CAP PDU
            if key in self._acl:
                self.problems.append("t=%.3f: incomplete L2CAP PDU dropped on handle 0x%03x" % (t, h))
            if len(data) < 4:
                self.problems.append("t=%.3f: short L2CAP start fragment" % t)
                self._acl.pop(key, None)
                return
            self._acl[key] = cur = [struct.unpack_from("<H", data, 0)[0] + 4, bytearray(data), t]
        if len(cur[1]) > self.MAX_FRAG:
            self.problems.append("t=%.3f: oversized L2CAP PDU discarded" % t)
            del self._acl[key]
            return
        if len(cur[1]) >= cur[0]:
            pdu = bytes(cur[1][:cur[0]])
            del self._acl[key]
            ln, cid = struct.unpack_from("<HH", pdu, 0)
            self._l2cap(cur[2], h, d, cid, pdu[4:4 + ln])

    # -------------------------------------------------------------------------------------------- L2CAP layer
    def _l2cap(self, t, h, d, cid, data):
        if cid == CID_SIGNALLING:
            i = 0
            while i + 4 <= len(data):
                code, ident, ln = data[i], data[i + 1], struct.unpack_from("<H", data, i + 2)[0]
                self._l2sig(t, h, d, code, ident, data[i + 4:i + 4 + ln])
                i += 4 + ln
            return
        ch = self._chan_by_dest.get((h, d, cid))
        if (ch is not None and ch["psm"] == PSM_AVCTP) or (ch is None and looks_like_avctp(data)):
            # the AVCTP channel is usually opened before the capture starts, so it is also recognised by its
            # header (single packet, PID 0x110E) on an unknown dynamic CID
            self._avrcp(t, h, d, cid, data)
            return
        if ch is None or ch["psm"] != PSM_AVDTP:
            return
        if ch["role"] == "signalling":
            self._avdtp(t, ch, d, data)
        else:
            m = ch["media"]
            m[d + "_pkts"] += 1
            m[d + "_bytes"] += len(data)
            if len(m[d + "_t"]) < self.MAX_MEDIA_TIMES:
                m[d + "_t"].append(t)
            if m["first_t"] is None:
                m["first_t"] = t
            m["last_t"] = t
            if d == "tester" and data and data[0] >> 6 != 2:
                m["non_rtp"] += 1

    def _l2sig(self, t, h, d, code, ident, p):
        other = "dut" if d == "tester" else "tester"
        if code == L2_CONN_REQ and len(p) >= 4:
            psm, scid = struct.unpack_from("<HH", p, 0)
            self._pending[(h, d, ident)] = {"psm": psm, "init_cid": scid, "t": t}
        elif code == L2_CONN_RSP and len(p) >= 8:
            dcid, scid, result, _status = struct.unpack_from("<HHHH", p, 0)
            req = self._pending.get((h, other, ident))
            if req is None or result == 1:                  # unknown request, or "pending" (final answer follows)
                return
            del self._pending[(h, other, ident)]
            if result != 0:
                self.channels.append({"handle": h, "psm": req["psm"], "initiator": other, "role": None,
                                      "opened_t": None, "closed_t": None, "closed_by": None, "refused": result, "refused_t": t,
                                      "media": None})
                return
            initiator = other
            init_cid, resp_cid = req["init_cid"], dcid
            tester_cid = init_cid if initiator == "tester" else resp_cid
            dut_cid = resp_cid if initiator == "tester" else init_cid
            role = None
            if req["psm"] == PSM_AVDTP:
                has_sig = any(c["handle"] == h and c["psm"] == PSM_AVDTP and c["role"] == "signalling"
                              and c["closed_t"] is None for c in self.channels)
                role = "media" if has_sig else "signalling"
            ch = {"handle": h, "psm": req["psm"], "initiator": initiator, "role": role, "opened_t": t,
                  "closed_t": None, "closed_by": None, "refused": None, "tester_cid": tester_cid, "dut_cid": dut_cid,
                  "media": {"tester_pkts": 0, "tester_bytes": 0, "dut_pkts": 0, "dut_bytes": 0, "first_t": None,
                            "last_t": None, "non_rtp": 0, "tester_t": [], "dut_t": []} if role == "media" else None}
            self.channels.append(ch)
            self._chan_by_dest[(h, "tester", dut_cid)] = ch       # frames the tester sends carry the DUT's CID
            self._chan_by_dest[(h, "dut", tester_cid)] = ch
        elif code == L2_DISCONN_REQ and len(p) >= 4:
            dcid, scid = struct.unpack_from("<HH", p, 0)          # dcid: receiver's endpoint, scid: sender's
            ch = self._chan_by_dest.get((h, d, dcid))
            if ch is not None and ch["closed_t"] is None:
                ch["closed_t"], ch["closed_by"] = t, d
                self._chan_by_dest.pop((h, "tester", ch["dut_cid"]), None)
                self._chan_by_dest.pop((h, "dut", ch["tester_cid"]), None)

    # -------------------------------------------------------------------------------------------- AVDTP layer
    def _avdtp(self, t, ch, d, data):
        if not data:
            return
        hdr = data[0]
        label, ptype, mtype = hdr >> 4, (hdr >> 2) & 0x3, MSG_TYPES[hdr & 0x3]
        key = (id(ch), d)
        if ptype == 0:                                       # single packet
            if len(data) < 2:
                self.problems.append("t=%.3f: AVDTP single packet without signal id" % t)
                return
            self._avmsg(t, ch, d, label, mtype, data[1] & 0x3F, data[2:])
        elif ptype == 1:                                     # start: NOSP, signal id
            if len(data) < 3:
                self.problems.append("t=%.3f: short AVDTP start packet" % t)
                return
            self._avfrag[key] = [data[2] & 0x3F, mtype, label, bytearray(data[3:]), t]
        else:                                                # continue (2) / end (3)
            cur = self._avfrag.get(key)
            if cur is None or cur[2] != label:
                self.problems.append("t=%.3f: AVDTP continuation without a start" % t)
                return
            cur[3] += data[1:]
            if ptype == 3:
                del self._avfrag[key]
                self._avmsg(cur[4], ch, d, label, cur[1], cur[0], bytes(cur[3]))

    def _avmsg(self, t, ch, d, label, mtype, sig_id, params):
        signal = SIGNALS.get(sig_id, "0x%02x" % sig_id)
        msg = {"t": t, "handle": ch["handle"], "from": d, "label": label, "type": mtype, "signal": signal,
               "params": decode_params(signal, mtype, params)}
        self.messages.append(msg)
        h = ch["handle"]
        if mtype == "command":
            tx = {"signal": signal, "initiator": d, "handle": h, "label": label, "t_cmd": t, "cmd": msg["params"],
                  "result": None, "t_rsp": None, "rsp": None}
            self.transactions.append(tx)
            self._open_tx[(h, d, label, signal)] = tx
        else:
            cmd_dir = "dut" if d == "tester" else "tester"
            tx = self._open_tx.pop((h, cmd_dir, label, signal), None)
            if tx is None:
                self.problems.append("t=%.3f: AVDTP %s %s from %s matches no command" % (t, signal, mtype, d))
                return
            tx.update(result=mtype, t_rsp=t, rsp=msg["params"])

    # -------------------------------------------------------------------------------------------- AVRCP layer
    def _avrcp(self, t, h, d, cid, data):
        m = decode_avrcp(data)
        if m is not None:
            m.update(t=t, handle=h, cid=cid, **{"from": d})
            self.avrcp.append(m)

    # -------------------------------------------------------------------------------------------- queries
    def handles_of(self, addr):
        """ACL handles belonging to `addr`. If the link came up before the capture (no Connection Complete seen) and
        exactly one handle carried AVDTP, that handle is assumed."""
        hs = [h for h, a in self.handles.items() if a == addr.upper()]
        if hs:
            return hs
        av = {c["handle"] for c in self.channels if c["psm"] == PSM_AVDTP}
        unknown = [h for h in av if h not in self.handles]
        return unknown if len(unknown) == 1 and len(av) == 1 else []

    def txs(self, addr=None, signal=None, initiator=None):
        hs = None if addr is None else set(self.handles_of(addr))
        return [x for x in self.transactions if (hs is None or x["handle"] in hs)
                and (signal is None or x["signal"] == signal) and (initiator is None or x["initiator"] == initiator)]

    def avdtp_channels(self, addr=None, role=None):
        hs = None if addr is None else set(self.handles_of(addr))
        return [c for c in self.channels if c["psm"] == PSM_AVDTP and (hs is None or c["handle"] in hs)
                and (role is None or c["role"] == role)]

    def avctp_channels(self, addr=None, psm=PSM_AVCTP):
        """AVCTP control (PSM 23) or browsing (PSM 27) channels whose set-up was in the capture."""
        hs = None if addr is None else set(self.handles_of(addr))
        return [c for c in self.channels if c["psm"] == psm and (hs is None or c["handle"] in hs)]

    def summary(self):
        return {"frames": self.frames, "acl_frames": self.acl_frames, "links": {"0x%03x" % h: a for h, a in
                                                                             self.handles.items()},
                "avdtp_messages": len(self.messages), "transactions": len(self.transactions),
                "channels": len(self.channels), "problems": self.problems[:20]}


def looks_like_avctp(data):
    """AVCTP single-packet header carrying the AV/C profile identifier 0x110E."""
    return len(data) >= 6 and (data[0] >> 2) & 0x3 == 0 and struct.unpack_from(">H", data, 1)[0] == AVRCP_PID


def decode_avrcp(data):
    """One AVCTP single packet -> dict, or None. Fields: label, cr ("command"/"response"), ipid, ctype, opcode, and
    for vendor-dependent BT SIG PDUs: pdu, pdu_name, params (bytes), param_len; decoded volume / event where known;
    for PASS THROUGH: op_id, state ("pressed"/"released")."""
    if not looks_like_avctp(data):
        return None
    hdr = data[0]
    m = {"label": hdr >> 4, "cr": "response" if hdr & 0x2 else "command", "ipid": bool(hdr & 0x1)}
    av = data[3:]
    if len(av) < 3:
        return None
    m["ctype"] = AVC_CTYPES.get(av[0] & 0x0F, "0x%x" % (av[0] & 0x0F))
    m["subunit"] = av[1]
    m["opcode"] = av[2]
    m["opcode_name"] = AVC_OPCODES.get(av[2], "0x%02x" % av[2])
    m["operands"] = bytes(av[3:])
    if av[2] == AVC_OP_PASSTHROUGH and len(av) >= 5:
        m["op_id"] = av[3] & 0x7F
        m["state"] = "released" if av[3] & 0x80 else "pressed"
    elif av[2] == AVC_OP_VENDOR and len(av) >= 6 and av[3:6] != BT_SIG_COMPANY:
        m["company"] = av[3:6].hex()
    elif av[2] == AVC_OP_VENDOR and len(av) >= 10 and av[3:6] == BT_SIG_COMPANY:
        pdu, ln = av[6], struct.unpack_from(">H", av, 8)[0]
        params = bytes(av[10:10 + ln])
        m.update(pdu=pdu, pdu_name=AVRCP_PDUS.get(pdu, "0x%02x" % pdu), packet_type=av[7] & 0x3, param_len=ln,
                 params=params, params_complete=len(av) - 10 >= ln, company=BT_SIG_COMPANY.hex())
        if pdu == 0x50 and params:
            m["volume"] = params[0] & 0x7F
            m["volume_top_bit"] = bool(params[0] & 0x80)
        elif pdu == 0x31 and params:
            m["event"] = params[0]
            if params[0] == EVENT_VOLUME_CHANGED and m["cr"] == "response" and len(params) >= 2:
                m["volume"] = params[1] & 0x7F
                m["volume_top_bit"] = bool(params[1] & 0x80)
        elif pdu == 0x10 and params:
            m["capability_id"] = params[0]
            if m["cr"] == "response" and len(params) >= 2:
                n = params[1]
                size = 3 if params[0] == CAP_COMPANY_ID else 1
                body = params[2:]
                m["capability_count"] = n
                m["capabilities"] = [body[i:i + size].hex() if size == 3 else body[i]
                                     for i in range(0, min(len(body), n * size) - size + 1, size)]
                m["capabilities_len_ok"] = len(body) == n * size
    return m


def media_packets(dec, addr, t0, t1=None, direction="tester"):
    """Number of media packets sent in [t0, t1] on the DUT's media channels."""
    n = 0
    for c in dec.avdtp_channels(addr, "media"):
        for t in c["media"][direction + "_t"]:
            if t >= t0 and (t1 is None or t <= t1):
                n += 1
    return n


def unanswered(txs):
    return [x for x in txs if x["result"] is None]


# ---- BTSnoop files ---------------------------------------------------------------------------------------------------
def write_btsnoop(path, frames):
    """frames: iterable of (unix_time, opcode, index, payload). Written in one go (the caller makes it durable)."""
    out = bytearray(struct.pack(">8sII", BTSNOOP_MAGIC, 1, BTSNOOP_DATALINK_MONITOR))
    for t, opcode, index, payload in frames:
        flags = (opcode & 0xFFFF) | ((index & 0xFFFF) << 16)
        ts = int(t * 1_000_000) + BTSNOOP_EPOCH_OFFSET_US
        out += struct.pack(">IIIIq", len(payload), len(payload), flags, 0, ts) + payload
    with open(path, "wb") as f:
        f.write(out)
        f.flush()
        os.fsync(f.fileno())
    return len(out)


def read_btsnoop(path, index=None):
    """Yield (unix_time, opcode, index, payload) from a datalink-2001 BTSnoop file (btmon / btcapture / ours)."""
    with open(path, "rb") as f:
        hdr = f.read(16)
        if len(hdr) < 16 or hdr[:8] != BTSNOOP_MAGIC:
            raise ValueError("%s is not a BTSnoop file" % path)
        if struct.unpack(">I", hdr[12:16])[0] != BTSNOOP_DATALINK_MONITOR:
            raise ValueError("%s is not a Linux-monitor (2001) BTSnoop file" % path)
        while True:
            rh = f.read(24)
            if len(rh) < 24:
                return
            _orig, incl, flags, _drops, ts = struct.unpack(">IIIIq", rh)
            payload = f.read(incl)
            if len(payload) < incl:
                return
            idx = (flags >> 16) & 0xFFFF
            if index is None or idx == index:
                yield (ts - BTSNOOP_EPOCH_OFFSET_US) / 1e6, flags & 0xFFFF, idx, payload


def decode_file(path, index=None):
    dec = Decoder()
    for t, op, _idx, payload in read_btsnoop(path, index):
        dec.feed(t, op, payload)
    return dec


# ---- live capture ------------------------------------------------------------------------------------------------------
class MonitorRecorder(threading.Thread):
    """Record one controller's HCI traffic from the kernel monitor channel (needs root / CAP_NET_RAW).
    Usage: r = MonitorRecorder(hci).open(); r.start(); ... r.stop(); r.decode(); r.save(path)"""

    MAX_FRAMES = 400000

    def __init__(self, hci):
        super().__init__(daemon=True, name="hci-trace")
        self.hci = hci
        self.sock = None
        self.frames = []
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.error = None
        self.truncated = 0
        self.dropped_over_cap = 0

    def open(self):
        from hci_raw import _hci_bind, AF_BLUETOOTH, BTPROTO_HCI
        s = socket.socket(AF_BLUETOOTH, socket.SOCK_RAW | socket.SOCK_CLOEXEC, BTPROTO_HCI)
        try:
            _hci_bind(s, HCI_DEV_NONE, HCI_CHANNEL_MONITOR)
        except OSError:
            s.close()
            raise
        s.settimeout(0.3)
        for opt in (33, socket.SO_RCVBUF):                 # SO_RCVBUFFORCE first (root), then the normal limit
            try:
                s.setsockopt(socket.SOL_SOCKET, opt, 8 * 1024 * 1024)
                break
            except OSError:
                continue
        self.sock = s
        return self

    def run(self):
        while not self.stop_ev.is_set():
            try:
                data, _a, flags, _addr = self.sock.recvmsg(65536)
            except socket.timeout:
                continue
            except OSError as e:
                self.error = str(e)
                return
            t = time.time()
            if flags & socket.MSG_TRUNC:
                self.truncated += 1
            if len(data) < 6:
                continue
            opcode, index, ln = struct.unpack_from("<HHH", data, 0)
            if index != self.hci:
                continue
            with self.lock:
                if len(self.frames) < self.MAX_FRAMES:
                    self.frames.append((t, opcode, index, bytes(data[6:6 + ln])))
                else:
                    self.dropped_over_cap += 1

    def stop(self):
        self.stop_ev.set()
        if self.is_alive():
            self.join(2)
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def snapshot(self):
        with self.lock:
            return list(self.frames)

    def decode(self, since=None):
        dec = Decoder()
        for t, op, _i, p in self.snapshot():
            if since is None or t >= since:
                dec.feed(t, op, p)
        return dec

    def integrity(self):
        notes = []
        if self.error:
            notes.append("monitor socket error: %s" % self.error)
        if self.truncated:
            notes.append("%d frame(s) truncated by the kernel" % self.truncated)
        if self.dropped_over_cap:
            notes.append("%d frame(s) beyond the %d-frame cap were not kept" % (self.dropped_over_cap, self.MAX_FRAMES))
        return {"ok": not notes, "frames": len(self.frames), "notes": notes}

    def save(self, path):
        return write_btsnoop(path, self.snapshot())
