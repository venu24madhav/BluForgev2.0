# Real-device reference: SD-319Pro headset, A2DP music stream

Recorded 17 Dec 2026 on 204.24 (ct523c-ab1a), radio hci0 (80:84:89:08:E2:0A, Intel BE200) as the phone/source.
Headset: SD-319Pro, 6A:EA:C1:BE:24:EB, class 0x240404 (audio headset), vendor id 0x05D6, A2DP Sink + AVRCP.
Already paired and connected before the run, so connection setup is NOT in this capture.

Command: `bluforge_classic.py --hci 0 a2dp 6A:EA:C1:BE:24:EB -t 60 --source noise --level 3 --interval 5`
(noise = full-band music-like signal; level 3 = quiet; level does not change the Bluetooth data rate.)

## Fingerprint (host side, 65 s)
| What | Value |
|---|---|
| Codec negotiated | SBC 48 kHz, joint stereo, 16 blocks, 8 subbands, loudness, bitpool 2..53 (max 357 kbit/s) |
| Bitpool used | 53 almost always (35 packets at 51) |
| Media packets | 74.9 per second, one every 13.33 ms (p5 13.25, p95 13.42, max 56.5 ms) |
| Packet size | 608 bytes L2CAP payload (5 SBC frames), one ACL fragment of 612 bytes each |
| Data rate | 364-367 kbit/s steady, no bursts (0% back-to-back packets) |
| Reverse traffic | none: the headset sent no data packets while streaming |
| Power saving | no sniff mode: the link stayed active the whole time |
| Channel map (AFH) | 20 of 79 channels in use (busy 2.4 GHz around the unit) |
| Link quality | RSSI offset -4..-8 dB, link quality 173, controller TX power 15 dBm reported |
| Host-seen packet delay | avg 16.9 ms, p95 42 ms, p99 61 ms, max 103 ms; 1 underrun; 0 disconnects |

## What this does NOT show
- The radio level: packet types (2-DH5/3-DH5), retransmissions, the headset's baseband ACKs and exact hop timing.
  Those need an air sniffer; btmon only sees the host <-> controller side.
- How a phone (rather than Linux BlueZ/PipeWire) paces SBC: the source here is our own stack, the sink is the real headset.

## Files
- `a2dp_sd319pro.btsnoop` - raw btmon capture (open with `btmon -r` or Wireshark)
- `fingerprint.json` - output of `../fingerprint_a2dp.py`
- `20261217-201216_a2dp_6AEAC1BE24EB.json/.csv` - BluForge's own KPI result for the run
- `a2dp_run.log` - console log
