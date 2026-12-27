"""Conformance runner end to end against a simulated DUT: the fake station produces the same HCI monitor frames a real
A2DP sink would (built with the byte-level helpers of test_conformance_core), so the runner, verdict rules, SIG
test-case mapping and report writer are exercised exactly as on hardware - only BlueZ/PipeWire are replaced."""
import json
import os
import struct
import tempfile
import unittest

import _path  # noqa: F401
import conf_catalog as cat
import conf_report
import report_a2dp_conf
import report_render
import conf_runner as cr
import conf_station
import conf_trace as tr
from test_conformance_core import DUT, acl, av, ev_conn_complete, ev_disconn, l2, l2sig, SBC_CAPS_FULL

SDP_OK = """Service Name: Audio Sink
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
"""
SDP_NO_SINK = """Service Name: Hands-Free unit
Service RecHandle: 0x10001
Service Class ID List:
  "Handsfree" (0x111e)
"""
CONF = bytes([0x21, 0x15, 2, 53])


class FakeDut:
    """What the simulated earbud does. Change attributes per test."""
    sdp = SDP_OK
    sbc_caps = SBC_CAPS_FULL
    delay_reporting = True
    connects_as_source = False              # a device that is source and sink, and opens the stream the other way round
    delay_ticks = 1200
    reject_start = False
    answers_connect = True          # does it react to "make the DUT connect"?
    closes_with_avdtp = True


