"""The downloadable A2DP report: the PDF writer, the KPI model (limits, not-measured, quality checks, tampered files), the HTML and
PDF it draws, and the download route. No radios, no root, no network.

tests/data/htws006_load_20261125.{json,csv} is a REAL result: a 30 s interference stream to a real headset (HTWS006) on resource 1.2,
saved by BluForge 1.3.0 on 2026-11-25. The other results in this file are that one with fields changed, to exercise the rules."""
import copy
import hashlib
import json
import os
import re
import tempfile
import unittest
import zlib
from html.parser import HTMLParser
from unittest import mock
import _path  # noqa: F401
import bluforge_report
import pdf_writer
import report_a2dp
import report_render
import server
from test_server import LiveServer

HERE = os.path.dirname(os.path.abspath(__file__))
STEM = "htws006_load_20261125"


def real_bytes():
    with open(os.path.join(HERE, "data", STEM + ".json"), "rb") as f:
        j = f.read()
    with open(os.path.join(HERE, "data", STEM + ".csv"), "rb") as f:
        c = f.read()
    return j, c


def real_doc():
    return json.loads(real_bytes()[0])


def as_a2dp_test(doc, **thresholds):
    """The real run, relabelled as an A2DP *test* with limits; `pass` and `fail_reasons` are left for the caller to set."""
    sm = doc["summary"]
    sm["test"], sm["role"] = "a2dp", "test"
    sm["thresholds"] = dict({"min_active_pct": 95.0, "max_xruns": 5, "max_disconnects": 0, "min_rssi": None,
                             "max_delay_ms": None, "max_jitter_ms": None}, **thresholds)
    sm.pop("csv_sha256", None)                     # the samples file is not supplied with these
    return doc


def build(doc, csv=None):
    return report_a2dp.build(json.dumps(doc).encode(), csv)


def kpi(model, name):
    """The row of the KPI table called `name`: (result, criterion, status)."""
    for sec in model["sections"]:
        for b in sec["blocks"]:
            for row in b.get("rows", []) if b["type"] == "table" else []:
                if isinstance(row, list) and isinstance(row[0], dict) and row[0].get("text") == name and len(row) == 5:
                    return row[1]["text"], row[2]["text"], row[3]["status"]
    raise KeyError(name)


def kpi_note(model, name):
    """The "what it means" text of the KPI row called `name`."""
    for sec in model["sections"]:
        for b in sec["blocks"]:
            for row in b.get("rows", []) if b["type"] == "table" else []:
                if isinstance(row, list) and isinstance(row[0], dict) and row[0].get("text") == name and len(row) == 5:
                    return row[4]["text"]
    raise KeyError(name)


def quality(model):
    """{check name: (status, detail)} of the measurement quality table."""
    sec = next(s for s in model["sections"] if s["title"] == "Measurement quality checks")
    rows = next(b for b in sec["blocks"] if b["type"] == "table")["rows"]
    return {r[0]["text"]: (r[2]["status"], r[1]["text"]) for r in rows}


