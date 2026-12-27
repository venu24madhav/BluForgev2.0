#!/usr/bin/env python3
"""
avctp_raw.py - BluForge's own AVRCP Controller on a plain L2CAP socket (PSM 23), for the commands BlueZ never sends: UNIT INFO,
SUBUNIT INFO, GetCapabilities(COMPANY_ID) and deliberately invalid commands. BlueZ's AVRCP must be released first, because a
device accepts one control channel. The same bytes are in the HCI trace of the run.
"""
import socket
import time

import conf_trace as tr

CTYPE = {"CONTROL": 0x0, "STATUS": 0x1, "NOTIFY": 0x3, "NOT_IMPLEMENTED": 0x8, "ACCEPTED": 0x9}
HEADER_PID = bytes([0x11, 0x0E])
SIG = tr.BT_SIG_COMPANY


def frame(label, response, ctype, subunit, opcode, operands):
    return bytes([(label & 0xF) << 4 | (2 if response else 0)]) + HEADER_PID + bytes([CTYPE[ctype], subunit, opcode]) + operands


def pdu(pdu_id, params):
    """Operands of an AVRCP specific (vendor dependent) command."""
    return SIG + bytes([pdu_id, 0, len(params) >> 8, len(params) & 0xFF]) + params


class AvctpLink:
    def __init__(self, sock, clock=time.time):
        self.s, self.clock, self.label = sock, clock, 0

    def request(self, ctype, subunit, opcode, operands, timeout=2.0):
        """Send one command and return the DUT's first response to it (conf_trace.decode_avrcp) or None. The DUT's own commands
        that arrive meanwhile are answered, as a phone would, so the DUT does not give up the connection."""
        self.label = (self.label + 1) % 16
        self.s.send(frame(self.label, False, ctype, subunit, opcode, operands))
        end = self.clock() + timeout
        while self.clock() < end:
            self.s.settimeout(max(0.05, end - self.clock()))
            try:
                data = self.s.recv(1024)
            except (socket.timeout, TimeoutError):
                break
            if not data:
                raise OSError("the device closed the control channel")
            m = tr.decode_avrcp(data)
            if m is None:
                continue
            if m["cr"] == "command":
                ok = m["opcode"] == tr.AVC_OP_PASSTHROUGH
                self.s.send(frame(m["label"], True, "ACCEPTED" if ok else "NOT_IMPLEMENTED", m["subunit"], m["opcode"], m["operands"]))
            elif m["label"] == self.label and m["opcode"] == opcode:
                return m
        return None

    def close(self):
        self.s.close()


def connect(local, addr, timeout=10):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    try:
        s.bind((local, 0))
        s.settimeout(timeout)
        s.connect((addr, tr.PSM_AVCTP))
    except OSError:
        s.close()
        raise
    return AvctpLink(s)
