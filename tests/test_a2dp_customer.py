"""The A2DP report with KPI tables and graphs, and the packet capture that every A2DP run saves."""
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

import _path  # noqa: F401
import acl_meter
import bluforge_classic as bc
import bluforge_report
import conf_runner as cr
import pcap_writer
import report_a2dp_customer as R
import server
from test_a2dp_combined import BAD, GOOD, checks
from test_report_series import _bytes, _series
from test_server import LiveServer

ADDR = "00:11:22:33:44:55"
A6 = bytes.fromhex("554433221100")
KEY = bytes(range(1, 17))


def counted(raw):
    """The series as a run stores it now: with packet counts, sizes and link details."""
    d = json.loads(raw)
    for r in d["runs"]:
        s = r["summary"]
        s.setdefault("acl_total", {"seconds": 60.0, "tx_bytes": 1000000, "done_bytes": 999000, "rx_bytes": 300})
        s["acl_total"].update(tx_bytes=1000000, tx_packets=2000, rx_packets=10, tx_min_bytes=7, tx_max_bytes=683)
        s["link"] = {"handle": 256, "link_type": 1, "cipher": 1, "key_bits": 128}
    return _bytes(d)


def cells(m, table, name):
    t = next(t for t in m["tables"] if table in t["title"])
    if "kv" in t:
        return dict(t["kv"])[name]
    return [c["text"] if isinstance(c, dict) else c for c in next(r for r in t["rows"] if r[0]["text"] == name)]


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = _bytes(_series())

    def test_no_limits_firmware_distance_or_note_and_problems_are_facts(self):
        d = _series()
        d["summary"].update(dut_firmware="9.9.9", distance_m=7.0, setup_note="far corner", fail_reasons=[
            "run 1 failed: 9 audio xruns/underruns (> 5); no samples collected", "run 3 could not be completed: the device did not answer"])
        d["runs"][0]["summary"].update(active_pct=90.0, xruns=9, xruns_measured=True, fail_reasons=[
            "transport active only 90.0% of the time (< 95.0%)", "9 audio xruns/underruns (> 5)", "no samples collected"])
        m = R.build(_bytes(d), {})
        page, text = R.render_html(m), " ".join(m["notes"])
        for gone in ("9.9.9", "far corner", "Firmware", "istance", "limit", "(> 5)", "95.0%"):
            self.assertNotIn(gone, page)
        for said in ("only 90.0 % of the time in test 1", "test 1 (9 times)", "Test 1: no samples collected.", "Test 3 could not be completed: the device did not answer."):
            self.assertIn(said, text)

    def test_a_test_without_any_data_says_why_and_shows_nothing_empty(self):
        d = _series()
        d["runs"] = []
        d["summary"].update(runs_done=0, kpis={}, runs=[{"index": i, "error": "x"} for i in (1, 2, 3)], fail_reasons=[
            "run %d could not be completed: Failed: br-connection-page-timeout" % i for i in (1, 2, 3)] + ["no run produced a result"])
        page = bluforge_report.make(_bytes(d), None, "html")[0].decode()
        self.assertIn("In every attempt, the device did not answer the connection request (page timeout).", page)
        self.assertIn("0 of 3", page)
        for gone in ("NOT VALID", "limit", "irmware", "istance", "Graphs", "median"):
            self.assertNotIn(gone, page)
        self.assertTrue(bluforge_report.make(_bytes(d), None, "pdf")[0].startswith(b"%PDF"))

    def test_tables_use_averages_and_no_grade(self):
        m = R.build(self.raw, {})
        page = R.render_html(m)
        for word in ("median", "percentile", "PASS", "FAIL", "nquiry", "Not checked", "Total data received"):
            self.assertNotIn(word, page)
        row = cells(m, "Stream and throughput", "Average throughput (kbps)")
        vals = [float(v) for v in row[1:-2]]
        self.assertAlmostEqual(float(row[-2]), sum(vals) / len(vals), delta=0.11)
        pdf, pages = R.render_pdf(m)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"/Subtype /Image", pdf)

    def test_own_packet_counts_are_shown_and_the_checks_capture_is_not_used(self):
        m = R.build(counted(self.raw), {}, "/no/such/file")
        self.assertEqual(cells(m, "Stream and throughput", "Total ACL packets")[1], "2,010")
        self.assertEqual(cells(m, "Stream and throughput", "Average packet size (bytes)")[1], "500")
        self.assertEqual(cells(m, "Connection details", "Link type"), "ACL (BR/EDR)")
        self.assertFalse([t for t in m["tables"] if "ACL packets (" in t["title"]])
        self.assertIn("Total ACL packets", dict(m["kpis"]))

    def test_codec_in_words(self):
        self.assertEqual(R._codec_text("SBC", {"freq": 48000, "mode": "joint", "bitpool_max": 53, "bitrate_kbps_max": 357.0}),
                         "SBC, 48 kHz, joint stereo, bitpool up to 53, up to 357 kbps")
        self.assertEqual(R._codec_text("AAC", "800084820000"), "AAC, 48 kHz, stereo, up to 131 kbps, variable bit rate")
        for odd in (None, "zz", [], {}, 5):
            self.assertEqual(R._codec_text("X", odd), "X")

    def test_problems_stay_visible(self):
        n = " ".join(R.build(self.raw, checks(GOOD, BAD))["notes"])
        self.assertIn("Please check the left and right", " ".join(R.build(self.raw, checks(("audio_listening", cr.FAIL, [("right channel tone", False, "heard: left")])))["notes"]))
        n = " ".join(R.build(self.raw, checks(("sdp_record", cr.FAIL, [("Record", False, "none found")])))["notes"])
        self.assertIn("Record (none found)", n)
        d = json.loads(self.raw)
        d["runs"][0]["summary"]["acl_integrity"] = {"ok": False, "notes": ["send backlog"]}
        self.assertIn("must not be used", " ".join(R.build(_bytes(d), {})["notes"]))
        d = json.loads(self.raw)
        d["summary"]["runs_requested"] = 9
        self.assertIn("did not complete", " ".join(R.build(_bytes(d), {})["notes"]))

    def test_an_unanswered_step_is_not_blamed_on_the_device(self):
        p = ("dut_initiated_setup", cr.FAIL, [("Stream set up", False, "no media transport")])
        c = checks(p, prompts=[{"text": "Switch it off. x", "answer": None}])
        self.assertNotIn("no media transport", " ".join(R.build(self.raw, c)["notes"]))
        c["prompts"][0]["answer"] = "done"
        self.assertIn("no media transport", " ".join(R.build(self.raw, c)["notes"]))

    def test_one_run_alone(self):
        d = json.loads(self.raw)
        one = {"summary": dict(d["runs"][0]["summary"], test="a2dp", addr=ADDR), "samples": d["runs"][0]["samples"]}
        raw = _bytes(one)
        page = bluforge_report.make(raw)[0].decode()
        self.assertIn("1. Connection timing", page)
        self.assertNotIn("Average per test", page)
        one["summary"]["csv_sha256"] = "00" * 32
        self.assertIn("must not be used", bluforge_report.make(_bytes(one), b"x")[0].decode())

    def test_a_stopped_stream_is_said_in_plain_words(self):
        import report_a2dp_customer
        self.assertEqual(report_a2dp_customer.plain_error("audio stream stopped unexpectedly: audio writer stopped: [Errno 32] Broken pipe"),
                         "the audio stream stopped before the end of the test")

    def test_no_run_with_data_falls_back(self):
        empty = _bytes({"schema": 2, "runs": [], "summary": {"test": "a2dp_series", "addr": ADDR, "runs_requested": 1, "runs": [{"index": 1, "error": "x"}]}})
        self.assertIn(b"there are no measurements to report", bluforge_report.make(empty)[0])
        self.assertIn(b"RESULT NOT VALID", bluforge_report.make_a2dp_checks(checks(GOOD), empty)[0])


