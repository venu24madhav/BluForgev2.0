# Can the data BluForge reads from the HCI layer be trusted?

Short answer: it is **real data from our own radio, but it is not everything that happens on the air, and it is not what the earbud experiences.**
"Legit" and "complete" are different things.

## First, what HCI is (and is not)
The earbuds are reached **only over the air**, by the Intel BE200 radio. HCI (Host Controller Interface) is the boundary between BluForge
(software on the LANforge host) and **our own radio**. On these units the BE200 is attached to the host over USB inside the machine, and HCI
runs across that. So HCI is not a connection to the earbud; it is what our radio tells the host, and what the host tells our radio.
Nothing is read from the earbud except what it sends back over the air (acknowledgements, data, its AVDTP signalling).

BluForge opens the controller in two ways: exclusive access for the job that drives it, and a passive monitor that mirrors every packet
between host and controller. Packets are timestamped by the kernel when they are received.

## What kind of number is it?
| Kind | Examples | How far to trust it |
|---|---|---|
| **Observed at the host boundary** | ACL packets and bytes handed to the controller, the controller's "completed" events, AVDTP signalling (START, SUSPEND, DELAYREPORT), kernel timestamps | Exact for what crossed that boundary. Checked on hardware (below). |
| **Computed from those observations** | link delay, jitter, throughput, active share, suspended time | As good as the observations; the method is written down in `A2DP_DELAY.md`. |
| **Reported by the controller's firmware** | RSSI, link quality, the channel (AFH) map, TX power | Genuine, but it is the Intel firmware's own report. **RSSI and link quality have not been validated against a reference instrument.** |
| **Reported by the other device** | sink-reported audio delay | Only what the sink chooses to say; many do not report it. Shown as "reported", never as "measured". |
| **Not observable from the host** | the earbud's buffer, decoder and DAC; audible dropouts; baseband retransmissions; true interference at the earbud's antenna; loss to a real sink | Never invented. Shown as "not measured". |

## What it does and does not mean
* **Not fabricated.** Every figure comes from packets and events that really occurred at the host/controller boundary. Nothing is simulated or estimated.
* **Not the listener's experience.** Link delay is the time for the host to push a packet across the link. Audio latency also includes the host's
  buffer and encoder and the earbud's own buffer and decoder.
* **Timestamps are host time.** They include USB transport and scheduling. On an idle unit this is small and stable (below), but a heavily loaded
  host adds noise.
* **The controller is a black box.** Retransmissions, interference handling and some scheduling happen inside the firmware and are hidden from HCI.
  The effect shows up in delay and jitter, not as a list of retransmitted packets.
* **BLE Sniff is not an over-the-air sniffer.** It records what our radio's scanner reported while it was scanning; it can miss packets, and it does
  not capture other devices' connected traffic.

## What was checked on hardware
| Check | Result |
|---|---|
| Sender-side delay vs the receiving radio's own timestamp of the same packet (1280 and 3314 packets) | median difference +0.1 to +0.5 ms; 95 % within 1.5 ms |
| Meter integrity on a 40 s A2DP run | 8560 frames, 0 unmatched completions, 0 truncated |
| Measured throughput vs the codec's bitrate | 253 kbit/s ACL, matching AAC |
| Behaviour under impairment (DTM sweep, Wi-Fi-shaped interferer, six radios at full-band maximum power) | worst packet rose 19 to 27 ms, jitter rose, hop map shrank 79 to 20-39 channels; sender and receiver figures agreed (27.1 / 27.3 ms) |
| Saved BLE capture vs the file on the unit | byte-identical (md5), decodes in tshark |
| Known beacon sent by one radio, seen by another | 8 of 8 checks pass on both units |
| A defect the measurement itself exposed | an LE scan started by BlueZ raised jitter 2.3 to 3.7 ms; fixed, and the meter now warns about any scan during a run |

## What has not been checked
* **Any real third-party earbud, headset, phone or car kit.** All delay and jitter checks used two radios of the same unit as sender and receiver.
  Against a real sink only the sending side is visible.
* RSSI and link quality against a reference.
* Emitted interference against a spectrum analyzer.

## Built-in guard rails
* A run whose measurement is invalid (`valid: false`) or "not measured" is not a pass.
* The meter reports and warns when something else uses the radio during a run (LE scan, advertising, connection attempt, inquiry).
* Every result file records tool version, UTC start and end, host and kernel; the CSV checksum is stored in the JSON.

## How to quote it
Say "A2DP **link** delay and jitter, as measured at the host", compare a device against a **known-good baseline of the same codec** (an idle pair
has jitter about 2.3 ms for AAC and 5.2 ms for SBC, not zero), and never call it audio latency.
