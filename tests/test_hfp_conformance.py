"""HFP profile validation end to end against a simulated Hands-Free device: the fake RFCOMM link plays a headset's side of
the AT dialogue (driven by what BluForge's Audio Gateway sends), so the SDP checks, the AG, the procedures, the verdict
rules, the SIG test-case mapping and the report writer run as on hardware; only the radio is replaced."""
import json
import os
import socket
import tempfile
import unittest

import _path  # noqa: F401
import conf_report
import conf_runner as cr
import hfp_ag
import hfp_at
import hfp_conf as hf

ADDR = "00:11:22:33:44:55"


def sdp_text(features=0x0037, version=0x0109, channel=3, classes=(0x111E, 0x1203), name="Fake headset"):
    lines = ["Sequence", "\tAttribute 0x0000 - ServiceRecordHandle", "\t\tUINT32 0x00010001",
             "\tAttribute 0x0001 - ServiceClassIDList", "\t\tSequence"]
    lines += ["\t\t\tUUID16 0x%04x - x" % c for c in classes]
    lines += ["\tAttribute 0x0004 - ProtocolDescriptorList", "\t\tSequence", "\t\t\tSequence", "\t\t\t\tUUID16 0x0100 - L2CAP",
              "\t\t\tSequence", "\t\t\t\tUUID16 0x0003 - RFCOMM", "\t\t\t\tUINT8 0x%02x" % channel,
              "\tAttribute 0x0009 - BluetoothProfileDescriptorList", "\t\tSequence", "\t\t\tSequence",
              "\t\t\t\tUUID16 0x111e - Handsfree", "\t\t\t\tUINT16 0x%04x" % version]
    if name:
        lines += ["\tAttribute 0x0100", "\t\tString %s" % name]
    if features is not None:
        lines += ["\tAttribute 0x0311", "\t\tUINT16 0x%04x" % features]
    # an A2DP sink record too, as a real headset has
    lines += ["Sequence", "\tAttribute 0x0001 - ServiceClassIDList", "\t\tSequence", "\t\t\tUUID16 0x110b - AudioSink"]
    return "\n".join(lines) + "\n"


class Hf:
    """What the simulated headset does."""
    brsf = (hfp_ag.HF_ECNR | hfp_ag.HF_THREEWAY | hfp_ag.HF_CLIP | hfp_ag.HF_VOL | hfp_ag.HF_CODEC_NEG | hfp_ag.HF_HF_IND)
    sdp_features = 0x0037               # EC/NR, 3-way, CLI, volume, wide band speech
    codecs = "1,2"
    cmer = "AT+CMER=3,0,0,1"
    order_swap = False                  # send AT+CIND? before AT+CIND=?
    first = None                        # a command sent before AT+BRSF
    bcs_answer = None                   # None: echo the codec ID
    vgs_after_slc = True
    drop_on = None                      # close the link when the AG sends a line starting with this
    can_reject = True
    binds_anyway = False                # AT+BIND although the phone has no HF indicators
    silent = False                      # accepts the channel and never says anything
    fears_rfu = False                   # gives up when the phone sets reserved feature bits
    bad_command = None                  # one malformed command after the SLC


