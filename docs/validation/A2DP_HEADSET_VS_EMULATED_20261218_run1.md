# Side-by-side: real SD-319Pro vs BluForge hci0 -> hci1 (18 Dec 2026, 1% volume)

Same sender (hci0, 80:84:89:08:E2:0A), same command, 60 s each, run back to back:
`bluforge_classic.py --hci 0 a2dp <addr> -t 60 --source noise --level 1 --interval 5 --codec sbc`
Unit booted with `irqpoll` (hci1 at 3 ms per command). Captured with btmon, measured with `../fingerprint_a2dp.py`.

| What | Real SD-319Pro | Emulated hci0->hci1 | Diff |
|---|---|---|---|
| Codec / bitpool max | SBC 48000 Hz, 53 | SBC 48000 Hz, 58 |  |
| Bitpool used | 53:4756 | 58:4650 |  |
| Data on air (kbit/s) | 364.8 | 378.52 | +3.8% |
| Packets per second | 75.0 | 71.91 | -4.1% |
| Packet size p50 (bytes) | 608 | 658 | +8.2% |
| SBC frames per packet | 5:4756 | 5:4650 |  |
| Gap p50 / p95 / max (ms) | 13.333 / 13.409 / 26.55 | 13.334 / 13.439 / 1706.638 |  |
| Gap stdev (ms) | 0.201 | 28.738 |  |
| ACL fragments per packet | 1:4756 | 1:4650 |  |
| Sender delay avg / p95 / p99 (ms) | 9.175 / 17.55 / 23.45 | 11.417 / 15.25 / 17.55 |  |
| Jitter avg (ms) | 3.049 | 4.745 |  |
| AFH channels in use | 20-20 | 30-57 |  |
| RSSI offset / link quality | -9.42 / 255.0 | -84.0 / 255.0 |  |
| Mode changes (sniff) | 0 | 0 |  |
| Underruns / disconnects | 1 / 0 | 1 / 0 |  |
| Result | PASS | PASS |  |

## Reading it
- **Same traffic shape.** Same codec (SBC 48 kHz), same 5 SBC frames per packet, one ACL fragment per packet,
  packets every 13.33 ms, no power-save. Data rate within 4% (379 vs 365 kbit/s).
- **Bigger packets on the emulated link** (658 vs 608 bytes) because hci1's Linux sink allows SBC bitpool 58 and
  the headset 53. Capping the bitpool at 53 would make the packets identical.
- **Two stalls in the emulated run** (1.0 s at 22 s, 1.7 s at 27 s) explain the 4% lower packet rate and the big stdev.
  They coincide with an SSH login to the unit (13:51:35) and several systemd reloads (13:51:17-40) by another session;
  BluForge's own 5 s samples were also late then, while packet delay stayed under 18 ms. So the host paused, not the
  radio link. Not proven; a repeat on a quiet unit should show no gaps.
- **Delay**: emulated is tighter (p99 18 vs 23 ms), as expected for two radios in one box.
- **Channel map**: the headset used 20 channels; the emulated link 30-57, narrowing over the run as it learned the busy
  channels. Different receivers judge channels differently.
- **RSSI -84** on the emulated link is the same as before the fix: one card may have a weak or missing antenna. Check physically.

## Verdict
At 1% volume, an emulated music link between two BluForge radios matches this real headset's on-air traffic
pattern within a few percent. Remaining differences: bitpool cap (fixable in BluForge), host stalls under other load,
and the emulated link's wider channel map.
