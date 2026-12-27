"""AVRCP profile validation end to end against a simulated DUT: the fake station writes the same HCI monitor frames a
real headset would (L2CAP / AVCTP / AV/C bytes), so the SDP checks, trace decoding, procedures, verdict rules, SIG
test-case mapping and report writer run exactly as on hardware; only BlueZ is replaced."""
import json
import os
import struct
import tempfile
import unittest

import _path  # noqa: F401
import avrcp_conf as av
import conf_report
import conf_runner as cr
import conf_sdp
import conf_trace as tr
from test_conformance_core import DUT, acl, l2, l2sig, ev_conn_complete, ev_disconn

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "sdp_raw_speaker.txt"), encoding="utf-8") as _f:
    SDP_SPEAKER = _f.read()   # a real speaker's records

OPS = {v: k for k, v in tr.AVC_CTYPES.items()}


def avc(label, response, ctype, opcode, operands, subunit=0x48, ipid=False):
    hdr = (label << 4) | (0x2 if response else 0) | (0x1 if ipid else 0)
    return bytes([hdr]) + struct.pack(">H", tr.AVRCP_PID) + bytes([OPS[ctype], subunit, opcode]) + operands


def vendor(label, response, ctype, pdu, params):
    return avc(label, response, ctype, tr.AVC_OP_VENDOR,
               tr.BT_SIG_COMPANY + bytes([pdu, 0]) + struct.pack(">H", len(params)) + params)


class FakeDut:
    sdp = SDP_SPEAKER
    opens_avctp_itself = False
    events = [tr.EVENT_VOLUME_CHANGED]
    pt_answer = "ACCEPTED"           # answer to PASS THROUGH
    pt_delay = 0.010
    volume_echo = None               # None: echo the requested volume
    first_notify = "INTERIM"
    rejects = {0x10: 1, 0x31: 1, 0xFF: 0, 0x50: 2}     # error code for an invalid command, by PDU; None: accepts it
    top_bit = 0                      # top bit of the answer to a volume with the reserved bit set
    own_channel = True               # accepts BluForge's own control channel
    company = bytes.fromhex("001958")
    buttons = [0x44, 0x4B]           # PLAY, FORWARD pressed when the operator is asked


class FakeLink:
    """BluForge's own control channel (avctp_raw.AvctpLink) to the simulated DUT."""
    def __init__(self, st):
        self.st, self.sent = st, []

    def request(self, ctype, subunit, opcode, operands, timeout=2.0):
        d, st = self.st.dut, self.st
        self.sent.append((opcode, operands))
        st.t += 0.02
        if opcode in (tr.AVC_OP_UNIT_INFO, tr.AVC_OP_SUBUNIT_INFO):
            return tr.decode_avrcp(avc(1, True, "STABLE", opcode, bytes([7, 0x48, 0, 0x19, 0x58]), subunit))
        pdu, params = operands[3], operands[7:]
        bad = (pdu == 0x10 and params[0] not in (2, 3)) or (pdu == 0x31 and params[0] == 0xFF) or pdu == 0xFF or (pdu == 0x50 and not params)
        if bad and d.rejects[pdu] is not None:
            return tr.decode_avrcp(vendor(1, True, "REJECTED", pdu, bytes([d.rejects[pdu]])))
        if pdu == 0x10:
            return tr.decode_avrcp(vendor(1, True, "STABLE", pdu, bytes([params[0], 1]) + d.company))
        if pdu == 0x31:
            return tr.decode_avrcp(vendor(1, True, "INTERIM", pdu, bytes([0x0D, st.vol])))
        if pdu == 0x50 and params:
            return tr.decode_avrcp(vendor(1, True, "ACCEPTED", pdu, bytes([params[0] & 0x7F | d.top_bit])))
        return tr.decode_avrcp(vendor(1, True, "ACCEPTED", pdu, b"\0"))

    def close(self):
        pass


