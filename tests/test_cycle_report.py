"""The connection reliability test: what is read from its packet capture, and its report."""
import json
import os
import struct
import tempfile
import unittest

import _path  # noqa: F401
import bluforge_report
import cycle_packets as cp
import pcap_writer
import report_cycle_customer as R

ADDR = "00:11:22:33:44:55"
A6 = bytes.fromhex("554433221100")
T0 = 1800000000.0
evt = lambda code, body: (3, bytes([code, len(body)]) + body)  # noqa: E731
cmd = lambda op, body: (2, struct.pack("<HB", op, len(body)) + body)  # noqa: E731
ASK = cmd(0x0405, A6 + bytes(7))


def l2(h, cid, data, sent):
    p = struct.pack("<HH", len(data), cid) + data
    return (4 if sent else 5), struct.pack("<HH", h | 0x2000, len(p)) + p


def up(h, status=0):
    return evt(0x03, bytes([status]) + struct.pack("<H", h) + A6 + b"\x01\x00")


def link(t, h=0x100, paging=0.5):
    """A connection that is asked for at t, up after `paging`, encrypted 100 ms later and has its audio stream open 200 ms after that."""
    u = t + paging
    return [(t, *ASK), (u, *up(h)), (u + 0.1, *evt(0x08, b"\0" + struct.pack("<H", h) + b"\x02")),
            (u + 0.11, *evt(0x0E, b"\x01\x08\x14\0" + struct.pack("<H", h) + b"\x10")),
            (u + 0.15, *l2(h, 1, struct.pack("<BBHHH", 2, 1, 4, 0x19, 0x40), True)), (u + 0.16, *l2(h, 1, struct.pack("<BBHHHHH", 3, 1, 8, 0x50, 0x40, 0, 0), False)),
            (u + 0.25, *l2(h, 0x50, b"\x10\x06\x04", True)), (u + 0.3, *l2(h, 0x40, b"\x12\x06", False))]


def off(t, h=0x100, took=0.08):
    return [(t, *cmd(0x0406, struct.pack("<HB", h, 0x13))), (t + took, *evt(0x05, b"\0" + struct.pack("<H", h) + b"\x16"))]


def row(n, t, ok=True, until=1.0, off_at=None, **kw):
    return dict({"n": n, "at": t, "until": t + until, "off_at": off_at, "ok": ok, "transport_ms": 900.0}, **kw)


def scene():
    """1 fine, 2 needs two requests, 3 no answer, 4 dropped by the device, 5 connected by the device itself."""
    f = link(T0) + off(T0 + 5)
    f += [(T0 + 10, *ASK), (T0 + 10.4, *up(0, 4))] + link(T0 + 10.5) + off(T0 + 15)
    f += [(T0 + 20, *ASK), (T0 + 25.1, *up(0, 4))]
    f += link(T0 + 30) + [(T0 + 32.5, *evt(0x05, b"\0\x00\x01\x13"))]
    own = link(T0 + 38)
    f += [(T0 + 38, *evt(0x04, A6 + bytes(4)))] + own[1:]
    rows = [row(1, T0, off_at=T0 + 4.9), row(2, T0 + 10, until=1.6, off_at=T0 + 14.9), row(3, T0 + 20, ok=False, until=5.2, error="Failed: br-connection-page-timeout"),
            row(4, T0 + 30), row(5, T0 + 40, until=0.1)]
    return f, rows


def result(rows, facts, **kw):
    ok = sum(1 for r in rows if r["ok"])
    return json.dumps({"summary": dict({"test": "cycle", "addr": ADDR, "hci": 1, "dut": {"name": "Buds"}, "radio": {"addr": "AA:BB:CC:DD:EE:FF"}, "cycles": len(rows), "ok": ok,
                                        "cycles_requested": len(rows), "gap_s": 3.0, "duration_s": 50.0, "link": facts, "tool_version": "1",
                                        "pcap": {"file": "x.pcap", "complete": True}, "started_at": "2026-12-28T10:00:00+00:00"}, **kw), "samples": rows}).encode()


