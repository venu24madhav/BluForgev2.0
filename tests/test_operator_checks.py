import json
import os
import struct
import time
import unittest
import _path  # noqa: F401
import avrcp_checks as C
import conf_trace as tr
import hfp_checks as H
import operator_io


class Pipe:
    def __init__(self):
        self.r, self.w = os.pipe()
    def fileno(self):
        return self.r
    def send(self, obj):
        os.write(self.w, (json.dumps(obj) + "\n").encode())


class OperatorIO(unittest.TestCase):
    def test_answer_arrives_without_blocking(self):
        out, p = [], Pipe()
        op = operator_io.Operator(True, lambda **k: out.append(k), stream=p)
        pid = op.ask("ringing?", ["ringing", "not ringing"], timeout=5)
        op.poll()
        self.assertFalse(op.answered(pid))
        p.send({"prompt": pid, "answer": "ringing"})
        op.poll()
        self.assertEqual(op.answer(pid), "ringing")
        self.assertEqual([o["m"] for o in out], ["prompt", "prompt_done"])

    def test_bad_choice_and_timeout_give_none(self):
        p = Pipe()
        op = operator_io.Operator(True, lambda **k: None, stream=p)
        a = op.ask("x", ["yes", "no"], timeout=5)
        p.send({"prompt": a, "answer": "maybe"})
        op.poll()
        self.assertTrue(op.answered(a))
        self.assertIsNone(op.answer(a))
        b = op.ask("y", ["yes"], timeout=0.05)
        time.sleep(0.1)
        op.poll()
        self.assertTrue(op.answered(b))
        self.assertIsNone(op.answer(b))

    def test_no_operator_asks_nothing(self):
        out = []
        op = operator_io.Operator(False, lambda **k: out.append(k))
        self.assertIsNone(op.ask("x", ["yes"]))
        self.assertTrue(op.answered(None))
        self.assertEqual(out, [])


def hfp(**kw):
    s = {"scenario": "call", "slc_ok": True, "codec_negotiation": True, "hf_codecs": [1, 2], "hf_feature_names": [],
         "codec": "mSBC", "codec_attempts": [{"codec": "mSBC", "bcs": "ok", "sco": "up"}], "sco_ms": 40,
         "sco_tx_pct_of_expected": 100.0, "mic_msbc_frames_ok": 2600, "voice_link_settings_requested": "T2",
         "voice_link_result": {"status": 0, "air_mode": "transparent", "link_type": "eSCO"},
         "dut_answered": True, "dut_hangup": True}
    s.update(kw)
    return s


def by_id(tcs):
    return {t["id"]: t["verdict"] for t in tcs}


class HfpVerdicts(unittest.TestCase):
    def test_full_pass_with_operator(self):
        v = by_id(H.evaluate(hfp(), {"present": True, "ringing": "ringing", "tone": "yes"}))
        self.assertEqual(v["HFP/HF/SLC/BV-06-C"], "PASS")
        self.assertEqual(v["HFP/HF/ACC/BV-13-C"], "PASS")
        self.assertEqual(v["HFP/HF/ACC/BV-07-C"], "PASS")
        self.assertEqual(v["HFP/HF/ICA/BV-04-C"], "PASS")
        self.assertEqual(v["HFP/HF/TCA/BV-01-C"], "PASS")
        self.assertEqual(v["HFP/HF/ACS/BV-15-C"], "NOT RUN")

    def test_without_operator_nothing_audible_is_claimed(self):
        v = by_id(H.evaluate(hfp(dut_hangup=False, call_ended_by_ag_ok=True), {"present": False}))
        self.assertEqual(v["HFP/HF/ACC/BV-13-C"], "INCONCLUSIVE")
        self.assertEqual(v["HFP/HF/ICA/BV-04-C"], "NOT RUN")
        self.assertEqual(v["HFP/HF/TCA/BV-01-C"], "NOT RUN")
        self.assertEqual(v["HFP/HF/TCA/BV-02-C"], "PASS")

    def test_operator_says_no(self):
        v = by_id(H.evaluate(hfp(), {"present": True, "ringing": "not ringing", "tone": "no"}))
        self.assertEqual(v["HFP/HF/ICA/BV-04-C"], "FAIL")
        self.assertEqual(v["HFP/HF/ACC/BV-13-C"], "FAIL")

    def test_end_on_earbud_without_chup_fails(self):
        v = by_id(H.evaluate(hfp(dut_hangup=False, call_ended_by_ag_ok=True), {"present": True, "end": "done"}))
        self.assertEqual(v["HFP/HF/TCA/BV-01-C"], "FAIL")

    def test_cvsd_without_negotiation(self):
        v = by_id(H.evaluate(hfp(codec_negotiation=False, codec="CVSD", mic_msbc_frames_ok=None, sco_rx_bytes=1000,
                                 mic_rms_dbfs=-35.0, voice_link_settings_requested="S3"), {"present": True, "tone": "yes"}))
        self.assertEqual(v["HFP/HF/SLC/BV-04-C"], "PASS")
        self.assertEqual(v["HFP/HF/ACS/BV-07-C"], "PASS")
        self.assertNotIn("HFP/HF/ACC/BV-13-C", v)


