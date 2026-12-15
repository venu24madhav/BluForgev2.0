#!/usr/bin/env python3
"""
conf_report.py - write a conformance run's report: JSON (complete), CSV (one row per SIG test case), a self-contained
HTML page, and a short summary in logs/classic so the run shows up in the GUI's results list like every other test.

Layout of one run (folder name = start time + DUT address):
    logs/conformance/<stamp>_<ADDR>/report.json      everything, machine-readable
    logs/conformance/<stamp>_<ADDR>/report.html      the page a customer reads / prints / shares
    logs/conformance/<stamp>_<ADDR>/testcases.csv    per SIG test-case verdicts
    logs/conformance/<stamp>_<ADDR>/trace.btsnoop    HCI evidence (opens in Wireshark or `btmon -r`)
    logs/classic/<stamp>_conformance_<ADDR>.json      summary for the results list
Every file is written crash-safely (durable.atomic_write_bytes).
"""
import csv
import datetime
import html
import io
import json
import os
import socket

import conf_catalog as cat
import conf_runner as cr
import durable
from version import __version__, RESULT_SCHEMA

VERDICT_ORDER = [cr.FAIL, cr.ERROR, cr.INCONC, cr.PASS, cr.NA, cr.NOT_RUN]
COLORS = {cr.PASS: "#1b7f3b", cr.FAIL: "#b3261e", cr.INCONC: "#a15c00", cr.ERROR: "#6b2fa3", cr.NA: "#5f6368",
          cr.NOT_RUN: "#80868b"}


def _a2dp_dut_rows(prof):
    return [("Address", prof["addr"]), ("Name", prof.get("name")), ("A2DP Sink record", prof.get("a2dp_sink")),
            ("A2DP version", prof.get("a2dp_version")), ("AVDTP version", prof.get("avdtp_version")),
            ("Codecs offered", ", ".join(prof.get("codecs") or []) or None),
            ("SBC capabilities", _sbc_text(prof.get("sbc_caps"))),
            ("Delay reporting", prof.get("delay_reporting"))]


def _avrcp_dut_rows(prof):
    def cats(c):
        return ", ".join("category %d" % x for x in c) if c else None

    def feat(v):
        return None if v is None else "0x%04X" % v
    return [("Address", prof["addr"]), ("Name", prof.get("name")),
            ("AVRCP Target (TG) record", prof.get("tg_record")), ("TG version", prof.get("tg_version")),
            ("TG supported features", feat(prof.get("tg_features"))), ("TG categories", cats(prof.get("tg_categories"))),
            ("AVRCP Controller (CT) record", prof.get("ct_record")), ("CT version", prof.get("ct_version")),
            ("CT supported features", feat(prof.get("ct_features"))), ("CT categories", cats(prof.get("ct_categories"))),
            ("AVCTP version", prof.get("avctp_version")), ("Browsing", prof.get("browsing")),
            ("Events the TG supports", ", ".join(prof.get("events_supported") or []) or None)]


def _hfp_dut_rows(prof):
    return [("Address", prof["addr"]), ("Name", prof.get("name")), ("Hands-Free record", prof.get("hf_record")),
            ("HFP version", prof.get("version")), ("RFCOMM channel", prof.get("channel")),
            ("SDP supported features", ", ".join(prof.get("sdp_feature_names") or []) or None),
            ("AT+BRSF features", ", ".join(prof.get("hf_brsf_names") or []) or None),
            ("Codecs (AT+BAC)", ", ".join(prof.get("codecs") or []) or None),
            ("HF indicators (AT+BIND)", ", ".join(prof.get("hf_indicators") or []) or None)]


def suite(name):
    """What differs between the A2DP Sink and the AVRCP runs: catalogue, order, wording, file names."""
    if name == "hfp":
        import hfp_conf as m
        return {"name": "hfp", "test": "hfp-conformance", "catalog": m, "order": m.ORDER,
                "title": "HFP profile validation report", "folder_suffix": "_hfp", "summary_tag": "hfpconf",
                "dut_rows": _hfp_dut_rows, "tcrl": "Traditional.TCRL.p50 (package 105p1)"}
    if name == "avrcp":
        import avrcp_conf as m
        return {"name": "avrcp", "test": "avrcp-conformance", "catalog": m, "order": m.ORDER,
                "title": "AVRCP profile validation report", "folder_suffix": "_avrcp", "summary_tag": "avrcpconf",
                "dut_rows": _avrcp_dut_rows, "tcrl": "Traditional.TCRL.p50 (package 105p1)"}
    return {"name": "a2dp", "test": "conformance", "catalog": cat, "order": cr.ORDER,
            "title": "A2DP Sink / AVDTP conformance report", "folder_suffix": "", "summary_tag": "conformance",
            "dut_rows": _a2dp_dut_rows, "tcrl": "package 105p1 (Nov 2026)"}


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


def _badge(v):
    return '<span class="v" style="background:%s">%s</span>' % (COLORS.get(v, "#555"), html.escape(v))


