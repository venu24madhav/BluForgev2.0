"""Connection time split into its phases (DUT answering the call, security), from HCI commands and events."""
import struct
import unittest

import _path  # noqa: F401
import acl_meter as M

ADDR = "6A:EA:C1:BE:24:EB"
RAW = bytes(reversed(bytes.fromhex(ADDR.replace(":", ""))))


def page(m, ts_ms):
    m.feed(M.MON_COMMAND_PKT, struct.pack("<HB", 0x0405, 13) + RAW + b"\x18\xcc\x01\x00\x00\x00\x01", ts_ms * 10**6)


def complete(m, ts_ms, status=0, handle=0x100):
    body = struct.pack("<BH", status, handle) + RAW + b"\x01\x00"
    m.feed(M.MON_EVENT_PKT, bytes([0x03, len(body)]) + body, ts_ms * 10**6)


def encrypted(m, ts_ms, handle=0x100):
    body = struct.pack("<BHB", 0, handle, 1)
    m.feed(M.MON_EVENT_PKT, bytes([0x08, len(body)]) + body, ts_ms * 10**6)


class Phases(unittest.TestCase):
    def test_answer_and_security(self):
        m = M.AclMeter(0)
        page(m, 1000)
        complete(m, 2150)
        encrypted(m, 2307)
        self.assertEqual(m.connect_phases(ADDR), {"seen": True, "failed_pages": 0, "answer_ms": 1150.0, "security_ms": 157.0})

    def test_unanswered_call_counts_in_the_answer_time(self):
        m = M.AclMeter(0)
        page(m, 0)
        complete(m, 5120, status=0x04)            # page timeout: the DUT never answered
        page(m, 5200)
        complete(m, 5900)
        encrypted(m, 6000)
        ph = m.connect_phases(ADDR.lower())
        self.assertEqual(ph["failed_pages"], 1)
        self.assertEqual(ph["answer_ms"], 5900.0)

    def test_no_page_seen(self):
        self.assertIsNone(M.AclMeter(0).connect_phases(ADDR))


if __name__ == "__main__":
    unittest.main()
