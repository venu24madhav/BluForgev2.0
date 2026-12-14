#!/usr/bin/env python3
"""A small PDF writer for BluForge reports. Standard library only (zlib compresses the page streams).

A4 pages, the three standard fonts every PDF viewer has (Helvetica, Helvetica-Bold, Courier: nothing is embedded),
text, lines, rectangles, polylines, and a simple page flow: wrapped paragraphs, bullet lists, tables with a repeating
header row, banners and line charts. Text is written in WinAnsi (cp1252); a character that encoding lacks is replaced by
a plain-ASCII stand-in (for example ">=" for the "greater or equal" sign) so nothing ever shows as a wrong glyph.

Coordinates in the public methods are in points, measured from the TOP-LEFT corner of the page (PDF itself counts from the
bottom-left; this module converts).
"""
import datetime
import hashlib
import math
import os
import zlib

PAGE_W, PAGE_H = 595.28, 841.89          # A4, in points (1 pt = 1/72 inch)

# Glyph widths in 1/1000 em from Adobe's Helvetica and Helvetica-Bold AFM files: WinAnsi codes 32..126, then a few extras.
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
         556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,
         722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556,
         556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
         260, 334, 584]
_HELV_X = {133: 1000, 145: 222, 146: 222, 147: 333, 148: 333, 149: 350, 150: 556, 151: 1000, 153: 1000, 169: 737, 174: 737,
           176: 400, 177: 584, 181: 556, 183: 278, 215: 584, 160: 278}
_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
         556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833,
         722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611,
         556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389,
         280, 389, 584]
_BOLD_X = {133: 1000, 145: 278, 146: 278, 147: 500, 148: 500, 149: 350, 150: 556, 151: 1000, 153: 1000, 169: 737, 174: 737,
           176: 400, 177: 584, 181: 611, 183: 278, 215: 584, 160: 278}


def _table(base, extra):
    t = {32 + i: w for i, w in enumerate(base)}
    t.update(extra)
    return t


_WIDTHS = {False: _table(_HELV, _HELV_X), True: _table(_BOLD, _BOLD_X)}
_MONO = 600
_DEFAULT = {False: 556, True: 611}

# ------------------------------------------------------------------ optional face: Century Gothic
# Advance widths (1/1000 em) of Century Gothic and Century Gothic Bold for WinAnsi codes 32..255, read from the font's hmtx
# table. Only these metrics are kept here (the font itself is licensed and is never part of BluForge): with them the layout is
# right whether the reader's computer has the font or the viewer substitutes another sans-serif. When the font files are on the
# machine that writes the PDF (see FONT_DIRS), they are embedded and the PDF shows Century Gothic everywhere.
_GOTHIC = [
    277, 295, 309, 720, 554, 775, 757, 198, 369, 369, 425, 606, 277, 332, 277, 437, 554, 554, 554, 554, 554, 554, 554, 554,
    554, 554, 277, 277, 606, 606, 606, 591, 867, 740, 574, 813, 744, 536, 485, 872, 683, 226, 482, 591, 462, 919, 740, 869,
    592, 871, 607, 498, 426, 655, 702, 960, 609, 592, 480, 351, 605, 351, 672, 500, 378, 683, 682, 647, 685, 650, 314, 673,
    610, 200, 203, 502, 200, 938, 610, 655, 682, 682, 301, 388, 339, 608, 554, 831, 480, 536, 425, 351, 672, 351, 606, 0,
    554, 0, 354, 554, 502, 1000, 553, 553, 502, 1174, 498, 251, 1194, 0, 480, 0, 0, 351, 351, 502, 484, 606, 500, 1000,
    439, 1000, 388, 251, 1137, 0, 425, 592, 280, 295, 554, 554, 554, 554, 672, 615, 369, 747, 369, 425, 606, 332, 747, 500,
    400, 549, 332, 344, 375, 576, 564, 333, 324, 332, 369, 425, 831, 831, 831, 591, 740, 740, 740, 740, 740, 740, 992, 813,
    536, 536, 536, 536, 226, 226, 226, 226, 790, 740, 869, 869, 869, 869, 869, 606, 868, 655, 655, 655, 655, 592, 592, 554,
    683, 683, 683, 683, 683, 683, 1157, 647, 650, 650, 650, 650, 200, 200, 200, 200, 655, 610, 655, 655, 655, 655, 655,
    549, 653, 608, 608, 608, 608, 536, 682, 536]
