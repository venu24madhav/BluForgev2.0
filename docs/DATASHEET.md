# BluForge: Bluetooth test and interference tool for LANforge

**Put realistic Bluetooth load on your Wi-Fi test bench, and measure how a Bluetooth link behaves, using the LANforge units you already own.**
Version 1.4.0. One web page. No extra hardware. No scripting.

## Why it exists
2.4 GHz Wi-Fi shares the air with Bluetooth earbuds, speakers, car kits, keyboards and beacons. BluForge turns the Intel BE200 radios in your
LANforge units into Bluetooth test radios, so coexistence can be tested the same way every time.

## What you can do
| | |
|---|---|
| **Interference** | BLE test modes (single channel, sweep, hop, Wi-Fi-channel shaped, full band), advertising floods, and realistic Classic traffic: A2DP audio, file transfer, video, keyboard and mouse. |
| **Advertise** | Spec-correct BLE advertising: the four legacy PDU types and five beacon profiles (iBeacon, Eddystone UID and URL, AltBeacon, a generic sensor). |
| **BLE Sniff** | Survey every device advertising nearby; record what the radio hears to a `.pcap` that opens in Wireshark. |
| **Bluetooth Classic** | Test a device under test (earbuds, speaker, car kit): pair and connect, A2DP stream, AVRCP, HFP call, connect/disconnect cycling. |
| **A2DP link delay and jitter** | Per-packet delay and jitter from kernel timestamps, with a known-good baseline (idle pair: AAC jitter about 2.3 ms, SBC about 5.2 ms). |
| **A2DP KPIs** | Connection, stream start, throughput, link delay, jitter and stability, over repeated runs, with PASS/FAIL limits. Exact definitions and limits of the numbers: `A2DP_KPI_SPEC.md`. |
| **Test reports** | Download a PDF or HTML report of every music (A2DP), call (HFP) and button/volume (AVRCP) test. Page one says in plain words whether the product works and what to do; charts and the detail follow for engineers. |
| **Cluster** | On a LANforge manager, one page lists and controls the radios of every clustered unit that runs BluForge (`1.1.hci0`, `1.2.hci1`, ...). |

## Why it is trustworthy
* Talks to the controller directly over raw HCI; every radio is handed back to BlueZ when a job ends.
* Results say what they measure and what they do not. A run that could not measure something says "not measured", never a pass.
* Result files carry the tool version, UTC times, host and kernel; CSV checksums are recorded in the JSON.
* About 600 hardware-free tests, plus a written QA report that lists open findings. See `QA_REPORT.md` and `DATA_TRUST.md`.

## Requirements
LANforge unit (Linux) with Intel BE200 radios; Python 3 (standard library only); PipeWire or PulseAudio for Classic audio tests. A manager and its resources
need BluForge installed on each. Offline installer included.

## Know the limits
* Profile tests (A2DP, AVRCP, HFP) have been run against a real third-party earbud (December 2026: music, calls with both voice codecs,
  buttons and volume). Other earbuds, speakers and car kits have not been tried yet; phones and other devices that send audio are not tested.
* "Link delay" is the delay of the Bluetooth link as the host sees it. It is **not** the audio latency a listener hears.
* No login, plain HTTP: use on an isolated lab network.
* On a unit with real PulseAudio (not PipeWire) the A2DP test cannot count audio underruns: it reports them as "not measured" and does not judge them.
* Not a Bluetooth qualification tool, and not a calibrated emulator of any specific device.
