# Real-device check: Bluetooth Classic with a headset

BluForge 1.3.0, 2026-11-25. One real third-party headset, one short run of each check.

| | |
|---|---|
| Device tested | HTWS006 headset, `5C:35:89:B4:55:93` (A2DP sink, AVRCP, HFP) |
| Test radio | `hci0`, Intel BE200 (`80:84:89:08:E2:0A`), on resource 1.2 (`ct523c-ab1a`, 192.168.204.24) |
| Software | BluForge 1.3.0, BlueZ 5.77, PulseAudio, kernel 7.2.10+ |
| Saved runs | 16:03 to 16:07 IST (10:33 to 10:37 UTC) |
| Not recorded | the distance between the headset and the unit |

## In short
All four saved runs passed, and the result files are intact. A BluForge radio connected to a real headset it did not
make, streamed audio to it, set up a hands-free (HFP) link with it and connected and disconnected it five times in a row.

This is one headset and one short run of each check. It shows the tests work against real hardware. It is not a statement
about how good the headset is, and it is not a qualification.

## Results
| # | Check | Result | Numbers |
|---|---|---|---|
| 1 | First connection after the headset was switched on | Connected | 6.4 s |
| 2 | A2DP audio stream, 30 s (the interference stream, `load`, with a test tone) | Pass | SBC 44.1 kHz, 337 kbit/s sent, active 99.9 %, 0 disconnects, 0 stream restarts, never suspended |
| 3 | HFP service link | Pass | up in 62 ms |
| 4 | HFP audio link (SCO), 15 s | Pass | up in 39 ms; 240,000 bytes sent, 239,760 received (99.9 %) |
| 5 | Connect and disconnect, 5 times | 5 of 5 | connect 356 to 483 ms, average 415 ms |
| 6 | AVRCP volume command | Accepted | set to 32, read back as 32 in 455 ms; the effect on the headset was not confirmed |

"Pass" is the tool's own verdict. In check 2 the only limit set was "stream active at least 80 % of the time", so Pass means
the stream kept running. It does not say the delay was good; the delay figures are below.

## A2DP link delay and jitter (check 2)
2,077 audio packets of 612 bytes. Link delay is the time each packet takes to cross the link as the host sees it. It is not
the audio latency a listener hears: the host's buffer and the headset's own buffer and decoder are not in it. The headset
reported no audio delay of its own.

Compared with the idle baseline for the same codec (SBC, PulseAudio, our own two radios on this unit, from
`A2DP_DELAY.md`, 734 packets):

| | HTWS006, this run | Baseline |
|---|---|---|
| Link delay, average | 12 ms | 12 ms |
| Link delay, median | 11 ms | 12 ms |
| Link delay, 95th percentile | 23 ms | 17 ms |
| Link delay, 99th percentile | 33 ms | 18 ms |
| Link delay, worst packet | 79 ms | 33 ms |
| Jitter, average | 5.6 ms | 5.3 ms |

Typical packets take the same time as on the baseline and the jitter is about the same. The slow packets are slower: the
99th percentile is 33 ms against 18 ms, and the worst packet is 79 ms against 33 ms. During the run the radio used only 20 of
the 79 Bluetooth channels, which usually means the 2.4 GHz band was busy, and that would lengthen the slow tail. No other
BluForge job was running on the unit, but this run cannot tell whether the cause is the room, the distance or the headset.
Keep these result files as the baseline for this headset.

The stream was never suspended. The 5-second suspend seen between our own two radios on this unit did not happen with a
real headset.

## Data checks
* The meter's own integrity block is clean: 4,463 frames, 0 truncated, 0 unmatched completions, 0 impossible delays,
  kernel timestamps, `valid: true`.
* Nothing else used the radio during the run: no LE scan, advertising, connection attempt or inquiry was recorded.
* The SHA-256 of each saved CSV was recomputed on the unit and equals the checksum stored in its result file (3 of 3).
* Everything is seen from the host side of the radio. No sniffer was on the air.

## What this does not show
* **Sound.** Nobody listened to the tone and nothing was recorded, so audibility and sound quality are untested. The tone
  played at the headset's own volume, 88 of 127 (about 70 %). I had set the volume to 32 first, but the volume test puts the
  original level back when it finishes.
