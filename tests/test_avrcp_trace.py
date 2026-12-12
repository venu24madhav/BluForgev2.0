import struct
import unittest
import _path  # noqa: F401
import avrcp_checks as C
import conf_trace as tr


def avctp(label, response, ctype, opcode, operands, ipid=False):
    hdr = (label << 4) | (0x2 if response else 0) | (0x1 if ipid else 0)
    return bytes([hdr]) + struct.pack(">H", tr.AVRCP_PID) + bytes([ctype, 0x48, opcode]) + operands


def vendor(label, response, ctype, pdu, params):
    return avctp(label, response, ctype, tr.AVC_OP_VENDOR,
                 tr.BT_SIG_COMPANY + bytes([pdu, 0]) + struct.pack(">H", len(params)) + params)


def acl(cid, payload, handle=0x100):
    l2 = struct.pack("<HH", len(payload), cid) + payload
    return struct.pack("<HH", handle | (0x2 << 12), len(l2)) + l2


class Decode(unittest.TestCase):
    def test_set_volume_command_and_response(self):
        c = tr.decode_avrcp(vendor(3, False, 0x0, 0x50, b"\x20"))
        self.assertEqual((c["cr"], c["ctype"], c["pdu_name"], c["volume"], c["label"]), ("command", "CONTROL", "SetAbsoluteVolume", 32, 3))
        r = tr.decode_avrcp(vendor(3, True, 0x9, 0x50, b"\x1e"))
        self.assertEqual((r["cr"], r["ctype"], r["volume"], r["volume_top_bit"]), ("response", "ACCEPTED", 30, False))

    def test_volume_changed_notification(self):
        m = tr.decode_avrcp(vendor(5, True, 0xD, 0x31, bytes([0x0D, 0x40])))
        self.assertEqual((m["ctype"], m["event"], m["volume"]), ("CHANGED", 0x0D, 0x40))

    def test_passthrough(self):
        m = tr.decode_avrcp(avctp(1, False, 0x0, tr.AVC_OP_PASSTHROUGH, bytes([0x44, 0x00])))
        self.assertEqual((m["op_id"], m["state"]), (0x44, "pressed"))
        m = tr.decode_avrcp(avctp(1, False, 0x0, tr.AVC_OP_PASSTHROUGH, bytes([0xC4, 0x00])))
        self.assertEqual(m["state"], "released")

    def test_not_avctp(self):
        self.assertIsNone(tr.decode_avrcp(b"\x80\x60\x00\x01\x00\x00\x00"))       # RTP media
        self.assertIsNone(tr.decode_avrcp(b"\x00\x01"))

    def test_decoder_finds_avrcp_on_unknown_cid(self):
        d = tr.Decoder()
        d.feed(1.0, tr.MON_ACL_TX, acl(0x41, vendor(2, False, 0x0, 0x50, b"\x10")))
        d.feed(1.1, tr.MON_ACL_RX, acl(0x40, vendor(2, True, 0x9, 0x50, b"\x10")))
        self.assertEqual([(m["from"], m["cr"]) for m in d.avrcp], [("tester", "command"), ("dut", "response")])


def msgs(*items):
    out = []
    for t, frm, raw in items:
        m = tr.decode_avrcp(raw)
        m.update(t=t, **{"from": frm})
        out.append(m)
    return out


class Verdict(unittest.TestCase):
    """AVRCP/TG/VLH/BV-02-C and AVRCP v1.6.3 section 6.13.3."""

    def test_pass_and_actual_value(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(4, True, 0x9, 0x50, b"\x20"))), 32, 0.9, 3.0)
        self.assertEqual((r["verdict"], r["actually_set"], r["response_ms"]), ("pass", 32, 50.0))

    def test_different_value_is_allowed_but_noted(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(4, True, 0x9, 0x50, b"\x1f"))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "pass")
        self.assertIn("set 31 when 32", r["note"])

    def test_rejected_fails(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(4, True, 0xA, 0x50, b"\x01"))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "fail")

    def test_no_response_fails(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20"))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "fail")

    def test_response_with_other_label_does_not_count(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(5, True, 0x9, 0x50, b"\x20"))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "fail")

    def test_top_bit_fails(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(4, True, 0x9, 0x50, b"\xa0"))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "fail")

    def test_changed_notification_after_our_command_fails(self):
        r = C.set_volume_step(msgs((1.0, "tester", vendor(4, False, 0x0, 0x50, b"\x20")),
                                   (1.05, "dut", vendor(4, True, 0x9, 0x50, b"\x20")),
                                   (1.2, "dut", vendor(6, True, 0xD, 0x31, bytes([0x0D, 0x20])))), 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "fail")
        self.assertEqual(r["volume_changed_notifications"], [32])

    def test_not_sent(self):
        r = C.set_volume_step([], 32, 0.9, 3.0)
        self.assertEqual(r["verdict"], "not_sent")
        self.assertEqual(C.overall([r]), "not_run")
        self.assertEqual(C.overall([]), "fail")


if __name__ == "__main__":
    unittest.main()
