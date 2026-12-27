# Downloadable test reports

After an **A2DP stream test** or a **realistic interference stream** BluForge can give you a report of the run as a **PDF** or as one
self-contained **HTML** file: the KPIs (link delay, jitter, RSSI, throughput and more), each one checked against the limit you set (or
reported without one), the checks that say whether the measurement and the result file can be trusted, charts, and the raw sampling
rows. A report for connect cycling is the next step; it will use the same machinery (see "Adding a report").

## The A2DP report (since 2026-12-27)
An A2DP test (one run or a series) now gives the customer report of `src/report_a2dp_customer.py`: a KPI strip, *Key Observations*, connection
timing per phase, connection details, stream and throughput with ACL packet counts and sizes, then the graphs. Averages only, and no
PASS / FAIL. It replaces the layout described below for A2DP tests; that layout is still used for the interference stream, and for an
A2DP test in which no run gave data. Profile checks without a streaming test keep their own report. *Key Observations* lists what was
found on the device or the link, and any result that must not be used. It does not list what BluForge did not test.

**Packet capture.** Every A2DP run saves `logs/classic/<run>.pcap` (HCI, opens in Wireshark). Download it with *Test 1 packets (PCAP)* next to the
report links, or from `/api/classic/result/<run>.pcap`. Link keys, PIN codes and pairing keys are replaced by zeros; the audio and the Bluetooth
addresses are in it. A capture stops at 200 MB, and none is made when less than 1 GB of disk is free; the test itself goes on.

**Font.** The PDF is set in Century Gothic. The font is embedded only when its files are on the unit (`pdf_writer.FONT_DIRS`); otherwise the
reader's computer supplies it or a similar one.

## The AVRCP and HFP reports (since 2026-12-28)
An AVRCP or HFP validation run gives a report in the same style (`src/report_avrcp_customer.py`, `src/report_hfp_customer.py`). Times, packets and
commands are read from the run's packet capture. These come from the run instead: what the person at the device answered, which calls worked, and the
HFP voice quality (an estimate) and audio delay. Older runs open in this style too. A run whose capture has no AVRCP or hands-free exchange keeps the
profile report. The AVRCP run sets the volume 10 times, so its answer time is an average.

**Packet capture.** Every validation run (A2DP, AVRCP, HFP) has *Packets (PCAP)* next to its report links, or `/api/conformance/run/<run>/packets.pcap`.
Link keys, PIN codes and pairing keys are replaced by zeros in every download, `trace.btsnoop` too. An HFP capture holds the voice audio of the test.

## Getting one
* **On the page:** when a run finishes, its result box (Bluetooth Classic tab, and the line under *Realistic interference*) ends with
  `Report: View (HTML) | Download HTML | Download PDF | Result (JSON) | Samples (CSV)`.
* **By address:** `/api/classic/report/<result>.html` (opens in the browser; add `?download=1` to save it) or `/api/classic/report/<result>.pdf`.
  `<result>` is the file name in `logs/classic/` without its extension, for example `20261125-160349_load_5C3589B45593`. On a
  manager page a resource's result is named `<unit base>__<result>` (resource 1.2 is `100__...`); the page's links already do this.
  ```bash
  curl -o run.pdf http://192.168.206.99:5480/api/classic/report/100__20261125-160349_load_5C3589B45593.pdf
  ```
* A manager builds the report itself from the result file it fetches from the resource, so a resource needs no new code for this.
* The report is built from the saved `.json` (and checked against the `.csv` when it is there); nothing about it is stored. Any older
  result of version 1.3.x works; a field a version did not write is shown as "not recorded".

## What is in it
1. **Result bar:** PASS / FAIL (A2DP test), OK / FLAGGED (interference stream, which never judges the receiver), or **RESULT NOT VALID**,
   with the reasons, and a line for what was not measured or only reported.
2. **Test setup:** device (name and address), radio, unit, times, duration, codec, test signal, sound server, and the limits used.
3. **KPI validation:** every KPI with its value, its criterion and a status (below).
4. **Measurement quality checks:** is the measurement, and the file, trustworthy (below).
5. **Context:** the same codec on an idle pair of our own radios (SBC and AAC, from `A2DP_DELAY.md`), for reading the numbers. Never a limit.
6. **Charts:** link delay, jitter, throughput, RSSI offset and link quality per sampling interval.
7. **Events** during the run, the **interval samples**, **how to read the report**, and **source and integrity** (SHA-256 of the result file and
   of its samples file, tool version, when the report was made).