# ---------------------------------------------------------------------------------------------------- the PDF writer
class PdfWriter(unittest.TestCase):
    def test_unsupported_characters_get_plain_stand_ins(self):
        self.assertEqual(pdf_writer.encode_text("a≥b → c µs 中"), b"a>=b -> c \xb5s ?")
        self.assertEqual(pdf_writer.encode_text("x\ty\nz"), b"x    y z")

    def test_widths_are_helvetica_metrics(self):
        self.assertAlmostEqual(pdf_writer.text_width("Hello", 10), (722 + 556 + 222 + 222 + 556) * 10 / 1000.0)
        self.assertAlmostEqual(pdf_writer.text_width("Hello", 10, bold=True), (722 + 556 + 278 + 278 + 611) * 10 / 1000.0)
        self.assertAlmostEqual(pdf_writer.text_width("ab", 10, mono=True), 12.0)

    def test_wrapping_keeps_every_line_inside_the_width_and_breaks_long_words(self):
        lines = pdf_writer.wrap_text("one two three four five six seven eight nine ten " + "q" * 120 + "\nsecond paragraph", 120, 9)
        self.assertGreater(len(lines), 5)
        for ln in lines:
            self.assertLessEqual(pdf_writer.text_width(ln, 9), 120 + 1e-6)
        self.assertIn("second paragraph", lines)
        self.assertEqual("".join(lines).replace(" ", "").count("q"), 120)

    def test_ticks_are_round_and_cover_the_range(self):
        ticks, lo, hi = pdf_writer.nice_ticks(0, 79.2, 4)
        self.assertEqual((ticks[0], ticks[-1]), (lo, hi))
        self.assertGreaterEqual(hi, 79.2)
        self.assertEqual(pdf_writer.nice_ticks(3, 3)[0][0] <= 3 <= pdf_writer.nice_ticks(3, 3)[0][-1], True)

    def make_pdf(self, rows=3):
        d = pdf_writer.Pdf("T (with) \\ odd", "s", footer="footer")
        d.heading("Heading")
        d.paragraph("text (parentheses) and \\ backslash " * 6)
        d.table([("A", 1, "l"), ("B", 2, "r"), ("C", 2, "c")],
                [{"group": "G"}] + [[{"text": "row %d" % i, "bold": True}, "x" * 90, {"text": "PASS", "status": "pass"}] for i in range(rows)])
        d.chart({"title": "c", "x_label": "t", "series": [{"name": "s", "color": "#0969da", "points": [(0, 1), (1, 3), (2, 2)]}]})
        return d.save()

    def test_the_output_is_a_wellformed_pdf(self):
        pdf = self.make_pdf()
        self.assertTrue(pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF"))
        xref_at = int(re.search(rb"startxref\n(\d+)\n", pdf).group(1))
        self.assertEqual(pdf[xref_at:xref_at + 4], b"xref")
        count = int(re.search(rb"xref\n0 (\d+)\n", pdf).group(1))
        entries = re.findall(rb"(\d{10}) 00000 n \n", pdf)
        self.assertEqual(len(entries), count - 1)
        for num, off in enumerate(entries, 1):
            self.assertTrue(pdf[int(off):].startswith(b"%d 0 obj" % num), "object %d" % num)

    def test_page_contents_inflate_and_escape_special_characters(self):
        pdf = self.make_pdf()
        streams = [zlib.decompress(m) for m in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)]
        text = b"\n".join(streams)
        self.assertIn(b"\\(parentheses\\)", text)
        self.assertIn(b"\\\\ backslash", text)

    def test_a_long_table_flows_onto_new_pages_and_every_page_has_a_footer_number(self):
        pdf = self.make_pdf(rows=120)
        pages = int(re.search(rb"/Count (\d+)", pdf).group(1))
        self.assertGreater(pages, 2)
        streams = [zlib.decompress(m) for m in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)]
        for i, s in enumerate(streams, 1):
            self.assertIn(("Page %d of %d" % (i, pages)).encode(), s)

    def test_a_chart_with_one_point_says_so_instead_of_drawing(self):
        d = pdf_writer.Pdf("T")
        d.chart({"title": "c", "x_label": "t", "series": [{"name": "s", "color": "#000000", "points": [(1, 1)]}]})
        self.assertIn(b"Not enough samples", zlib.decompress(re.findall(rb"stream\n(.*?)\nendstream", d.save(), re.S)[0]))


