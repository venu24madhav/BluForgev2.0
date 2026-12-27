"""HFP and AVRCP customer reports: verdict comes from the SIG test cases, never re-graded; HTML and PDF both build."""
import json
import unittest

import _path  # noqa: F401
import bluforge_report
from report_a2dp import ReportError


def hfp(cases, **kw):
    s = {"test": "hfp", "addr": "5C:35:89:B4:55:93", "dut": {"name": "HTWS006"}, "started_at": "2026-12-09T13:33:27+00:00",
         "codec": "CVSD", "hf_codecs": [1, 2], "codec_negotiation": True, "sco_ms": 17, "slc_ok": True,
         "voice_link_settings_requested": "S3", "voice_link_request": {"packet_types": ["2-EV3"]},
         "voice_link_result": {"link_type": "eSCO", "tx_interval_slots": 12, "retrans_window_slots": 2},
         "protocol_timeline": [[0.1, "slc_up"], [1.0, "ring"], [4.0, "ring"], [5.0, "answered"], [5.1, "bcs 1"]],
         "operator": {"present": True, "prompts": [{"id": "p1", "text": "ringing?", "answer": "ringing"}]},
         "test_cases": cases, "fail_reasons": []}
    s.update(kw)
    return json.dumps({"summary": s, "samples": [{"t": 1, "lq": 50, "rssi": -6, "sco_tx_Bps": 16000, "sco_rx_Bps": 16000},
                                                  {"t": 2, "lq": 60, "rssi": -7, "sco_tx_Bps": 16000, "sco_rx_Bps": 16000}]}).encode()


TC = lambda i, v: {"id": i, "title": "t", "verdict": v, "evidence": "e " + i, "coverage": "full"}  # noqa: E731


class Hfp(unittest.TestCase):
    def test_pass_and_not_run_listed(self):
        body, ct, name = bluforge_report.make(hfp([TC("A", "PASS"), TC("B", "NOT RUN")]), fmt="html")
        h = body.decode()
        self.assertIn("All 1 HFP test case that were run passed", h)
        self.assertIn("1 check could not be run", h)
        self.assertIn("Key observations", h)
        self.assertIn("HTWS006", h)
        self.assertIn("RING sent 2 times", h)
        self.assertTrue(name.startswith("BluForge_HFP_HTWS006_20261209T133327Z"))

    def test_fail_beats_inconclusive(self):
        m = bluforge_report.make(hfp([TC("A", "INCONCLUSIVE"), TC("B", "FAIL")]), fmt="html")[0].decode()
        self.assertIn("verdictbar vb-fail", m)

    def test_inconclusive_is_incomplete(self):
        m = bluforge_report.make(hfp([TC("A", "PASS"), TC("B", "INCONCLUSIVE")]), fmt="html")[0].decode()
        self.assertIn("INCOMPLETE", m)

    def test_non_test_case_failure_fails(self):
        m = bluforge_report.make(hfp([TC("A", "PASS")], fail_reasons=["no microphone audio received"]), fmt="html")[0].decode()
        self.assertIn("verdictbar vb-fail", m)

    def test_csv_mismatch_fails(self):
        m = bluforge_report.make(hfp([TC("A", "PASS")], csv_sha256="00" * 32), csv_bytes=b"x", fmt="html")[0].decode()
        self.assertIn("DOES NOT MATCH", m)
        self.assertIn("RESULT NOT VALID", m)

    def test_pdf(self):
        body, ct, _ = bluforge_report.make(hfp([TC("A", "PASS")]), fmt="pdf")
        self.assertTrue(body.startswith(b"%PDF"))


class Plain(unittest.TestCase):
    def test_hfp_plain_lines_follow_the_run(self):
        raw = hfp([TC("A", "PASS")], dut_answered=True, dut_hangup=True, sco_rx_bytes=1000, codec="mSBC", mic_msbc_frames_ok=50,
                  operator={"present": True, "prompts": [{"id": "p1", "text": "Is it ringing?", "answer": "ringing"},
                                                         {"id": "p2", "text": "Do you hear a tone?", "answer": "yes"}]})
        h = bluforge_report.make(raw, fmt="html")[0].decode()
        for line in ("It rang when a call came in.", "Pressing its button answered the call.",
                     "could hear the call sound", "HD voice"):
            self.assertIn(line, h)
        self.assertIn("Key observations", h)
        for gone in ("Phone calls work on this DUT.", "Nothing to fix.", "In plain words", "pre-check"):   # no headline, advice or scope line
            self.assertNotIn(gone, h)
        self.assertNotIn("FAIL</span>", h)
        self.assertTrue(bluforge_report.make(raw, fmt="pdf")[0].startswith(b"%PDF"))

    def test_the_observations_panel_has_no_headline_or_advice(self):
        h = bluforge_report.make(hfp([TC("A", "PASS")]), fmt="html")[0].decode()
        self.assertIn("Key observations", h)
        self.assertNotIn("one point to look at", h)
        self.assertNotIn("Nothing to fix", h)


class Avrcp(unittest.TestCase):
    def test_volume(self):
        s = {"test": "avrcp-volume", "addr": "x", "verdict": "fail", "test_case": "AVRCP/TG/VLH/BV-02-C", "trace": {"ok": True, "frames": 3},
             "steps": [{"requested": 2, "response": "ACCEPTED", "actually_set": 2, "response_ms": 20, "verdict": "pass", "problems": []},
                       {"requested": 6, "response": "REJECTED", "verdict": "fail", "problems": ["rejected"]}]}
        h = bluforge_report.make(json.dumps({"summary": s}).encode(), fmt="html")[0].decode()
        self.assertIn("verdictbar vb-fail", h)
        self.assertIn("1 of 2 volume steps", h)
        self.assertTrue(bluforge_report.make(json.dumps({"summary": s}).encode(), fmt="pdf")[0].startswith(b"%PDF"))

    def test_watch_without_trace_is_not_a_pass(self):
        s = {"test": "avrcp-watch", "addr": "x", "keys": {"PLAY": 1}, "fail_reasons": []}
        h = bluforge_report.make(json.dumps({"summary": s}).encode(), fmt="html")[0].decode()
        self.assertIn("RESULT NOT VALID", h)

    def test_watch_repeated_change_is_observation(self):
        s = {"test": "avrcp-watch", "addr": "x", "started_at": "2026-12-09T13:34:25+00:00",
             "test_cases": [TC("AVRCP/CT/PTH/BV-01-C", "PASS")],
             "presses": [{"key": "PLAY", "t": 1796823274.4, "released_after_s": 0.02}],
             "volume_notifications": [{"ctype": "INTERIM", "volume": 127, "t": 1}, {"ctype": "CHANGED", "volume": 127, "t": 2}]}
        h = bluforge_report.make(json.dumps({"summary": s}).encode(), fmt="html")[0].decode()
        self.assertIn("verdictbar vb-pass", h)
        self.assertIn("Observation (not graded)", h)

    def test_wrong_kind(self):
        with self.assertRaises(ReportError):
            import report_profiles
            report_profiles.build_hfp(json.dumps({"summary": {"test": "a2dp"}}).encode())


if __name__ == "__main__":
    unittest.main()