class FakeStation:
    def __init__(self, dut=None):
        self.dut = dut or FakeDut()
        self.addr, self.hci, self.t, self.frames = DUT, 1, 1000.0, []
        self.h = 0x0C
        self.link = False
        self.avrcp = False
        self.chan = None             # (tester_cid, dut_cid)
        self.label = 0
        self.ident = 1
        self.vol = 64
        self.next_cid = 0x40

    # ---- frames
    def _add(self, op_payload, dt=0.002):
        self.t += dt
        self.frames.append((self.t, op_payload[0], op_payload[1]))

    def _send(self, frm, data, dt=0.002):
        tcid, dcid = self.chan
        self._add(acl(self.h, frm, l2(dcid if frm == "tester" else tcid, data)), dt)

    def _lbl(self):
        self.label = (self.label + 1) % 16
        return self.label

    def _open_avctp(self, initiator):
        self.ident += 1
        tcid, dcid = self.next_cid, self.next_cid + 0x10
        self.next_cid += 1
        init_cid, resp_cid = (tcid, dcid) if initiator == "tester" else (dcid, tcid)
        other = "dut" if initiator == "tester" else "tester"
        self._add(acl(self.h, initiator, l2sig(tr.L2_CONN_REQ, self.ident, struct.pack("<HH", tr.PSM_AVCTP, init_cid))))
        self._add(acl(self.h, other, l2sig(tr.L2_CONN_RSP, self.ident, struct.pack("<HHHH", resp_cid, init_cid, 0, 0))))
        self.chan = (tcid, dcid)
        self.avrcp = True
        # what BlueZ does once AVRCP is up: GetCapabilities(EVENTS_SUPPORTED), then register for the volume
        lb = self._lbl()
        self._send("tester", vendor(lb, False, "STATUS", 0x10, bytes([3])))
        ev = bytes(self.dut.events)
        self._send("dut", vendor(lb, True, "STABLE", 0x10, bytes([3, len(ev)]) + ev), 0.02)
        if tr.EVENT_VOLUME_CHANGED in self.dut.events:
            lb = self._lbl()
            self._send("tester", vendor(lb, False, "NOTIFY", 0x31, bytes([0x0D, 0, 0, 0, 0])))
            self._send("dut", vendor(lb, True, self.dut.first_notify, 0x31, bytes([0x0D, self.vol])), 0.02)
            self.notify_label = lb

    def _close_avctp(self, by):
        tcid, dcid = self.chan
        self.ident += 1
        dst, src = (dcid, tcid) if by == "tester" else (tcid, dcid)
        self._add(acl(self.h, by, l2sig(tr.L2_DISCONN_REQ, self.ident, struct.pack("<HH", dst, src))))
        self.avrcp = False

    # ---- station API used by avrcp_conf
    def now(self):
        return self.t

    def stopped(self):
        return False

    def pump(self, s):
        self.t += s

    def wait(self, pred, timeout, step=0.25):
        end = self.t + timeout
        while self.t < end:
            if pred():
                return True
            self.t += step
        return bool(pred())

    def trace_available(self):
        return True

    def trace_count(self):
        return len(self.frames)

    def decode(self):
        dec = tr.Decoder()
        for t, op, p in self.frames:
            dec.feed(t, op, p)
        return dec

    def alias(self):
        return "Fake speaker"

    def connected(self):
        return self.link

    def avrcp_connected(self):
        return self.avrcp

    def sdp_raw(self):
        return True, self.dut.sdp

    def connect_device(self, timeout=30):
        if not self.link:
            self.h += 1
            self._add(ev_conn_complete(self.h, DUT))
            self.link = True
        self._open_avctp("dut" if self.dut.opens_avctp_itself else "tester")

    def connect_a2dp(self, timeout=30):
        self.connect_device(timeout)

    def connect_avrcp(self, timeout=20):
        if not self.avrcp:
            self._open_avctp("tester")

    def disconnect_avrcp(self, timeout=15):
        if self.avrcp:
            self._close_avctp("tester")

    def disconnect_link(self, timeout=20):
        if self.link:
            self._add(ev_disconn(self.h, 0x16))
            self.link = self.avrcp = False

    def avctp_open(self, timeout=10):
        if self.avrcp or not self.dut.own_channel:
            raise cr.StationError("refused")
        self.raw = FakeLink(self)
        return self.raw

    def passthrough(self, key):
        op = av.OP_IDS[key]
        for flag in (0x00, 0x80):
            lb = self._lbl()
            self._send("tester", avc(lb, False, "CONTROL", tr.AVC_OP_PASSTHROUGH, bytes([op | flag, 0])))
            self._send("dut", avc(lb, True, self.dut.pt_answer, tr.AVC_OP_PASSTHROUGH, bytes([op | flag, 0])),
                       self.dut.pt_delay)
        if key in ("VOLUME_UP", "VOLUME_DOWN"):
            self.vol = max(0, min(127, self.vol + (8 if key == "VOLUME_UP" else -8)))
            self._send("dut", vendor(self.notify_label, True, "CHANGED", 0x31, bytes([0x0D, self.vol])), 0.05)
            lb = self._lbl()
            self._send("tester", vendor(lb, False, "NOTIFY", 0x31, bytes([0x0D, 0, 0, 0, 0])))
            self._send("dut", vendor(lb, True, "INTERIM", 0x31, bytes([0x0D, self.vol])))
            self.notify_label = lb

    def transport_volume(self):
        return self.vol if self.link else None

    def set_volume(self, v):
        lb = self._lbl()
        self._send("tester", vendor(lb, False, "CONTROL", 0x50, bytes([v])))
        got = v if self.dut.volume_echo is None else self.dut.volume_echo
        self._send("dut", vendor(lb, True, "ACCEPTED", 0x50, bytes([got])), 0.03)
        self.vol = got

    def press_buttons(self):
        for op in self.dut.buttons:
            for flag in (0x00, 0x80):
                lb = self._lbl()
                self._send("dut", avc(lb, False, "CONTROL", tr.AVC_OP_PASSTHROUGH, bytes([op | flag, 0])), 0.1)
                self._send("tester", avc(lb, True, "ACCEPTED", tr.AVC_OP_PASSTHROUGH, bytes([op | flag, 0])))