def pt(t, frm, op, released=False, cr="command"):
    raw = bytes([0x00 | (0x2 if cr == "response" else 0)]) + struct.pack(">H", tr.AVRCP_PID) + \
        bytes([0x0, 0x48, tr.AVC_OP_PASSTHROUGH, op | (0x80 if released else 0), 0])
    m = tr.decode_avrcp(raw)
    m.update(t=t, **{"from": frm})
    return m


def volchg(t, vol):
    raw = bytes([0x2]) + struct.pack(">H", tr.AVRCP_PID) + bytes([0xD, 0x48, 0x00]) + tr.BT_SIG_COMPANY + \
        bytes([0x31, 0]) + struct.pack(">H", 2) + bytes([0x0D, vol])
    m = tr.decode_avrcp(raw)
    m.update(t=t, **{"from": "dut"})
    return m


class ButtonVerdicts(unittest.TestCase):
    def test_press_release_and_claimed_keys(self):
        msgs = [pt(1.0, "dut", 0x44), pt(1.1, "dut", 0x44, True), pt(3.0, "dut", 0x4B), pt(3.2, "dut", 0x4B, True),
                pt(1.05, "tester", 0x44, cr="response"), volchg(5.0, 80)]
        r = C.evaluate_buttons(msgs, ["PLAY", "NEXT", "ABSOLUTE_VOLUME"])
        v = by_id(r["test_cases"])
        self.assertEqual(v["AVRCP/CT/PTH/BV-01-C"], "PASS")
        self.assertEqual(v["AVRCP/CT/PTT/BV-01-C"], "PASS")
        self.assertEqual(v["AVRCP/CT/PTT/BV-02-C"], "NOT RUN")
        self.assertEqual(v["AVRCP/TG/VLH/BV-04-C"], "PASS")
        self.assertEqual(r["keys_seen"], ["FORWARD", "PLAY"])

    def test_late_or_missing_release_fails(self):
        v = by_id(C.evaluate_buttons([pt(1.0, "dut", 0x44), pt(3.5, "dut", 0x44, True)], [])["test_cases"])
        self.assertEqual(v["AVRCP/CT/PTH/BV-01-C"], "FAIL")
        v = by_id(C.evaluate_buttons([pt(1.0, "dut", 0x46)], [])["test_cases"])
        self.assertEqual(v["AVRCP/CT/PTH/BV-01-C"], "FAIL")

    def test_missing_claimed_key_fails(self):
        v = by_id(C.evaluate_buttons([pt(1.0, "dut", 0x44), pt(1.1, "dut", 0x44, True)], ["PLAY", "STOP"])["test_cases"])
        self.assertEqual(v["AVRCP/CT/PTT/BV-01-C"], "FAIL")

    def test_claimed_volume_never_changed_fails(self):
        v = by_id(C.evaluate_buttons([], ["ABSOLUTE_VOLUME"])["test_cases"])
        self.assertEqual(v["AVRCP/TG/VLH/BV-04-C"], "FAIL")
        self.assertEqual(v["AVRCP/CT/PTH/BV-01-C"], "NOT RUN")


if __name__ == "__main__":
    unittest.main()