class FakeLink:
    def __init__(self, st, dut):
        self.st, self.dut = st, dut
        self.q = []
        self.closed = False
        self.dead = False
        script = ([dut.first] if dut.first else []) + ["AT+BRSF=%d" % dut.brsf]
        if dut.brsf & hfp_ag.HF_CODEC_NEG:
            script.append("AT+BAC=" + dut.codecs)
        script += ["AT+CIND?", "AT+CIND=?"] if dut.order_swap else ["AT+CIND=?", "AT+CIND?"]
        script.append(dut.cmer)
        if dut.brsf & hfp_ag.HF_THREEWAY:
            script.append("AT+CHLD=?")
        if dut.brsf & hfp_ag.HF_HF_IND:
            script += ["AT+BIND=1,2", "AT+BIND=?", "AT+BIND?"]
        script += ["AT+CLIP=1"]
        if dut.vgs_after_slc:
            script += ["AT+VGS=7", "AT+VGM=8"]
        if dut.brsf & hfp_ag.HF_HF_IND:
            script.append("AT+BIEV=2,80")
        if dut.bad_command:
            script.append(dut.bad_command)
        self.script = [] if dut.silent else script
        self._next()

    def _next(self):
        if self.script:
            self.q.append(self.script.pop(0))

    def settimeout(self, t):
        self.timeout = t

    def send(self, data):
        if self.dead:
            raise OSError("closed")
        for line in data.decode().split("\r\n"):
            if not line:
                continue
            if self.dut.drop_on and line.startswith(self.dut.drop_on):
                self.dead = True
            if line.startswith("+BRSF: "):
                f = int(line.split()[1])
                if not f & hfp_ag.AG_CODEC_NEG:
                    self.script = [c for c in self.script if not c.startswith("AT+BAC")]
                if not f & hfp_ag.AG_HF_IND and not self.dut.binds_anyway:
                    self.script = [c for c in self.script if not c.startswith(("AT+BIND", "AT+BIEV"))]
                if f >> 15 and self.dut.fears_rfu:
                    self.script = []
            if line in ("OK", "ERROR"):
                self._next()
            elif line.startswith("+BCS: "):
                cid = line.split()[1]
                self.q.append("AT+BCS=%s" % (self.dut.bcs_answer or cid))

    def recv(self, n):
        if self.dead:
            return b""
        if self.q:
            self.st.t += 0.01
            return (self.q.pop(0) + "\r").encode()
        self.st.t += getattr(self, "timeout", 0.1) or 0.1
        raise socket.timeout()

    def push(self, cmd):
        self.q.append(cmd)

    def close(self):
        self.closed = True


class FakeStation:
    def __init__(self, dut=None, sdp=None, system_ag=False):
        self.dut = dut or Hf()
        self.addr, self.hci, self.t = ADDR, 1, 1000.0
        self.sdp = sdp if sdp is not None else sdp_text(self.dut.sdp_features)
        self.links = []
        self.incoming = []
        self.system_ag = system_ag
        self.sco_count = 0
        self.link = True

    def now(self):
        return self.t

    def stopped(self):
        return False

    def pump(self, s):
        self.t += s

    def wait(self, pred, timeout, step=0.25):
        return bool(pred())

    def trace_available(self):
        return False

    def alias(self):
        return "Fake headset"

    def sdp_raw(self):
        return True, self.sdp

    def connected(self):
        return self.link

    def disconnect_link(self, timeout=20):
        self.link = False

    def hfp_release_system(self):
        pass

    def rfcomm_connect(self, ch, timeout=15):
        if ch != 3:
            raise ConnectionRefusedError("refused")
        self.t += 0.05
        self.link = True
        lk = FakeLink(self, self.dut)
        self.links.append(lk)
        return lk

    def ag_listen_start(self):
        if self.system_ag:
            raise cr.StationError("the unit's sound server already offers the Hands-Free Audio Gateway")

    def ag_accept(self, timeout):
        return self.incoming.pop(0) if self.incoming else None

    def ag_listen_stop(self):
        pass

    def sco_open(self, codec, timeout=10):
        self.sco_count += 1
        self.codec = codec
        return object(), 40, 60

    def sco_info(self, t0):
        if self.codec == "CVSD":
            return {"requested": {"settings": "S3"}, "result": {"air_mode": "CVSD", "link_type": "eSCO",
                                                                 "tx_interval_slots": 12, "retrans_window_slots": 2}}
        return {"requested": {"settings": "T2"}, "result": {"air_mode": "transparent", "link_type": "eSCO",
                                                             "tx_interval_slots": 12, "retrans_window_slots": 4}}

    def sco_exchange(self, sco, codec, seconds, service=None, stream=None, cap=None):
        self.t += seconds
        out = {"tx_bytes": 1000, "rx_bytes": 48000, "tx_pct": 100.0 if codec != "LC3-SWB" else None}
        if codec == "mSBC":
            out.update(msbc_frames_ok=400, msbc_junk=0)
        if codec == "CVSD":
            out["rms_dbfs"] = -40.0
        return out

    def sco_close(self, sco):
        pass

    def sco_released(self, t1):
        return True

    def signal(self):
        return 0

    def current(self):
        return self.links[-1] if self.links else None