def run(dut=None, operator=None, procedures=None):
    st = FakeStation(dut)
    st.connect_device()              # paired and connected, as on the bench
    op = operator or cr.Operator(None)
    return st, av.run(st, op, procedures)


def tc(res, tid):
    return next(r for r in res["testcases"] if r["id"] == tid)


class SdpChecks(unittest.TestCase):
    def test_real_speaker_records(self):
        recs = conf_sdp.parse_raw(SDP_SPEAKER)
        tg = next(r for r in recs if av.UUID_TG in conf_sdp.raw_classes(r))
        checks, facts = av.check_avrcp_record(tg, "TG")
        self.assertTrue(all(ok is not False for _, ok, _ in checks), checks)
        self.assertEqual((facts["categories"], conf_sdp.version_str(facts["version"])), ([2], "1.5"))
        ct = next(r for r in recs if av.UUID_CT in conf_sdp.raw_classes(r))
        checks, facts = av.check_avrcp_record(ct, "CT")
        self.assertEqual(facts["categories"], [1])

    def test_missing_features_and_no_category(self):
        rec = {0x0001: [("uuid", 0x110C)], 0x0004: [[("uuid", 0x0100), 23], [("uuid", 0x0017), 0x0104]],
               0x0009: [[("uuid", 0x110E), 0x0106]]}
        names = {n: ok for n, ok, _ in av.check_avrcp_record(rec, "TG")[0]}
        self.assertFalse(names["Supported Features (0x0311) present"])
        rec[0x0311] = 0x0000
        names = {n: ok for n, ok, _ in av.check_avrcp_record(rec, "TG")[0]}
        self.assertFalse(names["At least one category supported (%s)" % av.S_CAT])

    def test_v16_category1_target_needs_browsing_descriptor(self):
        rec = {0x0001: [("uuid", 0x110C)], 0x0004: [[("uuid", 0x0100), 23], [("uuid", 0x0017), 0x0104]],
               0x0009: [[("uuid", 0x110E), 0x0106]], 0x0311: 0x0001}
        res = {n: ok for n, ok, _ in av.check_avrcp_record(rec, "TG")[0]}
        self.assertFalse(res["Additional protocol descriptor: browsing channel (L2CAP PSM 27 + AVCTP)"])
        rec[0x000D] = [[[("uuid", 0x0100), 27], [("uuid", 0x0017), 0x0104]]]
        res = {n: ok for n, ok, _ in av.check_avrcp_record(rec, "TG")[0]}
        self.assertTrue(res["Additional protocol descriptor: browsing channel (L2CAP PSM 27 + AVCTP)"])

    def test_reserved_bits_and_v16_controller_class(self):
        rec = {0x0001: [("uuid", 0x110E)], 0x0004: [[("uuid", 0x0100), 23], [("uuid", 0x0017), 0x0104]],
               0x0009: [[("uuid", 0x110E), 0x0106]], 0x0311: 0x0011}
        res = {n: ok for n, ok, _ in av.check_avrcp_record(rec, "CT")[0]}
        self.assertFalse(res["Reserved feature bits are 0"])
        self.assertFalse(res["Service class A/V Remote Control Controller (0x110F)"])


