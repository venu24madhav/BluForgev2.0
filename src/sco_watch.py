#!/usr/bin/env python3
"""
sco_watch.py - passive record of the synchronous (SCO/eSCO) link set-up on one controller.

Opens a raw HCI socket (HCI_CHANNEL_RAW, root) next to BlueZ - it does not take the controller away - and keeps:
  - the host's request: HCI Setup Synchronous Connection (0x0428) or Enhanced Setup Synchronous Connection (0x043D):
    Max_Latency, Packet_Type, Retransmission_Effort, air coding;
  - the result: Synchronous Connection Complete (event 0x2C) and Changed (0x2D): link type, Transmission_Interval,
    Retransmission_Window, packet lengths, air mode.

`settings_name()` matches a request against the HFP v1.10 parameter sets (tables 6.11, 6.12 and 6.14):
D0/D1 (SCO), S1-S4 (eSCO CVSD), T1/T2 (eSCO transparent, mSBC).
"""
import socket
import struct
import threading
import time

SOL_HCI, HCI_FILTER = 0, 2
HCI_COMMAND_PKT, HCI_EVENT_PKT = 0x01, 0x04
OP_SETUP_SYNC, OP_ENH_SETUP_SYNC = 0x0428, 0x043D
EV_SYNC_COMPLETE, EV_SYNC_CHANGED = 0x2C, 0x2D
EV_DISCONN_COMPLETE = 0x05

# eSCO Packet_Type bits (HCI Setup Synchronous Connection): bits 0-5 allow HV1..EV5,
# bits 6-9 are "may NOT be used" for 2-EV3, 3-EV3, 2-EV5, 3-EV5.
PT_HV1, PT_HV2, PT_HV3, PT_EV3, PT_EV4, PT_EV5 = [1 << i for i in range(6)]
PT_NO_2EV3, PT_NO_3EV3, PT_NO_2EV5, PT_NO_3EV5 = [1 << i for i in range(6, 10)]
AIR_MODES = {0x00: "u-law", 0x01: "A-law", 0x02: "CVSD", 0x03: "transparent"}
LINK_TYPES = {0x00: "SCO", 0x02: "eSCO"}


def packet_types(pt):
    """Names of the packet types a Packet_Type field allows."""
    out = [n for b, n in ((PT_HV1, "HV1"), (PT_HV2, "HV2"), (PT_HV3, "HV3"), (PT_EV3, "EV3"),
                          (PT_EV4, "EV4"), (PT_EV5, "EV5")) if pt & b]
    out += [n for b, n in ((PT_NO_2EV3, "2-EV3"), (PT_NO_3EV3, "3-EV3"), (PT_NO_2EV5, "2-EV5"),
                           (PT_NO_3EV5, "3-EV5")) if not pt & b]
    return out


def settings_name(max_latency, pt, retrans, transparent):
    """HFP parameter set this request matches, or None. EDR-only sets (S2-S4, T2) mean 2-EV3 allowed."""
    allowed = set(packet_types(pt))
    if not transparent:
        if max_latency in (4, 5) and allowed & {"HV1", "HV3"} and retrans in (0x00, 0xFF):
            return "D1" if "HV3" in allowed else "D0"
        if "2-EV3" in allowed:
            if max_latency == 12 and retrans == 0x02:
                return "S4"
            if max_latency == 10 and retrans == 0x01:
                return "S3"
            if max_latency == 7 and retrans == 0x01:
                return "S2"
        if "EV3" in allowed and max_latency == 7 and retrans == 0x01:
            return "S1"
        return None
    if "2-EV3" in allowed and max_latency == 13 and retrans == 0x02:
        return "T2"
    if "EV3" in allowed and max_latency == 8 and retrans == 0x02:
        return "T1"
    return None