class Meter(unittest.TestCase):
    def test_counts_sizes_and_link(self):
        m = acl_meter.AclMeter(0)
        m.feed(2, b"\x05\x04\x0d" + A6 + bytes(7), 1)
        m.feed(3, b"\x03\x0b\x00\x00\x01" + A6 + b"\x01\x00", 2)
        m.feed(3, b"\x08\x04\x00\x00\x01\x01", 3)
        m.feed(3, b"\x0e\x07\x01\x08\x14\x00\x00\x01\x10", 4)
        self.assertEqual(m.link_report(ADDR), {"handle": 256, "link_type": 1, "cipher": 1, "key_bits": 128})
        self.assertIsNone(m.link_report("AA:AA:AA:AA:AA:AA"))
        acl = lambda n: struct.pack("<HHHH", 0x2100, n, n - 4, 0x41) + bytes(n - 4)  # noqa: E731
        m.feed(4, acl(500), 5)
        m.start_sizes()
        a = m.snapshot_all()
        for n in (7, 600, 90):
            m.feed(4, acl(n), 6)
        m.feed(5, acl(12), 7)
        self.assertEqual(m.size_range([256]), (7, 600))
        self.assertIsNone(m.size_range([1]))
        b = m.snapshot_all()
        b["t"] = a["t"] + 1
        r = acl_meter.rates_for(a, b, [256])
        self.assertEqual((r["tx_packets"], r["rx_packets"], r["tx_bytes"]), (3, 1, 697))


