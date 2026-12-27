"""One A2DP report from the streaming runs and the profile checks: neither part may hide what the other found."""
import json
import os
import tempfile
import unittest
from unittest import mock

import _path  # noqa: F401
import bluforge_report
import conf_runner as cr
import report_a2dp_combined as RC
import report_a2dp_conf as C
import report_render
import server
from test_report_series import _bytes, _series
from test_server import LiveServer


def checks(*procs, prompts=(), **run):
    return {"run": dict({"operator": "gui", "trace": {}, "host": "u", "hci": 1}, **run), "dut_profile": {"addr": "00:11:22:33:44:55", "name": "Buds"},
            "tool": {"version": "x"}, "prompts": list(prompts),
            "procedures": [{"procedure": p, "title": p, "verdict": v, "checks": [{"name": n, "ok": ok, "detail": d, "signal": None} for n, ok, d in cs]}
                           for p, v, cs in procs],
            "testcases": [{"id": "A/1", "verdict": cr.PASS, "coverage": "full", "procedures": ["sdp_record"]}]}


GOOD = ("sdp_record", cr.PASS, [("Record", True, "one")])
BAD = ("audio_listening", cr.FAIL, [("Right tone", False, "left")])


class Combined(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _series(["--max-delay-ms", "25"])
        cls.raw = _bytes(cls.doc)
        bad = json.loads(cls.raw)
        bad["summary"]["fail_reasons"] = ["run 1: disconnected"]
        cls.failed = _bytes(bad)
        cls.empty = _bytes({"schema": 2, "runs": [], "summary": {"test": "a2dp_series", "addr": "00:11:22:33:44:55", "runs_requested": 1,
                                                                "runs": [{"index": 1, "error": "x"}]}})

    def label(self, series, chk):
        return RC.build(series, chk)["verdict"]["label"]

    def test_a_failure_in_either_part_fails_the_report(self):
        self.assertEqual(self.label(self.raw, checks(GOOD)), "PASS")
        m = RC.build(self.raw, checks(GOOD, BAD))
        self.assertEqual(m["verdict"]["label"], "FAIL")
        self.assertIn("Right tone: left", m["verdict"]["detail"])
        self.assertEqual(m["plain"]["checks"][0][0], "fail")
        m = RC.build(self.failed, checks(GOOD))
        self.assertEqual(m["verdict"]["label"], "FAIL")
        self.assertIn("disconnected", m["verdict"]["detail"])
        self.assertEqual(self.label(self.empty, checks(BAD)), "FAIL")

    def test_a_part_without_a_result_is_never_a_pass(self):
        self.assertEqual(self.label(self.empty, checks(GOOD)), "RESULT NOT VALID")
        self.assertEqual(self.label(self.raw, checks(("sdp_record", cr.INCONC, [("Record", None, "?")]))), "INCOMPLETE")
        self.assertEqual(self.label(self.raw, checks(("sdp_record", cr.NOT_RUN, []))), "INCOMPLETE")

    def test_a_part_that_was_not_run_is_named(self):
        for m, text in ((RC.build(self.raw, None), RC.NOT_RUN[RC.CHECKS]), (RC.build(None, checks(GOOD)), RC.NOT_RUN[RC.PERF])):
            self.assertIn(text, m["verdict"]["sub"])
            self.assertEqual(m["title"], RC.REPORT_TITLE)
            self.assertIn(("na", text), m["plain"]["checks"])
            report_render.render_html(m), report_render.render_pdf(m)

    def test_every_row_of_both_reports_is_kept(self):
        chk = checks(GOOD, BAD)
        m = RC.build(self.raw, chk)
        have = json.dumps(m["sections"])
        for part in (RC.S.build(self.raw), C.build(chk)):
            for sec in part["sections"]:
                if sec["title"] in ("Outside the scope of this test", "Test conditions"):
                    continue
                for b in sec["blocks"]:
                    for r in b.get("rows", []):
                        self.assertIn(json.dumps(r), have)
        self.assertNotIn("separate Conformance report", have)
        self.assertEqual(len({s["title"] for s in m["sections"]}), len(m["sections"]))

    def test_an_unanswered_step_is_not_blamed_on_the_device(self):
        p = ("dut_initiated_setup", cr.FAIL, [("Stream set up", False, "no media transport")])
        step = {"text": "Switch it off, then on. It should connect.", "answer": None}
        text = json.dumps(RC.build(self.raw, checks(p, prompts=[step])))
        self.assertIn("does not show a fault of the DUT", text)
        self.assertIn("Steps without an answer", text)
        text = json.dumps(RC.build(self.raw, checks(p, prompts=[dict(step, answer="detected")])))
        self.assertNotIn("does not show a fault of the DUT", text)


class Partner(unittest.TestCase):
    S = "20261224-152218_a2dpseries_5C3589B45593.json"

    def test_nearest_of_the_same_device_and_unit(self):
        c = "20261224-152621_conformance_5C3589B45593.json"
        names = ["20261224-100000_conformance_5C3589B45593.json", c, "20261224-152300_conformance_AABBCCDDEEFF.json",
                 "2__20261224-152219_conformance_5C3589B45593.json", "20261224-152220_avrcpconf_5C3589B45593.json", None, "junk"]
        self.assertEqual(server.a2dp_partner(self.S, names), c)
        self.assertEqual(server.a2dp_partner(c, [self.S, "20261224-100000_a2dpseries_5C3589B45593.json"]), self.S)
        self.assertIsNone(server.a2dp_partner(self.S, ["20261226-152621_conformance_5C3589B45593.json"]))
        self.assertIsNone(server.a2dp_partner("20261224-152218_a2dp_5C3589B45593.json", names))

    def test_both_links_open_the_same_report(self):
        with tempfile.TemporaryDirectory() as d:
            res, conf = os.path.join(d, "classic"), os.path.join(d, "conformance")
            run = os.path.join(conf, "20261224-152621_001122334455")
            os.makedirs(res), os.makedirs(run)
            with open(os.path.join(res, "20261224-152218_a2dpseries_001122334455.json"), "wb") as f:
                f.write(_bytes(_series()))
            with open(os.path.join(res, "20261224-152621_conformance_001122334455.json"), "w") as f:
                f.write("{}")
            with open(os.path.join(run, "report.json"), "w") as f:
                json.dump(checks(GOOD, BAD), f)
            with mock.patch.object(server, "RESULTS_DIR", res), mock.patch.object(server, "CONF_DIR", conf):
                s = LiveServer()
                try:
                    for fmt in ("html", "pdf"):
                        a = s.req("GET", "/api/classic/report/20261224-152218_a2dpseries_001122334455." + fmt)
                        b = s.req("GET", "/api/conformance/run/20261224-152621_001122334455/report." + fmt)
                        self.assertEqual((a[0], b[0]), (200, 200))
                    a = s.req("GET", "/api/classic/report/20261224-152218_a2dpseries_001122334455.html")[2].decode()
                    b = s.req("GET", "/api/conformance/run/20261224-152621_001122334455/report.html")[2].decode()
                    for page in (a, b):
                        self.assertIn("1. Connection timing", page)
                    self.assertEqual(a, b)
                    with open(os.path.join(run, "report.json"), "w") as f:      # damaged: the saved page is served instead
                        f.write("{")
                    with open(os.path.join(run, "report.html"), "w") as f:
                        f.write("saved page")
                    self.assertEqual(s.req("GET", "/api/conformance/run/20261224-152621_001122334455/report.html")[2], b"saved page")
                    self.assertEqual(s.req("GET", "/api/classic/report/20261224-152218_a2dpseries_001122334455.html")[0], 200)
                finally:
                    s.close()

    def test_make_without_checks_still_works(self):
        self.assertIn(b"1. Connection timing", bluforge_report.make(_bytes(_series()))[0])


if __name__ == "__main__":
    unittest.main()