class Decoding(unittest.TestCase):
    def test_get_capabilities_response(self):
        m = tr.decode_avrcp(vendor(2, True, "STABLE", 0x10, bytes([3, 2, 0x01, 0x0D])))
        self.assertEqual((m["capability_id"], m["capabilities"], m["capabilities_len_ok"]), (3, [1, 13], True))
        m = tr.decode_avrcp(vendor(2, True, "STABLE", 0x10, bytes([2, 1]) + tr.BT_SIG_COMPANY))
        self.assertEqual(m["capabilities"], ["001958"])
        m = tr.decode_avrcp(vendor(2, True, "STABLE", 0x10, bytes([3, 3, 0x0D])))
        self.assertFalse(m["capabilities_len_ok"])

    def test_unit_info(self):
        m = tr.decode_avrcp(avc(1, False, "STATUS", tr.AVC_OP_UNIT_INFO, b"\xff" * 5, subunit=0xFF))
        self.assertEqual((m["opcode_name"], m["subunit"]), ("UNIT INFO", 0xFF))

    def test_pairing_notify_two_responses(self):
        msgs = []
        for i, (frm, data) in enumerate([("tester", vendor(4, False, "NOTIFY", 0x31, bytes([13, 0, 0, 0, 0]))),
                                         ("dut", vendor(4, True, "INTERIM", 0x31, bytes([13, 50]))),
                                         ("dut", vendor(4, True, "CHANGED", 0x31, bytes([13, 60])))]):
            m = tr.decode_avrcp(data)
            m.update(t=float(i), handle=1, cid=0x40, **{"from": frm})
            msgs.append(m)
        txs = av.transactions(msgs)
        self.assertEqual([r["ctype"] for r in txs[0]["rsps"]], ["INTERIM", "CHANGED"])


