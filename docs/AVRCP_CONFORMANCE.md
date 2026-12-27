# BluForge: AVRCP profile validation

## 1. What it is

The AVRCP test checks how a Bluetooth device (headset, earbud, speaker) behaves as an **A/V Remote Control** device.
The BluForge unit plays the phone. The device under test (DUT) is checked in both AVRCP roles it may have:

* **Target (TG)**: the DUT receives commands, for example "volume up" from the phone.
* **Controller (CT)**: the DUT sends commands, for example "play" when you press its button.

It works the same way as the A2DP test ([CONFORMANCE.md](CONFORMANCE.md)): BluForge runs its own procedures, records
the HCI traffic, decodes the AVCTP / AV/C / AVRCP messages from that trace, judges each message against the
specification, and then gives a verdict for each Bluetooth SIG AVRCP test-case ID.

The same limits apply as for A2DP: **BluForge is a pre-compliance tool, not a Validated Test System**, and a PASS is
not a qualification result. Only the SIG test-case IDs are used; the procedures and wording are BluForge's own.

### Sources

| Document | Used for |
|---|---|
| AVRCP specification v1.6.3 | every check (sections are cited in each check's name and in the report) |
| AVRCP Test Suite (TS) p23 | which test-case IDs exist and what each one is about |
| AVRCP ICS p20 | role and feature conditions |
| TCRL package 105p1 (Traditional.TCRL.p50) | the list of 139 active AVRCP test-case IDs |

## 2. How to run it

1. Pair and connect the DUT on the Classic tab, and reserve the radio for Classic.
2. Open **B. AVRCP profile validation**, pick the procedures (all by default) and the operator mode.
3. Press Start. With operator mode **GUI**, BluForge asks you to press buttons on the DUT or to make it connect /
   disconnect. With **none**, those assisted procedures are skipped (NOT RUN).
4. When it is done, open the report (HTML), or download the trace (`trace.btsnoop`, opens in Wireshark).

Results are saved in `logs/conformance/<time>_<ADDRESS>_avrcp/` (report.json, report.html, report.pdf, testcases.csv,
trace.btsnoop). Command line: `bluforge_classic.py --hci 0 avrcp-conformance <ADDRESS> [--procedures ...]
[--operator none|tty|gui]`.

Note: the run releases and re-creates the connection to the DUT several times, so any audio playing to it stops briefly.

## 3. Procedures

| Procedure | Who acts | What is checked | Spec |
|---|---|---|---|
| AVRCP SDP records | auto | TG and CT records: service classes, L2CAP PSM 23 + AVCTP with version, profile descriptor with version, Supported Features present, at least one category, no reserved bits, browsing / cover-art descriptors when claimed | 8, Tables 8.1, 8.2 |
| Control channel set up by the tester | auto | the DUT accepts the AVCTP control channel BluForge opens | 4.1.1, 4.1.2 |
| GetCapabilities answered (TG) | auto | STABLE within TMTP (1000 ms), capability ID echoed, count matches, only defined events, category 2 Target lists VOLUME_CHANGED | 6.4.1, Table 4.5 |
| Notifications answered (TG) | auto | first answer INTERIM (never CHANGED first) within TMTP, event ID echoed, volume is 7 bits | 6.7.2, 6.13.3 |
| PASS THROUGH to the DUT (TG) | auto | for each claimed category, the mandatory keys (cat 1: play, stop; cat 2: volume up, down) pressed and released: ACCEPTED, echoed, within TRCP (100 ms) | 4.6, Table 4.7, 6.2 |
| Absolute volume (TG) | auto | SetAbsoluteVolume to a new value and back: ACCEPTED, one 7-bit parameter, within TMTC (200 ms), no CHANGED after our own command | 6.13.2, 6.13.3 |
| Buttons on the DUT (CT) | operator | the operator presses media buttons; each press released within 2 s, addressed to the panel subunit, each claimed category used | 4.6, Table 4.8 |
| Control channel released by the tester | auto | AVCTP channel closed when BluForge releases AVRCP | 4.1.1, 4.1.2 |
| Control channel set up by the DUT | operator | the DUT opens AVCTP itself | 4.1.1, 4.1.2 |
| Control channel released by the DUT | operator | the DUT closes AVCTP (or the link) itself | 4.1.1, 4.1.2 |
| Commands the DUT sent (CT) | auto | every command the DUT sent in the run: SIG company ID, parameter lengths, defined capability / event IDs, 7-bit volume, UNIT/SUBUNIT INFO as STATUS, never the IPID bit | 4.3.1, 6.4.1, 6.7.2 |

Timings are measured at the tester's HCI, so they include the radio link; the spec timers are for the DUT alone.

## 4. Test-case coverage

Of the 139 AVRCP test cases in the TCRL, 17 are fully covered, 8 partly, and 114 are listed as **not supported** with
a reason. Each row of the report's test-case table says which procedure and which check decided it.

Main reasons for the gaps:

* **BlueZ only sends valid commands.** The tester side is the stock BlueZ AVRCP stack, so BluForge cannot send
  malformed or unusual commands (invalid PDUs, wrong company IDs, fragmented messages, UNIT INFO from the tester...).
  These need BluForge's own AVCTP sender, a later step.
* **Browsing, media player selection, cover art, player settings, now-playing lists.** Not supported by the speakers
  and earbuds this tool is aimed at, and not reachable through BlueZ's controller API.
* **Test cases where the DUT must do something specific** (for example change its own player state) are marked
  NOT RUN when it did not happen during the run, instead of failing.

A test case is **NOT APPLICABLE** when the DUT has no record for that role, or does not claim the category the test
case is about (for example the category 1 PASS THROUGH test on a speaker whose Target is category 2 only).