class Capture(unittest.TestCase):
    def test_keys_never_reach_the_file(self):
        smp = struct.pack("<HHHH", 0x2100, 21, 17, 6) + b"\x06" + KEY
        packets = [(2, b"\x0b\x04\x16" + A6 + KEY), (3, b"\x18\x17" + A6 + KEY + b"\x04"), (3, b"\x15\x17\x01" + A6 + KEY),
                   (2, b"\x0d\x04\x17" + A6 + b"\x10" + KEY), (2, b"\x19\x20\x1c" + bytes(12) + KEY), (2, b"\x1a\x20\x12\x00\x01" + KEY),
                   (4, smp), (5, smp), (2, b"\x05\x04\x0d" + A6 + bytes(7))]
        with tempfile.TemporaryDirectory() as d:
            c = pcap_writer.RunCapture(os.path.join(d, "x.pcap"))
            for op, p in packets:
                self.assertEqual(len(pcap_writer.without_keys(op, p)), len(p))
                c.frame(op, p, 1_700_000_000_123_456_000)
            c.frame(9, b"note", 1)                      # not a packet
            c.close()
            with open(os.path.join(d, "x.pcap"), "rb") as f:
                data = f.read()
        self.assertEqual(c.report(), {"file": "x.pcap", "packets": len(packets), "bytes": len(data), "complete": True})
        self.assertNotIn(KEY[:8], data)
        self.assertIn(b"\x05\x04\x0d" + A6, data)       # an ordinary packet is untouched
        audio = struct.pack("<HHHH", 0x2100, 21, 17, 0x41) + b"\x06" + KEY
        self.assertEqual(pcap_writer.without_keys(4, audio), audio)

    def test_a_full_file_or_disk_error_ends_the_capture_only(self):
        with tempfile.TemporaryDirectory() as d:
            c = pcap_writer.RunCapture(os.path.join(d, "x.pcap"), 60)
            c.frame(3, bytes(100), 1)
            self.assertFalse(c.report()["complete"])
            c.close()
            c = pcap_writer.RunCapture(os.path.join(d, "y.pcap"))
            with mock.patch.object(c.w, "write", side_effect=OSError("disk full")):
                c.frame(3, b"\x01\x01\x00", 1)
            self.assertFalse(c.report()["complete"])
            c.close()

    def test_start_and_end(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bc, "LOG_DIR", d):
            rec = bc.Recorder("a2dp", ADDR, 0)
            a, b = bc.start_run_capture(rec), bc.start_run_capture(rec)
            self.assertNotEqual(a.name, b.name)
            self.assertEqual(bc.end_run_captures()["file"], b.name)
            self.assertIsNone(bc.end_run_captures())
            with mock.patch.object(bc.shutil, "disk_usage", return_value=mock.Mock(free=1)):
                self.assertIsNone(bc.start_run_capture(rec))

    def test_download(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(server, "RESULTS_DIR", d):
            with open(os.path.join(d, "20261224-152221_a2dp_001122334455.pcap"), "wb") as f:
                f.write(b"capture")
            s = LiveServer()
            try:
                r = s.req("GET", "/api/classic/result/20261224-152221_a2dp_001122334455.pcap")
                self.assertEqual((r[0], r[2]), (200, b"capture"))
                self.assertEqual(s.req("GET", "/api/classic/result/nothing.pcap")[0], 404)
                self.assertEqual(s.req("GET", "/api/classic/result/..%2Fx.pcap")[0], 404)
            finally:
                s.close()


if __name__ == "__main__":
    unittest.main()