* **AVRCP.** The volume command was accepted by BlueZ; whether the headset changed its volume was not checked. The button
  watch (needs a person pressing buttons) was not run today.
* **A call.** Only the HFP link and its audio path were tested. No call was placed or answered.
* **Audio underruns.** They are not measured on a PulseAudio unit, and the full A2DP test (with delay and jitter limits) is
  refused here by design.
* **Repeatability and length.** One 30-second stream and one run of each other check, so there is no spread, and reconnect
  and resume and long runs were not tried.
* **Other devices.** Only HTWS006, and only SBC. The other two paired headsets did not answer (switched off or out of
  range). No phone, car kit or other codec was tried.
* **RSSI and link quality.** Classic RSSI is an offset from the ideal receive range (0 means in range), not dBm. Link
  quality (184 to 255 during the stream) is the Intel firmware's own number. Neither has been checked against a reference.

## Earlier testing on this headset
`docs/INSTALL_LOG.md` records hand tests on the same headset on 2026-10-22, before the link-delay meter and the `load` stream
existed: an AAC stream, AVRCP volume and buttons, HFP and connect cycling. I did not re-check that earlier run. Its figures
are close to today's:

| | 2026-10-22 (log entry, `hci1`) | 2026-11-25 (this run, `hci0`) |
|---|---|---|
| HFP service link | 64 ms | 62 ms |
| SCO up | 33 ms | 39 ms |
| SCO bytes sent / received | 240,000 / 239,472 | 240,000 / 239,760 |
| Connect and disconnect, 5 times | 5 of 5, connect average 1.5 s | 5 of 5, connect average 0.4 s |
| A2DP codec | AAC | SBC |

The connect time is shorter today; the cause was not investigated (different radio and different code version).

As far as the repo's records show, this is the first time the 1.3.0 link-delay meter, the `load` stream and a live
channel-map (AFH) read were run against a real sink (`INSTALL_LOG.md` on 2026-11-02: "earbuds were off";
`A2DP_DELAY.md`: "none was available").

## Suggested next steps
1. Repeat the stream three times for 60 s or more at a recorded distance, and add at least one more headset, to get a spread.
2. Run the full A2DP test (delay and jitter limits, underrun count) from a PipeWire unit against the same headset.
3. Run the AVRCP button watch with a person pressing buttons, and a real HFP call.
4. Check whether a test tone should be limited in level before it streams to a headset someone may be wearing.
5. Update the documents that still say no real device was tested: `README.md`, `QA_REPORT.md`, `DATASHEET.md`,
   `DATA_TRUST.md`, `DATA_INTEGRITY.md` and `A2DP_DELAY.md`.

## How it was run, and the files
`hci0` was reserved for Classic and released afterwards; the unit was idle again at the end. The connection and the volume
command went through the unit's BluForge API on port 5480. The three saved runs were started from the command line on the
unit with the same program the web page uses (`bluforge_classic.py`), as root. The web page's own buttons were not used.

* `--hci 0 load 5C:35:89:B4:55:93 -t 30 --source tone --interval 5`
* `--hci 0 hfp 5C:35:89:B4:55:93 --scenario slc -t 15` and the same with `--scenario sco`
* `--hci 0 cycle 5C:35:89:B4:55:93 -n 5 --gap 3`

The web page's A2DP test stopped at once on its first try because this unit uses PulseAudio (by design); it saved no result.
The volume command has no result file either; its reply was read from the API.

Result files, in `/opt/ericsson-bluforge/logs/classic/` on 192.168.204.24:

| Run | Files (`.json`, `.csv`) | SHA-256 of the CSV |
|---|---|---|
| A2DP stream | `20261125-160349_load_5C3589B45593` | `036c1d68ef96952ca438c9d4ca235db20b862d2b8b510a0b0f959ae22713c0b5` |
| HFP service link | `20261125-160429_hfp_5C3589B45593` (no CSV) | - |
| HFP audio link | `20261125-160442_hfp_5C3589B45593` | `4d572bf6b604a6de4b884c0f201b6d4ef31bf5d4920adb148630a20544cd5ed6` |
| Connect cycle | `20261125-160510_cycle_5C3589B45593` | `a76bd627c55d85048f11054967abf83534be59edfb979051f193db37d46513c5` |
