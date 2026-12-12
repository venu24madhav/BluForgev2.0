# 10 - Downloadable test reports (A2DP)

Files covered: `src/bluforge_report.py`, `src/report_a2dp.py`, `src/report_render.py`, `src/pdf_writer.py`; the route in `src/server.py`
(`_classic_report`, `_read_result`) and the links in `src/static/classic.js` (`reportLinks`, `resultName`). What the report contains and how
each KPI is judged is in `docs/REPORTS.md`; this page says how the code is put together. Functions are named instead of numbered by line
because these files change often.

## The idea in one picture
```
saved result  logs/classic/<stamp>_<test>_<addr>.json (+ .csv)
      |  read by the server (from the resource when the name is "<unit base>__<file>")
bluforge_report.make(json_bytes, csv_bytes, "pdf"|"html")
      |  report_a2dp.build()  ->  a MODEL: a plain dict (title, verdict, sections of tables / charts / paragraphs)
      |  report_render.render_html(model)  or  report_render.render_pdf(model)  ->  pdf_writer.Pdf
bytes + Content-Type + file name
```
Everything the report shows is in the result file. Nothing is measured or estimated at report time; the report only compares, recomputes
(to check the file) and lays out.

## `bluforge_report.py` (entry point)
* `make(json_bytes, csv_bytes, fmt, now, source_name)`: returns `(body, content_type, file_name)`. Picks the builder from `summary.test`
  (`BUILDERS`: `a2dp` and `load`), raises `ReportError` for anything else with a message the server shows (HTTP 422).
* `test_kind()`: reads `summary.test` without building anything.

## `report_a2dp.py` (the model)
* `build()`: parses the file, builds the KPI rows, the quality rows, the verdict, the sections and the charts. Returns the model.
* `_kpi_rows()` and class `_Kpis`: one row per KPI as `[name, value, criterion, status chip, note]`, grouped by bands. `_Kpis` also counts what was
  judged, reported only, not measured (this run could have measured it), and not measured by design (a real receiver's side).
* `_quality_rows()`: the measurement and file checks. Returns the rows and the names of the **hard** failures that make the result not valid.
* `_derive_failures()`: applies the limits again to the figures of the result. A PASS that this contradicts is a hard failure ("Verdict agrees
  with the limits"). The reverse (FAIL with a reason the report cannot derive, such as a lost link) is accepted: the run knew more.
* `_startup_spike()`, `_delay_intervals()`, `_interval_s()`: how the first `STARTUP_S` (3 s) compare with the rest. Flagged (the "Start-up transient" quality check, and a note on the
  worst-packet row) when the slowest packet of the run is in those seconds and the slowest later one is under `STARTUP_RATIO` (75 %) of it.
* `_weak_signal()`: intervals with an RSSI offset below 0 and the longest stretch; it becomes a sentence in the RSSI row.
* `_charts()` and `_series()`: the five charts from the interval samples; intervals without audio packets are left out of the delay charts.
* `REFERENCE`: link delay and jitter of an idle pair of our own radios per codec, copied from `docs/A2DP_DELAY.md`. Context only.
* Helpers `_dict`, `_list`, `_num`, `_fmt`, `_ms`: every field is read through them, so a result from another version, or a damaged one, shows
  "not recorded" instead of raising. `tests/test_report.py::Robustness` pins this.
* Constants `MIN_RUN_S`, `MIN_PACKETS`, `AFH_MIN_CHANNELS`, `THROUGHPUT_TOLERANCE`, `SAMPLE_MATCH_TOLERANCE`: the thresholds of the quality checks.

## `report_render.py` (HTML and PDF from the model)
* `render_html()`: one file, inline CSS, inline SVG charts (`_svg_chart`), no script, no link, no web font. Every value goes through `_e()`
  (`html.escape`). The page has print rules for A4.
* `render_pdf()`: walks the same model and calls `pdf_writer.Pdf` methods (`heading`, `paragraph`, `bullets`, `table`, `chart`, `banner`).
* Model blocks: `para` (style `label` is a bold lead-in), `bullets`, `kv` (key/value table), `table` (columns `(title, weight, align)`;
  cells are strings or dicts `{text, bold, mono, status, label}`; a row `{"group": ...}` is a band), `chart`.

## `pdf_writer.py` (the PDF)
* Tables: `_HELV`/`_BOLD` are the Helvetica and Helvetica-Bold glyph widths from Adobe's AFM files (WinAnsi codes 32-126 plus a few extras),
  which is what makes wrapping and right-alignment exact. `text_width()`, `wrap_text()` (breaks long words such as hashes), `encode_text()`
  (cp1252, with plain stand-ins such as `>=` for characters it lacks).
* Class `Pdf`: primitives (`text`, `line`, `rect`, `polyline`; coordinates from the top-left) and a flow (`heading`, `paragraph`, `bullets`, `banner`,
  `table`, `chart`, `need`, `space`). `table()` repeats its header on every page and shrinks a status chip rather than let it overflow.
  `save()` adds the "Page x of y" footers, compresses the page streams with zlib, writes the cross-reference table and returns the bytes.
* The fonts are the three every viewer has (Helvetica, Helvetica-Bold, Courier), so nothing is embedded and the file stays small.

## The route and the page
* `GET /api/classic/report/<name>.html|pdf` (`_classic_report`): validates the name (`REPORT_FILE`), reads the `.json` and `.csv` through
  `_read_result` (local file, or `CLUSTER.fetch_result` for `<unit base>__<file>`), builds the report, sends it with
  `Content-Disposition` (HTML inline unless `?download=1`, PDF as attachment), `nosniff`, and for HTML a strict Content-Security-Policy.
* `classic.js`: `showResult(sm, gdev)` and `clShowResult(sm, gdev)` add `reportLinks()` for `a2dp` and `load` results. `resultName()` turns
  `saved_as` into the file name and prefixes the unit base (`Math.floor(dev / 100) * 100`) for a resource's radio, the same naming the cluster uses.

## Engine fields the report uses (written by `job_a2dp`)
`dut` (name, class, profiles), `radio` (hci, address), `requested_duration_s`, `interval_s`, `not_measured` (for example `["xruns"]` on PulseAudio),
and `xruns_measured`. All are optional for the report, so results from before 2026-11-25 still work.

## Things I noticed
1. The reference numbers in `REFERENCE` are copied by hand from `A2DP_DELAY.md`; if that table is re-measured, change both.
2. The report layout has only been looked at as HTML source and as PDF pages rendered with poppler; it has not been opened in every browser.
3. A report for a very long run (hours) draws every interval in the charts (a polyline of a few hundred to thousands of points) but only the first 80
   rows of the sample table; the whole series is in the `.csv`.