## KPIs and how each is judged
A limit is judged only when you set it (the A2DP test's *PASS if...* fields); otherwise the KPI is reported with the status INFO and
the result bar says so. The interference stream judges nothing about the receiver.

| KPI | Judged against | Notes |
|---|---|---|
| Stream active share | `min_active_pct` | Worse of the sampled transport state and the stream signalling on the air |
| Disconnects | `max_disconnects` (test only) | Reconnects and their times are reported |
| Stream suspended by the receiver | none expected; WARNING if any | AVDTP SUSPEND from the receiver |
| A2DP setup time | - | Start to sink ready |
| Audio underruns (xruns) | `max_xruns` (test only) | **Not measured on PulseAudio** (it cannot count them): shown as NOT MEASURED, never as zero or a pass |
| Link delay: average, median, 95th, **99th**, worst | p99 against `max_delay_ms` | Host-observed, whole milliseconds (accurate to about 1 ms). **Not the audio latency a listener hears** |
| Link jitter: **mean**, 95th, worst, RFC 3550 | mean against `max_jitter_ms` | Mean absolute difference in delay between consecutive packets |
| Controller flush events | none expected; WARNING if any | The controller dropped queued audio |
| Packet loss | - | Counted only with an internal receiver; otherwise NOT MEASURED (a real receiver's side is not visible) |
| Delay reported by the sink | - | What the receiver says, labelled as reported |
| ACL throughput sent / completed, totals, codec maximum | - | Exact byte counts from the HCI monitor |
| RSSI (offset) | `min_rssi` | An offset from the controller's golden receive range (0 = in range), **not dBm**. The note names the weak-signal stretches (how many intervals were below 0 and the longest one) |
| Link quality, transmit power | - | The controller's own figures, not validated against a reference |
| Hop channels in use (AFH) | WARNING at 20 of 79 | The specification keeps at least 20: 20 means the band was as busy as the controller can handle |

Status chips: **PASS** (judged, within the limit), **FAIL** (judged, outside it), **WARNING** (reported, worth attention), **INFO**
(reported, no limit), **NOT MEASURED** (this run could not observe it; the reason is given) and **N/A**.

## Measurement quality checks
| Check | What it tests | If it fails |
|---|---|---|
| HCI capture complete | frames, truncated frames, unmatched completions, backlog | **not valid** |
| Timestamps trustworthy | kernel clock, impossible delays, orphan fragments | **not valid** |
| Link delay measurement valid | the meter's own `valid` flag | **not valid** (warning if no delay was measured) |
| No other use of the radio | LE scan, advertising, connection attempt, inquiry on the radio of the link | warning, with the share of the run |
| Run long enough | at least 30 s | warning: p99 and the worst packet rest on few packets |
| Enough audio packets | at least 500 delay samples | warning |
| Start-up transient | the slowest packet of the run is in the first 3 s and clearly slower (under 75 %) than any later one | warning: the worst packet, and a little of the 99th percentile, include the stream start-up |
| Radio readings present | RSSI and link quality in at least 90 % of the intervals | warning |
| Throughput counted exactly | HCI-monitor bytes, not hciconfig counters | warning |
| Controller completed what was sent | sent and completed kbit/s within 5 % | warning |
| Result file layout known | schema 2 | warning |
| Samples file checksum | SHA-256 of the `.csv` equals the one stored in the result | **not valid** (not checked when the csv is not supplied) |
| Summary agrees with the interval samples | RSSI, link quality, TX power and the three throughput series recomputed from the rows | **not valid** |
| Verdict agrees with the limits | the limits are applied again to the figures; a PASS that violates them is refused | **not valid** |
| Run completed as requested | duration against the requested one (recorded since 2026-11-25) | warning |

A **hard** failure (marked not valid) replaces the result bar with **RESULT NOT VALID**: the figures must not be used. This follows the rule
in `DATA_INTEGRITY.md`: a measurement that cannot be trusted is never a pass.

## What it never does
It does not estimate. Audio latency a listener hears, what the receiver did with the audio and over-the-air retransmissions are listed as
**not measured by design**, with the reason. It does not invent limits: there is no industry limit for link delay or jitter, so the limits are
the operator's, ideally set from a baseline of the same codec (`A2DP_DELAY.md`, "Using it").

## Files
| File | Job |
|---|---|
| `src/report_a2dp.py` | Result file -> report model (a plain dict): KPIs, statuses, quality checks, charts, notes |
| `src/report_render.py` | Model -> one self-contained HTML file (inline CSS and SVG, no script, no network) or a PDF |
| `src/pdf_writer.py` | A small PDF writer (A4, standard fonts, tables, charts, page flow); standard library only |
| `src/bluforge_report.py` | The entry point: `make(json_bytes, csv_bytes, "pdf"|"html")` |
| `src/server.py` | `GET /api/classic/report/<result>.html|pdf` |
| `src/static/classic.js` | The report links in the result boxes |

**Adding a report** for another test (HFP, AVRCP, cycling): write `report_<name>.py` with a `build(json_bytes, csv_bytes, now, source_name)` that returns
the same kind of model, add it to `BUILDERS` in `bluforge_report.py`, and add the links for that test in `classic.js`. The renderers need no change.

## Safety
Everything that comes from a result file is escaped in the HTML (a Bluetooth device chooses its own name, so it is not trusted); the HTML is sent
with a strict Content-Security-Policy and has no script. A report name must match `[A-Za-z0-9_.-]` (optionally `<digits>__` first) and end in
`.html` or `.pdf`, so a path cannot be reached. Cross-site pages cannot fetch it (the same-site rules of `ACCESS_CONTROL.md` apply).

## Tests
`tests/test_report.py` (62 tests): the PDF writer (wellformed file, metrics, wrapping), the model on a **real** result
(`tests/data/htws006_load_20261125.json/.csv`, a 30 s stream to a real headset) and on that result with fields changed (limits, untrustworthy
delay, changed samples file, a PASS that breaks its limits, odd or missing fields), the start-up flag and the weak-signal note, the HTML (self-contained, balanced, escaped) and the route.
