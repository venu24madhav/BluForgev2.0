# BluForge A2DP test: KPI specification

For the datasheet. It says what each number is, where the clock starts and stops, how it is measured and what it does not mean.
Wording is deliberate: quote the KPI names as written here.

## 1. What the test does

BluForge plays an audio file to the device under test (DUT: earbuds, headphones, a speaker or a car kit) over Bluetooth A2DP and
measures the link from its own side. A test is a **series of runs** (3 by default; use 5 to show a firmware change). Every run starts
from a disconnected DUT, so connection time is measured each time. The result shows the **median and range** of each KPI over the
runs, and each run is also kept.

**What a measurement is**: Bluetooth messages between BluForge's radio and the DUT, stamped by the Linux kernel (HCI monitor
channel, nanoseconds), plus exact byte counts. Times are accurate to about 1 ms. A figure that could not be observed is shown as
**not measured**, with the reason. It is never estimated, never shown as zero and never counted as a pass.

## 2. The KPIs

| # | KPI | Unit | Starts | Stops | Better |
|---|---|---|---|---|---|
| 1a | **Connection time** | ms | BluForge sends its connect request | The DUT is connected for audio (the A2DP connection is up, not just the radio link) | lower |
| 1b | **Ready to play** | ms | BluForge sends its connect request | Connection **and** A2DP stream setup finished: the DUT can take audio | lower |
| 2a | **Stream start: DUT answers START** | ms | BluForge sends AVDTP START | The DUT's accept answer arrives | lower |
| 2b | **Stream start: first audio accepted** | ms | BluForge sends AVDTP START | The first audio packet is accepted by the DUT's link | lower |
| 3 | **Codec** | text | | | n/a |
| 4a | **Audio delivered vs the codec's rate** | % | Whole run | | higher |
| 4a′ | Audio data delivered (raw figure behind 4a) | kbit/s | Whole run | | higher |
| 4b | **Worst interval, % of normal rate** | % | Each reporting interval after start-up, against the run's normal rate | | higher |
| 5a | **Link delay, median** (packet delivery time) | ms | An audio packet's first fragment is handed to the radio | The radio reports the packet's last fragment sent and acknowledged | lower |
| 5b | **Link delay, 99th percentile** | ms | as 5a | as 5a | lower |
| 5c | **Jitter** | ms | | | lower |
| 6a | **Disconnects** | count | | | lower |
| 6b | **Stream pauses asked for by the DUT** | count | | | lower |
| 6c | **Audio dropped by the radio** (flush events) | count | | | lower |
| 6d | **Stream active** | % of the run | | | higher |

**Definitions**
* **Connection time** (1a) and **Ready to play** (1b) use BluForge's own clock around its connect request. Radio link up comes
  about 0.25 s before 1a ends (measured on 26 Nov 2026); 1a is the time until the DUT is usable for audio, which is what a user waits for.
* **Audio delivered vs the codec's rate** (4a) is the audio the DUT's link accepted divided by the rate the agreed codec setting sends (SBC: fixed; known only for SBC, otherwise not measured). A healthy link shows about 100 to 104 %, because the count includes about 3 % packet headers. It is not the radio's capacity. A2DP is sent at the codec's rate
  (for example SBC at 44.1 kHz, joint stereo, bitpool 53 is 328 kbit/s at most), so this KPI answers "did the link keep up?"
* **Worst interval** (4b) is the lowest interval rate as a percentage of the run's normal rate, ignoring the first interval (stream
  start-up). A short stall that an average hides appears here. Needs at least 3 usable intervals, otherwise it is not measured.
* **Link delay** (5a, 5b) is per audio packet (one AVDTP/RTP packet is one L2CAP frame): median and 99th percentile over the whole
  run. The 99th percentile shows a weak receiver or retries first.
* **Jitter** (5c) is the mean of `|delay[i] - delay[i-1]|` for consecutive packets (RFC 3393 IPDV, absolute value).
* **Stream active** (6d) is the share of the run during which audio was flowing.
* **Audio dropped by the radio** (6c) counts flush events, where the radio discarded audio data it could not send.