class Packets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        frames, cls.rows = scene()
        with tempfile.TemporaryDirectory() as d:                      # through a real pcap file, as in a test
            p = os.path.join(d, "x.pcap")
            cap = pcap_writer.RunCapture(p)
            for t, op, data in frames:
                cap.frame(op, data, int(t * 1e9))
            cap.close()
            cls.found = cp.links(cp.read_pcap(p), ADDR)
        cls.facts = cp.add_to_cycles(cls.rows, cls.found)

    def test_steps_of_a_connection(self):
        r = self.rows[0]
        for key, ms in (("paging_ms", 500), ("security_ms", 100), ("profile_ms", 200), ("setup_ms", 800), ("release_ms", 80)):
            self.assertAlmostEqual(r[key], ms, delta=0.3, msg=key)
        self.assertEqual((r["requests"], r["dropped"], r["by_device"]), (1, False, False))
        self.assertEqual(self.facts, {"link_type": 1, "cipher": "AES-CCM", "key_bits": 128, "connections": 4, "encrypted": 4})

    def test_a_repeated_request_counts_in_the_time(self):
        self.assertEqual(self.rows[1]["requests"], 2)
        self.assertAlmostEqual(self.rows[1]["setup_ms"], 1300, delta=0.3)

    def test_failed_dropped_and_self_made_connections(self):
        self.assertEqual(self.rows[2]["hci_status"], 4)
        self.assertNotIn("setup_ms", self.rows[2])
        self.assertEqual((self.rows[3]["dropped"], self.rows[3]["end_reason"], self.rows[3]["held_s"]), (True, 0x13, 2.0))
        self.assertTrue(self.rows[4]["by_device"])

    def test_the_report_says_what_happened(self):
        m = R.build(result(self.rows, self.facts))
        text = " ".join(m["notes"])
        for said in ("Connection 3 failed: the device did not answer the connection request (page timeout).", "Connection 4 dropped by itself 2.0 s after it came up: the device ended the connection.",
                     "connected by itself before BluForge asked in connection 5", "ask more than once in connection 2"):
            self.assertIn(said, text)
        self.assertEqual(dict(m["kpis"])["Successful"], "4 of 5")
        self.assertEqual(dict(m["kpis"])["Success rate"], "80.0 %")
        total = next(r for r in m["tables"][1]["rows"] if r[0]["text"].startswith("Set-up latency"))
        self.assertEqual([c["text"] for c in total[1:4]], ["967", "800", "1,300"])                 # connections 1, 2 and 4

    def test_html_and_pdf_without_a_grade(self):
        raw = result(self.rows, self.facts)
        page = bluforge_report.make(raw, None, "html")[0].decode()
        for word in ("PASS", "FAIL", "median", "percentile", "None"):
            self.assertNotIn(word, page)
        self.assertTrue(bluforge_report.make(raw, None, "pdf")[0].startswith(b"%PDF"))


class DeviceHangsUp(unittest.TestCase):
    def test_a_device_that_ends_the_link_after_the_audio_was_closed_is_timed_and_not_a_drop(self):
        f = link(T0) + [(T0 + 5, *l2(0x100, 0x50, b"\x20\x08\x04", True)), (T0 + 5.01, *l2(0x100, 0x40, b"\x22\x08", False)),
                        (T0 + 5.19, *evt(0x05, b"\0\x00\x01\x13"))]
        rows = [row(1, T0, off_at=T0 + 4.99)]
        facts = cp.add_to_cycles(rows, cp.links(f, ADDR))
        self.assertAlmostEqual(rows[0]["release_ms"], 190, delta=0.3)
        self.assertEqual((rows[0]["dropped"], rows[0]["release_by_device"]), (False, True))
        m = R.build(result(rows, facts))
        self.assertIn("Disconnection (link ended by the device)", [r[0]["text"] for r in m["tables"][1]["rows"]])

    def test_no_disconnection_column_without_a_value(self):
        rows = [row(1, T0, off_at=T0 + 9)]
        facts = cp.add_to_cycles(rows, cp.links(link(T0), ADDR))
        self.assertNotIn("Disconnection", [c[0] for c in R.build(result(rows, facts))["tables"][3]["columns"]])


class Report(unittest.TestCase):
    def test_nothing_connected(self):
        rows = [row(n, T0 + n * 10, ok=False, hci_status=4, requests=4) for n in (1, 2)]
        m = R.build(result(rows, {"link_type": None, "cipher": None, "key_bits": None, "connections": 0, "encrypted": 0}))
        self.assertEqual(m["notes"], ["Connections 1 and 2 failed: the device did not answer the connection request (page timeout)."])
        self.assertNotIn("Encryption", dict(m["tables"][2]["kv"]))
        self.assertEqual(m["bars"] + m["lines"], [])
        R.A.render_pdf(m), R.A.render_html(m)

    def test_a_test_from_before_the_captures(self):
        rows = [{"n": n, "ok": True, "transport_ms": 400.0 + n} for n in (1, 2, 3)]
        m = R.build(result(rows, None, pcap=None))
        self.assertIn("BluForge's own clock", " ".join(m["notes"]))
        self.assertEqual(dict(m["kpis"])["Dropped"], "not recorded")
        self.assertNotIn("dropped by itself", " ".join(m["notes"]))

    def test_a_long_test_lists_only_the_connections_that_need_a_look(self):
        rows = [row(n, T0 + n * 10, setup_ms=500.0, paging_ms=300.0, security_ms=100.0, profile_ms=100.0, requests=1) for n in range(1, 101)]
        rows[41].update(ok=False, hci_status=0x10)
        m = R.build(result(rows, {"link_type": 1, "connections": 99, "encrypted": 99}))
        self.assertEqual([r[0]["text"] for r in m["tables"][3]["rows"]], ["42"])
        self.assertEqual(dict(m["tables"][0]["kv"])["Most successful in a row"], "58")

    def test_no_connection_at_all_has_no_report(self):
        with self.assertRaises(bluforge_report.ReportError):
            bluforge_report.make(result([], None))


if __name__ == "__main__":
    unittest.main()
