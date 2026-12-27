"""What a customer report must never do: show something that was not measured as good, or blame the device without evidence."""
import _path  # noqa: F401
import json
import unittest

import conf_runner as cr
import report_a2dp_conf
import report_a2dp_series as series
import report_avrcp_conf
import report_render


def empty_series(err):
    return json.dumps({"schema": 2, "summary": {"test": "a2dp_series", "addr": "00:11:22:33:44:55", "runs_requested": 1, "pass": False,
                                               "fail_reasons": ["no run produced a result"], "runs": [{"index": 1, "error": err}]},
                       "runs": []}).encode()


class Honesty(unittest.TestCase):
    def test_a_series_without_data_claims_nothing(self):
        m = series.build(empty_series("this DUT/stack offers no A2DP profile for codec 'aac' (available: a2dp-sink)"))
        text = json.dumps(m, default=str)
        self.assertEqual(m["verdict"]["level"], "invalid")
        self.assertNotIn("No disconnections", text)
        self.assertNotIn("the DUT does not support the requested codec", text)
        self.assertNotIn("0 disconnect(s)", text)

    def test_an_unanswered_connect_step_is_not_a_failure(self):
        class Op:
            present = True

        class St:
            addr = "00:11:22:33:44:55"
            now = staticmethod(lambda: 0.0)
            transport = staticmethod(lambda: None)
            wait = staticmethod(lambda f, t: bool(f()))

        class Ctx:
            op, st, profile = Op, St, {"declared": {}}
            need_operator = staticmethod(lambda *a: None)
            ensure_disconnected = staticmethod(lambda: None)
            step_name = staticmethod(lambda a, b: a)
            decode = staticmethod(lambda: None)
        for ans, ok in ((None, None), (cr.Operator.DETECTED, False)):
            Ctx.act = staticmethod(lambda *a, _r=ans, **k: _r)
            checks, _n, _e = cr.p_dut_initiated_setup(Ctx)
            self.assertIs(checks[0]["ok"], ok)

    @staticmethod
    def checks_report(*procs):
        """A small stored A2DP checks run: (procedure, verdict, [(name, ok, detail)], reason)."""
        return {"run": {"operator": "none", "trace": {}}, "dut_profile": {"addr": "00:11:22:33:44:55"}, "tool": {"version": "x"},
                "procedures": [{"procedure": p, "title": p, "verdict": v, "reason": why,
                                "checks": [{"name": n, "ok": ok, "detail": d, "signal": ("tester", "OPEN")} for n, ok, d in cs]} for p, v, cs, why in procs],
                "testcases": [{"id": "A/1", "verdict": cr.PASS, "coverage": "partial", "procedures": ["sdp_record"]},
                              {"id": "A/2", "verdict": cr.NOT_RUN, "coverage": "none", "procedures": []}]}

    def test_a_test_problem_does_not_hide_a_failure(self):
        for mod in (report_a2dp_conf, report_avrcp_conf):
            m = mod.build(self.checks_report(("sdp_record", cr.FAIL, [("Record", False, "missing")], None),
                                             ("media_transport", cr.ERROR, [], "the radio stopped")))
            self.assertEqual(m["verdict"]["label"], "RESULT NOT VALID")
            self.assertIn("the radio stopped", m["verdict"]["detail"])
            self.assertIn("Record: missing", m["verdict"]["detail"])
            self.assertEqual(m["plain"]["checks"][0][0], "fail")

    def test_nothing_measured_is_never_shown_as_good(self):
        for mod in (report_a2dp_conf, report_avrcp_conf):
            m = mod.build(self.checks_report(("sdp_record", cr.NOT_RUN, [], "not selected")))
            self.assertEqual(m["verdict"]["label"], "NOT RUN")
            self.assertNotIn("pass", [c.get("level") for c in m["cards"]])
            self.assertNotIn("pass", [st for st, _t in m["plain"]["checks"]])
            report_render.render_html(m), report_render.render_pdf(m)

    def test_the_listening_check_is_not_called_a_measurement(self):
        rep = self.checks_report(("sdp_record", cr.PASS, [("Record", True, "")], None))
        rep["run"].update(operator="gui", device={"type": "product", "control": "person"})
        text = json.dumps(report_a2dp_conf.build(rep))
        self.assertNotIn("Every result is taken", text)
        self.assertIn("listening check is the answer of a person", text)

    def test_response_time_and_totals_come_from_the_stored_checks(self):
        m = report_a2dp_conf.build(self.checks_report(("sdp_record", cr.PASS, [("OPEN", True, "OPEN accepted after 8 ms"), ("X", None, "tester never sent CLOSE")], None)))
        self.assertEqual(next(c for c in m["cards"] if "Slowest" in c["kicker"])["metric"], "8 ms")
        self.assertIn("Of the 2 SIG test cases: 1 passed (1 of them checked only in part), 0 failed, 0 not applicable, 1 not decided or not run.", m["verdict"]["sub"])
        self.assertIn("BluForge never sent CLOSE", json.dumps(m))
        self.assertIn("not confirmed", json.dumps(m["facts"]))


if __name__ == "__main__":
    unittest.main()