def operator_for(st, answers=None):
    """An operator who does what the prompt asks on the simulated device."""
    answers = answers or {}

    def ask(prompt):
        text = prompt["text"]
        lk = st.current()
        for key, ans in answers.items():
            if key in text:
                return ans
        if "start" in prompt["choices"]:
            return "start"
        if "play" in prompt["choices"]:
            return "play"
        if "hear the tone" in text:
            return "yes"
        if "Answer the call" in text:
            lk.push("ATA")
        elif "End it on" in text:
            lk.push("AT+CHUP")
        elif "Reject the call" in text:
            if not st.dut.can_reject:
                return "cannot"
            lk.push("AT+CHUP")
        elif "Redial" in text:
            lk.push("AT+BLDN")
        elif "volume up or volume down" in text:
            lk.push("AT+VGS=11")
        elif "then switch it on" in text:
            st.incoming.append(FakeLink(st, st.dut))
            st.links.append(st.incoming[-1])
        elif "leave it off" in text:
            lk.dead = True
        for _ in range(20):
            d = prompt["detect"]()
            if d:
                return cr.Operator.DETECTED if d is True else None
        return None
    return cr.Operator(ask)


def run(dut=None, attended=False, sdp=None, procedures=None, answers=None, system_ag=False):
    st = FakeStation(dut, sdp, system_ag)
    op = operator_for(st, answers) if attended else cr.Operator(None)
    return st, hf.run(st, op, procedures)


def proc(res, p):
    return res["procedures"][p]


def tc(res, tid):
    return next(r for r in res["testcases"] if r["id"] == tid)


def failed(res, p):
    return [c for c in proc(res, p)["checks"] if c["ok"] is False]


class AtSyntax(unittest.TestCase):
    def test_good_and_bad(self):
        for c in ("AT+BRSF=959", "AT+BAC=1,2", "AT+CMER=3,0,0,1", "AT+CHLD=?", "AT+CHLD=12", "AT+BIND=1,2", "AT+BIEV=2,80",
                  "AT+VGS=15", "AT+VGS=09", "AT+VGM=07", "ATD+15551234;", "ATD>3;", "AT+BLDN", "ATA", "AT+CHUP", "AT+NREC=0", "AT+BIA=0,1,,1"):
            self.assertTrue(hfp_at.check(c)[0], c)
        for c in ("AT+VGS=16", "AT+VGS=016", "AT+CMER=3,0,0,2", "ATD123", "AT+NREC=1", "AT+CHLD=9", "AT+BAC=", "AT+CLIP=2"):
            self.assertIs(hfp_at.check(c)[0], False, c)
        for c in ("AT+XAPL=0000-0000-0100,7", "AT+CKPD=200", "AT+FOO"):
            self.assertIsNone(hfp_at.check(c)[0], c)


class Catalog(unittest.TestCase):
    def test_tcrl_has_144_hf_ids(self):
        self.assertEqual(hf.summary()["total"], 144)
        for e in hf.CATALOG.values():
            self.assertTrue(e["procedures"] or e["reason"], e["id"])
            self.assertTrue(e["id"].startswith("HFP/HF/"))

    def test_every_mapped_tag_is_produced_somewhere(self):
        src = open(hf.__file__, encoding="utf-8").read()
        for tid, (_p, tag, *_r) in hf._COVERED.items():
            base = tag[1].split(":")[0]
            self.assertIn('"%s' % base, src, tid)