class Run(unittest.TestCase):
    def test_good_speaker_unattended(self):
        st, res = run()
        p = res["procedures"]
        for k in ("sdp_records", "control_connect_tester", "get_capabilities", "register_notification",
                  "passthrough_tg", "absolute_volume", "control_release_tester"):
            self.assertEqual(p[k]["verdict"], cr.PASS, (k, p[k]))
        for k in ("buttons_ct", "dut_initiated_connect", "dut_initiated_release"):
            self.assertEqual(p[k]["verdict"], cr.NOT_RUN, k)
        self.assertEqual(tc(res, "AVRCP/TG/CEC/BV-01-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "AVRCP/TG/PTT/BV-02-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "AVRCP/TG/PTT/BV-01-C")["verdict"], cr.NA)    # target claims cat 2 only
        self.assertEqual(tc(res, "AVRCP/TG/VLH/BV-02-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "AVRCP/TG/VLH/BV-04-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "AVRCP/TG/ICC/BV-01-C")["verdict"], cr.PASS)
        self.assertEqual(res["profile"]["events_supported"], ["VOLUME_CHANGED"])

    def test_dut_opening_avctp_first_is_redone_by_tester(self):
        d = FakeDut()
        d.opens_avctp_itself = True
        _st, res = run(d)
        self.assertEqual(res["procedures"]["control_connect_tester"]["verdict"], cr.PASS)
        self.assertTrue(any("released and connected again" in n for n in res["procedures"]["control_connect_tester"]["notes"]))

    def test_mandatory_passthrough_not_implemented_fails(self):
        d = FakeDut()
        d.pt_answer = "NOT_IMPLEMENTED"
        _st, res = run(d)
        self.assertEqual(res["procedures"]["passthrough_tg"]["verdict"], cr.FAIL)
        self.assertEqual(tc(res, "AVRCP/TG/PTT/BV-02-C")["verdict"], cr.FAIL)

    def test_slow_passthrough_fails_trcp(self):
        d = FakeDut()
        d.pt_delay = 0.150
        _st, res = run(d)
        bad = [c for c in res["procedures"]["passthrough_tg"]["checks"] if c["ok"] is False]
        self.assertTrue(bad and all("TRCP" in c["name"] for c in bad))

    def test_cat2_without_volume_event_fails(self):
        d = FakeDut()
        d.events = [0x01]
        _st, res = run(d)
        self.assertEqual(res["procedures"]["get_capabilities"]["verdict"], cr.FAIL)
        self.assertEqual(res["procedures"]["register_notification"]["verdict"], cr.INCONC)

    def test_changed_before_interim_fails(self):
        d = FakeDut()
        d.first_notify = "CHANGED"
        _st, res = run(d)
        self.assertEqual(res["procedures"]["register_notification"]["verdict"], cr.FAIL)

    def guided(self, st, press=None, choice="no such button", procedures=("buttons_ct",), emitted=None):
        """An operator who starts, then presses what the screen asks for (label -> AV/C op id) or picks `choice`."""
        press = {"Play / Pause": 0x44, "Next track": 0x4B} if press is None else press
        asked = []

        def ask(prompt):
            asked.append(prompt["title"])
            if "start" in prompt["choices"]:
                return "start"
            if prompt["title"] in press:
                self.assertFalse(prompt["detect"]())           # nothing pressed yet
                ops = press[prompt["title"]]
                for op in ops if isinstance(ops, list) else [ops]:
                    st.dut.buttons = [op]
                    st.press_buttons()
                    if prompt["detect"]():
                        return cr.Operator.DETECTED
            return choice
        op = cr.Operator(ask, emit=lambda **k: emitted.append(k) if emitted is not None else None)
        return av.run(st, op, list(procedures)), asked

    def test_wrong_button_is_named_and_the_step_goes_on(self):
        st, ev = FakeStation(), []
        st.connect_device()
        res, _asked = self.guided(st, press={"Play / Pause": [0x4B, 0x46]}, emitted=ev)
        self.assertEqual([e["text"] for e in ev if e["m"] == "prompt_note"], ["Received: Next track. Please press Play / Pause."])
        self.assertEqual(res["procedures"]["buttons_ct"]["verdict"], cr.PASS)

    def test_no_buttons_at_all_is_not_applicable(self):
        st = FakeStation()
        st.connect_device()
        res, _asked = self.guided(st, press={})
        self.assertEqual(res["procedures"]["buttons_ct"]["verdict"], cr.NA)

    def release(self, act):
        st, seen = FakeStation(), []
        st.connect_device()

        def ask(prompt):
            if "start" in prompt["choices"]:
                return "start"
            st.disconnect_avrcp()                             # this unit restarts the connection by itself
            seen.append(prompt["detect"]())
            st._open_avctp("tester")
            act(st)
            return cr.Operator.DETECTED if prompt["detect"]() else None
        res = av.run(st, cr.Operator(ask), ["dut_initiated_release"])
        self.assertEqual(seen, [False])                       # not taken for the operator's action
        return res["procedures"]["dut_initiated_release"]

    def test_release_by_the_dut_is_told_from_our_own(self):
        self.assertEqual(self.release(lambda st: st._close_avctp("dut"))["verdict"], cr.PASS)
        self.assertEqual(self.release(lambda st: st._add(ev_disconn(st.h, 0x13)))["verdict"], cr.PASS)
        self.assertEqual(self.release(lambda st: None)["verdict"], cr.INCONC)

    def test_same_volume_after_up_and_down_is_noted(self):
        st = FakeStation()
        st.connect_device()

        def ask(prompt):
            if "start" in prompt["choices"]:
                return "start"
            if prompt["title"].startswith("Volume"):
                st._send("dut", vendor(st.notify_label, True, "CHANGED", 0x31, bytes([0x0D, 16])))
                return cr.Operator.DETECTED if prompt["detect"]() else None
            return "no such button"
        res = av.run(st, cr.Operator(ask), ["buttons_ct"])
        self.assertTrue(any("same volume after" in n for n in res["procedures"]["buttons_ct"]["notes"]))

    def test_absent_operator_is_asked_only_once(self):
        st, asked = FakeStation(), []
        st.connect_device()
        res = av.run(st, cr.Operator(lambda p: asked.append(p["title"])), None)
        self.assertEqual(len(asked), 1, asked)
        for k in ("buttons_ct", "dut_initiated_connect", "dut_initiated_release"):
            self.assertEqual(res["procedures"][k]["verdict"], cr.NOT_RUN)

    def test_buttons_with_operator(self):
        st = FakeStation()
        st.connect_device()

        res, asked = self.guided(st)
        self.assertEqual(asked, ["5 short steps at the device", "Play / Pause", "Next track", "Previous track", "Volume up", "Volume down"])
        rep = conf_report.build(res, {"addr": DUT, "hci": 1, "started": "2026-12-22T08:00:00+00:00", "stamp": "x"}, "avrcp")
        import report_avrcp_conf as rac
        m = rac.build(rep)
        buttons = dict(m["findings"])["Buttons:"]
        self.assertIn("Play / Pause: received (Play)", buttons)
        self.assertIn("Volume up: not on device", buttons)
        card = next(c for c in m["cards"] if c["kicker"] == "Buttons received")
        got = [g for g in res["procedures"]["buttons_ct"]["evidence"]["guided"] if g["result"] == "received"]
        self.assertEqual(card["metric"], "%d of 5" % len(got))
        self.assertIn("Volume up (not on device)", card["support"])
        self.assertEqual(res["procedures"]["buttons_ct"]["verdict"], cr.PASS, res["procedures"]["buttons_ct"])
        self.assertEqual(tc(res, "AVRCP/CT/PTH/BV-01-C")["verdict"], cr.PASS)
        self.assertEqual(tc(res, "AVRCP/CT/PTT/BV-01-C")["verdict"], cr.PASS)

    def test_an_unreachable_dut_is_never_called_not_applicable(self):
        st = FakeStation(FakeDut())
        st.sdp_raw = lambda: (False, "the DUT did not answer the connection request")
        res = av.run(st, cr.Operator(None))
        self.assertEqual(res["procedures"]["sdp_records"]["verdict"], cr.ERROR)
        self.assertEqual({p["verdict"] for k, p in res["procedures"].items() if k != "sdp_records"}, {cr.NOT_RUN})
        self.assertFalse([r["id"] for r in res["testcases"] if r["verdict"] == cr.NA])

    def test_no_avrcp_record_is_not_applicable(self):
        d = FakeDut()
        d.sdp = SDP_SPEAKER.split("Sequence\n\tAttribute 0x0000 - ServiceRecordHandle\n\t\tUINT32 0x00010002")[0]
        _st, res = run(d)
        self.assertEqual(res["procedures"]["sdp_records"]["verdict"], cr.NA)
        self.assertTrue(all(r["verdict"] in (cr.NA, cr.NOT_RUN) for r in res["testcases"]))

    def test_report_written(self):
        st, res = run()
        rep = conf_report.build(res, {"addr": DUT, "hci": 1, "started": "s", "finished": "f", "stamp": "20261214-120000"},
                                "avrcp")
        with tempfile.TemporaryDirectory() as d:
            folder, summary = conf_report.save(rep, d)
            self.assertTrue(folder.endswith("_avrcp"))
            self.assertEqual(summary["test"], "avrcp-conformance")
            self.assertEqual(sum(summary["covered_verdicts"].values()),
                             sum(e["coverage"] != "none" for e in av.CATALOG.values()))
            with open(os.path.join(folder, "report.html"), encoding="utf-8") as f:
                page = f.read()
            self.assertIn("AVRCP Remote Control Validation Report", page)
            self.assertIn("TG/PTT/BV-02-C", page)
            for s in ("Candela", "Key observations", "Key Findings", "(limit 100 ms)", "How to read this report",
                      "not a Bluetooth SIG qualification", "section 6.2"):
                self.assertIn(s, page)
            with open(os.path.join(folder, "report.pdf"), "rb") as f:
                pdf = f.read()
            self.assertTrue(pdf.startswith(b"%PDF-"))
            with open(os.path.join(folder, "report.json"), encoding="utf-8") as f:
                json.load(f)
            self.assertTrue(os.path.isfile(os.path.join(d, "classic", "20261214-120000_avrcpconf_%s.json"
                                                        % DUT.replace(":", ""))))