def parse_command(op, p):
    """Decode a Setup / Enhanced Setup Synchronous Connection command's parameters."""
    if op == OP_SETUP_SYNC and len(p) >= 17:
        handle, _tx, _rx, lat, voice, retrans, pt = struct.unpack_from("<HIIHHBH", p)
        transparent = (voice & 0x3) == 0x3
        return {"cmd": "setup", "acl_handle": handle, "max_latency_ms": lat, "packet_type": pt,
                "packet_types": packet_types(pt), "retrans_effort": retrans,
                "air_coding": "transparent" if transparent else "CVSD",
                "settings": settings_name(lat, pt, retrans, transparent)}
    if op == OP_ENH_SETUP_SYNC and len(p) >= 59:
        handle = struct.unpack_from("<H", p)[0]
        tx_coding = p[10]                                  # Transmit_Coding_Format: coding format octet
        lat, pt, retrans = struct.unpack_from("<HHB", p, 54)
        transparent = tx_coding in (0x03, 0x05)            # coding format: 0x02 CVSD, 0x03 transparent, 0x05 mSBC
        return {"cmd": "enhanced_setup", "acl_handle": handle, "max_latency_ms": lat, "packet_type": pt,
                "packet_types": packet_types(pt), "retrans_effort": retrans,
                "air_coding": "transparent" if transparent else ("CVSD" if tx_coding == 0x02 else "0x%02x" % tx_coding),
                "settings": settings_name(lat, pt, retrans, transparent)}
    return None


def parse_event(ev, p):
    if ev == EV_DISCONN_COMPLETE and len(p) >= 4:
        status, handle, reason = struct.unpack_from("<BHB", p)
        return {"event": "disconnect", "status": status, "handle": handle, "reason": reason}
    if ev == EV_SYNC_COMPLETE and len(p) >= 17:
        status, handle = struct.unpack_from("<BH", p)
        addr = ":".join("%02X" % b for b in reversed(p[3:9]))
        link, interval, window, rx_len, tx_len, air = struct.unpack_from("<BBBHHB", p, 9)
        return {"event": "complete", "status": status, "handle": handle, "addr": addr,
                "link_type": LINK_TYPES.get(link, "0x%02x" % link), "tx_interval_slots": interval,
                "retrans_window_slots": window, "rx_packet_len": rx_len, "tx_packet_len": tx_len,
                "air_mode": AIR_MODES.get(air, "0x%02x" % air)}
    if ev == EV_SYNC_CHANGED and len(p) >= 9:
        status, handle, interval, window, rx_len, tx_len = struct.unpack_from("<BHBBHH", p)
        return {"event": "changed", "status": status, "handle": handle, "tx_interval_slots": interval,
                "retrans_window_slots": window, "rx_packet_len": rx_len, "tx_packet_len": tx_len}
    return None


def parse_packet(pkt):
    """One raw HCI packet (type octet first) -> a dict, or None if it is not a synchronous-link one."""
    if len(pkt) >= 4 and pkt[0] == HCI_COMMAND_PKT:
        op, plen = struct.unpack_from("<HB", pkt, 1)
        return parse_command(op, pkt[4:4 + plen])
    if len(pkt) >= 3 and pkt[0] == HCI_EVENT_PKT:
        ev, plen = pkt[1], pkt[2]
        return parse_event(ev, pkt[3:3 + plen])
    return None


class ScoWatch:
    """Background reader; `records` collects every request and result in order, with a time stamp."""

    def __init__(self, hci):
        self.hci = hci
        self.records = []
        self.error = None
        self._stop = threading.Event()
        self._sock = None
        self._t = None

    def start(self):
        try:
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
            s.bind((self.hci,))
            # all command + event packets, every event code
            s.setsockopt(SOL_HCI, HCI_FILTER, struct.pack("<IIIHxx", (1 << HCI_COMMAND_PKT) | (1 << HCI_EVENT_PKT),
                                                          0xFFFFFFFF, 0xFFFFFFFF, 0))
            s.settimeout(0.3)
            self._sock = s
        except OSError as e:
            self.error = "cannot open the HCI monitor: %s" % e
            return self
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def _run(self):
        while not self._stop.is_set():
            try:
                pkt = self._sock.recv(1024)
            except socket.timeout:
                continue
            except OSError as e:
                self.error = str(e)
                return
            rec = parse_packet(pkt)
            if rec:
                rec["t"] = round(time.time(), 3)
                self.records.append(rec)

    def stop(self):
        self._stop.set()
        if self._t:
            self._t.join(1.0)
        if self._sock:
            self._sock.close()
        return self.records

    def summary(self):
        """Last request and last successful completion: what was asked for and what was agreed."""
        req = [r for r in self.records if "cmd" in r]
        done = [r for r in self.records if r.get("event") == "complete"]
        ok = [r for r in done if r["status"] == 0]
        return {"requests": req[-4:], "requested": req[-1] if req else None,
                "result": (ok or done or [None])[-1], "error": self.error}