class FakeStation:
    def __init__(self, dut=None, trace=True):
        self.dut = dut or FakeDut()
        self.addr = DUT
        self.hci = 1
        self.t = 1000.0
        self.frames = []
        self.trace = trace
        self.h = 0x0B
        self.is_connected = False
        self.tp = None              # transport dict or None
        self.streaming = False
        self.media_dut_cid = None
        self.sig = None             # (tester_cid, dut_cid)
        self.label = 0
        self.ident = 10
        self.stop_flag = False
        self.idle_since = None

    # ---- frames
    def _add(self, op_payload):
        self.t += 0.002
        self.frames.append((self.t, op_payload[0], op_payload[1]))

    def _cmd(self, frm, sig, params=b"", result="accept", rparams=b""):
        self.label = (self.label + 1) % 16
        tcid, dcid = self.sig
        to_cid = dcid if frm == "tester" else tcid
        back_cid = tcid if frm == "tester" else dcid
        other = "dut" if frm == "tester" else "tester"
        self._add(acl(self.h, frm, l2(to_cid, av(self.label, "command", sig, params))))
        self._add(acl(self.h, other, l2(back_cid, av(self.label, result, sig, rparams))))

    def _open(self, initiator, init_cid, resp_cid):
        self.ident += 1
        other = "dut" if initiator == "tester" else "tester"
        self._add(acl(self.h, initiator, l2sig(tr.L2_CONN_REQ, self.ident, struct.pack("<HH", 0x19, init_cid))))
        self._add(acl(self.h, other, l2sig(tr.L2_CONN_RSP, self.ident, struct.pack("<HHHH", resp_cid, init_cid, 0, 0))))

    def _caps(self):
        c = bytes([1, 0, 7, 6, 0, 0]) + self.dut.sbc_caps
        return c + (bytes([8, 0]) if self.dut.delay_reporting else b"")

    def _setup(self, initiator):
        if not self.is_connected:
            self._add(ev_conn_complete(self.h, DUT))
            self.is_connected = True
        if initiator == "tester":
            self._open("tester", 0x40, 0x41)
            self.sig = (0x40, 0x41)
            self._cmd("tester", "DISCOVER", rparams=bytes([1 << 2, 0x08]))
            self._cmd("tester", "GET_ALL_CAPABILITIES", bytes([1 << 2]), rparams=self._caps())
            self._cmd("tester", "SET_CONFIGURATION", bytes([1 << 2, 3 << 2, 1, 0, 7, 6, 0, 0]) + CONF
                      + (bytes([8, 0]) if self.dut.delay_reporting else b""))
            self._cmd("tester", "OPEN", bytes([1 << 2]))
            self._open("tester", 0x42, 0x43)
        else:
            self._open("dut", 0x50, 0x60)
            self.sig = (0x60, 0x50)
            self._cmd("dut", "DISCOVER", rparams=bytes([3 << 2, 0x08 if self.dut.connects_as_source else 0x00]))
            self._cmd("dut", "GET_CAPABILITIES", bytes([3 << 2]), rparams=bytes([1, 0, 7, 6, 0, 0, 0xFF, 0xFF, 2, 53]))
            self._cmd("dut", "SET_CONFIGURATION", bytes([3 << 2, 1 << 2, 1, 0, 7, 6, 0, 0]) + CONF)
            self._cmd("dut", "OPEN", bytes([3 << 2]))
            self._open("dut", 0x52, 0x62)
        self.media_dut_cid = 0x43 if initiator == "tester" else 0x52
        if self.dut.delay_reporting:
            self._cmd("dut", "DELAYREPORT", bytes([3 << 2]) + struct.pack(">H", self.dut.delay_ticks))
        self.tp = {"state": "idle", "codec": "SBC", "config_hex": CONF.hex(), "delay_ms": 120.0 if
                   self.dut.delay_reporting else None}

    # ---- station interface
    def now(self):
        return self.t

    def stopped(self):
        return self.stop_flag

    def pump(self, seconds):
        end = self.t + seconds
        while self.t < end:
            if self.streaming:
                self._add(acl(self.h, "tester", l2(self.media_dut_cid, bytes([0x80, 0x60]) + bytes(40))))
                self.t += 0.018                       # ~50 packets/s
            else:
                self.t += 0.05
            if not self.streaming and self.idle_since is not None and self.t - self.idle_since > 5 and \
                    self.tp and self.tp["state"] == "active":
                self._cmd("tester", "SUSPEND", bytes([1 << 2]))
                self.tp["state"] = "idle"
                self.idle_since = None

    def wait(self, pred, timeout, step=0.25):
        end = self.t + timeout
        while self.t < end:
            if pred():
                return True
            self.pump(step)
        return bool(pred())

    def trace_available(self):
        return self.trace

    def trace_count(self):
        return len(self.frames)

    def decode(self):
        d = tr.Decoder()
        for t, op, p in self.frames:
            d.feed(t, op, p)
        return d

    def alias(self):
        return "Fake Buds"

    def connected(self):
        return self.is_connected

    def transport(self):
        return dict(self.tp) if self.tp else None

    def remote_endpoints(self):
        if not self.is_connected:
            return []
        return [{"uuid": "0000110b-0000-1000-8000-00805f9b34fb", "codec": 0, "capabilities": self.dut.sbc_caps,
                 "delay_reporting": self.dut.delay_reporting}]

    def sdp_text(self):
        return True, self.dut.sdp

    def connect_a2dp(self, timeout=30):
        if self.tp is None:
            self._setup("tester")

    def disconnect_a2dp(self, timeout=20):
        self.stop_audio()
        if self.tp is not None:
            self._cmd("tester", "CLOSE", bytes([1 << 2]))
            self._add(acl(self.h, "tester", l2sig(tr.L2_DISCONN_REQ, 50, struct.pack("<HH", self.media_dut_cid,
                                                                                       0x42))))
            self.tp = None

    def disconnect_link(self, timeout=20):
        self.stop_audio()
        if self.is_connected:
            self._add(ev_disconn(self.h, 0x16))
            self.is_connected, self.tp = False, None

    def ensure_sbc(self):
        return "a2dp-sink-sbc"

    def start_audio(self, pcm):
        if self.tp is None:
            raise cr.StationError("no transport")
        if self.tp["state"] != "active":
            if self.dut.reject_start:
                self._cmd("tester", "START", bytes([1 << 2]), result="reject", rparams=bytes([1 << 2, 0x31]))
                return
            self._cmd("tester", "START", bytes([1 << 2]))
            self.tp["state"] = "active"
        self.streaming = True
        self.idle_since = None

    def stop_audio(self):
        if self.streaming:
            self.streaming = False
            self.idle_since = self.t

    # ---- operator-triggered DUT behaviour
    def dut_connects(self):
        if self.dut.answers_connect:
            self._setup("dut")

    def dut_disconnects(self):
        if self.dut.closes_with_avdtp and self.tp is not None:
            self._cmd("dut", "CLOSE", bytes([1 << 2]))
        self._add(ev_disconn(self.h, 0x13))
        self.is_connected, self.tp = False, None


