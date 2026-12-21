# Real-device validation: does a BluForge link look like a real Bluetooth device?

Method: record a real device's traffic with btmon, record BluForge's radio-to-radio emulation of the same
traffic the same way, and compare both with `tools/fingerprint_a2dp.py` (packet rate, size, timing, SBC
bitpool/frames, delay, channel map).

| File | What |
|---|---|
| SD319PRO_REFERENCE_20261217.md | Reference: SD-319Pro headset receiving A2DP music from hci0 |
| A2DP_HEADSET_VS_EMULATED_20261217.md | First comparison, hci1 found slow (IRQ 16 disabled at boot), reverse test, fix with `irqpoll` |
| A2DP_HEADSET_VS_EMULATED_20261218_run1.md | Side by side at 1% volume after the fix |
| A2DP_HEADSET_VS_EMULATED_20261218_run2.md | Repeat: emulated link clean, real headset degraded (real devices vary run to run) |

The raw btmon captures are kept on the test unit (Desktop/BluForge/recordings/) and are not published:
they contain other people's devices and pairing material (see .gitignore).

Usage: `python3 tools/fingerprint_a2dp.py capture.btsnoop [--index 0] [--json out.json]`
