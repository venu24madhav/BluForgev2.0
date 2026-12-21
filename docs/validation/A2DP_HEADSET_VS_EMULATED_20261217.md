# A2DP music stream: real headset vs BluForge radio-to-radio emulation

17 Dec 2026, 204.24. Same sender (hci0), same command (`a2dp -t 60 --source noise --level 3 --interval 5`),
same 60 s, captured with btmon, measured with `fingerprint_a2dp.py`.

- Real: hci0 -> SD-319Pro headset (`sd319pro_20261217_2012/`)
- Emulated: hci0 -> hci1 (`emulated_hci0_to_hci1_20261217_2015/`), SBC forced; plus one run left at default codec (`aac_default/`)

## Result: the emulated link does NOT look like the real headset

| What | Real SD-319Pro | Emulated hci0->hci1 (SBC) | Emulated (default) |
|---|---|---|---|
| Codec | SBC, bitpool max 53 (357 kbit/s) | SBC, bitpool max 58 (387 kbit/s) | AAC (headset can't do AAC) |
| Bitpool actually used | 53 | **12** most of the time (encoder backed off) | n/a |
| Air data rate | **367 kbit/s** | **38 kbit/s** (10x less) | 28 kbit/s |
| Packets per second | 75, one every 13.3 ms | 8, one every ~105 ms (p95 208 ms) | 18 |
| SBC frames per packet | 5 | 15 | n/a |
| Steadiness | very regular (stdev 1.9 ms) | irregular (stdev 51 ms, gaps up to 823 ms) | irregular |
| Packet delay at sender | avg 17 ms, p95 42 ms | **avg 485 ms, p95 624 ms** | avg 212 ms |
| One-way delay hci0->hci1 | n/a | avg 1004 ms, 0% loss | avg 627 ms, 0% loss |
| Reverse/control traffic | none | some AVDTP/AVRCP signalling | some |
| AFH channels in use | 20 of 79 | 57-63 of 79 | 61-66 |
| RSSI offset / link quality | -4..-8 / 173 | -84 / 255 | -84 / 255 |
| Disconnects / loss | 0 / - | 0 / 0% | 0 / 0% |

## What it means
1. **The emulated link puts ~10x less traffic on air than a real headset.** As interference it would badly
   under-represent a music headset. The audio "passes" (no loss, no disconnect) but only because PipeWire's
   SBC encoder cut its bitpool from 53 to 12 to keep up.
2. **The bottleneck is the hci0->hci1 path, not the codec.** Sender-side delivery takes ~500 ms per packet,
   so the encoder throttles. This fits the known hci1 slowness on this unit (every HCI command ~150-210 ms vs
   ~2 ms on hci0; its USB host controller shares IRQ 16). Not yet proven: hci1 could be swapped/tested in
   another slot, or another radio pair used.
3. **Codec must be pinned to what the real device uses.** Left alone, two Linux radios pick AAC; the headset uses SBC.
4. **AFH differs** (20 vs ~60 channels). Same room, different picture: the receivers classify channels differently,
   and the hci0->hci1 link may be short-range enough to tolerate busy channels. Worth watching, not a bug yet.
5. **RSSI -84 between two radios in the same box** is suspicious (headset across the room reads -6).
   Possible antenna/cabling issue on one card; check physically.

## Next steps (proposed)
- Find why hci0->hci1 is slow: run hci1->hci0 (reverse) and, if possible, move hci1's card to another slot.
- Make BluForge's "music headset" profile pin SBC bitpool 53 / 48 kHz and *alarm* when the achieved air rate
  falls well below the reference (367 kbit/s) instead of silently passing.
- Repeat with a phone as source (needs an air sniffer to see the phone side).

## Reverse test: hci1 -> hci0 (17 Dec, `emulated_hci1_to_hci0_20261217_2025/`)
SBC could not be forced in this direction (hci0's sink rejected hci1's SBC SET_CONFIGURATION, "Configuration not
supported"; two failed attempts kept in `failed_attempt/`), so both directions are compared with the default codec,
AAC (target 320 kbit/s VBR).

| What | hci0 -> hci1 (AAC) | hci1 -> hci0 (AAC) |
|---|---|---|
| Data on air | 28 kbit/s | **9 kbit/s** |
| Packets per second | 18 | 6 |
| Gap between packets p50 / p95 / max | 99 / 103 / 314 ms | 105 / 312 / 936 ms |
| Sender: controller reports packet done (avg / p95) | 212 / 210 ms | **613 / 936 ms** |
| True one-way delay, sender -> receiver's host (avg / p95) | **627 / 621 ms** | **37 / 117 ms** |
| Loss | 0% | 0% |

### Diagnosis
- When **hci1 receives**, packets take ~600 ms to reach the host. When **hci1 sends**, packets reach hci0 in ~37 ms
  (the air link is fine) but hci1 takes ~600 ms to *report* them done, so the sender throttles.
- So the slow part is **hci1's controller -> host direction** (events and incoming data over USB), not the radio link
  and not BluForge's code. It matches every HCI command on hci1 taking ~150-210 ms (the Command Complete *event*
  is late) and hci1's USB host controller (OHCI, usb5) sharing IRQ 16 with usb4 and the SMBus.
- Any emulated link that uses hci1, in either direction, is starved. hci0 alone (real headset test) is normal.

### Recommended
1. Move hci1's BE200 to another USB port/controller (or swap cards) and re-run hci0 -> hci1; expect ~360 kbit/s SBC.
2. BluForge: refuse or warn on a radio whose HCI command round-trip is above ~20 ms (cheap check at start-up), and
   fail a "music headset" emulation whose air rate falls far below the reference.
3. Pairing side effect: hci1 had hci0 stored as dual-mode and tried BLE instead of Classic; re-pairing from hci1 fixed it.

## After the fix: hci0 -> hci1 with `irqpoll` (18 Dec, `emulated_hci0_to_hci1_irqpoll_20261218_*/`)
Fix: kernel boot option `irqpoll` (added to the 7.2.10+ entry in /boot/grub2/grub.cfg). IRQ 16 is no longer
disabled at boot; hci1 answers commands in 3 ms (was 206 ms). Same test, SBC forced.

| What | Real SD-319Pro | Emulated BEFORE fix | Emulated AFTER fix |
|---|---|---|---|
| Data on air | 364 kbit/s | 39 kbit/s | **395 kbit/s** |
| Packets per second | 74.9 | 8.3 | **75.0** |
| Gap between packets p50 / p95 / max | 13.33 / 13.42 / 56.5 ms | 105 / 208 / 823 ms | **13.33 / 13.44 / 16.3 ms** |
| SBC frames per packet | 5 | 15 | **5** |
| Bitpool used | 53 | 12 (backed off) | 58 |
| Packet size (L2CAP payload) | 608 B | 568 B | 658 B |
| Sender delay avg / p95 / p99 | 17 / 42 / 61 ms | 485 / 624 / 831 ms | 11 / 15 / 17 ms |
| One-way delay hci0 -> hci1 | n/a | 1004 ms | 11 ms, 0% loss |
| AFH channels in use | 20 | 57-63 | 22-41 |
| Disconnects | 0 | 0 | 0 |

### Verdict
The emulated music link now has the same shape as the real headset: same packet rate (75/s), same 13.33 ms
timing, same 5 SBC frames per packet, steady. It runs about 8% hotter (395 vs 364 kbit/s) because hci1's
Linux sink offers SBC bitpool up to 58 where this headset offers 53. To match a specific headset exactly,
cap the bitpool to that device's value (53 here). The emulated link is cleaner (lower delay) than the real one,
as expected for two radios in one box; a real headset across the room adds delay spikes and a narrower channel map.

### Still to do
- Make `irqpoll` part of every shipping unit's setup and check `dmesg | grep "Disabling IRQ"` is empty.
- Optional: a "headset profile" that pins SBC bitpool 53 / 48 kHz so emulated == reference within ~1%.
- Repeat for a call headset (HFP) and a keyboard (HID) to cover the other device types.
