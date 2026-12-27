"""The customer A2DP report (a test series) and the before/after comparison: the verdict, the KPI table, the checks that refuse
untrustworthy or altered data, and the comparison rules. The series comes from the fake-hardware series run
(tests/test_a2dp_series.py), so it has exactly the layout the test writes."""
import copy
import glob
import json
import os
import tempfile
import unittest
from unittest import mock

import _path  # noqa: F401
import a2dp_kpis as K
import bluforge_report as R
import report_a2dp_series as RS
from report_a2dp import ReportError
import server
import test_a2dp_series as TS
from test_server import LiveServer


def _series(extra=()):
    rc, sm, ctx = TS.run_series(list(extra))
    f = glob.glob(os.path.join(ctx["dir"], "classic", "*_a2dpseries_*.json"))[0]
    with open(f, "rb") as fh:
        return json.loads(fh.read())


def _bytes(doc):
    return json.dumps(doc).encode()


def _restore(doc):
    """Store the KPIs again from the (edited) run data, as the test would have."""
    for meta, run in zip(doc["summary"]["runs"], doc["runs"]):
        meta["kpis"] = K.run_kpis(run["summary"], run["samples"])
    doc["summary"]["kpis"] = K.aggregate([m["kpis"] for m in doc["summary"]["runs"]])
    return doc


def _with_p99(doc, values):
    doc = copy.deepcopy(doc)
    for run, v in zip(doc["runs"], values):
        run["summary"]["link_delay"]["delay_ms"]["p99"] = v
    return _restore(doc)


def _texts(model):
    out = [json.dumps(model.get("findings") or [])]
    for sec in model["sections"]:
        for b in sec["blocks"]:
            out.append(json.dumps(b))
    return " ".join(out)


class SeriesReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _series(["--max-delay-ms", "25"])

    def test_a_good_series_passes_and_names_what_was_judged(self):
        m = RS.build(_bytes(self.doc))
        self.assertEqual(m["verdict"]["label"], "PASS")
        self.assertIn("packet delivery time, 99th percentile", m["verdict"]["detail"])
        self.assertIn("FW 1.2.3", m["subtitle"])

    def test_every_kpi_has_a_row(self):
        t = _texts(RS.build(_bytes(self.doc)))
        for _k, _g, name, *_ in K.KPIS:
            self.assertIn(name, t)
        self.assertIn("Codec agreed", t)

    def test_a_limit_is_judged_on_the_worst_run(self):
        doc = _with_p99(self.doc, [18.0, 30.0, 19.0])
        m = RS.build(_bytes(doc))
        kpis = [s for s in m["sections"] if s["title"].startswith("Performance KPIs")][0]
        row = [r for r in kpis["blocks"][1]["rows"] if isinstance(r, list) and r[0]["text"].startswith("Packet delivery time, 99th")][0]
        self.assertEqual(row[5]["status"], "fail")
        self.assertEqual(row[1]["text"], "19.0 ms")                    # the median looks fine; the worst run does not

    def test_altered_stored_kpis_make_the_result_not_valid(self):
        doc = copy.deepcopy(self.doc)
        doc["summary"]["runs"][1]["kpis"]["kpis"]["delivery_p99_ms"] = 5.0
        m = RS.build(_bytes(doc))
        self.assertEqual(m["verdict"]["label"], "RESULT NOT VALID")
        self.assertIn("run 2 delivery_p99_ms", m["verdict"]["detail"])

    def test_an_untrustworthy_run_makes_the_result_not_valid(self):
        doc = copy.deepcopy(self.doc)
        doc["runs"][0]["summary"]["link_delay"]["valid"] = False
        m = RS.build(_bytes(_restore(doc)))
        self.assertEqual(m["verdict"]["label"], "RESULT NOT VALID")
        self.assertIn("run 1: the delay measurement is not trustworthy", m["verdict"]["detail"])

    def test_without_limits_it_says_nothing_was_judged(self):
        doc = copy.deepcopy(self.doc)
        doc["summary"]["thresholds"]["max_delay_ms"] = None
        doc["summary"]["thresholds"]["min_active_pct"] = None
        doc["summary"]["thresholds"]["max_disconnects"] = None
        m = RS.build(_bytes(doc))
        self.assertIn("no acceptance limits were configured", m["verdict"]["sub"])

    def test_a_disconnection_is_a_problem_on_the_plain_page(self):
        doc = copy.deepcopy(self.doc)
        doc["runs"][0]["summary"]["disconnects"] = 1
        m = RS.build(_bytes(_restore(doc)))
        checks = m["plain"]["checks"]
        self.assertIn(("fail", "The link disconnected 1 time(s) during streaming; audio was interrupted at each disconnection."),
                      [tuple(c) for c in checks])
        self.assertNotIn("No drop-outs", json.dumps(checks))
        self.assertIn("covers only the period before the disconnection", _texts(m))
        clean = json.dumps(RS.build(_bytes(self.doc))["plain"]["checks"])
        self.assertIn("No disconnections, stream suspensions or flushed audio packets", clean)

    def test_a_disconnected_start_is_claimed_only_when_every_run_connected_afresh(self):
        self.assertIn("Each run started from a disconnected state", _texts(RS.build(_bytes(self.doc))))
        doc = copy.deepcopy(self.doc)
        doc["runs"][1]["summary"]["connect_ms"] = None                      # this run found the device already connected
        t = _texts(RS.build(_bytes(_restore(doc))))
        self.assertNotIn("Each run started from a disconnected state", t)
        self.assertIn("not every run started from a disconnected state", t)

    def test_a_series_that_stopped_early_is_incomplete(self):
        doc = copy.deepcopy(self.doc)
        doc["summary"]["runs_requested"] = 5
        self.assertEqual(RS.build(_bytes(doc))["verdict"]["label"], "INCOMPLETE")

    def test_a_single_run_result_is_not_a_series(self):
        with self.assertRaises(ReportError):
            RS.build(_bytes({"summary": {"test": "a2dp"}}))

    def test_the_device_name_is_escaped_in_html(self):
        doc = copy.deepcopy(self.doc)
        doc["summary"]["dut"] = {"name": "<script>alert(1)</script>"}
        body, ctype, _ = R.make(_bytes(doc), None, "html")
        self.assertNotIn(b"<script>", body)
        self.assertIn(b"&lt;script&gt;", body)

    def test_the_pdf_is_a_pdf(self):
        body, ctype, name = R.make(_bytes(self.doc), None, "pdf")
        self.assertTrue(body.startswith(b"%PDF-") and body.rstrip().endswith(b"%%EOF"))
        self.assertTrue(name.startswith("BluForge_A2DP_") and name.endswith(".pdf"))


class CompareReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _series()

    def test_a_clear_improvement_is_called_with_its_chance_by_luck(self):
        a = _with_p99(self.doc, [30.0, 32.0, 35.0])
        b = _with_p99(self.doc, [20.0, 21.0, 22.0])
        b["summary"]["dut_firmware"] = "FW 1.2.4"
        m = RS.build_compare(_bytes(a), _bytes(b))
        t = _texts(m)
        self.assertEqual(m["verdict"]["label"], "1 BETTER, 0 WORSE")
        self.assertIn("BETTER", t)
        self.assertIn("10.0 %", t)                                       # 3 runs against 3

    def test_overlapping_runs_are_no_clear_change(self):
        a = _with_p99(self.doc, [20.0, 30.0, 25.0])
        b = _with_p99(self.doc, [22.0, 28.0, 24.0])
        self.assertEqual(RS.build_compare(_bytes(a), _bytes(b))["verdict"]["label"], "NO CLEAR CHANGE")

    def test_different_distances_are_not_like_for_like(self):
        b = copy.deepcopy(self.doc)
        b["summary"]["distance_m"] = 5.0
        m = RS.build_compare(_bytes(self.doc), _bytes(b))
        self.assertEqual(m["verdict"]["label"], "NOT LIKE FOR LIKE")
        self.assertIn("different or unrecorded distances", m["verdict"]["detail"])

    def test_an_invalid_series_is_named(self):
        b = copy.deepcopy(self.doc)
        b["summary"]["runs"][0]["kpis"]["kpis"]["jitter_ms"] = 0.01
        m = RS.build_compare(_bytes(self.doc), _bytes(b))
        self.assertIn("not valid", m["verdict"]["detail"])

    def test_both_formats(self):
        for fmt, magic in (("html", b"<!doctype html>"), ("pdf", b"%PDF-")):
            body, _ct, name = R.make_compare(_bytes(self.doc), _bytes(self.doc), fmt)
            self.assertTrue(body.startswith(magic), fmt)
            self.assertIn("compare", name)


