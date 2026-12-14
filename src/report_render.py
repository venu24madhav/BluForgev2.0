#!/usr/bin/env python3
"""Draws a report MODEL (see report_a2dp.py) as one self-contained HTML file or as a PDF.

The HTML has its style and its charts (inline SVG) inside the file: no script, no web font, no network, so it opens the same
on an isolated lab network and prints cleanly (A4). The PDF is written by pdf_writer.py, with nothing but the standard library.
Everything that came from a result file (device names, notes, file names) is escaped in the HTML: a Bluetooth device chooses
its own name, so it cannot be trusted to be plain text.
"""
import html
import re

import pdf_writer

COLORS = pdf_writer.STATUS_COLORS
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _e(s):
    return html.escape(str(s), quote=True)


# ------------------------------------------------------------------ HTML
CSS = """
:root{--ink:#1f2328;--muted:#57606a;--line:#d0d7de;--band:#e7edf5;--navy:#0b2545;--zebra:#f6f8fa;
--pass:#1a7f37;--fail:#cf222e;--warn:#9a6700;--info:#57606a;--nm:#6639ba;--na:#8c959f;--invalid:#cf222e}
*{box-sizing:border-box}
body{margin:0;background:#f3f5f8;color:var(--ink);font:14px/1.45 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif}
.page{max-width:1000px;margin:0 auto;background:#fff;padding:28px 34px 40px;box-shadow:0 1px 4px rgba(0,0,0,.12)}
.brand{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);font-weight:700}
h1{margin:4px 0 2px;font-size:28px;color:var(--navy)}
.sub{font-size:16px;color:var(--muted);margin-bottom:8px}
.facts{display:flex;flex-wrap:wrap;gap:6px 22px;margin:6px 0 14px;font-size:13px;color:var(--muted)}
.facts b{color:var(--ink)}
.verdict{border-radius:6px;padding:14px 18px;color:#fff;margin:6px 0 10px}
.verdict .label{font-size:26px;font-weight:800;letter-spacing:.02em}
.verdict .detail{font-size:14px;margin-top:2px}
.verdict .sub2{font-size:12px;opacity:.92;margin-top:4px}
.v-pass{background:var(--pass)}.v-fail,.v-invalid{background:var(--fail)}.v-warn{background:var(--warn)}
h2{font-size:18px;color:var(--navy);border-bottom:2px solid #8c959f;padding-bottom:3px;margin:26px 0 10px;break-after:avoid}
p{margin:6px 0}.label{font-weight:700}
table{border-collapse:collapse;width:100%;margin:6px 0 10px;font-size:12.5px}
th,td{padding:5px 7px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}
thead th{background:var(--navy);color:#fff;font-weight:700}
tbody tr:nth-child(even) td{background:var(--zebra)}
tr.group th{background:var(--band);color:var(--navy);font-weight:700}
table.kv th{width:26%;background:none;color:var(--ink);font-weight:700}
table.kv td{background:none!important}
td.c,th.c{text-align:center}td.r,th.r{text-align:right}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px;word-break:break-all}
.chip{display:inline-block;color:#fff;font-size:11px;font-weight:700;padding:1px 7px;border-radius:3px;white-space:nowrap}
.chip-pass{background:var(--pass)}.chip-fail,.chip-invalid{background:var(--fail)}.chip-warn{background:var(--warn)}
.chip-info{background:var(--info)}.chip-nm{background:var(--nm)}.chip-na{background:var(--na)}
.chart{margin:10px 0 14px;break-inside:avoid}.chart svg{width:100%;height:auto;display:block}
ul{margin:6px 0 6px 20px;padding:0}li{margin:3px 0}
footer{margin-top:30px;border-top:1px solid var(--line);padding-top:8px;color:var(--muted);font-size:12px}
@media print{@page{size:A4;margin:12mm}body{background:#fff;font-size:10.5px}.page{box-shadow:none;max-width:none;padding:0}
h1{font-size:22px}table{font-size:9.5px}tr,.chart,.verdict{break-inside:avoid}thead{display:table-header-group}
.chip,.verdict,thead th,tr.group th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def _svg_chart(spec, height=150):
    W, pl, pr, pt = 680.0, 46.0, 12.0, 40.0
    H = float(height) + 62
    pb = H - 36
    series = [s for s in spec.get("series", []) if s.get("points")]
    pts_all = [p for s in series for p in s["points"]]
    out = ['<div class="chart"><svg viewBox="0 0 %g %g" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="%s">' % (W, H, _e(spec.get("title", "chart")))]
    out.append('<text x="0" y="14" font-size="13" font-weight="700" fill="#0b2545">%s</text>' % _e(spec.get("title", "")))
    if spec.get("y_label"):
        out.append('<text x="0" y="29" font-size="10.5" fill="#57606a">%s</text>' % _e(spec["y_label"]))
    if len({p[0] for p in pts_all}) < 2:
        out.append('<text x="0" y="60" font-size="12" fill="#57606a">Not enough samples to draw this chart (needs two or more intervals).</text></svg></div>')
        return "".join(out)
    lx = W
    for s in reversed(series):
        w = len(s["name"]) * 6.0 + 22
        lx -= w
        out.append('<rect x="%.1f" y="5" width="12" height="5" fill="%s"/><text x="%.1f" y="11.5" font-size="10.5" fill="#32383f">%s</text>' % (lx, s["color"], lx + 16, _e(s["name"])))
    xs, ys = [p[0] for p in pts_all], [p[1] for p in pts_all]
    x_lo, x_hi = min(spec.get("x_min", min(xs)), min(xs)), max(xs)
    yticks, y_lo, y_hi = pdf_writer.nice_ticks(min(spec.get("y_min", min(0.0, min(ys))), min(ys)), max(spec.get("y_max", max(ys)), max(ys)), 4)
    pw = W - pl - pr

    def px(v):
        return pl + (v - x_lo) / ((x_hi - x_lo) or 1.0) * pw

    def py(v):
        return pb - (v - y_lo) / ((y_hi - y_lo) or 1.0) * (pb - pt)

    for t in yticks:
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#e1e4e8"/>' % (pl, py(t), pl + pw, py(t)))
        out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#57606a" text-anchor="end">%s</text>' % (pl - 5, py(t) + 3.5, _e(pdf_writer.fmt_tick(t))))
    xticks, _a, _b = pdf_writer.nice_ticks(x_lo, x_hi, 6)
    for t in xticks:
        if x_lo - 1e-9 <= t <= x_hi + 1e-9:
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#8c959f"/>' % (px(t), pb, px(t), pb + 4))
            out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#57606a" text-anchor="middle">%s</text>' % (px(t), pb + 16, _e(pdf_writer.fmt_tick(t))))
    out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#8c959f"/><line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#8c959f"/>' % (pl, pt, pl, pb, pl, pb, pl + pw, pb))
    for s in series:
        pts = [(px(x), py(y)) for x, y in s["points"]]
        dash = ' stroke-dasharray="%s"' % " ".join("%g" % d for d in s["dash"]) if s.get("dash") else ""
        out.append('<polyline fill="none" stroke="%s" stroke-width="1.8" stroke-linejoin="round"%s points="%s"/>' % (
            s["color"], dash, " ".join("%.1f,%.1f" % p for p in pts)))
        if len(pts) <= 40:
            for x, y in pts:
                out.append('<rect x="%.1f" y="%.1f" width="4" height="4" fill="%s"/>' % (x - 2, y - 2, s["color"]))
    out.append('<text x="%.1f" y="%.1f" font-size="11" fill="#57606a" text-anchor="middle">%s</text></svg></div>' % (pl + pw / 2, H - 6, _e(spec.get("x_label", ""))))
    return "".join(out)


def _html_cell(cell, align, tag="td"):
    if not isinstance(cell, dict):
        cell = {"text": cell}
    cls = {"r": "r", "c": "c"}.get(align, "")
    if cell.get("status"):
        return '<%s class="%s"><span class="chip chip-%s">%s</span></%s>' % (tag, cls, _e(cell["status"]), _e(cell.get("label") or cell.get("text", "")), tag)
    text = str(cell.get("text", ""))
    mono = cell.get("mono") or HEX64.match(text)
    inner = "<b>%s</b>" % _e(text) if cell.get("bold") else _e(text)
    return '<%s class="%s%s">%s</%s>' % (tag, cls, " mono" if mono else "", inner, tag)


def _html_table(block):
    cols = block["columns"]
    total = float(sum(c[1] for c in cols))
    out = ["<table><colgroup>%s</colgroup><thead><tr>" % "".join('<col style="width:%.1f%%">' % (100 * c[1] / total) for c in cols)]
    out += ['<th class="%s">%s</th>' % ({"r": "r", "c": "c"}.get(c[2], ""), _e(c[0])) for c in cols]
    out.append("</tr></thead><tbody>")
    for row in block["rows"]:
        if isinstance(row, dict) and "group" in row:
            out.append('<tr class="group"><th colspan="%d">%s</th></tr>' % (len(cols), _e(row["group"])))
            continue
        out.append("<tr>" + "".join(_html_cell(c, cols[i][2]) for i, c in enumerate(row)) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def render_html_classic(model):
    v = model["verdict"]
    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
             "<title>%s - %s</title><style>%s</style></head><body><div class=\"page\">" % (_e(model["title"]), _e(model["subtitle"]), CSS),
             '<div class="brand">BluForge</div><h1>%s</h1><div class="sub">%s</div>' % (_e(model["title"]), _e(model["subtitle"])),
             '<div class="facts">%s</div>' % "".join("<span>%s: <b>%s</b></span>" % (_e(k), _e(val)) for k, val in model.get("facts", [])),
             '<div class="verdict v-%s"><div class="label">%s</div><div class="detail">%s</div>%s</div>' % (
                 _e(v["level"]), _e(v["label"]), _e(v["detail"]), ('<div class="sub2">%s</div>' % _e(v["sub"])) if v.get("sub") else "")]
    for sec in model["sections"]:
        parts.append("<section><h2>%s</h2>" % _e(sec["title"]))
        for b in sec["blocks"]:
            t = b["type"]
            if t == "para":
                parts.append('<p class="%s">%s</p>' % ("label" if b.get("style") == "label" else "", _e(b["text"])))
            elif t == "bullets":
                parts.append("<ul>%s</ul>" % "".join("<li>%s</li>" % _e(i) for i in b["items"]))
            elif t == "kv":
                parts.append('<table class="kv"><tbody>%s</tbody></table>' % "".join(
                    "<tr><th>%s</th>%s</tr>" % (_e(k), _html_cell({"text": val}, "l")) for k, val in b["rows"]))
            elif t == "table":
                parts.append(_html_table(b))
            elif t == "chart":
                parts.append(_svg_chart(b["spec"], b.get("height", 150)))
        parts.append("</section>")
    parts.append("<footer>%s</footer></div></body></html>" % _e(model["footer"]))
    return "".join(parts)


def render_html(model):
    """Every BluForge HTML report in the Candela style (report_theme.py)."""
    import report_theme
    return report_theme.render_html(model)


# ------------------------------------------------------------------ PDF
def render_pdf(model, now=None):
    d = pdf_writer.Pdf("%s - %s" % (model["title"], model["subtitle"]), subject=model["title"], footer=model["footer"],
                       face=model.get("pdf_face"))
    d.y += 4
    d.text(d.LEFT, d.y + 8, "BLUFORGE", size=8.5, bold=True, color="#57606a")
    d.y += 14
    d.heading(model["title"], size=21, rule=False, keep=40)
    d.paragraph(model["subtitle"], size=12, color="#57606a")
    facts = "     ".join("%s: %s" % (k, val) for k, val in model.get("facts", []))
    if facts:
        d.paragraph(facts, size=8.5, color="#57606a")
    d.space(4)
    v = model["verdict"]
    d.banner(v["label"], v["detail"], color=COLORS.get(v["level"], "#57606a"), sub=v.get("sub", ""))
    pl = model.get("plain")
    if pl:
        import report_theme
        d.heading("In plain words", keep=80)
        d.paragraph(pl["headline"], size=12, bold=True, color="#0b2545", keep=20)
        d.table([("", 1.6, "c"), ("", 12.0, "l")],
                [[{"text": report_theme.PLAIN_LABEL.get(st, st.upper()), "status": st}, {"text": txt}] for st, txt in pl.get("checks", [])],
                size=9.0, header=False)
        if pl.get("advice"):
            d.paragraph("What to do: " + pl["advice"], size=9.5, bold=True, keep=0)
        d.paragraph("BluForge is a pre-check: it finds problems early. It does not replace the official Bluetooth certification. "
                    "DUT = device under test: the Bluetooth product being tested. The pages that follow give the technical detail for engineers.", size=8.2, color="#57606a", keep=0)
    if model.get("findings"):
        d.heading("Key findings", keep=60)
        d.bullets([(" ".join(f) if isinstance(f, (tuple, list)) else str(f)) for f in model["findings"]], size=8.6)
    for sec in model["sections"]:
        first = sec["blocks"][0] if sec["blocks"] else {}
        d.heading(sec["title"], keep=170 if first.get("type") == "bars" and first["spec"].get("pdf_bars") else 60)
        for b in sec["blocks"]:
            t = b["type"]
            if t == "bars" and b["spec"].get("pdf_bars"):
                d.bars(b["spec"])
                continue
            if t == "bars":
                s = b["spec"]
                dec = s.get("decimals", 1)
                names = []
                for g in s["groups"]:
                    for x in g["bars"]:
                        if x["name"] not in names:
                            names.append(x["name"])
                rows = [[{"text": g["label"], "bold": True}] + [
                    {"text": ("%.*f %s" % (dec, x["value"], s.get("unit", ""))) if x.get("value") is not None else "not measured"}
                    for n in names for x in g["bars"] if x["name"] == n] for g in s["groups"]]
                d.paragraph("%s. %s" % (s.get("title", ""), s.get("desc", "")), size=8.6, keep=0)
                d.table([("", 2.0, "l")] + [(n, 3.0, "r") for n in names], rows, size=8.2)
                continue
            if t == "para":
                if b.get("style") == "label":
                    d.paragraph(b["text"], size=8.6, bold=True, color="#0b2545", keep=40)
                else:
                    d.paragraph(b["text"], size=8.6, keep=0)
            elif t == "bullets":
                d.bullets(b["items"], size=8.6)
            elif t == "kv":
                rows = []
                for k, val in b["rows"]:
                    val = str(val)
                    rows.append([{"text": k, "bold": True}, {"text": val, "mono": bool(HEX64.match(val))}])
                d.table([("", 3.0, "l"), ("", 9.0, "l")], rows, size=8.2, header=False)
            elif t == "table":
                d.table(b["columns"], b["rows"], size=b.get("size", 8.0))
            elif t == "chart":
                d.chart(b["spec"], height=b.get("height", 150))
    return d.save(now=now)