class OwnCommands(unittest.TestCase):
    TCS = ("TG/ICC/BV-01-C", "TG/ICC/BV-02-C", "TG/CFG/BV-02-C", "TG/CFG/BI-01-C", "TG/NFY/BI-01-C", "TG/VLH/BI-01-C", "TG/VLH/BI-02-C")

    def go(self, **kw):
        d = FakeDut()
        for k, v in kw.items():
            setattr(d, k, v)
        return run(d, procedures=["protocol_commands"])

    def test_good_speaker(self):
        st, res = self.go()
        self.assertEqual(res["procedures"]["protocol_commands"]["verdict"], cr.PASS, res["procedures"]["protocol_commands"])
        for t in self.TCS:
            self.assertEqual(tc(res, "AVRCP/" + t)["verdict"], cr.PASS, t)
        self.assertEqual(tc(res, "AVRCP/TG/INV/BI-01-C")["verdict"], cr.NA)          # only for a category 1 Target
        self.assertTrue(st.avrcp)                                                    # the usual connection is back

    def test_never_asks_for_a_louder_volume(self):
        st, _res = self.go()
        for op, operands in st.raw.sent:
            if op == tr.AVC_OP_VENDOR and operands[3] == 0x50 and operands[7:]:
                self.assertEqual(operands[7] & 0x7F, st.vol)

    def test_faults_are_named(self):
        ok = dict(FakeDut.rejects)
        for kw, t in (({"rejects": {**ok, 0x10: 0}}, "TG/CFG/BI-01-C"), ({"rejects": {**ok, 0x31: None}}, "TG/NFY/BI-01-C"),
                      ({"rejects": {**ok, 0x50: None}}, "TG/VLH/BI-01-C"), ({"top_bit": 0x80}, "TG/VLH/BI-02-C"),
                      ({"company": bytes.fromhex("001122")}, "TG/CFG/BV-02-C")):
            _st, res = self.go(**kw)
            self.assertEqual([x for x in self.TCS if tc(res, "AVRCP/" + x)["verdict"] == cr.FAIL], [t], kw)

    def test_another_error_for_a_missing_volume_is_only_noted(self):
        _st, res = self.go(rejects={**FakeDut.rejects, 0x50: 1})
        self.assertEqual(res["procedures"]["protocol_commands"]["verdict"], cr.PASS)
        self.assertIn("only warns", " ".join(res["procedures"]["protocol_commands"]["notes"]))

    def test_channel_refused_is_not_a_failure(self):
        _st, res = self.go(own_channel=False)
        self.assertEqual(res["procedures"]["protocol_commands"]["verdict"], cr.INCONC)