class FormFields(unittest.TestCase):
    def argv(self, **p):
        base = {"addr": "AA:BB:CC:DD:EE:FF", "duration": 60, "source": "sweep"}
        base.update(p)
        return server.build_classic_argv("c_a2dp", 1, base)

    def test_runs_firmware_distance_and_note_reach_the_test(self):
        a = self.argv(runs=3, dut_firmware="1.2.3 (beta)", distance_m=1.5, setup_note="bench, line of sight")
        for pair in (["--runs", "3"], ["--dut-firmware", "1.2.3 (beta)"], ["--distance-m", "1.5"], ["--setup-note", "bench, line of sight"]):
            i = a.index(pair[0])
            self.assertEqual(a[i:i + 2], pair)

    def test_blank_fields_are_left_out(self):
        a = self.argv(runs="", dut_firmware="", distance_m="", setup_note="")
        self.assertFalse({"--runs", "--dut-firmware", "--distance-m", "--setup-note"} & set(a))

    def test_unsafe_text_and_bad_numbers_are_refused(self):
        for bad in ({"dut_firmware": "<b>1.2</b>"}, {"setup_note": "x" * 121}, {"setup_note": "a\nb"}, {"runs": 11}, {"runs": 0},
                    {"distance_m": -1}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.argv(**bad)


class CompareRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        doc = _series()
        cls.A, cls.B = "20261126-100000_a2dpseries_AABBCCDDEEFF", "20261126-110000_a2dpseries_AABBCCDDEEFF"
        for n, d in ((cls.A, _with_p99(doc, [30.0, 32.0, 35.0])), (cls.B, _with_p99(doc, [20.0, 21.0, 22.0]))):
            with open(os.path.join(cls.tmp, n + ".json"), "w") as f:
                json.dump(d, f)
        cls.patch = mock.patch.object(server, "RESULTS_DIR", cls.tmp)
        cls.patch.start()
        cls.s = LiveServer()

    @classmethod
    def tearDownClass(cls):
        cls.s.close()
        cls.patch.stop()

    def test_html_and_pdf(self):
        st, hdr, body = self.s.req("GET", "/api/classic/compare/%s/%s.html" % (self.A, self.B))
        self.assertEqual(st, 200)
        self.assertIn("default-src 'none'", hdr["Content-Security-Policy"])
        self.assertIn(b"1 BETTER, 0 WORSE", body)
        st, hdr, body = self.s.req("GET", "/api/classic/compare/%s/%s.pdf" % (self.A, self.B))
        self.assertEqual((st, body[:5]), (200, b"%PDF-"))
        self.assertTrue(hdr["Content-Disposition"].startswith("attachment;"))

    def test_the_series_report_route(self):
        st, _hdr, body = self.s.req("GET", "/api/classic/report/%s.html" % self.A)
        self.assertEqual(st, 200)
        self.assertIn(b"A2DP Audio Performance Report", body)

    def test_unknown_and_unsafe_names(self):
        self.assertEqual(self.s.req("GET", "/api/classic/compare/%s/nope.html" % self.A)[0], 404)
        self.assertEqual(self.s.req("GET", "/api/classic/compare/..%%2F..%%2Fetc/%s.html" % self.A)[0], 404)
        self.assertEqual(self.s.req("GET", "/api/classic/compare/%s.html" % self.A)[0], 404)


if __name__ == "__main__":
    unittest.main()


class ThemedReport(unittest.TestCase):
    """The Candela-style page: headline cards, key findings, bar charts, collapsible sections, still one script-free file."""

    @classmethod
    def setUpClass(cls):
        cls.doc = _series(["--max-delay-ms", "25"])
        cls.m = RS.build(_bytes(cls.doc))
        import report_render
        cls.html = report_render.render_html(cls.m)

    def test_cards_findings_and_charts_are_there(self):
        self.assertEqual(len(self.m["cards"]), 4)
        self.assertTrue(self.m["findings"])
        self.assertIn("Key Findings", self.html)
        self.assertIn("Candela", self.html)
        self.assertGreaterEqual(self.html.count("<svg"), 5)
        self.assertIn("<details", self.html)

    def test_it_is_still_one_script_free_file(self):
        for bad in ("<script", "<link", "<img", "<iframe", "src=", "@import", "url(", "https://"):
            self.assertNotIn(bad, self.html, bad)

    def test_a_kpi_that_was_not_measured_is_never_drawn_as_a_bar(self):
        import report_theme
        svg = report_theme._bars({"title": "t", "unit": "ms", "decimals": 1, "groups": [
            {"label": "Run 1", "bars": [{"name": "a", "color": "#000", "value": None}, {"name": "b", "color": "#111", "value": 5.0}]}]})
        self.assertIn("not measured", svg)
        self.assertEqual(svg.count("<rect"), 2 + 1)         # two legend swatches and one real bar

    def test_the_throughput_chart_says_why_there_is_no_percentage(self):
        txt = _texts(self.m)
        self.assertTrue("codec's rate" in txt)