# ---------------------------------------------------------------------------------------------------- the model
class RealRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.json, cls.csv = real_bytes()
        cls.m = report_a2dp.build(cls.json, cls.csv, source_name=STEM + ".json")

    def test_it_is_an_ok_interference_stream_report(self):
        v = self.m["verdict"]
        self.assertEqual((v["level"], v["label"]), ("pass", "OK"))
        self.assertEqual(self.m["title"], "A2DP interference-stream report")
        self.assertIn("does not judge the receiver", v["detail"])

    def test_the_figures_are_the_ones_in_the_result(self):
        sm = real_doc()["summary"]
        d, j = sm["link_delay"]["delay_ms"], sm["link_delay"]["jitter_ms"]
        self.assertEqual(kpi(self.m, "Link delay, average")[0], "%d ms" % round(d["avg"]))
        self.assertEqual(kpi(self.m, "Link delay, 99th percentile")[0], "%d ms" % round(d["p99"]))
        self.assertEqual(kpi(self.m, "Link delay, worst packet")[0], "%d ms" % round(d["max"]))
        self.assertEqual(kpi(self.m, "Link jitter, mean")[0], "%.2f ms" % j["avg"])
        self.assertEqual(kpi(self.m, "Stream active share")[0], "99.9 %")
        self.assertIn("min 184", kpi(self.m, "Link quality")[0])

    def test_underruns_are_not_measured_on_pulseaudio_never_zero_or_pass(self):
        res, _crit, status = kpi(self.m, "Audio underruns (xruns)")
        self.assertEqual((res, status), ("not measured", "nm"))
        self.assertIn("underruns", self.m["verdict"]["sub"])

    def test_the_receiver_side_is_not_observable_and_says_so(self):
        self.assertEqual(kpi(self.m, "Packet loss to the receiver")[2], "nm")
        self.assertEqual(kpi(self.m, "Delay reported by the sink")[0], "not reported")

    def test_afh_at_the_spec_minimum_is_a_warning_in_the_verdict(self):
        self.assertEqual(kpi(self.m, "Hop channels in use (AFH)")[2], "warn")
        self.assertIn("hop channels", self.m["verdict"]["sub"])

    def test_quality_checks_pass_on_a_clean_run_except_the_start_up_spike_this_run_really_has(self):
        q = quality(self.m)
        self.assertEqual({k: v[0] for k, v in q.items() if v[0] not in ("pass", "na")}, {"Start-up transient": "warn"})
        self.assertEqual(q["Samples file checksum"][0], "pass")
        self.assertEqual(q["Summary agrees with the interval samples"][0], "pass")

    def test_the_reference_for_the_same_codec_is_context_not_a_limit(self):
        sec = next(s for s in self.m["sections"] if s["title"].startswith("Context"))
        text = " ".join(b.get("text", "") for b in sec["blocks"] if b["type"] == "para")
        self.assertIn("never a limit", text)
        rows = next(b for b in sec["blocks"] if b["type"] == "table")["rows"]
        self.assertEqual(rows[3][0]["text"], "Link delay, 99th percentile")
        self.assertEqual(rows[3][2]["text"], "18 ms")                     # 17.6 from docs/A2DP_DELAY.md

    def test_the_source_section_carries_the_hashes(self):
        sec = next(s for s in self.m["sections"] if s["title"] == "Source and integrity")
        kv = dict(sec["blocks"][0]["rows"])
        self.assertEqual(kv["Result file SHA-256"], hashlib.sha256(self.json).hexdigest())
        self.assertEqual(kv["Samples file SHA-256 (stored in the result)"], hashlib.sha256(self.csv).hexdigest())

    def test_the_file_name_is_safe_and_names_the_run(self):
        self.assertRegex(self.m["filename"], r"^[A-Za-z0-9._-]+$")
        self.assertIn("20261125T103349Z", self.m["filename"])


