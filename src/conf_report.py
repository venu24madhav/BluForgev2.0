#!/usr/bin/env python3
"""
conf_report.py - write a conformance run's report: JSON (complete), CSV (one row per SIG test case), a self-contained
HTML page, and a short summary in logs/classic so the run shows up in the GUI's results list like every other test.

Layout of one run (folder name = start time + DUT address):
    logs/conformance/<stamp>_<ADDR>/report.json      everything, machine-readable
    logs/conformance/<stamp>_<ADDR>/report.html      the page a customer reads / prints / shares
    logs/conformance/<stamp>_<ADDR>/report.pdf       the same report as a PDF
    logs/conformance/<stamp>_<ADDR>/testcases.csv    per SIG test-case verdicts
    logs/conformance/<stamp>_<ADDR>/trace.btsnoop    HCI evidence (opens in Wireshark or `btmon -r`)
    logs/classic/<stamp>_conformance_<ADDR>.json      summary for the results list
Every file is written crash-safely (durable.atomic_write_bytes).
"""
import csv
import datetime
import io
import json
import os
import socket

import conf_catalog as cat
import conf_runner as cr
import durable
from version import __version__, RESULT_SCHEMA


def suite(name):
    """What differs between the A2DP Sink and the AVRCP runs: catalogue, order, file names."""
    if name == "hfp":
        import hfp_conf as m
        return {"name": "hfp", "test": "hfp-conformance", "catalog": m, "order": m.ORDER,
                "folder_suffix": "_hfp", "summary_tag": "hfpconf"}
    if name == "avrcp":
        import avrcp_conf as m
        return {"name": "avrcp", "test": "avrcp-conformance", "catalog": m, "order": m.ORDER,
                "folder_suffix": "_avrcp", "summary_tag": "avrcpconf"}
    return {"name": "a2dp", "test": "conformance", "catalog": cat, "order": cr.ORDER,
            "folder_suffix": "", "summary_tag": "conformance"}


def build(result, meta, suite_name="a2dp"):
    """result: conf_runner.run() (or avrcp_conf.run()) output. meta: addr, hci, started, finished, trace{...}, ..."""
    S = suite(suite_name)
    tc = result["testcases"]
    procs = [result["procedures"][p] for p in S["order"]]
    return {
        "schema": RESULT_SCHEMA, "kind": "conformance", "suite": S["name"],
        "tool": {"name": "BluForge", "version": __version__, "catalog_version": S["catalog"].CATALOG_VERSION},
        "disclaimer": S["catalog"].DISCLAIMER,
        "run": meta,
        "dut_profile": result["profile"],
        "counts": {"testcases": cr.counts(tc), "procedures": cr.counts(procs)},
        "procedures": procs,
        "testcases": tc,
        "prompts": result["prompts"],
        "test_suites": S["catalog"].TEST_SUITES,
        **({"kpis": result["kpis"]} if "kpis" in result else {}),
    }


def csv_bytes(report):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["test_case", "official_title", "group", "kind", "mapping", "coverage", "automation", "verdict", "partial", "basis"])
    for r in report["testcases"]:
        title = r.get("ts_title") or ""
        w.writerow([r["id"], title, r["group"], r["kind"], r["mapping"], r.get("coverage", ""), r["automation"], r["verdict"],
                    "yes" if r.get("partial") else "", r.get("basis", "")])
    return buf.getvalue().encode("utf-8")


def customer_report(report, trace_path, fmt="html"):
    """(bytes, file name) of the KPI report of an AVRCP or HFP run, or None when its capture has nothing to report on (the profile
    is missing, or no connection was made): the profile report is used then."""
    import report_a2dp_customer
    import report_avrcp_customer
    import report_hfp_customer
    mod = {"avrcp": report_avrcp_customer, "hfp": report_hfp_customer}.get(report.get("suite"))
    if mod is None or not trace_path or not os.path.isfile(trace_path):
        return None
    try:
        m = mod.build(report, trace_path)
    except mod.NoData:
        return None
    body = report_a2dp_customer.render_html(m).encode("utf-8") if fmt == "html" else report_a2dp_customer.render_pdf(m)[0]
    return body, "%s.%s" % (m["filename"], fmt)


