#!/usr/bin/env python3
"""The Candela look for every BluForge report: a hero with the logo, four headline cards, key findings, bar and line charts, and
collapsible sections (the style of the Network in a Box roaming report). Draws the same report MODEL as report_render.py (see
report_a2dp.py), plus three optional keys that a report may add:

  model["cards"]     [{"kicker", "metric", "support", "level"}]   up to four headline numbers
  model["findings"]  [str | (bold lead, text)]                    the few sentences a customer reads first
  block type "bars"  a grouped horizontal bar chart (see _bars)

Self-contained and script-free: the sections are <details> elements, the logo and every chart are inline SVG, nothing is loaded from
anywhere. Everything that came from a result file (a Bluetooth device chooses its own name) is escaped.
"""
import html
import re

import pdf_writer

HEX64 = re.compile(r"^[0-9a-f]{64}$")
# palette of the roaming report: navy, blue, light blue, green, amber, rose
INK, MUTED, NAVY, BLUE, LIGHT, GREEN, AMBER, ROSE = "#10223f", "#526782", "#15345f", "#4b78c7", "#7aa6e8", "#1f8f73", "#d98a00", "#d45f7b"
RUN_COLORS = [NAVY, LIGHT, AMBER, GREEN, ROSE, "#6f42c1", "#0e7490", "#8c959f"]
CHIP = {"pass": "good", "fail": "bad", "invalid": "bad", "warn": "warn", "info": "neutral", "nm": "neutral", "na": "neutral"}

# the "Candela Technologies" word mark of the roaming report, drawn inline (no image file, so the page stays one file)
LOGO = ('<svg class="brand-logo" viewBox="0 0 144 73" role="img" aria-label="Candela Technologies" xmlns="http://www.w3.org/2000/svg">'
        '<text x="10" y="40" font-family="Arial,sans-serif" font-weight="bold" font-size="26" fill="#006330">Candela</text>'
        '<text x="10" y="55" font-family="Arial,sans-serif" font-size="9" letter-spacing="2" fill="#006330">TECHNOLOGIES</text></svg>')