class StartUpAndSignal(unittest.TestCase):
    """The first seconds of a stream are slow while the transport starts; a weak-signal stretch is what slows the rest."""

    def rows(self, spec, interval=1.0):
        """samples with a given worst packet (ms) per interval, spec: [(worst_ms, rssi)]"""
        return [{"t": round(interval * (i + 1) + 0.28, 2), "state": "active", "rssi": r, "lq": 255, "tx_kbps": 337.0, "done_kbps": 337.0, "rx_kbps": 0.0,
                 "delay_avg_ms": 12.0, "delay_p95_ms": 22.0, "delay_max_ms": w, "jitter_ms": 5.0, "delay_n": 68, "xruns": 0}
                for i, (w, r) in enumerate(spec)]

    def doc_with(self, spec, interval=1.0):
        doc = real_doc()
        doc["samples"] = self.rows(spec, interval)
        return doc

    def test_the_real_run_has_a_start_up_spike_and_the_report_says_so_in_numbers(self):
        m = report_a2dp.build(*real_bytes())
        st, detail = quality(m)["Start-up transient"]
        self.assertEqual(st, "warn")
        self.assertIn("79 ms", detail)
        self.assertIn("41 ms", detail)
        self.assertIn("Came in the first", kpi_note(m, "Link delay, worst packet"))
        self.assertIn("start-up transient", m["verdict"]["sub"])

    def test_a_judged_p99_says_when_the_start_up_is_inside_it(self):
        doc = as_a2dp_test(real_doc(), max_delay_ms=40.0)
        self.assertIn("start-up", kpi_note(build(doc), "Link delay, 99th percentile"))

    def test_a_spike_after_the_start_up_is_not_called_start_up(self):
        m = build(self.doc_with([(30, 0), (28, 0), (29, 0), (120, -9), (31, 0), (30, 0)]))
        self.assertEqual(quality(m)["Start-up transient"][0], "pass")
        self.assertNotIn("Came in the first", kpi_note(m, "Link delay, worst packet"))

    def test_a_first_interval_only_a_little_slower_than_the_rest_is_not_flagged(self):
        m = build(self.doc_with([(44, 0), (41, 0), (40, 0), (41, 0), (40, 0), (39, 0)]))
        self.assertEqual(quality(m)["Start-up transient"][0], "pass")

    def test_what_counts_as_start_up_follows_the_interval_length(self):
        flagged = lambda spec, iv: quality(build(self.doc_with(spec, iv)))["Start-up transient"][0]       # noqa: E731
        self.assertEqual(flagged([(100, 0)] + [(30, 0)] * 6, 1.0), "warn")                                   # first of 1 s intervals
        self.assertEqual(flagged([(30, 0)] * 3 + [(100, 0)] + [(30, 0)] * 3, 1.0), "pass")                   # the 4th second is no longer start-up
        self.assertEqual(flagged([(100, 0)] + [(30, 0)] * 5, 5.0), "warn")                                   # the first 5 s interval covers it

    def test_a_run_too_short_to_compare_has_no_start_up_row(self):
        m = build(self.doc_with([(100, 0), (30, 0)]))
        self.assertNotIn("Start-up transient", quality(m))

    def test_weak_signal_stretches_are_named_in_the_rssi_row(self):
        m = build(self.doc_with([(30, 0), (30, 0), (60, -5), (90, -8), (60, -3), (30, 0), (30, 0)]))
        note = kpi_note(m, "RSSI (offset)")
        self.assertIn("3 of 7 intervals", note)
        self.assertIn("lowest -8 dB", note)
        self.assertRegex(note, r"from about \d+ s to \d+ s")

    def test_a_link_that_stayed_in_range_says_nothing_extra(self):
        self.assertNotIn("Below the normal range in", kpi_note(report_a2dp.build(*real_bytes()), "RSSI (offset)"))

    def test_the_longest_stretch_is_the_one_reported(self):
        m = build(self.doc_with([(30, -1), (30, 0), (60, -2), (60, -4), (60, -6), (30, 0)]))
        self.assertIn("lowest -6 dB", kpi_note(m, "RSSI (offset)"))
        self.assertIn("4 of 6 intervals", kpi_note(m, "RSSI (offset)"))