def save(report, logs_dir, recorder=None):
    """Write all files; returns the run folder. Never raises on a write problem of the trace (it is noted instead)."""
    run = report["run"]
    S = suite(report.get("suite", "a2dp"))
    stamp = run.get("stamp") or datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    addr = report["dut_profile"]["addr"].replace(":", "")
    folder = os.path.join(logs_dir, "conformance", "%s_%s%s" % (stamp, addr, S["folder_suffix"]))
    os.makedirs(folder, exist_ok=True)
    durable.sweep_temp_files(folder)
    if recorder is not None:
        try:
            recorder.save(os.path.join(folder, "trace.btsnoop"))
            run.setdefault("trace", {})["file"] = "trace.btsnoop"
        except OSError as e:
            run.setdefault("trace", {}).setdefault("notes", []).append("trace not saved: %s" % e)
    run["folder"] = folder
    durable.atomic_write_bytes(os.path.join(folder, "testcases.csv"), csv_bytes(report))
    # the customer report, all profiles in the style of the A2DP performance report (HTML and PDF)
    import report_render
    if S["name"] == "hfp":
        import report_hfp_conf as rmod
    elif S["name"] == "avrcp":
        import report_avrcp_conf as rmod
    else:
        import report_a2dp_combined as rmod
    trace, pdf = os.path.join(folder, "trace.btsnoop") if (run.get("trace") or {}).get("file") else None, True

    def page(fmt):
        try:
            got = customer_report(report, trace, fmt)
        except Exception as e:                     # a problem in the KPI report must not lose the run
            got = None
            run.setdefault("notes", []).append("KPI report not written: %s: %s" % (type(e).__name__, e))
        if got:
            return got[0]
        model = rmod.build(None, report) if S["name"] == "a2dp" else rmod.build(report)
        return report_render.render_html(model).encode("utf-8") if fmt == "html" else report_render.render_pdf(model)
    durable.atomic_write_bytes(os.path.join(folder, "report.html"), page("html"))
    try:
        durable.atomic_write_bytes(os.path.join(folder, "report.pdf"), page("pdf"))
    except Exception as e:                         # the HTML report stands on its own; a PDF problem must not lose the run
        pdf = False
        run.setdefault("notes", []).append("PDF report not written: %s" % e)
    durable.atomic_write_bytes(os.path.join(folder, "report.json"), json.dumps(report, indent=1, default=str).encode())
    tcc = report["counts"]["testcases"]
    fails = [r["id"] for r in report["testcases"] if r["verdict"] == cr.FAIL]
    errs = [p["procedure"] for p in report["procedures"] if p["verdict"] == cr.ERROR]
    covered = {}                                                 # the same counts, only for test cases BluForge can run
    for r in report["testcases"]:
        if (r.get("coverage") or "none") != "none":
            covered[r["verdict"]] = covered.get(r["verdict"], 0) + 1
    summary = {"test": S["test"], "addr": report["dut_profile"]["addr"], "hci": run.get("hci"),
               "duration_s": run.get("duration_s"), "pass": not fails and not errs,
               "fail_reasons": (["FAIL: %s" % ", ".join(fails[:8]) + (" ..." if len(fails) > 8 else "")] if fails else [])
               + (["tester ERROR in: %s" % ", ".join(errs)] if errs else []),
               "verdicts": tcc, "covered_verdicts": covered, "procedure_verdicts": report["counts"]["procedures"],
               "report": os.path.relpath(os.path.join(folder, "report.html"), logs_dir), "pdf": pdf,
               "schema": RESULT_SCHEMA, "tool_version": __version__, "host": socket.gethostname()}
    cdir = os.path.join(logs_dir, "classic")
    os.makedirs(cdir, exist_ok=True)
    doc = {"schema": RESULT_SCHEMA, "tool": {"name": "BluForge", "version": __version__}, "summary": summary,
           "events": [], "samples": []}
    durable.atomic_write_bytes(os.path.join(cdir, "%s_%s_%s.json" % (stamp, S["summary_tag"], addr)),
                               json.dumps(doc, indent=1, default=str).encode())
    return folder, summary
