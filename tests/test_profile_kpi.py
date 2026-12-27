#!/usr/bin/env python3
"""The AVRCP and HFP KPI reports, and the packet capture of every profile run with its keys blanked."""
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "src"), HERE]

import avrcp_conf as av
import conf_report
import conf_runner as cr
import conf_trace as tr
import pcap_writer
import report_avrcp_customer as RA
import report_hfp_customer as RH
import server
import test_avrcp_conformance as TA
import test_hfp_conformance as TH
from test_server import LiveServer

KEY = bytes(range(0xA0, 0xB0))
ADDR = "00:11:22:33:44:55"
RAW = bytes.fromhex(ADDR.replace(":", ""))[::-1]


def snoop(frames):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.btsnoop")
        tr.write_btsnoop(p, [(t, op, 1, x) for t, op, x in frames])
        with open(p, "rb") as f:
            return f.read()


SECRETS = [(1.0, 2, b"\x0b\x04\x16" + RAW + KEY), (1.1, 3, b"\x18\x17" + RAW + KEY + b"\x04"), (1.2, 17, b"\x09\x00" + KEY), (1.3, 3, b"\x05\x04\x00\x00\x01\x13")]


class Captures(unittest.TestCase):
    def test_keys_are_blank_in_both_formats(self):
        raw = snoop(SECRETS)
        self.assertEqual(raw.count(KEY), 3)
        a, b = pcap_writer.snoop_without_keys(raw), pcap_writer.snoop_to_pcap(raw)
        self.assertNotIn(KEY, a)
        self.assertNotIn(KEY, b)
        self.assertEqual(len(a), len(raw))
        self.assertIn(RAW, b)                                          # only the key is gone
        self.assertEqual(b[:24], pcap_writer.GLOBAL_HEADER)
        o, got = 24, []
        while o < len(b):
            sec, us, n, _n = struct.unpack("<IIII", b[o:o + 16])
            got.append((round(sec + us / 1e6, 3), struct.unpack(">I", b[o + 16:o + 20])[0], b[o + 20], b[o + 21:o + 16 + n]))
            o += 16 + n
        self.assertEqual([x[:3] for x in got], [(1.0, 0, 1), (1.1, 1, 4), (1.3, 1, 4)])      # not the program-to-kernel message
        self.assertEqual(got[2][3], SECRETS[3][2])

    def test_a_damaged_file_is_refused(self):
        self.assertRaises(ValueError, pcap_writer.snoop_to_pcap, b"nothing")
        self.assertEqual(len(pcap_writer.snoop_to_pcap(snoop(SECRETS)[:-3])), len(pcap_writer.snoop_to_pcap(snoop(SECRETS[:3]))))

    def test_download_from_the_unit(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(server, "CONF_DIR", d):
            for tail in ("", "_avrcp", "_hfp"):
                os.makedirs(os.path.join(d, "20261224-151520_001122334455" + tail))
                with open(os.path.join(d, "20261224-151520_001122334455" + tail, "trace.btsnoop"), "wb") as f:
                    f.write(snoop(SECRETS))
            s = LiveServer()
            try:
                for tail in ("", "_avrcp", "_hfp"):
                    st, h, body = s.req("GET", "/api/conformance/run/20261224-151520_001122334455%s/packets.pcap" % tail)
                    self.assertEqual((st, h["Content-Type"]), (200, "application/vnd.tcpdump.pcap"))
                    self.assertIn("20261224-151520_001122334455%s_packets.pcap" % tail, h["Content-Disposition"])
                    self.assertEqual(body, pcap_writer.snoop_to_pcap(snoop(SECRETS)))
                    self.assertNotIn(KEY, s.req("GET", "/api/conformance/run/20261224-151520_001122334455%s/trace.btsnoop" % tail)[2])
                for bad in ("20261224-151521_001122334455/packets.pcap", "..%2F..%2Fx/packets.pcap", "nothing/trace.btsnoop"):
                    self.assertEqual(s.req("GET", "/api/conformance/run/" + bad)[0], 404)
            finally:
                s.close()

    def test_download_of_a_run_on_a_resource(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(server, "CONF_DIR", d), \
                mock.patch.object(server, "CLUSTER") as hub:
            hub.fetch_conformance.return_value = (200, {}, snoop(SECRETS))
            s = LiveServer()
            try:
                st, _h, body = s.req("GET", "/api/conformance/run/20261224-151520_001122334455_hfp/packets.pcap")
            finally:
                s.close()
        self.assertEqual(hub.fetch_conformance.call_args[0], ("20261224-151520_001122334455_hfp", "trace.btsnoop"))
        self.assertEqual((st, KEY in body, len(body) > 24), (200, False, True))


def save(suite, res, frames, d):
    rec = type("R", (), {"save": lambda self, p: tr.write_btsnoop(p, [(t, o, 1, x) for t, o, x in frames])})()
    rep = conf_report.build(res, {"addr": res["profile"]["addr"], "hci": 1, "started": "2026-12-24T15:11:36+00:00", "finished": "f", "stamp": "20261224-151136"}, suite)
    folder, _s = conf_report.save(rep, d, rec)
    with open(os.path.join(folder, "report.html"), encoding="utf-8") as f:
        return rep, folder, f.read()


class Avrcp(unittest.TestCase):
    def test_volume_is_set_ten_times_and_put_back(self):
        st, res = TA.run(None, None, ["absolute_volume"])
        steps = res["procedures"]["absolute_volume"]["evidence"]["steps"]
        self.assertEqual(len(steps), av.VOLUME_COMMANDS)
        self.assertEqual(steps[-1]["requested"], res["procedures"]["absolute_volume"]["evidence"]["restored_volume"])
        self.assertEqual(len(res["procedures"]["absolute_volume"]["checks"]), 4)          # good repeats add no lines

    def test_a_repeat_that_goes_wrong_is_listed(self):
        st, n = TA.FakeStation(), []
        st.connect_device()
        good = st.set_volume

        def set_volume(v):
            n.append(v)
            if len(n) == 7:
                st._send("tester", TA.vendor(st._lbl(), False, "CONTROL", 0x50, bytes([v])))     # no answer
            else:
                good(v)
        st.set_volume = set_volume
        res = av.run(st, cr.Operator(None), ["absolute_volume"])
        self.assertEqual(res["procedures"]["absolute_volume"]["verdict"], cr.FAIL)

    def test_the_saved_report_is_the_kpi_report(self):
        st, res = TA.run()
        with tempfile.TemporaryDirectory() as d:
            rep, folder, page = save("avrcp", res, st.frames, d)
            for s in ("AVRCP Remote Control Performance Report", "Response time of the device (ms)", "Volume set by BluForge", "Set volume"):
                self.assertIn(s, page)
            for s in ("PASS", "FAIL", "median", "TG/PTT", "qualification"):
                self.assertNotIn(s, page)
            with mock.patch.object(server, "CONF_DIR", os.path.join(d, "conformance")):
                os.remove(os.path.join(folder, "report.html"))
                s = LiveServer()
                try:
                    a = s.req("GET", "/api/conformance/run/%s/report.html" % os.path.basename(folder))
                    b = s.req("GET", "/api/conformance/run/%s/report.pdf" % os.path.basename(folder))
                finally:
                    s.close()
            self.assertEqual((a[0], a[2].decode()), (200, page))
            self.assertEqual((b[0], b[2][:5]), (200, b"%PDF-"))

    def test_a_command_cut_off_by_bluforge_is_not_held_against_the_device(self):
        ch = [{"handle": 1, "opened_t": 0.5, "closed_t": 2.002, "closed_by": "tester", "initiator": "tester", "dut_cid": 0x41, "tester_cid": 0x42}]
        get = {"from": "tester", "cr": "command", "handle": 1, "opcode": 0, "opcode_name": "VENDOR", "pdu": 0x10, "capability_id": 3}
        msgs = [dict(get, t=1.0, label=1), dict(get, t=2.0, label=2)]         # the first one had a whole second and got no answer
        dec = type("D", (), {"avrcp": msgs, "avctp_channels": lambda self: ch})()
        with mock.patch.object(RA.tr, "read_btsnoop", return_value=iter([(9.0, 0, 1, b"")])), mock.patch.object(RA.tr, "decode_file", return_value=dec), \
                mock.patch.object(RA.av, "dut_handles", return_value={1}):
            cap = RA.read_capture("x", ADDR)
        self.assertEqual([x["cut"] for x in cap["tx"]], [False, True])
        self.assertEqual([(g["sent"], len(g["ms"])) for g in RA.commands(cap["tx"])], [(1, 0)])
        self.assertIn("Read supported features: the device did not answer 1 of 1 command(s).", RA.notes({}, RA.commands(cap["tx"])))

    def test_a_problem_of_bluforge_comes_first_and_is_not_the_devices(self):
        rep = {"procedures": [{"procedure": "passthrough_tg", "verdict": "FAIL", "checks": [{"name": "PLAY pressed ACCEPTED (AVRCP v1.6.3 section 4)", "ok": False, "detail": "REJECTED by the DUT"}]},
                              {"procedure": "absolute_volume", "verdict": "ERROR", "reason": "tester problem: no radio", "checks": []}]}
        n = RA.notes(rep, [])
        self.assertTrue(n[0].startswith("BluForge could not complete 1 step(s)"), n)
        self.assertIn("(no radio). The results are incomplete, so please repeat the test.", n[0])
        self.assertIn('Expected: "PLAY pressed ACCEPTED". Seen: REJECTED by the device.', n[1])
        self.assertIn("could not complete 1 step(s)", RH.notes({"procedures": [dict(rep["procedures"][1], procedure="volume")]}, [], [], [])[0])

    def test_without_an_exchange_the_profile_report_is_used(self):
        st, res = TA.run()
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("AVRCP Remote Control Validation Report", save("avrcp", res, st.frames[:1], d)[2])


# ---- a small hands-free session, packet by packet
def acl(cid, data):
    return struct.pack("<HHHH", 0x2100, len(data) + 4, len(data), cid) + data


def uih(text, dlci=14):
    b = text.encode()
    return bytes([dlci << 2 | 3, 0xEF, len(b) << 1 | 1]) + b + b"\0"


def session():
    fr = [(0.0, 3, b"\x04\x0a" + RAW + b"\x04\x04\x24\x01"), (0.3, 3, b"\x03\x0b\x00\x00\x01" + RAW + b"\x01\x00"), (0.4, 3, b"\x08\x04\x00\x00\x01\x01")]
    t = 0.5
    for cmd in ("AT+BRSF=639", "AT+BAC=1,2", "AT+CIND=?", "AT+CIND?", "AT+CMER=3,0,0,1", "AT+CHLD=?"):
        fr += [(t, 5, acl(0x41, uih(cmd + "\r"))), (t + 0.02, 4, acl(0x42, uih("\r\nOK\r\n")))]
        t += 0.05
    fr += [(2.0, 4, acl(0x42, uih("\r\n+BCS:2\r\n"))), (2.04, 5, acl(0x41, uih("AT+BCS=2\r"))), (2.1, 2, b"\x3d\x04\x00"),
           (2.16, 3, b"\x2c\x11\x00\x01\x01" + RAW + b"\x02\x0c\x04\x3c\x00\x3c\x00\x03")]
    for i in range(400):                                               # 3 s; every tenth packet of the first second is damaged
        x = 2.17 + i * 0.0075
        fr += [(x, 6, b"\x01\x01\x3c" + bytes(60)), (x + 0.001, 7, bytes([1, 1 | (0x10 if i % 10 == 0 and i < 130 else 0), 60]) + bytes(60))]
    fr += [(3.0, 3, b"\x0e\x07\x01\x05\x14\x00\x00\x01\xf4"), (4.0, 3, b"\x0e\x07\x01\x05\x14\x00\x00\x01\xf0"), (5.3, 3, b"\x05\x04\x00\x01\x01\x16")]
    return sorted(fr, key=lambda f: f[0])


class Hfp(unittest.TestCase):
    def model(self, volume=None):
        checks = [{"name": "Volume change on the device reported with AT+VGS (HFP v1.10 section 4.29)", "ok": volume, "detail": "nothing received"}]
        rep = {"suite": "hfp", "tool": {"version": "x"}, "run": {"started": "2026-12-24T15:15:20+00:00"}, "dut_profile": {"addr": ADDR, "name": "Buds", "channel": 7, "codecs": ["CVSD", "mSBC"]},
               "procedures": [{"procedure": "volume", "started": 0.0, "checks": checks},
                              {"procedure": "audio_msbc", "started": 1.0, "checks": [], "evidence": {"rssi": -2, "audio": {"seconds": 3}, "quality": {"mos": 4.09, "blocks": 900}}}]}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "trace.btsnoop")
            tr.write_btsnoop(p, [(t, o, 1, x) for t, o, x in session()])
            return RH.build(rep, p), conf_report.customer_report(rep, p)

    def rows(self, m, title):
        t = next(t for t in m["tables"] if title in t["title"])
        return {r[0]["text"]: r[1:] for r in t["rows"]}

    def test_every_number_is_the_one_in_the_capture(self):
        m, (page, name) = self.model()
        t = self.rows(m, "Connection timing")
        self.assertEqual([t[k][0] for k in ("Connection", "Security exchange", "Hands-free channel", "Set-up commands", "Set-up latency (total)")], ["300", "100", "100", "270", "770"])
        self.assertEqual(t["BluForge's own part"][0], "120")
        a = self.rows(m, "Call audio")
        self.assertEqual((a["Codec agreement (ms)"][0], a["Voice link set-up (ms)"][0]), ("40", "60"))
        self.assertEqual((a["Voice packets sent (TX)"][0], a["Voice packets received (RX)"][0], a["Voice data received (kB)"][0]), ("400", "400", "24.0"))
        self.assertEqual((a["Damaged packets (%)"][0], a["Signal level (dB)"][0]), ("3.2", "-14"))
        self.assertIn("Estimate from codec and packet loss, 1 to 5", a["Voice quality (MOS)"][1])
        self.assertIn(b"HFP Voice Call Performance Report", page)
        self.assertTrue(name.endswith(".html"))

    def test_observations_say_only_what_was_seen(self):
        m, _ = self.model(volume=False)
        self.assertIn("The person at the device pressed the volume button during a call, but no volume update (AT+VGS) came from the device.", m["notes"])
        self.assertTrue(any("on average 14 dB below the ideal range" in n for n in m["notes"]), m["notes"])
        self.assertFalse(any("volume" in n for n in self.model()[0]["notes"]))

    def test_without_a_hands_free_connection_the_profile_report_is_used(self):
        _st, res = TH.run()
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("HFP", save("hfp", res, session()[:3], d)[2])
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(conf_report.customer_report({"suite": "a2dp"}, os.path.join(d, "x")))


if __name__ == "__main__":
    unittest.main()
