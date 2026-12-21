# Repeat: real SD-319Pro vs BluForge hci0 -> hci1 (18 Dec 2026, 1% volume)

Same commands as compare_20261218_1349 (60 s each, SBC, --level 1), run back to back. "1st" columns are that earlier pair.
hci0<->hci1 had to be re-paired first (hci1 refused AVDTP with "Permission denied": stale keys); first failed attempt kept in emulated/failed_attempt/.

| What | Headset (1st) | Headset (now) | Emulated (1st) | Emulated (now) |
|---|---|---|---|---|
| Data on air (kbit/s) | 364.8 | 299.19 | 378.52 | 394.88 |
| Packets per second | 75.0 | 60.0 | 71.91 | 75.02 |
| Packet size p50 (B) | 608 | 631 | 658 | 658 |
| Bitpool used | 53 | 47 | 58 | 58 |
| SBC frames per packet | 5 | 6 | 5 | 5 |
| Gap p50 / p95 / max (ms) | 13.333 / 13.409 / 26.55 | 16.0 / 30.002 / 161.308 | 13.334 / 13.439 / 1706.638 | 13.333 / 13.444 / 14.054 |
| Gap stdev (ms) | 0.201 | 8.621 | 28.738 | 0.069 |
| Delay avg / p95 / p99 (ms) | 9.175 / 17.55 / 23.45 | 38.215 / 96.95 / 134.95 | 11.417 / 15.25 / 17.55 | 11.576 / 15.35 / 16.65 |
| Jitter avg (ms) | 3.049 | 10.363 | 4.745 | 4.638 |
| AFH channels | 20-20 | 20-20 | 30-57 | 22-34 |
| RSSI offset | -9.42 | -12.75 | -84.0 | -84.0 |
| Underruns / disconnects | 1 / 0 | 1 / 0 | 1 / 0 | 1 / 0 |
| Result | PASS | PASS | PASS | PASS |

## Reading it
- **Emulated link: clean and repeatable.** No pauses this time (largest gap 14 ms, stdev 0.07 ms), 75 packets/s,
  395 kbit/s, same as the irqpoll run earlier today. This supports the earlier explanation that the 1.0/1.7 s gaps
  in the first pair came from other activity on the unit, not from the radios.
- **Real headset: worse this time.** Its signal was weaker (RSSI offset -11..-16, was -6..-9), packet delay rose
  (avg 38 ms, p99 135 ms), and the sender's SBC encoder backed off: bitpool moved between 37 and 52 (mostly 41-49)
  and packed 6-7 frames per packet, so the rate fell to 299 kbit/s with 60 packets/s. That is what a real headset
  does when the link gets harder (moved, turned, someone in between, busier 2.4 GHz).
- **So the real device is not one fixed point.** Across two runs 30 minutes apart, the same headset gave 365 and
  299 kbit/s. The emulated link always looks like the headset on a good day.

## What this means for BluForge
To be realistic, a "music headset" emulation should offer more than the best case:
1. **Good link**: bitpool 53, 75 packets/s, ~357 kbit/s (matches the 1st headset run).
2. **Degraded link**: bitpool around 40-47, 6 frames per packet, ~60 packets/s, ~300 kbit/s, with more delay
   (matches this run).
Both are within reach by capping the receiver's bitpool; the delay/retransmission part needs real distance or an
attenuator between the two radios.