These KPIs are **performance measurements defined by BluForge**. They are not SIG test cases. Protocol checks traceable to SIG test-case IDs are in the separate Conformance run (report section A); the A2DP report is section B.

## 3. Verdict

* A KPI with a limit is judged on the **worst run**: Stream active %, disconnects, 99th percentile link delay, jitter. The defaults
  are **stream active at least 95 %** and **no disconnects**; the link delay and jitter limits are **set by the user** (no industry limit exists).
* **PASS**: every run completed and every limit held in every run. **FAIL**: the report names the run and the reason.
* **RESULT NOT VALID**: a run's measurement cannot be trusted (incomplete radio capture, missing kernel timestamps, or the stored
  KPIs disagree with the run data). Such figures must not be used.
* KPIs without a limit are reported, not judged. Use a reference device or the previous firmware as the yardstick.

## 4. Comparing two devices or two firmware versions

Use the same place, distance, codec and number of runs. A KPI is called **better** or **worse** only when **every run of one beats
every run of the other** by more than the measurement can resolve (1 ms for times). Otherwise it says **no clear change** or
**cannot tell**. The chance of such a clean split by luck is 10 % with 3 runs against 3 and 0.8 % with 5 against 5.

## 5. Conditions recorded in every report

These do not grade the DUT; they say whether two results can be compared: the codec of every run, the DUT's firmware version and
distance (as entered), the lowest signal offset per run (RSSI offset, 0 = normal range, not dBm), the fewest radio channels in use
(20 of 79 = a busy band), and anything else using the test radio (LE scan, advertising, inquiry). An LE scan alone raised the jitter
of an idle link from 2.3 ms to 2.9-3.7 ms.

## 6. What it does not measure (say so in customer material)

* **The audio delay a listener hears.** "Link delay" is the time to cross the Bluetooth link as the host sees it. The DUT's own
  buffer, decoder and DAC are not included, and they are usually larger. Never call this figure "latency".
* **Sound quality and audible dropouts.** Needs a microphone at the DUT's output.
* **Over-the-air retries.** The radio does not report them; they show in the 99th percentile link delay.
* **Sink-side buffer under-runs.** Not observable from the sending side.
* **Bluetooth qualification or SIG conformance.** This is a performance and interoperability test, not a PTS result.
  (The separate Conformance panel checks behaviour against procedures traceable to SIG test IDs; it is also not qualification.)

## 7. Baseline, so numbers can be judged

On an idle BluForge radio pair (Intel BE200, 2026-11-22), the mean jitter of a clean link is **about 2.3 ms with AAC and 5.2 ms with
SBC**, repeatable to about 0.1 ms; the link delay moves between about 7 and 18 ms. A clean link is not zero. Judge a DUT against a
known-good result of the same codec.

## 8. Validation status (to be stated honestly)

* Built and tested on simulated hardware and synthetic radio messages, and on a radio pair of the same unit.
* **One real-device series so far** (HTWS006 earbuds, 1 m, 3 runs x 60 s, 2026-11-26): PASS, every KPI measured. The stream start
  figures were cross-checked against a separate capture read by a separate parser and agree to 0.1 ms in all three runs.
* Not yet done: more earbuds, a comparison with a sniffer for link delay and jitter, and a degraded-link run showing the KPIs move.
* Results saved by BluForge before 1.4.0 show a wrong codec bitrate ("up to 771.8 kbit/s" where the link is 328.0 kbit/s). Only
  the codec description and the "Codec's maximum bit rate" line were affected; the measured KPIs above were not. Do not use such a report as a customer sample.

## 9. Code and tests

KPI definitions and comparison: `src/a2dp_kpis.py`. Measurement: `src/acl_meter.py`, `src/delay_stats.py`. The series:
`job_a2dp_series` in `src/bluforge_classic.py`. Reports: `src/report_a2dp_series.py`. Background: `A2DP_KPIS.md`, `A2DP_DELAY.md`.