_GOTHIC_BOLD = [
    280, 280, 360, 600, 560, 860, 680, 220, 380, 380, 440, 600, 280, 420, 280, 460, 560, 560, 560, 560, 560, 560, 560, 560,
    560, 560, 280, 280, 600, 600, 600, 560, 740, 740, 580, 780, 700, 520, 480, 840, 680, 280, 480, 620, 440, 900, 740, 840,
    560, 840, 580, 520, 420, 640, 700, 900, 680, 620, 500, 320, 640, 320, 600, 500, 420, 660, 660, 640, 660, 640, 280, 660,
    600, 240, 260, 580, 240, 940, 600, 640, 660, 660, 320, 440, 300, 600, 560, 800, 560, 580, 460, 340, 600, 340, 600, 0,
    560, 0, 280, 560, 480, 1000, 560, 560, 540, 1280, 520, 240, 1060, 0, 500, 0, 0, 280, 280, 480, 480, 600, 500, 1000,
    480, 1000, 440, 240, 1080, 0, 460, 620, 280, 280, 560, 560, 600, 560, 600, 560, 500, 740, 360, 460, 600, 420, 740, 500,
    400, 549, 336, 336, 420, 576, 600, 333, 340, 336, 360, 460, 840, 840, 840, 560, 740, 740, 740, 740, 740, 740, 900, 780,
    520, 520, 520, 520, 280, 280, 280, 280, 742, 740, 840, 840, 840, 840, 840, 600, 840, 640, 640, 640, 640, 620, 560, 600,
    660, 660, 660, 660, 660, 660, 1080, 640, 640, 640, 640, 640, 240, 240, 240, 240, 640, 600, 640, 640, 640, 640, 640,
    549, 660, 600, 600, 600, 600, 580, 660, 580]
FACES = {
    "helvetica": None,
    "century-gothic": {"names": ("CenturyGothic", "CenturyGothic-Bold"), "files": ("gothic.ttf", "gothicb.ttf"),
                       "widths": {False: {32 + i: w for i, w in enumerate(_GOTHIC) if w},
                                  True: {32 + i: w for i, w in enumerate(_GOTHIC_BOLD) if w}},
                       "default": {False: 554, True: 560}, "ascent": 750, "descent": -208, "bbox": (-169, -307, 1260, 1122)},
}
FONT_DIRS = [d for d in (os.environ.get("BLUFORGE_FONT_DIR"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fonts"),
                         "/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"), "C:/Windows/Fonts") if d]


def find_font_file(name):
    """Path of a font file (case-insensitive name) in FONT_DIRS and their subfolders, or None."""
    for d in FONT_DIRS:
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower() == name:
                    return os.path.join(root, f)
    return None


# Characters WinAnsi lacks, and plain stand-ins for them.
_STAND_IN = {"≥": ">=", "≤": "<=", "→": "->", "←": "<-", "≈": "~", "−": "-", "‑": "-",
             " ": " ", " ": " ", " ": " ", " ": " ", " ": " ", "Δ": "delta ", "≠": "!=",
             "✓": "OK", "✗": "x", "μ": "µ", "\t": "    ", "•": "•"}


def encode_text(s):
    """str -> WinAnsi bytes. Unknown characters become '?', control characters vanish."""
    out = bytearray()
    for ch in str(s):
        ch = _STAND_IN.get(ch, ch)
        for c in ch:
            if c in ("\n", "\r"):
                out.append(32)
                continue
            try:
                b = c.encode("cp1252")
            except UnicodeEncodeError:
                b = b"?"
            if b[0] < 32:
                continue
            out += b
    return bytes(out)