CSS = """
@page{size:A4 landscape;margin:10mm}
:root{--ink:#10223f;--muted:#526782;--line:rgba(22,52,95,.18);--navy:#15345f;--blue:#4b78c7;--green:#1f8f73;--red:#d45f7b;
--paper:#fff;--strong:#f7fbff}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);font-family:"Aptos","Segoe UI Variable","Segoe UI",sans-serif;
background:radial-gradient(circle at top left,rgba(75,120,199,.10),transparent 28%),radial-gradient(circle at top right,rgba(35,82,152,.10),transparent 32%),#fff}
.shell{max-width:1240px;margin:0 auto;padding:28px 18px 56px}
.hero{border-radius:18px;padding:26px 30px;background:#fff;border:1px solid var(--line);box-shadow:0 12px 34px rgba(17,26,31,.08)}
.hero-top{display:flex;justify-content:space-between;align-items:center;gap:24px}
h1{margin:0;font-family:Georgia,"Times New Roman",serif;font-size:clamp(1.9rem,4vw,3.1rem);line-height:1.08;letter-spacing:0}
.sub{font-size:16px;color:var(--muted);margin-top:6px}
.brand-logo{width:200px;height:auto;flex:none}
.facts{display:flex;flex-wrap:wrap;gap:6px 24px;margin-top:14px;font-size:13px;color:var(--muted)}.facts span{margin-right:24px}.facts b{color:var(--ink)}
.section{margin-top:22px}
.grid-4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.card,.panel{background:var(--paper);border:1px solid var(--line);border-radius:18px;padding:20px 22px;box-shadow:0 10px 28px rgba(22,52,95,.06)}
.card{border-top:5px solid var(--navy)}
.card.l-pass{border-top-color:var(--green)}.card.l-fail,.card.l-invalid{border-top-color:#b53050}.card.l-warn{border-top-color:#d98a00}
.kicker{font-size:11px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);margin-bottom:8px;font-weight:700}
.metric{font-size:32px;font-weight:700;line-height:1.1;margin-bottom:8px}
.metric.l-pass{color:var(--green)}.metric.l-fail,.metric.l-invalid{color:#b53050}.metric.l-warn{color:#9a6700}
.support{font-size:13px;color:var(--muted);line-height:1.45}
details.panel{padding:0}
details.panel>summary{list-style:none;cursor:pointer;padding:18px 22px;display:flex;justify-content:space-between;align-items:center;gap:12px}
details.panel>summary::-webkit-details-marker{display:none}
details.panel>summary::after{content:"Collapse";border:1px solid var(--line);border-radius:999px;background:var(--strong);padding:6px 12px;font-size:12px}
details.panel:not([open])>summary::after{content:"Expand"}
.section-body{padding:0 22px 20px}
h2{margin:0;font-size:18px;font-weight:700}
.chart-desc{margin:0 0 14px;font-size:13.5px;color:var(--muted);line-height:1.5}
.findings-list{margin:4px 0 0;padding-left:20px;display:grid;gap:10px;font-size:14px;line-height:1.55}
.findings-list li strong{color:var(--navy)}
p{margin:6px 0;line-height:1.5}.label{font-weight:700}
.verdictbar{border-radius:12px;padding:12px 18px;color:#fff;margin-top:16px}
.verdictbar .vl{font-size:22px;font-weight:800;letter-spacing:.02em}.verdictbar .vd{font-size:14px;margin-top:2px}.verdictbar .vs{font-size:12px;opacity:.93;margin-top:4px}
.vb-pass{background:var(--green)}.vb-fail,.vb-invalid{background:#b53050}.vb-warn{background:#9a6700}
.table-scroll{overflow-x:auto;width:100%}
.data-table{width:100%;border-collapse:collapse;font-size:13px;margin:4px 0 8px}
.data-table th{text-align:left;padding:10px 12px;background:#f2f6fc;font-weight:700;border-bottom:1px solid var(--line)}
.data-table td{padding:9px 12px;border-bottom:1px solid rgba(22,52,95,.08);vertical-align:top}
.data-table tbody tr:nth-child(even) td{background:#fafcff}
.data-table tr.group th{background:#e6eefb;color:var(--navy)}
.data-table.kv th{width:26%;background:none}
td.c,th.c{text-align:center}td.r,th.r{text-align:right}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px;word-break:break-all}
.chip{display:inline-block;border-radius:999px;padding:5px 9px;font-size:11px;font-weight:700;white-space:nowrap}
.chip-good{background:rgba(28,122,88,.12);color:var(--green)}.chip-warn{background:rgba(217,138,0,.16);color:#8a5a00}
.chip-bad{background:rgba(212,95,123,.14);color:#b53050}.chip-neutral{background:rgba(155,176,209,.2);color:var(--muted)}
.chart{margin:8px 0 14px;break-inside:avoid;overflow-x:auto}.chart svg{width:100%;height:auto;display:block}
.chart-title-center{text-align:center;font-size:16px;font-weight:700;margin:6px 0 10px}
ul{margin:6px 0 6px 20px;padding:0}li{margin:3px 0}
.footer{margin-top:18px;text-align:center;color:var(--muted);font-size:12px}
.plain{border-top:5px solid var(--navy)}.plain-head{font-size:24px;font-weight:700;margin:2px 0 12px;line-height:1.25}
.plain-list{list-style:none;margin:0;padding:0;display:grid;gap:9px;font-size:15px}.plain-list li{display:flex;gap:12px;align-items:baseline}
.plain-list .chip{min-width:96px;text-align:center}.plain-advice{margin-top:14px;font-size:15px}
.plain-note{margin-top:10px;font-size:12.5px;color:var(--muted)}
.obs-title{margin:0 0 10px}.obs-list{margin:0;padding-left:22px;display:grid;gap:7px;font-size:15px;line-height:1.45}
@media (max-width:980px){.grid-4{grid-template-columns:1fr 1fr}.hero-top{display:block}.brand-logo{margin-top:14px}}
@media print{body{background:#fff}.shell{max-width:none;padding:0}details.panel>summary::after{display:none}
.hero,.card,.panel{box-shadow:none}.section,.card,.panel,.chart{break-inside:avoid}.data-table{font-size:10px}thead{display:table-header-group}
.data-table th,.data-table td{padding:5px 7px}.grid-4{grid-template-columns:repeat(4,1fr)}
.chip,.plain,.verdictbar,.card,.data-table th,tr.group th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _e(s):
    return html.escape(str(s), quote=True)


def _fmtv(v, dec):
    return ("%.*f" % (dec, v)).rstrip("0").rstrip(".") if dec else "%d" % round(v)


# ------------------------------------------------------------------ charts
def _bars(spec):
    """Grouped horizontal bars, one group per run: spec = {title, desc, unit, decimals, groups:[{label, bars:[{name, color, value|None}]}],
    limit:{value,label}|None}. A bar with no value says 'not measured'; nothing is drawn for it."""
    groups = spec.get("groups") or []
    unit, dec = spec.get("unit", ""), spec.get("decimals", 1)
    vals = [b["value"] for g in groups for b in g["bars"] if b.get("value") is not None]
    lim = spec.get("limit")
    top = max(vals + ([lim["value"]] if lim else []) + [1e-9])
    ticks, _lo, hi = pdf_writer.nice_ticks(0.0, top * 1.08, 4)
    hi = max(hi, top)
    left, right, bar_w = 120.0, 130.0, 560.0
    W = left + bar_w + right
    row_h, gap, y0 = 15.0, 18.0, 30.0
    names = []
    for g in groups:
        for b in g["bars"]:
            if b["name"] not in [n[0] for n in names]:
                names.append((b["name"], b["color"]))
    H = y0 + sum(len(g["bars"]) * row_h + gap for g in groups) + 38

    def px(v):
        return left + bar_w * v / hi

    o = ['<div class="chart"><svg viewBox="0 0 %g %g" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="%s" font-family="Arial,sans-serif">' % (
        W, H, _e(spec.get("title", "chart")))]
    x = left
    for n, c in names:
        o.append('<rect x="%.0f" y="4" width="12" height="10" rx="2" fill="%s"/><text x="%.0f" y="13" font-size="11" fill="%s">%s</text>' % (x, c, x + 16, MUTED, _e(n)))
        x += 24 + 6.2 * len(n)
    for t in ticks:
        if t <= hi + 1e-9:
            o.append('<line x1="%.1f" x2="%.1f" y1="%.0f" y2="%.0f" stroke="%s"/>' % (px(t), px(t), y0 - 6, H - 30, "#cbd5e1" if t == 0 else "#e2e8f0"))
            o.append('<text x="%.1f" y="%.0f" text-anchor="middle" font-size="11" fill="%s">%s</text>' % (px(t), H - 16, MUTED, _e(pdf_writer.fmt_tick(t))))
    if lim:
        o.append('<line x1="%.1f" x2="%.1f" y1="%.0f" y2="%.0f" stroke="%s" stroke-width="1.5" stroke-dasharray="4,4"/>' % (px(lim["value"]), px(lim["value"]), y0 - 6, H - 30, ROSE))
        o.append('<text x="%.1f" y="%.0f" text-anchor="middle" font-size="11" font-weight="bold" fill="#b53050">%s</text>' % (px(lim["value"]), H - 4, _e(lim["label"])))
    else:
        o.append('<text x="%.1f" y="%.0f" text-anchor="middle" font-size="11" font-weight="bold" fill="%s">%s</text>' % (left + bar_w / 2, H - 4, MUTED, _e(unit)))
    y = y0
    for g in groups:
        o.append('<text x="%.0f" y="%.1f" text-anchor="end" font-size="12" font-weight="bold" fill="%s">%s</text>' % (left - 12, y + len(g["bars"]) * row_h / 2 + 4, INK, _e(g["label"])))
        for b in g["bars"]:
            v = b.get("value")
            if v is None:
                o.append('<text x="%.1f" y="%.1f" font-size="10" font-style="italic" fill="%s">not measured</text>' % (left + 6, y + 10, MUTED))
            else:
                o.append('<rect x="%.1f" y="%.1f" width="%.2f" height="12" rx="2" fill="%s"/>' % (left, y, max(1.5, px(v) - left), b["color"]))
                o.append('<text x="%.1f" y="%.1f" font-size="10" fill="%s">%s %s</text>' % (px(v) + 6, y + 10, INK, _e(_fmtv(v, dec)), _e(unit)))
            y += row_h
        y += gap
    o.append("</svg></div>")
    return "".join(o)


def _line(spec, height):
    """A line chart of a series over time; reuses the drawing code of the classic renderer."""
    import report_render
    return report_render._svg_chart(spec, height)


# ------------------------------------------------------------------ tables
def _cell(cell, align, tag="td"):
    if not isinstance(cell, dict):
        cell = {"text": cell}
    cls = {"r": "r", "c": "c"}.get(align, "")
    if cell.get("status"):
        return '<%s class="%s"><span class="chip chip-%s">%s</span></%s>' % (
            tag, cls, CHIP.get(cell["status"], "neutral"), _e(cell.get("label") or cell.get("text", "")), tag)
    text = str(cell.get("text", ""))
    mono = cell.get("mono") or HEX64.match(text)
    inner = "<b>%s</b>" % _e(text) if cell.get("bold") else _e(text)
    return '<%s class="%s%s">%s</%s>' % (tag, cls, " mono" if mono else "", inner, tag)


def _table(block):
    cols = block["columns"]
    out = ['<div class="table-scroll"><table class="data-table"><thead><tr>']
    out += ['<th class="%s">%s</th>' % ({"r": "r", "c": "c"}.get(c[2], ""), _e(c[0])) for c in cols]
    out.append("</tr></thead><tbody>")
    for row in block["rows"]:
        if isinstance(row, dict) and "group" in row:
            out.append('<tr class="group"><th colspan="%d">%s</th></tr>' % (len(cols), _e(row["group"])))
            continue
        out.append("<tr>" + "".join(_cell(c, cols[i][2]) for i, c in enumerate(row)) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _finding(f):
    if isinstance(f, (tuple, list)) and len(f) == 2:
        return "<li><strong>%s</strong> %s</li>" % (_e(f[0]), _e(f[1]))
    return "<li>%s</li>" % _e(f)


def _panel(title, body, is_open=True):
    return '<section class="section"><details class="panel"%s><summary><h2>%s</h2></summary><div class="section-body">%s</div></details></section>' % (
        " open" if is_open else "", _e(title), body)


# ------------------------------------------------------------------ executive summary (first page, before any detail)
PLAIN_LABEL = {"pass": "PASS", "fail": "FAIL", "warn": "REVIEW", "na": "NOT ASSESSED", "info": "NOTE"}
SUMMARY_TITLE = "Key observations"
ADVICE_LABEL = "Recommendation"
SCOPE_NOTE = ("Scope: BluForge measurements are an engineering pre-assessment performed by Candela Technologies equipment. They do not "
              "replace Bluetooth SIG qualification. DUT denotes the device under test. Detailed results, test conditions and the "
              "measurement method are given in the sections that follow.")


def plain_html(pl):
    """The 'Key observations' panel: the summary points as a plain list. No headline, status badges, recommendation or
    scope line: the verdict bar above already gives the result, and the sections below give the detail."""
    rows = "".join("<li>%s</li>" % _e(txt) for _st, txt in pl.get("checks", []))
    return ('<section class="section"><div class="panel plain"><h2 class="obs-title">%s</h2>'
            '<ul class="obs-list">%s</ul></div></section>') % (_e(SUMMARY_TITLE), rows)


# ------------------------------------------------------------------ page
FONTS = {"century-gothic": '"Century Gothic","CenturyGothic","URW Gothic","URW Gothic L","AppleGothic",sans-serif'}


def _font_css(font):
    """A report may ask for one face everywhere (headings, text, charts): model["font"] = a key of FONTS."""
    stack = FONTS.get(font)
    if not stack:
        return ""
    return "body,h1,h2,.metric,.kicker,table,svg,svg text{font-family:%s!important}" % stack


def render_html(model):
    v = model["verdict"]
    p = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         "<title>%s - %s</title><style>%s%s</style></head><body><main class=\"shell\">" % (
             _e(model["title"]), _e(model["subtitle"]), CSS, _font_css(model.get("font"))),
         '<section class="hero"><div class="hero-top"><div><h1>%s</h1><div class="sub">%s</div></div>%s</div>' % (_e(model["title"]), _e(model["subtitle"]), LOGO),
         '<div class="facts">%s</div>' % "".join("<span>%s: <b>%s</b></span>" % (_e(k), _e(val)) for k, val in model.get("facts", [])),
         '<div class="verdictbar vb-%s"><div class="vl">%s</div><div class="vd">%s</div>%s</div></section>' % (
             _e(v["level"]), _e(v["label"]), _e(v["detail"]), ('<div class="vs">%s</div>' % _e(v["sub"])) if v.get("sub") else "")]
    if model.get("plain"):
        p.append(plain_html(model["plain"]))
    cards = model.get("cards") or []
    if cards:
        p.append('<section class="section grid-4">')
        for c in cards:
            lv = "l-" + c["level"] if c.get("level") else ""
            p.append('<article class="card %s"><div class="kicker">%s</div><div class="metric %s">%s</div><div class="support">%s</div></article>' % (
                lv, _e(c["kicker"]), lv, _e(c["metric"]), _e(c.get("support", ""))))
        p.append("</section>")
    if model.get("findings"):
        p.append(_panel("Key Findings", '<ul class="findings-list">%s</ul>' % "".join(_finding(f) for f in model["findings"])))
    for sec in model["sections"]:
        body = []
        for b in sec["blocks"]:
            t = b["type"]
            if t == "para":
                body.append('<p class="%s">%s</p>' % ("label" if b.get("style") == "label" else "chart-desc", _e(b["text"])))
            elif t == "bullets":
                body.append("<ul>%s</ul>" % "".join("<li>%s</li>" % _e(i) for i in b["items"]))
            elif t == "kv":
                body.append('<table class="data-table kv"><tbody>%s</tbody></table>' % "".join(
                    "<tr><th>%s</th>%s</tr>" % (_e(k), _cell({"text": val}, "l")) for k, val in b["rows"]))
            elif t == "table":
                body.append(_table(b))
            elif t == "chart":
                body.append(_line(b["spec"], b.get("height", 150)))
            elif t == "bars":
                s = b["spec"]
                if s.get("title"):
                    body.append('<div class="chart-title-center">%s</div>' % _e(s["title"]))
                if s.get("desc"):
                    body.append('<p class="chart-desc">%s</p>' % _e(s["desc"]))
                body.append(_bars(s))
        p.append(_panel(sec["title"], "".join(body), sec.get("open", True)))
    p.append('<div class="footer">%s</div></main></body></html>' % _e(model["footer"]))
    return "".join(p)


def device_rows(run):
    """Set-up rows: what kind of device was tested and how its own actions were started."""
    d = run.get("device")
    if not d:                                        # a report.json written before devices were described
        return [("Person at the device", {"none": "no, so the checks that need one were not run", "gui": "yes",
                                          "tty": "yes"}.get(run.get("operator"), str(run.get("operator"))))]
    kind = "development board or prototype (no speaker, microphone or buttons)" if d.get("type") == "board" else "product with speaker and buttons"
    how = {"person": "by a person at the device, guided step by step", "ssh": "by commands that BluForge ran on the device over SSH",
           "console": "by commands typed on the device by an engineer",
           "none": "not performed: automatic checks only"}.get(d.get("control"), str(d.get("control")))
    return [("Device type", kind), ("Actions of the device", how + ("" if d.get("control") == "none" else
             ". Every result is taken from the Bluetooth traffic, not from the command or the person"))]
