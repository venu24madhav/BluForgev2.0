#!/usr/bin/env python3
"""Entry point of the downloadable test reports (HTML and PDF).

    body, content_type, file_name = make(json_bytes, csv_bytes, "pdf")

`json_bytes` is a saved result file exactly as the test wrote it (logs/classic/*.json), `csv_bytes` its samples file (optional;
when given, its checksum is compared with the one stored in the result). Today the A2DP stream test and series, the realistic
interference stream, the HFP call test, the two AVRCP tests and the connection reliability test have a report; other test types raise ReportError with that message. To add
one: write report_<name>.py with a build() that returns the same kind of model as report_a2dp.py,
and name it in BUILDERS.

Standard library only: the PDF is written by pdf_writer.py, the HTML is one self-contained file.
"""
import json

import report_a2dp
import report_a2dp_combined
import report_a2dp_customer
import report_a2dp_series
import report_cycle_customer
import report_profiles
import report_render
from report_a2dp import ReportError

BUILDERS = {"a2dp": report_a2dp.build, "load": report_a2dp.build, "a2dp_series": report_a2dp_series.build,
            "hfp": report_profiles.build_hfp, "avrcp-volume": report_profiles.build_avrcp_volume,
            "avrcp-watch": report_profiles.build_avrcp_watch}
FORMATS = {"html": "text/html; charset=utf-8", "pdf": "application/pdf"}


def test_kind(json_bytes):
    """The `test` field of a result file, or None when it is not a BluForge result."""
    try:
        return (json.loads(json_bytes).get("summary") or {}).get("test")
    except (ValueError, AttributeError, TypeError):
        return None


def make(json_bytes, csv_bytes=None, fmt="html", now=None, source_name=None, checks=None, trace=None):
    """(body bytes, Content-Type, suggested file name) for a result file. Raises ReportError when no report can be made.
    A2DP runs give the customer report (report_a2dp_customer.py). checks: the report.json (dict) of the profile checks of the same
    device; trace: path of their packet capture, used when the runs hold no packet counts of their own."""
    if fmt not in FORMATS:
        raise ReportError("unknown report format %r (use html or pdf)" % (fmt,))
    kind = test_kind(json_bytes)
    build = BUILDERS.get(kind)
    if build is None:
        build = report_a2dp.build                    # it raises the precise reason (not JSON, not a result, no report for this test yet)
    if kind in ("a2dp_series", "a2dp"):
        try:
            series = report_a2dp_customer.as_series(json_bytes, csv_bytes) if kind == "a2dp" else json_bytes
            return _customer(series, checks, trace, fmt, now)
        except report_a2dp_customer.NoRuns:          # no run gave data: there are no KPIs to show, only what went wrong
            if not (checks or {}).get("procedures"):
                return _drawn(report_a2dp_customer.build_failed(series), fmt, now)
    if kind == "cycle":
        return _drawn(report_cycle_customer.build(json_bytes), fmt, now)
    if kind == "a2dp_series":
        model = report_a2dp_combined.build(json_bytes, checks, now=now, source_name=source_name)
    else:
        model = build(json_bytes, csv_bytes, now=now, source_name=source_name)
    return _render(model, fmt, now), FORMATS[fmt], "%s.%s" % (model["filename"], fmt)


def _customer(series, checks, trace, fmt, now):
    return _drawn(report_a2dp_customer.build(series, checks or {}, trace), fmt, now)


def _drawn(model, fmt, now):
    body = report_a2dp_customer.render_html(model).encode("utf-8") if fmt == "html" else report_a2dp_customer.render_pdf(model, now=now)[0]
    return body, FORMATS[fmt], "%s.%s" % (model["filename"], fmt)


def make_a2dp_checks(checks, series=None, fmt="html", now=None, source_name=None, trace=None):
    """The same A2DP report, asked for from the side of the profile checks; series = the bytes of the streaming runs, or None (then
    the report of the checks alone)."""
    if series:
        try:
            return _customer(series, checks, trace, fmt, now)
        except report_a2dp_customer.NoRuns:
            pass
    model = report_a2dp_combined.build(series, checks, now=now, source_name=source_name)
    return _render(model, fmt, now), FORMATS[fmt], "%s.%s" % (model["filename"], fmt)


def _render(model, fmt, now):
    if fmt == "html":
        return report_render.render_html(model).encode("utf-8")
    return report_render.render_pdf(model, now=now)


def make_compare(json_a, json_b, fmt="html", now=None, names=(None, None)):
    """(body, Content-Type, file name) of the before/after comparison of two A2DP test series."""
    if fmt not in FORMATS:
        raise ReportError("unknown report format %r (use html or pdf)" % (fmt,))
    model = report_a2dp_series.build_compare(json_a, json_b, now=now, names=names)
    return _render(model, fmt, now), FORMATS[fmt], "%s.%s" % (model["filename"], fmt)