def operator_for(st, side_ok=True, clean=True, can_connect=True):
    def ask(prompt):
        t = prompt["text"]
        if "LEFT channel" in t:
            return "left" if side_ok else "both"
        if "RIGHT channel" in t:
            return "right"
        if "steady tone" in t:
            return "yes" if clean else "no"
        if "start" in prompt["choices"]:
            return "start"
        if "then switch it on" in t:
            if not can_connect:
                return "cannot"
            st.dut_connects()
            return cr.Operator.DETECTED if prompt["detect"]() is True else None
        if "leave it off" in t:
            st.dut_disconnects()
            return cr.Operator.DETECTED if prompt["detect"]() is True else None
        return None
    return cr.Operator(ask)


def tc(result, tid):
    return next(r for r in result["testcases"] if r["id"] == tid)


class RunnerEndToEnd(unittest.TestCase):
    def run_it(self, dut=None, trace=True, operator=True, procs=None, declared=None, **opkw):
        st = FakeStation(dut, trace)
        op = operator_for(st, **opkw) if operator else cr.Operator(None)
        return st, cr.run(st, op, procs, declared)

    def test_good_dut_passes_everything_with_an_operator(self):
        st, r = self.run_it()
        v = {p: x["verdict"] for p, x in r["procedures"].items()}
        self.assertEqual(set(v.values()), {cr.PASS}, json.dumps({p: (x["verdict"], [c for c in x["checks"] if c["ok"]
                                                                                   is not True], x.get("reason"))
                                                                 for p, x in r["procedures"].items()}, indent=1))
        self.assertEqual(r["profile"]["a2dp_version"], "1.3")
        self.assertEqual(r["profile"]["sbc_caps_source"], "AVDTP trace")
        self.assertTrue(r["profile"]["delay_reporting"])
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-18-C")["verdict"], cr.PASS)       # START, ACP
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-26-C")["verdict"], cr.PASS)       # Get All Capabilities
        # BlueZ used Get ALL Capabilities, so plain Get Capabilities (BV-08) was not exercised: INCONCLUSIVE
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-08-C")["verdict"], cr.INCONC)
        self.assertEqual(tc(r, "AVDTP/SNK/INT/SIG/SMG/BV-05-C")["verdict"], cr.PASS)       # DUT sent Discover
        self.assertEqual(tc(r, "AVDTP/SNK/INT/SIG/SMG/BV-23-C")["verdict"], cr.INCONC)     # DUT never sent Abort
        self.assertEqual(tc(r, "A2DP/SNK/AVP/BI-01-C")["verdict"], cr.NOT_RUN)
        self.assertEqual(tc(r, "A2DP/SNK/SET/BV-01-C")["verdict"], cr.PASS)
        self.assertFalse(tc(r, "A2DP/SNK/SET/BV-01-C")["partial"])
        self.assertEqual(tc(r, "A2DP/SNK/SET/BV-01-C")["coverage"], "full")
        self.assertEqual(tc(r, "A2DP/SNK/AS/BV-01-C")["coverage"], "partial")
        self.assertEqual(len(r["prompts"]), 6)                     # one "go to the device", then five steps

    def test_start_rejected_fails_the_right_cases(self):
        d = FakeDut()
        d.reject_start = True
        _, r = self.run_it(d)
        self.assertEqual(r["procedures"]["avdtp_tester_start_suspend"]["verdict"], cr.FAIL)
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-18-C")["verdict"], cr.FAIL)
        self.assertIn("BAD_STATE", tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-18-C")["basis"])
        self.assertEqual(tc(r, "A2DP/SNK/SUS/BV-01-C")["verdict"], cr.FAIL)
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-06-C")["verdict"], cr.PASS)       # Discover still fine

    def test_without_an_operator_assisted_procedures_are_not_run(self):
        _, r = self.run_it(operator=False)
        for p in ("audio_listening", "dut_initiated_setup", "dut_initiated_release"):
            self.assertEqual(r["procedures"][p]["verdict"], cr.NOT_RUN, p)
        self.assertEqual(r["procedures"]["avdtp_tester_setup"]["verdict"], cr.PASS)
        row = tc(r, "A2DP/SNK/SET/BV-01-C")                 # needs only the automatic procedures
        self.assertEqual((row["verdict"], row["partial"]), (cr.PASS, False))
        self.assertEqual(tc(r, "A2DP/SNK/SET/BV-02-C")["verdict"], cr.NOT_RUN)   # needs the DUT to connect: operator
        self.assertEqual(tc(r, "AVDTP/SNK/INT/SIG/SMG/BV-05-C")["verdict"], cr.NOT_RUN)

    def test_without_a_trace_protocol_checks_are_inconclusive_not_passed(self):
        _, r = self.run_it(trace=False)
        self.assertEqual(r["procedures"]["avdtp_tester_setup"]["verdict"], cr.INCONC)
        self.assertEqual(r["procedures"]["media_transport"]["verdict"], cr.INCONC)
        self.assertEqual(r["procedures"]["sbc_capabilities"]["verdict"], cr.PASS)         # from BlueZ endpoints
        self.assertEqual(r["profile"]["sbc_caps_source"], "BlueZ remote endpoint")
        self.assertEqual(tc(r, "AVDTP/SNK/ACP/SIG/SMG/BV-18-C")["verdict"], cr.INCONC)

    def test_missing_mandatory_sbc_values_fail_cc(self):
        d = FakeDut()
        d.sbc_caps = bytes([0x31, 0x15, 2, 53])         # 44.1/48 joint only, 16 blocks, 8 subbands, loudness
        _, r = self.run_it(d)
        self.assertEqual(r["procedures"]["sbc_capabilities"]["verdict"], cr.FAIL)
        failed = [c["name"] for c in r["procedures"]["sbc_capabilities"]["checks"] if c["ok"] is False]
        self.assertEqual(len(failed), 4)                  # modes, blocks, subbands, allocation
        self.assertEqual(tc(r, "A2DP/SNK/CC/BV-01-C")["verdict"], cr.NOT_RUN)   # CC cases are not covered: no verdict is invented
        self.assertEqual(r["procedures"]["negotiated_config"]["verdict"], cr.PASS)

    def test_no_sink_record_makes_everything_else_not_applicable(self):
        d = FakeDut()
        d.sdp = SDP_NO_SINK
        _, r = self.run_it(d)
        self.assertEqual(r["procedures"]["sdp_record"]["verdict"], cr.FAIL)
        self.assertEqual({x["verdict"] for p, x in r["procedures"].items() if p != "sdp_record"}, {cr.NA})

    def test_device_connecting_as_source_proves_nothing_about_its_sink(self):
        d = FakeDut()
        d.connects_as_source = True
        _st, r = self.run_it(d)
        p = r["procedures"]["dut_initiated_setup"]
        self.assertEqual(p["verdict"], cr.INCONC)
        self.assertIn("music source", p["reason"])
        self.assertNotEqual(tc(r, "AVDTP/SNK/INT/SIG/SMG/BV-05-C")["verdict"], cr.PASS)

    def test_zero_delay_is_noted_not_failed(self):
        d = FakeDut()
        d.delay_ticks = 0
        _st, r = self.run_it(d)
        self.assertEqual(r["procedures"]["delay_reporting"]["verdict"], cr.PASS)
        self.assertIn("0 ms", " ".join(r["procedures"]["delay_reporting"]["notes"]))

    def test_no_delay_reporting_is_not_applicable(self):
        d = FakeDut()
        d.delay_reporting = False
        _, r = self.run_it(d)
        self.assertEqual(r["procedures"]["delay_reporting"]["verdict"], cr.NA)
        self.assertEqual(tc(r, "A2DP/SNK/SYN/BV-01-C")["verdict"], cr.NA)

    def test_operator_answers_drive_verdicts(self):
        _, r = self.run_it(side_ok=False, clean=False)
        self.assertEqual(r["procedures"]["audio_listening"]["verdict"], cr.FAIL)
        self.assertEqual(tc(r, "A2DP/SNK/AS/BV-01-C")["verdict"], cr.FAIL)

    def test_dut_that_cannot_connect_is_not_applicable_and_remembered(self):
        _, r = self.run_it(can_connect=False)
        self.assertEqual(r["procedures"]["dut_initiated_setup"]["verdict"], cr.NA)
        self.assertFalse(r["profile"]["declared"]["dut_can_connect"])

    def test_declared_profile_skips_without_asking(self):
        _, r = self.run_it(declared={"dut_can_connect": False, "listener": False})
        self.assertEqual(r["procedures"]["dut_initiated_setup"]["verdict"], cr.NA)
        self.assertEqual(r["procedures"]["audio_listening"]["verdict"], cr.NA)
        self.assertFalse(any("connect" in p["text"] for p in r["prompts"]
                             if "disconnect" not in p["text"]))

    def test_station_errors_are_tester_errors_not_dut_failures(self):
        class Broken(FakeStation):
            def connect_a2dp(self, timeout=30):
                raise cr.StationError("PipeWire is down")
        st = Broken()
        r = cr.run(st, cr.Operator(None), ["sdp_record", "negotiated_config"])
        self.assertEqual(r["procedures"]["negotiated_config"]["verdict"], cr.ERROR)
        self.assertIn("PipeWire is down", r["procedures"]["negotiated_config"]["reason"])
        self.assertEqual(r["procedures"]["avdtp_tester_setup"]["verdict"], cr.NOT_RUN)

    def test_unexpected_exception_is_contained(self):
        class Crashy(FakeStation):
            def sdp_text(self):
                raise RuntimeError("boom")
        r = cr.run(Crashy(), cr.Operator(None), ["sdp_record", "avdtp_tester_setup"])
        self.assertEqual(r["procedures"]["sdp_record"]["verdict"], cr.ERROR)
        self.assertEqual(r["procedures"]["avdtp_tester_setup"]["verdict"], cr.PASS)

    def test_selection_and_unknown_names(self):
        _, r = self.run_it(procs=["sdp_record"])
        self.assertEqual(r["procedures"]["avdtp_tester_setup"]["verdict"], cr.NOT_RUN)
        with self.assertRaises(ValueError):
            cr.run(FakeStation(), cr.Operator(None), ["nope"])


class Verdicts(unittest.TestCase):
    def test_rules(self):
        mk = lambda *oks: [{"ok": o} for o in oks]
        self.assertEqual(cr.verdict_of(mk(True, True)), cr.PASS)
        self.assertEqual(cr.verdict_of(mk(True, None)), cr.INCONC)
        self.assertEqual(cr.verdict_of(mk(None, False)), cr.FAIL)
        self.assertEqual(cr.verdict_of([]), cr.INCONC)
        self.assertEqual(cr._combine([cr.PASS, cr.NOT_RUN]), cr.PASS)
        self.assertEqual(cr._combine([cr.NA, cr.NA]), cr.NA)
        self.assertEqual(cr._combine([cr.PASS, cr.NA]), cr.PASS)
        self.assertEqual(cr._combine([cr.ERROR, cr.PASS]), cr.ERROR)
        self.assertEqual(cr._combine([cr.NOT_RUN]), cr.NOT_RUN)

    def test_tone_channels(self):
        pcm = cr.tone_pcm(0.01, left=True, right=False)
        samples = struct.unpack("<%dh" % (len(pcm) // 2), pcm)
        self.assertTrue(any(samples[0::2]))
        self.assertFalse(any(samples[1::2]))
        self.assertEqual(len(pcm), 480 * 4)


class Report(unittest.TestCase):
    def test_report_files(self):
        st = FakeStation()
        r = cr.run(st, operator_for(st))
        rec = type("R", (), {"save": lambda self, p: tr.write_btsnoop(p, [(t, o, 1, pl) for t, o, pl in st.frames])})()
        meta = {"stamp": "20261206-120000", "addr": DUT, "hci": 1, "host": "unit", "started": "a", "finished": "b",
                "duration_s": 12.0, "trace": {"notes": []}, "ts_documents": []}
        rep = conf_report.build(r, meta)
        with tempfile.TemporaryDirectory() as d:
            folder, summary = conf_report.save(rep, d, rec)
            for f in ("report.html", "report.pdf", "report.json", "testcases.csv", "trace.btsnoop"):
                self.assertTrue(os.path.getsize(os.path.join(folder, f)) > 0, f)
            self.assertTrue(summary["pass"])
            self.assertIs(summary["pdf"], True)
            with open(os.path.join(d, "classic", "20261206-120000_conformance_%s.json" % DUT.replace(":", ""))) as f:
                self.assertEqual(json.load(f)["summary"]["test"], "conformance")
            with open(os.path.join(folder, "report.html"), encoding="utf-8") as f:
                page = f.read()
            self.assertNotIn("not a Bluetooth SIG Validated Test System", page)
            self.assertIn("AVDTP/SNK/ACP/SIG/SMG/BV-18-C", page)
            with open(os.path.join(folder, "testcases.csv")) as f:
                rows = f.read().splitlines()
            self.assertEqual(len(rows), len(cat.CATALOG) + 1)
            # the saved trace decodes back to the same protocol story
            self.assertEqual(len(tr.decode_file(os.path.join(folder, "trace.btsnoop")).txs(DUT, "START")), 2)

    def test_html_is_escaped(self):
        st = FakeStation()
        r = cr.run(st, cr.Operator(None), ["sdp_record"])
        r["profile"]["name"] = "<script>x</script>"
        rep = conf_report.build(r, {"addr": DUT, "hci": 1})
        page = report_render.render_html(report_a2dp_conf.build(rep))
        self.assertNotIn("<script>x", page)

    def test_failing_run_summary(self):
        d = FakeDut()
        d.reject_start = True
        st = FakeStation(d)
        rep = conf_report.build(cr.run(st, cr.Operator(None)), {"stamp": "s", "addr": DUT, "hci": 1})
        with tempfile.TemporaryDirectory() as dd:
            _, summary = conf_report.save(rep, dd)
        self.assertFalse(summary["pass"])
        self.assertIn("AVDTP/SNK/ACP/SIG/SMG/BV-18-C", summary["fail_reasons"][0])


class DeclaredProfile(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(conf_station.parse_declared(["mono=yes", "dut_can_connect=no"]),
                         {"mono": True, "dut_can_connect": False})
        with self.assertRaises(ValueError):
            conf_station.parse_declared(["volume=yes"])
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"declared": {"listener": False, "junk": 1}}, f)
        self.assertEqual(conf_station.parse_declared([], f.name), {"listener": False})
        os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