def text_width(s, size=10.0, bold=False, mono=False, face=None):
    """Width in points of `s` set in the chosen font at `size` (face: a key of FACES; None = Helvetica)."""
    b = encode_text(s)
    if mono:
        return len(b) * _MONO * size / 1000.0
    f = FACES.get(face) if face else None
    t, d = (f["widths"][bold], f["default"][bold]) if f else (_WIDTHS[bold], _DEFAULT[bold])
    return sum(t.get(c, d) for c in b) * size / 1000.0


def wrap_text(s, width, size=10.0, bold=False, mono=False, face=None):
    """Greedy word wrap of `s` into lines no wider than `width` points. Explicit newlines are kept; a single word wider than the
    line (a hash, a path) is broken between characters."""
    lines = []
    for para in str(s).split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if text_width(cand, size, bold, mono, face) <= width:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            while text_width(word, size, bold, mono, face) > width and len(word) > 1:
                n = len(word)
                while n > 1 and text_width(word[:n], size, bold, mono, face) > width:
                    n -= 1
                lines.append(word[:n])
                word = word[n:]
            cur = word
        lines.append(cur)
    return lines or [""]


def _pdf_string(b):
    out = ["("]
    for c in b:
        if c in (0x28, 0x29, 0x5C):
            out.append("\\" + chr(c))
        elif 32 <= c <= 126:
            out.append(chr(c))
        else:
            out.append("\\%03o" % c)
    out.append(")")
    return "".join(out)


def _utf16_hex(s):
    return "<FEFF" + str(s).encode("utf-16-be").hex().upper() + ">"


def rgb(c):
    """'#rrggbb' or an (r, g, b) tuple of 0..1 floats -> (r, g, b)."""
    if isinstance(c, str):
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return tuple(c)


def nice_ticks(lo, hi, n=5):
    """About `n` round tick values covering [lo, hi]. Returns (ticks, lo_axis, hi_axis)."""
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        hi = lo + (abs(lo) * 0.1 if lo else 1.0)
    span = hi - lo
    raw = span / max(1, n)
    mag = 10 ** int(math.floor(math.log10(raw)))
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if span / step <= n + 0.5:
            break
    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    ticks, v = [], start
    while v <= end + step * 1e-9:
        ticks.append(round(v, 10))
        v += step
    return ticks, ticks[0], ticks[-1]


def fmt_tick(v):
    return ("%g" % round(v, 6)) if abs(v) < 1e6 else "%.3g" % v


STATUS_COLORS = {"pass": "#1a7f37", "fail": "#cf222e", "warn": "#9a6700", "info": "#57606a", "nm": "#6639ba", "na": "#8c959f",
                 "invalid": "#cf222e"}