class GoodHeadsetUnattended(unittest.TestCase):
    def setUp(self):
        self.st, self.res = run()

    def test_procedures(self):
        v = {p: proc(self.res, p)["verdict"] for p in hf.ORDER}
        for p in ("sdp_record", "slc_tester", "audio_cvsd", "audio_msbc", "volume", "indicators", "call_by_ag",
                  "slc_release_tester", "at_syntax"):
            self.assertEqual(v[p], cr.PASS, (p, proc(self.res, p)))
        self.assertEqual(v["audio_lc3swb"], cr.NA)
        for p in ("incoming_answer", "incoming_reject", "outgoing_redial", "slc_dut_connect", "slc_dut_release"):
            self.assertEqual(v[p], cr.NOT_RUN, p)

    def test_test_cases(self):
        for tid in ("HFP/HF/SLC/BV-02-C", "HFP/HF/SLC/BV-06-C", "HFP/HF/SLC/BV-09-C", "HFP/HF/ACC/BV-12-C",
                    "HFP/HF/ACC/BV-13-C", "HFP/HF/ACC/BV-07-C", "HFP/HF/WBS/BV-02-C", "HFP/HF/WBS/BV-04-C",
                    "HFP/HF/SGSIT/ATTR/BV-04-C", "HFP/HF/SGSIT/ATTR/BV-05-C", "HFP/HF/TCA/BV-02-C", "HFP/HF/ICR/BV-02-C",
                    "HFP/HF/ICA/BV-06-C", "HFP/HF/TRS/BV-01-C", "HFP/HF/HFI/BV-01-C", "HFP/HF/RSV/BV-02-C",
                    "HFP/HF/RSV/BV-03-C"):
            self.assertEqual(tc(self.res, tid)["verdict"], cr.PASS, tc(self.res, tid))
        for tid in ("HFP/HF/SLC/BV-04-C", "HFP/HF/SGSIT/ATTR/BV-06-C", "HFP/HF/ACC/BV-06-C", "HFP/HF/SWB/BV-01-C"):
            self.assertEqual(tc(self.res, tid)["verdict"], cr.NA, tc(self.res, tid))
        self.assertEqual(tc(self.res, "HFP/HF/ICA/BV-04-C")["verdict"], cr.NOT_RUN)
        # the volume button needs a person: NOT RUN, never INCONCLUSIVE, when nobody is there
        self.assertEqual(tc(self.res, "HFP/HF/RSV/BV-01-C")["verdict"], cr.NOT_RUN)
        self.assertNotIn(cr.INCONC, {r["verdict"] for r in self.res["testcases"]})

    def test_profile(self):
        prof = self.res["profile"]
        self.assertEqual(prof["channel"], 3)
        self.assertEqual(prof["version"], "1.9")
        self.assertEqual(prof["codecs"], ["CVSD", "mSBC"])
        self.assertEqual(prof["hf_indicators"], ["enhanced safety", "battery level"])