def html_bytes(report):
    e = html.escape
    S = suite(report.get("suite", "a2dp"))
    run, prof = report["run"], report["dut_profile"]
    rows = []
    for k in VERDICT_ORDER:
        n = report["counts"]["testcases"].get(k, 0)
        if n:
            rows.append("<td>%s</td><td class='n'>%d</td>" % (_badge(k), n))
    counts = "<table class='counts'><tr>%s</tr></table>" % "".join(rows)
    dut_rows = S["dut_rows"](prof) + \
               [("Declared: " + k.replace("_", " "), v) for k, v in (prof.get("declared") or {}).items()]
    dut = "".join("<tr><th>%s</th><td>%s</td></tr>" % (e(k), e("unknown" if v is None else str(v)))
                  for k, v in dut_rows)
    procs = []
    for p in report["procedures"]:
        checks = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            {True: "&#10004;", False: "&#10008;", None: "?"}[c["ok"]], e(c["name"]), e(c.get("detail") or ""))
            for c in p.get("checks", []))
        notes = "".join("<li>%s</li>" % e(n) for n in p.get("notes", []))
        procs.append("<section class='proc'><h3>%s %s</h3><p class='sum'>%s</p>%s%s%s</section>" % (
            _badge(p["verdict"]), e(p.get("title") or p["procedure"]),
            e(S["catalog"].PROCEDURES[p["procedure"]]["summary"]
              + (" (%s)" % S["catalog"].PROCEDURES[p["procedure"]]["spec"] if S["catalog"].PROCEDURES[p["procedure"]].get("spec") else "")),
            "<p class='reason'>%s</p>" % e(p["reason"]) if p.get("reason") else "",
            "<table class='checks'><tr><th></th><th>Check</th><th>Detail</th></tr>%s</table>" % checks if checks else "",
            "<ul class='notes'>%s</ul>" % notes if notes else ""))
    tcs = "".join("<tr><td class='id'>%s%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        e(r["id"]), "<div class='title'>%s</div>" % e(r["ts_title"]) if r.get("ts_title") else "",
        _badge(r["verdict"]) + (" <small>partial</small>" if r.get("partial") else ""), e(r["mapping"]),
        e(r.get("coverage", "")) + ("<div class='title'>%s</div>" % e(r["note"]) if r.get("note") and r.get("coverage") == "partial" else ""),
        e(r["automation"].replace("_", " ")), e(r.get("basis", ""))) for r in report["testcases"])
    prompts = "".join("<li>%s &rarr; <b>%s</b></li>" % (e(p["text"]), e(str(p["answer"]))) for p in report["prompts"])
    tr = run.get("trace") or {}
    ev = "<p>HCI trace: %s</p>" % (e(tr.get("file") or "not recorded") + (" &mdash; %s" % e("; ".join(tr["notes"]))
                                                                        if tr.get("notes") else ""))
    ts = run.get("ts_documents") or []
    tsl = ", ".join("%s %s" % (d.get("revision") or d.get("file"), d.get("date") or "") for d in ts) or \
        "none imported (titles not shown; see conf_ts_import.py)"
    page = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BluForge %(title)s - %(addr)s</title>