class CustomerReport(unittest.TestCase):
    def test_failure_is_named_with_its_spec_section(self):
        import report_avrcp_conf as rac
        d = FakeDut()
        d.pt_delay = 0.150
        _st, res = run(d)
        rep = conf_report.build(res, {"addr": DUT, "hci": 1, "started": "2026-12-14T08:00:00+00:00", "stamp": "x"}, "avrcp")
        m = rac.build(rep)
        self.assertEqual(m["verdict"]["level"], "fail")
        self.assertIn("TRCP", m["verdict"]["detail"])
        self.assertEqual([c["kicker"] for c in m["cards"]], ["Functions passed", "Slowest key response", "Buttons received", "SIG test cases passed"])
        self.assertEqual([c["level"] for c in m["cards"][:2]], ["fail", "fail"])
        sec = {s["title"]: s["blocks"] for s in m["sections"]}
        keys = next(b["spec"] for b in sec["Response times"] if b["spec"]["limit"]["value"] == 100.0)
        self.assertTrue(all(x["value"] > 100 for g in keys["groups"] for x in g["bars"]), keys)
        self.assertEqual(m["plain"]["checks"][0][0], "fail")                          # a failure is the first observation
        self.assertEqual(len(sec["Functions"][0]["rows"]), len(rep["procedures"]))   # one row per function
        rows = [r for r in sec["Detailed checks"][0]["rows"] if isinstance(r, list) and r[2].get("status") == "fail"]
        self.assertTrue(rows and all(r[3]["text"] == "AVRCP v1.6.3 section 6.2" and "TG/PTT/BV-02-C" in r[4]["text"] for r in rows), rows)

    def test_spec_split(self):
        import report_avrcp_conf as rac
        self.assertEqual(rac._spec_of("Response within TMTP (1000 ms, AVRCP v1.6.3 section 6.2 (Timers))", "x"),
                         ("Response within TMTP (1000 ms)", "AVRCP v1.6.3 section 6.2 (Timers)"))
        self.assertEqual(rac._spec_of("Capability ID echoed", "fallback"), ("Capability ID echoed", "fallback"))


class Catalog(unittest.TestCase):
    def test_every_tcrl_id_listed_once(self):
        self.assertEqual(av.summary()["total"], sum(len(v.split()) for v in av.TCRL_IDS.values()))
        for e in av.CATALOG.values():
            self.assertTrue(e["procedures"] or e["reason"], e["id"])


if __name__ == "__main__":
    unittest.main()