class Faults(unittest.TestCase):
    def test_brsf_not_first(self):
        d = Hf()
        d.first = "AT+CLIP=1"
        _st, res = run(d)
        self.assertEqual(proc(res, "slc_tester")["verdict"], cr.FAIL)
        self.assertIn("first command is AT+BRSF", failed(res, "slc_tester")[0]["name"])
        self.assertEqual(tc(res, "HFP/HF/SLC/BV-02-C")["verdict"], cr.FAIL)

    def test_wrong_order(self):
        d = Hf()
        d.order_swap = True
        _st, res = run(d)
        self.assertTrue(any("order" in c["name"] for c in failed(res, "slc_tester")))

    def test_wide_band_claimed_but_no_msbc_in_bac(self):
        d = Hf()
        d.codecs = "1"
        _st, res = run(d)
        self.assertTrue(any("lists mSBC" in c["name"] for c in failed(res, "slc_tester")))
        self.assertEqual(tc(res, "HFP/HF/WBS/BV-04-C")["verdict"], cr.FAIL)
        self.assertEqual(proc(res, "audio_msbc")["verdict"], cr.NA)

    def test_sdp_and_brsf_differ(self):
        d = Hf()
        d.brsf &= ~hfp_ag.HF_CLIP
        _st, res = run(d)
        self.assertTrue(any("match AT+BRSF" in c["name"] and "caller ID" in c["detail"] for c in failed(res, "slc_tester")))

    def test_codec_mismatch(self):
        d = Hf()
        d.bcs_answer = "1"
        _st, res = run(d, procedures=["slc_tester", "audio_msbc"])
        self.assertEqual(proc(res, "audio_msbc")["verdict"], cr.FAIL)
        self.assertEqual(tc(res, "HFP/HF/ACC/BV-13-C")["verdict"], cr.FAIL)

    def test_bad_volume_value_fails_at_syntax(self):
        d = Hf()
        d.bad_command = "AT+VGS=20"
        _st, res = run(d)
        self.assertEqual(proc(res, "at_syntax")["verdict"], cr.FAIL)
        self.assertIn("AT+VGS=20", failed(res, "at_syntax")[0]["detail"])

    def test_device_drops_link_on_indicator(self):
        d = Hf()
        d.drop_on = "+CIEV: 1,0"
        _st, res = run(d, procedures=["slc_tester", "indicators"])
        self.assertEqual(proc(res, "indicators")["verdict"], cr.FAIL)
        self.assertEqual(tc(res, "HFP/HF/TRS/BV-01-C")["verdict"], cr.FAIL)

    def test_no_hfp_record(self):
        _st, res = run(sdp=sdp_text(classes=(0x1108,)))
        self.assertEqual(proc(res, "sdp_record")["verdict"], cr.NA)
        self.assertTrue(all(r["verdict"] in (cr.NA, cr.NOT_RUN) for r in res["testcases"]))

    def test_no_three_way_no_codec_neg(self):
        d = Hf()
        d.brsf = hfp_ag.HF_CLIP | hfp_ag.HF_VOL
        d.sdp_features = 0x0014
        _st, res = run(d)
        self.assertEqual(proc(res, "slc_tester")["verdict"], cr.PASS, proc(res, "slc_tester"))
        self.assertEqual(tc(res, "HFP/HF/SLC/BV-04-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "HFP/HF/SLC/BV-02-C")["verdict"], cr.NA)
        self.assertEqual(proc(res, "audio_cvsd")["verdict"], cr.PASS, proc(res, "audio_cvsd"))
        self.assertEqual(proc(res, "audio_msbc")["verdict"], cr.NA)


class Attended(unittest.TestCase):
    def test_all_operator_procedures(self):
        st, res = run(attended=True)
        for p in ("incoming_answer", "incoming_reject", "outgoing_redial", "slc_dut_connect", "slc_dut_release", "volume"):
            self.assertEqual(proc(res, p)["verdict"], cr.PASS, (p, proc(res, p)))
        for tid in ("HFP/HF/ICA/BV-04-C", "HFP/HF/TCA/BV-01-C", "HFP/HF/ICR/BV-01-C", "HFP/HF/OCL/BV-01-C",
                    "HFP/HF/SLC/BV-01-C", "HFP/HF/SLC/BV-05-C", "HFP/HF/RSV/BV-01-C"):
            self.assertEqual(tc(res, tid)["verdict"], cr.PASS, tc(res, tid))

    def test_device_cannot_reject(self):
        d = Hf()
        d.can_reject = False
        _st, res = run(d, attended=True, procedures=["slc_tester", "incoming_reject"])
        self.assertEqual(proc(res, "incoming_reject")["verdict"], cr.NA)

    def test_system_owns_the_ag(self):
        _st, res = run(attended=True, procedures=["slc_tester", "slc_dut_connect"], system_ag=True)
        self.assertEqual(proc(res, "slc_dut_connect")["verdict"], cr.NOT_RUN)
        self.assertIn("sound server", proc(res, "slc_dut_connect")["reason"])


class OtherPhones(unittest.TestCase):
    TCS = ("HFP/HF/SLC/BV-08-C", "HFP/HF/SLC/BV-10-C", "HFP/HF/SLC/BI-01-C", "HFP/HF/ACC/BV-05-C", "HFP/HF/HFI/BI-01-C")

    def test_good_headset(self):
        _st, res = run()
        self.assertEqual(proc(res, "other_phones")["verdict"], cr.PASS, proc(res, "other_phones"))
        for tid in self.TCS + ("HFP/HF/CLI/BV-01-C", "HFP/HF/OCA/BV-01-C", "HFP/HF/CIT/BV-01-C", "HFP/HF/TCA/BV-03-C"):
            self.assertEqual(tc(res, tid)["verdict"], cr.PASS, tc(res, tid))

    def check_fail(self, attr, value, tid):
        d = Hf()
        setattr(d, attr, value)
        _st, res = run(d, procedures=["other_phones"])
        self.assertEqual(tc(res, tid)["verdict"], cr.FAIL, tc(res, tid))
        self.assertEqual(tc(res, "HFP/HF/SLC/BV-08-C")["verdict"], cr.PASS)

    def test_bind_to_a_phone_without_indicators_fails(self):
        self.check_fail("binds_anyway", True, "HFP/HF/SLC/BV-10-C")

    def test_reserved_bits_not_ignored_fails(self):
        self.check_fail("fears_rfu", True, "HFP/HF/SLC/BI-01-C")

    def test_dropping_on_unknown_message_fails(self):
        self.check_fail("drop_on", "+BLUFORGE", "HFP/HF/HFI/BI-01-C")

    def test_simple_headset_is_not_applicable(self):
        d = Hf()
        d.brsf, d.sdp_features = hfp_ag.HF_CLIP | hfp_ag.HF_VOL, 0x0014
        _st, res = run(d)
        for tid in ("HFP/HF/SLC/BV-08-C", "HFP/HF/SLC/BV-10-C", "HFP/HF/ACC/BV-05-C"):
            self.assertEqual(tc(res, tid)["verdict"], cr.NA, tid)
        self.assertEqual(tc(res, "HFP/HF/SLC/BI-01-C")["verdict"], cr.PASS)


class SilentDevice(unittest.TestCase):
    def test_one_failure_and_no_tester_errors(self):
        d = Hf()
        d.silent = True
        st, res = run(d)
        self.assertEqual(proc(res, "slc_tester")["verdict"], cr.FAIL)
        for p in ("audio_cvsd", "volume", "call_by_ag", "other_phones"):
            self.assertEqual(proc(res, p)["verdict"], cr.NOT_RUN, proc(res, p))
            self.assertIn("did not complete", proc(res, p)["reason"])
        self.assertNotIn(cr.ERROR, {t["verdict"] for t in res["testcases"]})
        self.assertEqual(len(st.links), 2)                    # the test itself and one retry


class NothingHappens(unittest.TestCase):
    def test_pressed_but_nothing_sent_fails_and_silence_does_not(self):
        for ans, want in (("nothing happened", cr.FAIL), (None, cr.INCONC)):
            _st, res = run(attended=True, procedures=["incoming_answer"], answers={"Answer the call": ans})
            self.assertEqual(proc(res, "incoming_answer")["verdict"], want, ans)


class Report(unittest.TestCase):
    def test_report_written(self):
        _st, res = run()
        rep = conf_report.build(res, {"addr": ADDR, "hci": 1, "started": "2026-12-15T10:00:00+00:00", "finished": "f",
                                      "stamp": "20261215-100000", "operator": "none", "duration_s": 42.0}, "hfp")
        with tempfile.TemporaryDirectory() as d:
            folder, summary = conf_report.save(rep, d)
            self.assertTrue(folder.endswith("_hfp"))
            self.assertEqual(summary["test"], "hfp-conformance")
            self.assertTrue(summary["pass"], summary)
            with open(os.path.join(folder, "report.html"), encoding="utf-8") as f:
                page = f.read()
            for s in ("HFP Voice Call Performance Report", "Key observations", "Time to call-ready", "Call functions",
                      "Performance KPIs", "Industry target", "HFP v1.10 Table 6.14", "Outside the scope of this test",
                      "not a Bluetooth SIG qualification", "of the 144 Hands-Free test cases", "\u2264 1000 ms", "<svg"):
                self.assertIn(s, page)
            for s in ("SLC/BV-06-C", "AT+BCS=2", "None"):      # test cases and raw commands are not for the customer
                self.assertNotIn(s, page)
            with open(os.path.join(folder, "report.pdf"), "rb") as f:
                self.assertTrue(f.read().startswith(b"%PDF-"))
            with open(os.path.join(folder, "report.json"), encoding="utf-8") as f:
                json.load(f)
            self.assertTrue(os.path.isfile(os.path.join(d, "classic", "20261215-100000_hfpconf_%s.json"
                                                        % ADDR.replace(":", ""))))

    def test_unreachable_device_is_not_called_unsupported(self):
        st = FakeStation(Hf())
        st.sdp_raw = lambda: (False, "the DUT did not answer (3 attempts)")
        res = hf.run(st, operator_for(st), None, {}, say=lambda *a: None, emit=lambda **k: None)
        v = {p: r["verdict"] for p, r in res["procedures"].items()}
        self.assertEqual(v["sdp_record"], cr.ERROR)
        self.assertNotIn(cr.NA, v.values())
        self.assertEqual(v["slc_tester"], cr.NOT_RUN)

    def test_failure_names_spec_section_and_test_case(self):
        import report_hfp_conf as rh
        d = Hf()
        d.first = "AT+CLIP=1"
        _st, res = run(d)
        m = rh.build(conf_report.build(res, {"addr": ADDR, "hci": 1, "started": "2026-12-15T10:00:00+00:00", "stamp": "x"},
                                       "hfp"))
        self.assertEqual(m["verdict"]["level"], "fail")
        titles = [x["title"] for x in m["sections"]]
        self.assertEqual([t for t in titles if t in ("Call functions", "Test set-up", "Performance KPIs", "Traceability")],
                         ["Call functions", "Test set-up", "Performance KPIs", "Traceability"])
        # the call function names what went wrong and the spec section
        rows = next(x for x in m["sections"] if x["title"] == "Call functions")["blocks"][0]["rows"]
        bad = [r for r in rows if r[2].get("status") == "fail"]
        self.assertTrue(bad)
        self.assertIn("4.2.1.1", bad[0][1]["text"])
        self.assertIn("4.2.1.1", m["verdict"]["detail"])
        self.assertEqual(m["plain"]["checks"][0][0], "fail")              # failures come first in the key observations
        self.assertEqual(len(m["cards"]), 4)

    def test_failures_on_a_weak_signal_are_not_blamed_on_the_device(self):
        import report_hfp_conf as rh
        _st, res = run()
        # a weak signal can explain failed call audio, never a volume button that sent no command
        for failed, rssi, level in (("audio_msbc", 0, "fail"), ("audio_msbc", -26, "invalid"), ("volume", 0, "fail"), ("volume", -26, "fail")):
            for p in ("audio_msbc", "volume"):
                res["procedures"][p]["verdict"] = cr.FAIL if p == failed else cr.PASS
            res["procedures"]["audio_cvsd"]["evidence"]["rssi"] = rssi
            m = rh.build(conf_report.build(res, {"addr": ADDR, "hci": 1, "started": "2026-12-15T10:00:00+00:00", "stamp": "x"}, "hfp"))
            self.assertEqual(m["verdict"]["level"], level, (failed, rssi))
        self.assertIn("The signal was weak", m["verdict"]["detail"])

    def test_report_shows_voice_quality_and_delay_and_never_invents_them(self):
        import report_hfp_conf as rh
        _st, res = run()
        ev = {c: res["procedures"][c]["evidence"] for c in ("audio_cvsd", "audio_msbc")}
        ev["audio_cvsd"].update(delay={"ms": None, "reason": "the device cancels its echo"}, quality={"mos": None, "reason": "no loss data"})
        ev["audio_msbc"].update(delay={"ms": 80.0}, quality={"mos": 4.0, "mos_no_loss": 4.1, "lost_pct": 1.0})
        res["kpis"] = hf.kpis(res["procedures"], res["profile"])

        def model():
            m = rh.build(conf_report.build(res, {"addr": ADDR, "hci": 1, "started": "2026-12-15T10:00:00+00:00", "stamp": "x"}, "hfp"))
            return m, " ".join("%s %s" % x for x in m["findings"])
        m, text = model()
        self.assertEqual(m["cards"][1]["metric"], "4.0 of 5")
        self.assertIn("at most 80 ms", text)                              # BluForge's own share unknown: an upper bound
        self.assertIn("not measured, the DUT cancels its echo", text)
        ev["audio_msbc"]["delay"]["own_ms"] = [20, 35]
        self.assertIn("HD voice (mSBC) 45 to 60 ms", model()[1])


class Kpis(unittest.TestCase):
    def test_h2_stats_and_gaps(self):
        import hfp_audio as ha

        def f(q, ok=True):
            return bytes((1, ha.H2_SEQ[q], 0xAD if ok else 0)) + bytes(57)
        st = ha.h2_stats(bytes(100) + f(0) + f(1) + f(3) + f(0, False) + f(1))
        self.assertEqual((st["frames_ok"], st["frames_lost"], st["frames_bad"], st["lead_in_bytes"]), (4, 1, 1, 100))
        self.assertEqual(ha.gap_stats([0.0075, 0.03], 0.01), {"first_rx_ms": 10, "max_gap_ms": 30.0, "dropouts": 1})
        self.assertEqual(ha.gap_stats([], None)["dropouts"], None)

    def test_kpis_targets_and_sources(self):
        _st, res = run()
        k = {(r["area"], r["kpi"]): r for r in res["kpis"]}
        slc = k[("Connection", "Hands-Free connection ready (link + set-up commands)")]
        self.assertEqual((slc["basis"], slc["verdict"]), ("industry", cr.PASS))
        link = k[("HD voice (mSBC)", "Audio link type and settings")]
        self.assertEqual((link["basis"], link["source"], link["verdict"]), ("spec", "HFP v1.10 Table 6.14", cr.PASS))
        self.assertEqual(k[("Calls", "Incoming call rejected on the device")]["verdict"], hf.NOT_CHECKED)
        for r in res["kpis"]:                   # every spec target names a section; no industry target claims one
            self.assertTrue(r["source"].startswith(hf.SPEC) if r["basis"] == "spec" else r["source"] in (hf.INDUSTRY, hf.S_DELAY), r)

    def test_below_target_is_not_a_spec_failure(self):
        _st, res = run()
        r = res["procedures"]["audio_msbc"]
        r["evidence"]["sco_ms"] = 900
        r["evidence"].setdefault("audio", {}).update(
            dropouts=3, max_gap_ms=45.0, seconds=3,
            msbc={"frames_ok": 380, "frames_lost": 15, "frames_bad": 5, "frame_error_pct": 5.0})
        k = {(x["area"], x["kpi"]): x for x in hf.kpis(res["procedures"], res["profile"])}
        self.assertEqual(k[("HD voice (mSBC)", "Call audio link set-up time")]["verdict"], hf.BELOW)
        self.assertEqual(k[("HD voice (mSBC)", "Microphone audio dropouts (pauses over 20 ms)")]["verdict"], hf.BELOW)
        self.assertEqual(k[("HD voice (mSBC)", "HD voice frames lost or corrupted")]["verdict"], hf.BELOW)
        # the radio's own report never hides lost frames; it counts when it shows more loss than the frames
        r["evidence"]["audio"]["packet_status"] = {"ok": 1000, "possibly_invalid": 0, "no_data": 0, "partially_lost": 0}
        k = {(x["area"], x["kpi"]): x for x in hf.kpis(res["procedures"], res["profile"])}
        self.assertEqual(k[("HD voice (mSBC)", "HD voice frames lost or corrupted")]["verdict"], hf.BELOW)
        r["evidence"]["audio"]["packet_status"] = {"ok": 990, "possibly_invalid": 6, "no_data": 0, "partially_lost": 4}
        r["evidence"]["audio"]["msbc"] = {"frames_ok": 399, "frames_lost": 1, "frames_bad": 0, "frame_error_pct": 0.25}
        k = {(x["area"], x["kpi"]): x for x in hf.kpis(res["procedures"], res["profile"])}
        pk = k[("HD voice (mSBC)", "Voice packets damaged or lost on the radio link (reported by the radio)")]
        self.assertEqual(pk["verdict"], cr.PASS)
        self.assertIn("1.0 % (10 of 1000: 6 possibly invalid, 4 partially lost)", pk["measured"])
        self.assertNotIn(("HD voice (mSBC)", "HD voice frames lost or corrupted"), k)
        self.assertNotIn(cr.FAIL, {x["verdict"] for x in k.values()})

    def test_radio_that_hides_losses_is_not_trusted_for_normal_voice(self):
        _st, res = run()
        P = res["procedures"]
        P["audio_msbc"]["evidence"]["audio"].update(packet_status={"ok": 446}, msbc={
            "frames_ok": 419, "frames_lost": 13, "frames_bad": 0, "frame_error_pct": 3.01})
        P["audio_cvsd"]["evidence"]["audio"]["packet_status"] = {"ok": 900}
        P["audio_cvsd"]["evidence"]["quality"] = {"mos": 3.3, "mos_no_loss": 3.3, "lost_pct": 0.0}
        hf.voice_results({}, P, lambda *a: None)
        k = [x for x in hf.kpis(P, res["profile"]) if x["area"] == "Normal voice (CVSD)" and x["kpi"].startswith(("Voice packets", "Voice quality"))]
        self.assertEqual([x["verdict"] for x in k], [hf.NOT_CHECKED] * 2)
        self.assertIn("does not reliably report lost packets", k[0]["measured"])

    def test_unexpected_drop_counted(self):
        _st, res = run()
        prof = dict(res["profile"], link_drops=["volume"])
        k = {(x["area"], x["kpi"]): x for x in hf.kpis(res["procedures"], prof)}
        d = k[("Connection", "Unexpected disconnections during the test")]
        self.assertEqual(d["verdict"], hf.BELOW)
        self.assertIn("Volume synchronisation", d["measured"])


class Server(unittest.TestCase):
    def test_argv_and_catalog(self):
        import server
        argv = server.build_classic_argv("c_hfp_conformance", 0, {"addr": ADDR, "procedures": ["slc_tester"],
                                                                  "operator": "none"})
        self.assertIn("hfp-conformance", argv)
        self.assertIn("slc_tester", " ".join(argv))
        with self.assertRaises(ValueError):
            server.build_classic_argv("c_hfp_conformance", 0, {"addr": ADDR, "procedures": ["nope"]})
        cat = server.hfp_conformance_catalog()
        self.assertEqual(cat["summary"]["total"], 144)
        self.assertTrue(server.CONF_FOLDER_RE.match("20261215-100000_001122334455_hfp"))


if __name__ == "__main__":
    unittest.main()