<style>
body{font:14px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#202124;margin:0;background:#f6f7f9}
header{background:#0b3c5d;color:#fff;padding:18px 28px}header h1{margin:0;font-size:20px}header p{margin:4px 0 0;opacity:.85}
main{max-width:1150px;margin:0 auto;padding:20px 28px}
h2{font-size:17px;margin:26px 0 10px;border-bottom:1px solid #dadce0;padding-bottom:4px}
h3{font-size:15px;margin:0 0 6px}
table{border-collapse:collapse;width:100%%;background:#fff}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #eceff1;vertical-align:top}
th{font-weight:600;color:#3c4043}table.dut th{width:220px}
table.counts{width:auto}table.counts td{border:none;padding:4px 6px}.n{font-weight:600;padding-right:18px!important}
.v{color:#fff;border-radius:3px;padding:1px 6px;font-size:11px;font-weight:700;letter-spacing:.3px;white-space:nowrap}
.proc{background:#fff;border:1px solid #e0e3e7;border-radius:6px;padding:12px 14px;margin:10px 0}
.sum{color:#5f6368;margin:0 0 8px}.reason{color:#a15c00;margin:4px 0}.notes{color:#5f6368;margin:6px 0 0 18px;padding:0}
td.id{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;white-space:nowrap}.title{font-family:inherit;color:#5f6368;font-size:12px;white-space:normal}
.disc{background:#fff8e1;border:1px solid #f1d38a;border-radius:6px;padding:10px 14px;color:#5d4200}
footer{color:#80868b;font-size:12px;padding:20px 28px;text-align:center}
@media print{body{background:#fff}header{background:#fff;color:#000}.proc{break-inside:avoid}}
</style></head><body>
<header><h1>BluForge &mdash; %(title)s</h1>
<p>DUT %(addr)s %(name)s &middot; radio hci%(hci)s on %(host)s &middot; %(started)s &rarr; %(finished)s</p></header>
<main>
<p class="disc">%(disclaimer)s</p>
<h2>Summary (SIG test cases)</h2>%(counts)s
<p>Catalogue %(catv)s &middot; BluForge %(ver)s &middot; test suites: %(tsl)s</p>
<h2>Device under test (DUT profile)</h2><table class="dut">%(dut)s</table>
<h2>Procedures</h2>%(procs)s
<h2>SIG test cases</h2>
<p>Verdicts come from the BluForge procedures linked to each ID. <b>Mapping</b> &mdash; <i>exact</i>: the test's own procedure
was read in the test suite; <i>derived</i>: its title and role were checked against the signal the procedure exercises;
<i>group</i>: only the test group was matched. <b>Coverage</b> &mdash; <i>full</i>: BluForge performs the test and judges its
outcome; <i>partial</i>: only part of it (see the note), so a PASS is not a PASS of the whole test case; <i>none</i>: not covered.
A &ldquo;partial&rdquo; mark beside a verdict means some linked procedures did not run. Test case list: Bluetooth SIG TCRL
%(tcrl)s.</p>
<table><tr><th>Test case</th><th>Verdict</th><th>Mapping</th><th>Coverage</th><th>Automation</th><th>Basis</th></tr>%(tcs)s</table>
<h2>Operator prompts</h2><ul>%(prompts)s</ul>
<h2>Evidence</h2>%(ev)s
</main><footer>Generated by BluForge %(ver)s &middot; report schema %(schema)s</footer></body></html>""" % {
        "title": e(S["title"]), "tcrl": e(S["tcrl"]),
        "addr": e(prof["addr"]), "name": e("(%s)" % prof["name"]) if prof.get("name") else "", "hci": run.get("hci"),
        "host": e(str(run.get("host"))), "started": e(str(run.get("started"))), "finished": e(str(run.get("finished"))),
        "disclaimer": e(report["disclaimer"]), "counts": counts, "catv": e(report["tool"]["catalog_version"]),
        "ver": e(report["tool"]["version"]), "tsl": e(tsl), "dut": dut, "procs": "".join(procs), "tcs": tcs,
        "prompts": prompts or "<li>none</li>", "ev": ev, "schema": e(str(report["schema"]))}
    return page.encode("utf-8")


def _sbc_text(c):
    if not c:
        return None
    return "%s Hz; %s; blocks %s; subbands %s; %s; bitpool %d-%d" % (
        "/".join(str(x) for x in c["freq"]), "/".join(c["mode"]), "/".join(str(x) for x in c["blocks"]),
        "/".join(str(x) for x in c["subbands"]), "/".join(c["allocation"]), c["bitpool_min"], c["bitpool_max"])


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
    if S["name"] in ("avrcp", "hfp"):
        # customer report in the Candela style (plain words, one results table, spec section per check), HTML and PDF
        import report_render
        if S["name"] == "hfp":
            import report_hfp_conf as rmod
        else:
            import report_avrcp_conf as rmod
        model = rmod.build(report)
        durable.atomic_write_bytes(os.path.join(folder, "report.html"), report_render.render_html(model).encode("utf-8"))
        try:
            durable.atomic_write_bytes(os.path.join(folder, "report.pdf"), report_render.render_pdf(model))
        except Exception as e:                     # the HTML report stands on its own; a PDF problem must not lose the run
            run.setdefault("notes", []).append("PDF report not written: %s" % e)
    else:
        durable.atomic_write_bytes(os.path.join(folder, "report.html"), html_bytes(report))
    durable.atomic_write_bytes(os.path.join(folder, "report.json"), json.dumps(report, indent=1, default=str).encode())
    tcc = report["counts"]["testcases"]
    fails = [r["id"] for r in report["testcases"] if r["verdict"] == cr.FAIL]
    errs = [p["procedure"] for p in report["procedures"] if p["verdict"] == cr.ERROR]
    summary = {"test": S["test"], "addr": report["dut_profile"]["addr"], "hci": run.get("hci"),
               "duration_s": run.get("duration_s"), "pass": not fails and not errs,
               "fail_reasons": (["FAIL: %s" % ", ".join(fails[:8]) + (" ..." if len(fails) > 8 else "")] if fails else [])
               + (["tester ERROR in: %s" % ", ".join(errs)] if errs else []),
               "verdicts": tcc, "procedure_verdicts": report["counts"]["procedures"],
               "report": os.path.relpath(os.path.join(folder, "report.html"), logs_dir),
               "schema": RESULT_SCHEMA, "tool_version": __version__, "host": socket.gethostname()}
    cdir = os.path.join(logs_dir, "classic")
    os.makedirs(cdir, exist_ok=True)
    doc = {"schema": RESULT_SCHEMA, "tool": {"name": "BluForge", "version": __version__}, "summary": summary,
           "events": [], "samples": []}
    durable.atomic_write_bytes(os.path.join(cdir, "%s_%s_%s.json" % (stamp, S["summary_tag"], addr)),
                               json.dumps(doc, indent=1, default=str).encode())
    return folder, summary