class Limits(unittest.TestCase):
    """An A2DP test judges the KPIs that have a limit and only reports the rest."""

    def test_no_limits_means_reported_not_judged_and_the_verdict_says_so(self):
        doc = as_a2dp_test(real_doc())
        doc["summary"].update({"pass": True, "fail_reasons": []})
        m = build(doc)
        self.assertEqual(kpi(m, "Link delay, 99th percentile")[2:], ("info",))
        self.assertEqual(kpi(m, "Link delay, 99th percentile")[1], "no limit set")
        self.assertEqual((m["verdict"]["level"], m["verdict"]["label"]), ("pass", "PASS"))
        self.assertIn("link delay, jitter, RSSI reported but not judged", m["verdict"]["sub"])

    def test_a_p99_over_its_limit_fails_the_run_and_the_reason_is_shown(self):
        doc = as_a2dp_test(real_doc(), max_delay_ms=30.0, max_jitter_ms=8.0)
        doc["summary"].update({"pass": False, "fail_reasons": ["link delay p99 32.6 ms exceeds the limit of 30.0 ms"]})
        m = build(doc)
        self.assertEqual(kpi(m, "Link delay, 99th percentile")[2], "fail")
        self.assertEqual(kpi(m, "Link jitter, mean")[2], "pass")
        self.assertEqual((m["verdict"]["level"], m["verdict"]["label"]), ("fail", "FAIL"))
        self.assertIn("exceeds the limit", m["verdict"]["detail"])

    def test_every_limit_is_judged_with_its_own_rule(self):
        doc = as_a2dp_test(real_doc(), min_rssi=-3, max_delay_ms=40.0, max_jitter_ms=6.0, max_disconnects=0)
        doc["summary"].update({"pass": True, "fail_reasons": []})
        m = build(doc)
        for name in ("Stream active share", "Disconnects", "RSSI (offset)", "Link delay, 99th percentile", "Link jitter, mean"):
            self.assertEqual(kpi(m, name)[2], "pass", name)
        self.assertEqual(m["verdict"]["label"], "PASS")

    def test_a_load_run_never_judges_the_receiver_even_if_limits_are_in_the_file(self):
        doc = real_doc()
        doc["summary"]["thresholds"].update(max_delay_ms=1.0, max_jitter_ms=0.1, max_disconnects=0, min_rssi=-1)
        m = build(doc)
        for name in ("Link delay, 99th percentile", "Link jitter, mean", "Disconnects", "RSSI (offset)"):
            self.assertEqual(kpi(m, name)[2], "info", name)
        self.assertEqual(m["verdict"]["label"], "OK")

    def test_a_load_run_below_its_active_share_is_flagged_not_failed(self):
        doc = real_doc()
        doc["summary"].update({"active_pct": 40.0, "active_pct_sampled": 40.0, "pass": False, "fail_reasons": ["the interference stream was active only 40.0 %"]})
        m = build(doc)
        self.assertEqual((m["verdict"]["level"], m["verdict"]["label"]), ("warn", "FLAGGED"))
        self.assertEqual(kpi(m, "Stream active share")[2], "warn")

    def test_underruns_are_judged_when_the_sound_server_can_count_them(self):
        doc = as_a2dp_test(real_doc(), max_xruns=5)
        doc["summary"].update({"xruns_measured": True, "sound_server": "pipewire", "xruns": 9, "pass": False, "fail_reasons": ["9 audio xruns/underruns (> 5)"]})
        m = build(doc)
        self.assertEqual(kpi(m, "Audio underruns (xruns)"), ("9", "at most 5", "fail"))
        self.assertEqual(m["verdict"]["label"], "FAIL")

    def test_the_old_results_without_xruns_measured_are_read_from_the_sound_server(self):
        doc = as_a2dp_test(real_doc())
        del doc["summary"]["xruns_measured"]
        self.assertEqual(kpi(build(doc), "Audio underruns (xruns)")[2], "nm")             # pulse: not counted
        doc["summary"]["sound_server"] = "pipewire"
        self.assertEqual(kpi(build(doc), "Audio underruns (xruns)")[2], "pass")


class Trust(unittest.TestCase):
    """A result that cannot be trusted is never presented as a pass."""

    def test_a_changed_samples_file_makes_the_result_not_valid(self):
        j, c = real_bytes()
        m = report_a2dp.build(j, c.replace(b"13.626", b"13.627"))
        self.assertEqual((m["verdict"]["level"], m["verdict"]["label"]), ("invalid", "RESULT NOT VALID"))
        self.assertEqual(quality(m)["Samples file checksum"][0], "fail")

    def test_a_missing_samples_file_is_not_checked_rather_than_failed(self):
        self.assertEqual(quality(report_a2dp.build(real_bytes()[0]))["Samples file checksum"][0], "na")

    def test_a_summary_that_disagrees_with_its_own_samples_is_not_valid(self):
        doc = real_doc()
        doc["summary"]["tx_kbps"]["avg"] = 400.0
        m = build(doc)
        self.assertEqual(quality(m)["Summary agrees with the interval samples"][0], "fail")
        self.assertEqual(m["verdict"]["level"], "invalid")

    def test_a_pass_that_violates_its_own_limits_is_not_valid(self):
        doc = as_a2dp_test(real_doc(), max_delay_ms=5.0)
        doc["summary"].update({"pass": True, "fail_reasons": []})
        m = build(doc)
        self.assertEqual(quality(m)["Verdict agrees with the limits"][0], "fail")
        self.assertEqual(m["verdict"]["label"], "RESULT NOT VALID")

    def test_an_untrustworthy_delay_measurement_is_never_a_pass(self):
        doc = as_a2dp_test(real_doc(), max_delay_ms=100.0)
        doc["summary"]["link_delay"].update(valid=False, notes=["3 monitor frames were dropped"])
        doc["summary"].update({"pass": False, "fail_reasons": ["a delay/jitter limit was set but the delay measurement is not trustworthy"]})
        m = build(doc)
        self.assertEqual(kpi(m, "Link delay, 99th percentile")[2], "fail")
        self.assertEqual(quality(m)["Link delay measurement valid"][0], "fail")
        self.assertEqual(m["verdict"]["level"], "invalid")

    def test_an_incomplete_capture_is_not_valid(self):
        doc = real_doc()
        doc["summary"]["acl_integrity"].update(ok=False, truncated=4, notes=["4 truncated monitor frame(s)"])
        m = build(doc)
        self.assertEqual(quality(m)["HCI capture complete"][0], "fail")
        self.assertEqual(m["verdict"]["level"], "invalid")

    def test_another_use_of_the_radio_is_a_warning_with_its_text(self):
        doc = real_doc()
        doc["summary"]["link_delay"]["coexistence"]["warnings"] = ["An LE scan was on for 100 % of the run"]
        st, detail = quality(build(doc))["No other use of the radio"]
        self.assertEqual(st, "warn")
        self.assertIn("LE scan", detail)

    def test_a_short_run_is_flagged(self):
        doc = real_doc()
        doc["summary"]["duration_s"] = 12.0
        self.assertEqual(quality(build(doc))["Run long enough"][0], "warn")

    def test_a_run_stopped_early_is_flagged_when_the_request_was_recorded(self):
        doc = real_doc()
        doc["summary"]["requested_duration_s"] = 60
        self.assertEqual(quality(build(doc))["Run completed as requested"][0], "warn")
        doc["summary"]["requested_duration_s"] = 30
        self.assertEqual(quality(build(doc))["Run completed as requested"][0], "pass")