class Pdf:
    """One document. Use the flow methods (heading, paragraph, table, chart, ...) and call save() for the bytes."""

    LEFT, RIGHT, TOP, BOTTOM = 42.0, 42.0, 46.0, 52.0

    def __init__(self, title, subject="", footer="", face=None):
        """face: a key of FACES (None or "helvetica" = the standard Helvetica)."""
        self.title, self.subject, self.footer_text = title, subject, footer
        self.face = face if FACES.get(face) else None
        self.pages = []
        self.y = self.TOP
        self.add_page()

    def _tw(self, s, size=10.0, bold=False, mono=False):
        return text_width(s, size, bold, mono, self.face)

    # ------------------------------------------------------------------ geometry
    @property
    def width(self):
        return PAGE_W - self.LEFT - self.RIGHT

    def add_page(self):
        self.pages.append([])
        self.y = self.TOP

    def need(self, h):
        """Start a new page unless `h` points still fit on this one."""
        if self.y + h > PAGE_H - self.BOTTOM:
            self.add_page()

    def space(self, h):
        self.y += h

    def _op(self, s):
        self.pages[-1].append(s)

    # ------------------------------------------------------------------ primitives (absolute, y from the top)
    def text(self, x, y, s, size=9.0, bold=False, mono=False, color="#1f2328"):
        """`y` is the text baseline."""
        r, g, b = rgb(color)
        font = "F3" if mono else ("F2" if bold else "F1")
        self._op("BT /%s %.2f Tf %.3f %.3f %.3f rg %.2f %.2f Td %s Tj ET" % (
            font, size, r, g, b, x, PAGE_H - y, _pdf_string(encode_text(s))))

    def line(self, x1, y1, x2, y2, width=0.5, color="#d0d7de", dash=None):
        r, g, b = rgb(color)
        d = "[%s] 0 d " % " ".join("%g" % v for v in dash) if dash else "[] 0 d "
        self._op("q %s%.3f %.3f %.3f RG %.2f w %.2f %.2f m %.2f %.2f l S Q" % (d, r, g, b, width, x1, PAGE_H - y1, x2, PAGE_H - y2))

    def rect(self, x, y, w, h, fill=None, stroke=None, width=0.5):
        """`y` is the top edge."""
        ops = []
        if fill is not None:
            r, g, b = rgb(fill)
            ops.append("%.3f %.3f %.3f rg" % (r, g, b))
        if stroke is not None:
            r, g, b = rgb(stroke)
            ops.append("%.3f %.3f %.3f RG %.2f w" % (r, g, b, width))
        if not ops:
            return
        paint = "B" if (fill is not None and stroke is not None) else ("f" if fill is not None else "S")
        self._op("q %s %.2f %.2f %.2f %.2f re %s Q" % (" ".join(ops), x, PAGE_H - y - h, w, h, paint))

    def polyline(self, pts, width=1.0, color="#0969da", dash=None):
        if len(pts) < 2:
            return
        r, g, b = rgb(color)
        d = "[%s] 0 d " % " ".join("%g" % v for v in dash) if dash else "[] 0 d "
        path = " ".join("%.2f %.2f %s" % (x, PAGE_H - y, "m" if i == 0 else "l") for i, (x, y) in enumerate(pts))
        self._op("q %s%.3f %.3f %.3f RG %.2f w 1 j 1 J %s S Q" % (d, r, g, b, width, path))

    # ------------------------------------------------------------------ flow
    def heading(self, text, size=13.0, color="#0b2545", rule=True, keep=70.0):
        """A heading kept together with at least `keep` points of what follows."""
        self.need(size * 1.6 + keep)
        self.y += size * 0.5
        self.y += size
        self.text(self.LEFT, self.y, text, size=size, bold=True, color=color)
        self.y += 4
        if rule:
            self.line(self.LEFT, self.y, PAGE_W - self.RIGHT, self.y, width=0.8, color="#8c959f")
            self.y += 6
        else:
            self.y += 2

    def paragraph(self, text, size=9.0, color="#32383f", bold=False, leading=1.38, indent=0.0, keep=0.0, mono=False):
        lines = wrap_text(text, self.width - indent, size, bold, mono, self.face)
        lh = size * leading
        self.need(min(len(lines), 3) * lh + keep)
        for ln in lines:
            if self.y + lh > PAGE_H - self.BOTTOM:
                self.add_page()
            self.y += lh
            self.text(self.LEFT + indent, self.y - size * 0.28, ln, size=size, bold=bold, color=color, mono=mono)
        self.y += size * 0.35

    def bullets(self, items, size=9.0, color="#32383f", indent=12.0):
        lh = size * 1.38
        for it in items:
            lines = wrap_text(it, self.width - indent, size, face=self.face)
            self.need(min(len(lines), 3) * lh)
            first = True
            for ln in lines:
                if self.y + lh > PAGE_H - self.BOTTOM:
                    self.add_page()
                self.y += lh
                if first:
                    self.text(self.LEFT + 3, self.y - size * 0.28, "•", size=size, color=color)
                    first = False
                self.text(self.LEFT + indent, self.y - size * 0.28, ln, size=size, color=color)
            self.y += size * 0.25
        self.y += size * 0.2

    def banner(self, label, detail="", color="#1a7f37", sub=""):
        """A coloured result bar: big label, one detail line (wrapped) and an optional small line."""
        lines = wrap_text(detail, self.width - 24, 9.5, face=self.face) if detail else []
        sub_lines = wrap_text(sub, self.width - 24, 8, face=self.face) if sub else []
        h = 16 + 22 + len(lines) * 13 + len(sub_lines) * 11 + 8
        self.need(h + 6)
        top = self.y
        self.rect(self.LEFT, top, self.width, h, fill=color)
        self.text(self.LEFT + 12, top + 30, label, size=20, bold=True, color="#ffffff")
        y = top + 30
        for ln in lines:
            y += 13
            self.text(self.LEFT + 12, y, ln, size=9.5, color="#ffffff")
        for ln in sub_lines:
            y += 11
            self.text(self.LEFT + 12, y, ln, size=8, color="#f0f0f0")
        self.y = top + h + 8

    def chip(self, x, y_top, label, status, size=7.0):
        """A small coloured status chip; returns its width. `y_top` is the top of the chip."""
        w = self._tw(label, size, True) + 8
        self.rect(x, y_top, w, size + 5, fill=STATUS_COLORS.get(status, "#57606a"))
        self.text(x + 4, y_top + size + 1.6, label, size=size, bold=True, color="#ffffff")
        return w

    def table(self, columns, rows, size=8.0, header=True, zebra=True, pad_x=4.0, pad_y=3.0, first_bold=False):
        """columns: [(title, weight, align)] with align 'l', 'r' or 'c'. rows: lists of cells; a cell is a string or a dict
        {"text", "status", "label", "bold", "mono"}; a row may instead be {"group": "title"} for a band across all columns."""
        total = float(sum(c[1] for c in columns))
        widths = [self.width * c[1] / total for c in columns]
        lh = size * 1.3

        def draw_header():
            hh = lh + 2 * pad_y
            self.need(hh + 20)
            top = self.y
            self.rect(self.LEFT, top, self.width, hh, fill="#0b2545")
            x = self.LEFT
            for (title, _w, al), w in zip(columns, widths):
                tw = self._tw(title, size, True)
                tx = x + pad_x if al == "l" else (x + w - pad_x - tw if al == "r" else x + (w - tw) / 2)
                self.text(tx, top + pad_y + size, title, size=size, bold=True, color="#ffffff")
                x += w
            self.y = top + hh

        if header:
            draw_header()
        for ri, row in enumerate(rows):
            if isinstance(row, dict) and "group" in row:
                gh = size * 1.35 + 2 * pad_y
                self.need(gh + lh + 2 * pad_y + 4)
                self.rect(self.LEFT, self.y, self.width, gh, fill="#e7edf5")
                self.text(self.LEFT + pad_x, self.y + pad_y + size, row["group"], size=size, bold=True, color="#0b2545")
                self.y += gh
                continue
            cells = [c if isinstance(c, dict) else {"text": c} for c in row]
            wrapped, height = [], 0.0
            for ci, (cell, w) in enumerate(zip(cells, widths)):
                txt = str(cell.get("text", ""))
                if cell.get("status"):
                    lines = [cell.get("label") or txt]
                    ch = size + 5
                else:
                    bold = bool(cell.get("bold")) or (first_bold and ci == 0)
                    lines = wrap_text(txt, w - 2 * pad_x, size, bold, bool(cell.get("mono")), self.face)
                    ch = len(lines) * lh
                wrapped.append(lines)
                height = max(height, ch)
            height += 2 * pad_y
            if self.y + height > PAGE_H - self.BOTTOM:
                self.add_page()
                if header:
                    draw_header()
            top = self.y
            if zebra and ri % 2 == 1:
                self.rect(self.LEFT, top, self.width, height, fill="#f6f8fa")
            x = self.LEFT
            for ci, (cell, w, lines) in enumerate(zip(cells, widths, wrapped)):
                al = columns[ci][2]
                if cell.get("status"):
                    label = lines[0]
                    csize = 7.0
                    while csize > 5.0 and self._tw(label, csize, True) + 8 > w - 2 * pad_x:
                        csize -= 0.5
                    cw = self._tw(label, csize, True) + 8
                    cx = x + pad_x if al == "l" else (x + w - pad_x - cw if al == "r" else x + (w - cw) / 2)
                    self.chip(cx, top + pad_y, label, cell["status"], csize)
                else:
                    bold = bool(cell.get("bold")) or (first_bold and ci == 0)
                    mono = bool(cell.get("mono"))
                    for li, ln in enumerate(lines):
                        tw = self._tw(ln, size, bold, mono)
                        tx = x + pad_x if al == "l" else (x + w - pad_x - tw if al == "r" else x + (w - tw) / 2)
                        self.text(tx, top + pad_y + size + li * lh - 0.5, ln, size=size, bold=bold, mono=mono,
                                  color=cell.get("color") or "#1f2328")
                x += w
            self.line(self.LEFT, top + height, PAGE_W - self.RIGHT, top + height, width=0.4, color="#d0d7de")
            self.y = top + height
        self.y += 8

    def chart(self, spec, height=150.0):
        """A line chart. spec: {"title", "x_label", "y_label", "series": [{"name", "color", "points": [(x, y), ...]}],
        "y_min": optional}. Fewer than two points in every series draws a note instead."""
        series = [s for s in spec.get("series", []) if s.get("points")]
        pts_all = [p for s in series for p in s["points"]]
        h = height + 34
        self.need(h)
        top = self.y
        self.text(self.LEFT, top + 10, spec.get("title", ""), size=9.5, bold=True, color="#0b2545")
        if len({p[0] for p in pts_all}) < 2:
            self.text(self.LEFT, top + 32, "Not enough samples to draw this chart (needs two or more intervals).", size=8.5, color="#57606a")
            self.y = top + 44
            return
        # legend (right aligned on the title line)
        lx = PAGE_W - self.RIGHT
        for s in reversed(series):
            w = self._tw(s["name"], 7.5) + 16
            lx -= w
            self.rect(lx, top + 3.5, 8, 4, fill=s["color"])
            self.text(lx + 11, top + 9, s["name"], size=7.5, color="#32383f")
        pl, pr, pt = 40.0, 8.0, top + 28.0
        pb = pt + height - 30.0
        pw = self.width - pl - pr
        xs, ys = [p[0] for p in pts_all], [p[1] for p in pts_all]
        x_lo, x_hi = min(spec.get("x_min", min(xs)), min(xs)), max(xs)
        y_lo = min(spec.get("y_min", min(0.0, min(ys))), min(ys))
        yticks, y_lo, y_hi = nice_ticks(y_lo, max(spec.get("y_max", max(ys)), max(ys)), 4)
        x0 = self.LEFT + pl

        def px(v):
            return x0 + (v - x_lo) / ((x_hi - x_lo) or 1.0) * pw

        def py(v):
            return pb - (v - y_lo) / ((y_hi - y_lo) or 1.0) * (pb - pt)

        for t in yticks:
            self.line(x0, py(t), x0 + pw, py(t), width=0.35, color="#e1e4e8")
            lab = fmt_tick(t)
            self.text(x0 - 4 - self._tw(lab, 7), py(t) + 2.4, lab, size=7, color="#57606a")
        xticks, _a, _b = nice_ticks(x_lo, x_hi, 6)
        for t in xticks:
            if x_lo - 1e-9 <= t <= x_hi + 1e-9:
                self.line(px(t), pb, px(t), pb + 3, width=0.5, color="#8c959f")
                lab = fmt_tick(t)
                self.text(px(t) - self._tw(lab, 7) / 2, pb + 11, lab, size=7, color="#57606a")
        self.line(x0, pt, x0, pb, width=0.7, color="#8c959f")
        self.line(x0, pb, x0 + pw, pb, width=0.7, color="#8c959f")
        for s in series:
            pts = [(px(x), py(y)) for x, y in s["points"]]
            self.polyline(pts, width=1.3, color=s["color"], dash=s.get("dash"))
            if len(pts) <= 40:
                for x, y in pts:
                    self.rect(x - 1.6, y - 1.6, 3.2, 3.2, fill=s["color"])
        self.text(x0 + pw / 2 - self._tw(spec.get("x_label", ""), 7.5) / 2, pb + 21, spec.get("x_label", ""), size=7.5, color="#57606a")
        if spec.get("y_label"):
            self.text(self.LEFT, top + 21, spec["y_label"], size=7.5, color="#57606a")
        self.y = top + h

    def bars(self, spec):
        """Grouped horizontal bars (the PDF twin of report_theme._bars): spec = {title, desc, unit, decimals,
        groups: [{label, bars: [{name, color, value|None}]}], limit: {value, label}|None}."""
        groups = spec.get("groups") or []
        dec, unit = spec.get("decimals", 1), spec.get("unit", "")
        vals = [b["value"] for g in groups for b in g["bars"] if b.get("value") is not None]
        lim = spec.get("limit")
        top_v = max(vals + ([lim["value"]] if lim else []) + [1e-9])
        ticks, _lo, hi = nice_ticks(0.0, top_v * 1.08, 4)
        hi = max(hi, top_v)
        row_h, gap = 10.0, 7.0
        names = []
        for g in groups:
            for b in g["bars"]:
                if b["name"] not in [n[0] for n in names]:
                    names.append((b["name"], b["color"]))
        h = 30 + sum(len(g["bars"]) * row_h + gap for g in groups) + 22
        self.need(h + (30 if spec.get("desc") else 0))
        self.text(self.LEFT, self.y + 10, spec.get("title", ""), size=9.5, bold=True, color="#0b2545")
        if spec.get("desc"):
            self.y += 16
            self.paragraph(spec["desc"], size=8.0, color="#57606a")
            self.y -= 12
        top = self.y
        lx = PAGE_W - self.RIGHT
        for n, c in reversed(names):
            lx -= self._tw(n, 7.5) + 16
            self.rect(lx, top + 9.5, 8, 6, fill=c)
            self.text(lx + 11, top + 15.5, n, size=7.5, color="#32383f")
        left, right = self.LEFT + 95.0, PAGE_W - self.RIGHT - 60.0
        bw = right - left

        def px(v):
            return left + bw * v / hi

        y0 = top + 26
        y_end = top + h - 18
        for t in ticks:
            if t <= hi + 1e-9:
                self.line(px(t), y0 - 4, px(t), y_end, width=0.35, color="#cbd5e1" if t == 0 else "#e2e8f0")
                lab = fmt_tick(t)
                self.text(px(t) - self._tw(lab, 7) / 2, y_end + 9, lab, size=7, color="#57606a")
        y = y0
        for g in groups:
            lab = str(g["label"])
            self.text(left - 6 - self._tw(lab, 8, bold=True), y + len(g["bars"]) * row_h / 2 + 2.5, lab, size=8, bold=True, color="#10223f")
            for b in g["bars"]:
                v = b.get("value")
                if v is None:
                    self.text(left + 4, y + 7, "not measured", size=7, color="#57606a")
                else:
                    self.rect(left, y + 1, max(1.0, px(v) - left), 7.5, fill=b["color"])
                    txt = ("%.*f" % (dec, v)) + (" " + unit if unit else "")
                    self.text(px(v) + 4, y + 7.5, txt, size=7, color="#10223f")
                y += row_h
            y += gap
        if lim:
            self.line(px(lim["value"]), y0 - 4, px(lim["value"]), y_end, width=1.0, color="#d45f7b", dash=[3, 3])
            self.text(px(lim["value"]) - self._tw(lim["label"], 7, bold=True) / 2, y_end + 18, lim["label"], size=7, bold=True, color="#b53050")
        self.y = top + h + 6

    # ------------------------------------------------------------------ output
    def _footers(self):
        n = len(self.pages)
        saved = self.pages
        for i in range(n):
            self.pages = [saved[i]]
            self.line(self.LEFT, PAGE_H - self.BOTTOM + 14, PAGE_W - self.RIGHT, PAGE_H - self.BOTTOM + 14, width=0.4, color="#d0d7de")
            self.text(self.LEFT, PAGE_H - self.BOTTOM + 26, self.footer_text, size=7.5, color="#57606a")
            lab = "Page %d of %d" % (i + 1, n)
            self.text(PAGE_W - self.RIGHT - self._tw(lab, 7.5), PAGE_H - self.BOTTOM + 26, lab, size=7.5, color="#57606a")
        self.pages = saved

    def _face_objects(self, objs):
        """Font dictionaries of the document's face for F1 / F2, with their descriptors (and the font program, embedded, when
        its file is on this machine) added to `objs` from object 1000 on. Returns (F1 bytes, F2 bytes)."""
        f = FACES[self.face]
        out, num = [], 1000
        for bold in (False, True):
            name = f["names"][bold]
            path = find_font_file(f["files"][bold])
            ff = ""
            if path:
                try:
                    with open(path, "rb") as fh:
                        prog = fh.read()
                    data = zlib.compress(prog, 6)
                    objs[num + 1] = b"<< /Length %d /Length1 %d /Filter /FlateDecode >>\nstream\n" % (len(data), len(prog)) + data + b"\nendstream"
                    ff = " /FontFile2 %d 0 R" % (num + 1)
                except OSError:
                    ff = ""
            bb = f["bbox"]
            objs[num] = ("<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%d %d %d %d] /ItalicAngle 0 /Ascent %d "
                         "/Descent %d /CapHeight %d /StemV %d%s >>" % (name, bb[0], bb[1], bb[2], bb[3], f["ascent"], f["descent"],
                                                                      f["ascent"], 120 if bold else 80, ff)).encode()
            w = f["widths"][bold]
            widths = " ".join(str(w.get(c, 0)) for c in range(32, 256))
            out.append(("<< /Type /Font /Subtype /TrueType /BaseFont /%s /FirstChar 32 /LastChar 255 /Widths [%s] /FontDescriptor %d 0 R "
                        "/Encoding /WinAnsiEncoding >>" % (name, widths, num)).encode())
            num += 2
        return out[0], out[1]

    def save(self, now=None):
        """The finished document as bytes."""
        self._footers()
        n = len(self.pages)
        stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("D:%Y%m%d%H%M%SZ")
        objs = {}
        fonts = {"F1": "Helvetica", "F2": "Helvetica-Bold", "F3": "Courier"}
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        first_page = 8
        kids = " ".join("%d 0 R" % (first_page + 2 * i) for i in range(n))
        objs[2] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode()
        for i, (name, base) in enumerate(fonts.items()):
            objs[3 + i] = ("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % base).encode()
        extra = self._face_objects(objs) if self.face else None
        if extra:
            objs[3], objs[4] = extra
        info = "<< /Title %s /Subject %s /Author (BluForge) /Producer (BluForge pdf_writer) /Creator (BluForge) /CreationDate (%s) >>" % (
            _utf16_hex(self.title), _utf16_hex(self.subject), stamp)
        objs[6] = info.encode()
        objs[7] = b"<< >>"                                     # spare: keeps the page objects at a fixed offset
        for i, ops in enumerate(self.pages):
            content = zlib.compress("\n".join(ops).encode("latin-1"), 6)
            pn, cn = first_page + 2 * i, first_page + 2 * i + 1
            objs[pn] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources << /Font << /F1 3 0 R /F2 4 0 R "
                        "/F3 5 0 R >> >> /Contents %d 0 R >>" % (PAGE_W, PAGE_H, cn)).encode()
            objs[cn] = b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream"
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = {}
        for num in sorted(objs):
            offsets[num] = len(out)
            out += b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n"
        xref = len(out)
        size = max(objs) + 1
        out += b"xref\n0 %d\n0000000000 65535 f \n" % size
        for num in range(1, size):
            out += (b"%010d 00000 n \n" % offsets[num]) if num in offsets else b"0000000000 65535 f \n"   # unused numbers are free
        doc_id = hashlib.md5(bytes(out)).hexdigest()
        out += ("trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R /ID [<%s> <%s>] >>\nstartxref\n%d\n%%%%EOF\n" % (
            size, doc_id, doc_id, xref)).encode()
        return bytes(out)
