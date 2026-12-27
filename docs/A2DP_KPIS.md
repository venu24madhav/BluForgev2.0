# A2DP test: the KPIs a customer gets

BluForge plays music to the device under test (any Bluetooth A2DP sink: earbuds, headphones, speakers, car kits) and measures
the link from its own side. The test is repeated (3 runs by default), each run starting from a disconnected device, so the
report shows how well every figure repeats.

## The six KPIs
| # | KPI | What it tells the device's firmware team |
|---|---|---|
| 1 | **Connection and setup**: connection time; ready to play | How fast the device connects and is ready for audio |
| 2 | **Stream start**: the device answers START; first audio accepted | How fast the device follows "play" and the first audio gets through |
| 3 | **Codec**: codec and its quality setting | What the device agreed to (SBC, AAC, ...; bitpool) |
| 4 | **Throughput**: audio data delivered; weakest interval as % of normal | Whether the device's link kept up, and its worst dip |
| 5 | **Delivery time and jitter**: median and 99th percentile; jitter | How long audio packets took to be accepted, and how steady that was. A weak receiver or retries show in the 99th percentile first |
| 6 | **Stability**: disconnects; pauses asked for by the device; audio dropped by the radio; stream active % | Whether the stream ran without interruption |

Stream start, throughput, delivery time, jitter and stability come from the Bluetooth messages between BluForge's radio and
the device, stamped by the Linux kernel (HCI monitor), and from exact byte counts. Connection time and ready to play are taken
with BluForge's own clock around its connect request (connection time ends when the device is connected for audio, not when
the radio link comes up: on the 26 Nov run that was about 0.25 s later). Times are accurate to about 1 ms. A figure that could not be observed is shown as
**not measured**, with the reason; it is never estimated, never zero, never a pass.

**Not measured** (needs a microphone at the device's output): the audio delay a listener hears, sound quality, audible
dropouts. Over-the-air retries are not reported by the radio; they show in the 99th percentile delivery time.

## Verdict
* A KPI with a limit (stream active %, disconnects, 99th percentile delivery time, jitter) is judged on its **worst run**.
* **PASS**: every run completed and every limit held in every run. **FAIL**: names the run and the reason.
* **RESULT NOT VALID**: a run's measurement was not trustworthy (incomplete radio capture, missing kernel timestamps), or the
  KPIs stored by the test do not match its own run data (the report works them out again). Such figures must not be used.
* KPIs without a limit are reported, not judged. There is no industry limit for most of them: use a reference device or the
  previous firmware as the yardstick.

## Before / after (a firmware change, or two devices)
Test both in the same place, at the same distance, with the same number of runs, then open
`/api/classic/compare/<test A>/<test B>.html` (or `.pdf`), with the result names without `.json`. For each KPI the comparison says **better**, **worse**, **no clear change** or **cannot tell**:

* A change is called only when **every run of one is better than every run of the other**, and the difference is larger than
  the measurement resolves (1 ms for times). Otherwise: no clear change.
* The report gives the chance that such a clean split happens by luck alone: 10 % with 3 runs against 3, 0.8 % with 5 against
  5. **Use 5 runs on each side to show a firmware change reliably.**
* Different codecs, distances, test radios or run lengths are flagged as **not like for like**.

## Conditions shown with every report
They do not grade the device; they say whether results are comparable: anything else using the test radio (LE scan,
advertising, inquiry), the codec of every run, the lowest signal offset per run (RSSI offset; 0 = normal range, not dBm), the
fewest radio channels in use (20 of 79 = a busy band), and whether the distance was recorded.

## Running it
* **Page:** Bluetooth Classic tab, *A2DP stream test*: set *Runs*, *Device firmware version*, *Distance*, then *Start*. The
  result box shows the KPIs (median and range) and the report links.
* **Command line:** `bluforge_classic.py --hci 0 a2dp <addr> -t 60 --runs 3 --dut-firmware 1.2.3 --distance-m 1`
* **Files:** each run is saved as an ordinary A2DP result; the series is one more file (`*_a2dpseries_*.json`) holding every
  run's data, the KPIs and the SHA-256 of each run file. Reports: `/api/classic/report/<series>.html|pdf`; comparison:
  `/api/classic/compare/<series A>/<series B>.html|pdf`.

## Code and tests
`src/a2dp_kpis.py` (KPI definitions, median and range, comparison), `src/acl_meter.py` (`start_report`: stream start time),
`job_a2dp_series` in `src/bluforge_classic.py`, `src/report_a2dp_series.py` (report and comparison). Tests:
`tests/test_stream_start.py` (stream start, exact timings), `tests/test_a2dp_series.py` (series on simulated hardware, KPI and
comparison arithmetic), `tests/test_report_series.py` (reports, refusal of altered or untrustworthy data, routes, form fields).

## Status
Built and tested on simulated hardware and synthetic radio messages (2026-11-26). **First real-device run 2026-11-26 13:05**
(HTWS006 earbuds, 1 m, 3 runs x 60 s, unit 204.24, result `20261126-130524_a2dpseries_5C3589B45593`): PASS, every KPI measured.
Cross-checked against a separate capture of the same radio traffic read by a separate parser: the stream start figures
(answer, first audio, first packet) agree to 0.1 ms in all three runs; the radio link itself came up 241-254 ms before
BluForge's connection time ended (the A2DP connection after the link), which is why connection time is described as
"connected for audio".