class Robustness(unittest.TestCase):
    def test_not_a_result_is_a_clean_error(self):
        for raw, msg in ((b"not json", "not valid JSON"), (b"[1, 2]", "not a BluForge result"), (b'{"summary": 3}', "not a BluForge result"),
                         (json.dumps({"summary": {"test": "cycles"}}).encode(), "no report for 'cycles'")):
            with self.assertRaises(report_a2dp.ReportError) as cm:
                bluforge_report.make(raw)
            self.assertIn(msg, str(cm.exception))

    def test_an_unknown_format_is_refused(self):
        with self.assertRaises(report_a2dp.ReportError):
            bluforge_report.make(real_bytes()[0], fmt="docx")

    def test_a_result_from_an_older_version_with_almost_nothing_in_it_still_makes_both_formats(self):
        doc = {"summary": {"test": "a2dp", "addr": "AA:BB:CC:DD:EE:FF", "pass": True, "fail_reasons": []}, "samples": [], "events": []}
        raw = json.dumps(doc).encode()
        html, ct, name = bluforge_report.make(raw, fmt="html")
        pdf, ct2, name2 = bluforge_report.make(raw, fmt="pdf")
        self.assertTrue(html.startswith(b"<!doctype html>") and pdf.startswith(b"%PDF-"))
        self.assertEqual((ct, ct2), ("text/html; charset=utf-8", "application/pdf"))
        self.assertTrue(name.endswith(".html") and name2.endswith(".pdf"))
        self.assertIn(b"not recorded", html)

    def test_fields_of_the_wrong_type_never_raise(self):
        doc = real_doc()
        doc["summary"].update(rssi="x", link_quality=[1], afh=5, stream_control=7, acl_total="y", loopback=3, thresholds=None,
                              codec_detail="x", sink_reported_delay_ms=[1], dut=[], radio="z", media=4)
        doc["samples"] = [{"t": "a", "delay_avg_ms": None}, "junk", {"t": 1}]
        raw = json.dumps(doc).encode()
        for fmt in ("html", "pdf"):
            bluforge_report.make(raw, fmt=fmt)

    def test_charts_skip_intervals_without_audio_packets(self):
        doc = real_doc()
        doc["samples"][2]["delay_n"] = 0
        m = build(doc)
        chart = next(b for s in m["sections"] for b in s["blocks"] if b["type"] == "chart")
        self.assertEqual(len(chart["spec"]["series"][0]["points"]), len(doc["samples"]) - 1)

    def test_a_known_codec_gets_a_reference_and_an_unknown_one_says_there_is_none(self):
        doc = real_doc()
        doc["summary"]["codec"] = "LDAC"
        titles = [s["title"] for s in build(doc)["sections"]]
        self.assertIn("Context: reference", titles)
        doc["summary"]["codec"] = "AAC"
        self.assertTrue(any("same codec" in t for t in [s["title"] for s in build(doc)["sections"]]))


class Rendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = report_a2dp.build(*real_bytes(), source_name=STEM + ".json")
        cls.html = report_render.render_html(cls.m)
        cls.pdf = report_render.render_pdf(cls.m)

    def test_the_html_is_one_self_contained_file(self):
        for bad in ("<script", "<link", "<img", "<iframe", "http://", "https://", "src=", "@import", "url("):
            self.assertNotIn(bad, self.html.replace("http://www.w3.org/2000/svg", ""), bad)
        self.assertIn("<svg", self.html)

    def test_the_html_tags_are_balanced(self):
        void = {"meta", "col", "br", "hr", "input", "img", "link"}

        class P(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack, self.errors = [], []

            def handle_starttag(self, tag, attrs):
                if tag not in void:
                    self.stack.append(tag)

            def handle_endtag(self, tag):
                if tag in void:
                    return
                if not self.stack or self.stack[-1] != tag:
                    self.errors.append((tag, list(self.stack[-3:])))
                else:
                    self.stack.pop()
        p = P()
        p.feed(self.html)
        self.assertEqual((p.errors, p.stack), ([], []))

    def test_everything_from_the_file_is_escaped(self):
        doc = real_doc()
        evil = '<script>alert("x")</script><img src=x onerror=alert(1)>'
        doc["summary"]["dut"] = {"name": evil, "class": "0x1", "profiles": [evil]}
        doc["summary"]["host"] = evil
        doc["summary"]["fail_reasons"] = [evil]
        doc["summary"]["pass"] = False
        doc["events"].append({"t": 9, "event": evil, "x": evil})
        html = report_render.render_html(build(doc))
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;", html)

    def test_the_pdf_text_has_the_verdict_and_the_numbers(self):
        text = b"\n".join(zlib.decompress(m) for m in re.findall(rb"stream\n(.*?)\nendstream", self.pdf, re.S))
        for needle in (b"(OK)", b"Link delay, 99th percentile", b"NOT MEASURED", b"Page 1 of"):
            self.assertIn(needle, text)

    def test_the_pdf_has_the_expected_pages_and_metadata(self):
        self.assertRegex(self.pdf.decode("latin-1"), r"/Count [3-9]")
        self.assertIn(b"/Producer (BluForge pdf_writer)", self.pdf)

    def test_a_status_chip_never_overflows_its_cell(self):
        d = pdf_writer.Pdf("T")
        d.table([("A", 1, "l"), ("S", 1.0, "c")], [["x", {"text": "NOT MEASURED", "status": "nm"}]])
        text = zlib.decompress(re.findall(rb"stream\n(.*?)\nendstream", d.save(), re.S)[0]).decode("latin-1")
        size = float(re.search(r"/F2 ([\d.]+) Tf [\d. ]+ rg [\d. ]+ Td \(NOT MEASURED\)", text).group(1))
        self.assertLess(pdf_writer.text_width("NOT MEASURED", size, True) + 8, d.width / 2)


# ---------------------------------------------------------------------------------------------------- the download route
class ReportRoute(unittest.TestCase):
    NAME = "20261125-160349_load_5C3589B45593"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        j, c = real_bytes()
        for ext, data in (("json", j), ("csv", c)):
            with open(os.path.join(cls.tmp, "%s.%s" % (cls.NAME, ext)), "wb") as f:
                f.write(data)
        with open(os.path.join(cls.tmp, "20261125-170000_cycle_AABBCCDDEEFF.json"), "w") as f:
            json.dump({"summary": {"test": "probe", "pass": True}}, f)
        with open(os.path.join(cls.tmp, "20261125-170100_load_AABBCCDDEEFF.json"), "w") as f:
            f.write("{ broken")
        cls.patch = mock.patch.object(server, "RESULTS_DIR", cls.tmp)
        cls.patch.start()
        cls.s = LiveServer()

    @classmethod
    def tearDownClass(cls):
        cls.s.close()
        cls.patch.stop()

    def get(self, path, **kw):
        return self.s.req("GET", "/api/classic/report/" + path, **kw)

    def test_html_opens_in_the_browser_and_pdf_downloads(self):
        st, hdr, body = self.get(self.NAME + ".html")
        self.assertEqual((st, hdr["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertTrue(hdr["Content-Disposition"].startswith("inline;"))
        self.assertIn("default-src 'none'", hdr["Content-Security-Policy"])
        self.assertEqual(hdr["X-Content-Type-Options"], "nosniff")
        self.assertIn(b"A2DP interference-stream report", body)
        st, hdr, body = self.get(self.NAME + ".pdf")
        self.assertEqual((st, hdr["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(hdr["Content-Disposition"].startswith("attachment;") and hdr["Content-Disposition"].endswith('.pdf"'))
        self.assertTrue(body.startswith(b"%PDF-1.4"))

    def test_html_can_be_downloaded_instead_of_viewed(self):
        st, hdr, _ = self.get(self.NAME + ".html?download=1")
        self.assertEqual(st, 200)
        self.assertTrue(hdr["Content-Disposition"].startswith("attachment;"))

    def test_the_report_names_the_files_it_was_built_from_and_checks_the_samples(self):
        body = self.get(self.NAME + ".html")[2].decode()
        self.assertIn(self.NAME + ".json", body)
        self.assertIn("matches the one stored in the result", body)

    def test_a_missing_samples_file_still_gives_a_report(self):
        os.rename(os.path.join(self.tmp, self.NAME + ".csv"), os.path.join(self.tmp, self.NAME + ".csv.off"))
        try:
            st, _h, body = self.get(self.NAME + ".html")
            self.assertEqual(st, 200)
            self.assertIn(b"was not supplied", body)
        finally:
            os.rename(os.path.join(self.tmp, self.NAME + ".csv.off"), os.path.join(self.tmp, self.NAME + ".csv"))

    def test_unknown_and_unsafe_names_are_not_found(self):
        for name in ("nope.html", self.NAME + ".txt", self.NAME + ".json", "..%2F..%2Fetc%2Fpasswd.pdf", "a%20b.pdf", ".pdf", "999__x.pdf",
                     "20261125-999999_load_AABBCCDDEEFF.pdf"):
            self.assertEqual(self.get(name)[0], 404, name)

    def test_results_without_a_report_or_broken_files_are_refused_cleanly(self):
        st, _h, body = self.get("20261125-170000_cycle_AABBCCDDEEFF.pdf")
        self.assertEqual(st, 422)
        self.assertIn("no report for 'probe'", json.loads(body)["error"])
        self.assertEqual(self.get("20261125-170100_load_AABBCCDDEEFF.html")[0], 422)

    def test_a_resources_result_is_fetched_through_the_cluster_and_the_report_is_built_here(self):
        j, c = real_bytes()
        asked = []

        class FakeCluster:
            def fetch_result(self, name):
                asked.append(name)
                m = re.match(r"^(\d+)__(.+)$", name)
                if not m:
                    return None                                   # not a resource's file: the manager looks in its own folder
                if m.group(1) == "300":
                    return 502, {}, b'{"error": "resource 1.3 did not answer"}'
                return (200, {}, {"res_run.json": j, "res_run.csv": c}.get(m.group(2), b"")) if m.group(2).startswith("res_run") else (404, {}, b"{}")
        with mock.patch.object(server, "CLUSTER", FakeCluster()):
            st, hdr, body = self.get("100__res_run.pdf")
            self.assertEqual((st, hdr["Content-Type"]), (200, "application/pdf"))
            self.assertEqual(asked[:2], ["100__res_run.json", "100__res_run.csv"])             # the result and its samples file
            self.assertEqual(self.get("100__res_run.html")[0], 200)
            self.assertEqual(self.get("100__missing.pdf")[0], 404)
            self.assertEqual(self.get("300__res_run.pdf")[0], 502)                              # that resource is down: said so, not "no such result"
            self.assertEqual(self.get(self.NAME + ".pdf")[0], 200)                              # the manager's own result is still served

    def test_a_cross_site_page_cannot_pull_a_report_but_a_navigation_can(self):
        self.assertEqual(self.get(self.NAME + ".pdf", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"})[0], 403)
        self.assertEqual(self.get(self.NAME + ".pdf", headers={"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate"})[0], 200)


if __name__ == "__main__":
    unittest.main()
