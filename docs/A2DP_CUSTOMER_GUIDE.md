# BluForge music test (A2DP): customer guide

BluForge 1.4.0 · December 2026

## In one sentence

BluForge acts as the phone: it plays music to your Bluetooth product, checks that it follows the Bluetooth rules for music, and
measures how well it plays. No cables, no scripting, and a report you can read at a glance.

## Which products it is for

Products that **receive** music over Bluetooth: earbuds, headphones, speakers, soundbars and car kits.

Products that **send** music (phones, Bluetooth transmitters) are not covered by this test.

## Before you start

- The product is charged and switched on.
- It is not connected to any phone or computer (switch Bluetooth off on nearby phones it knows).
- It sits within 1 to 2 metres of the LANforge unit.
- Write down its firmware version: the report records it, and you need it to compare firmware later.
- Optional: decide your pass marks, for example "no disconnections" or "the slowest sound packets arrive within 50 ms".
- For the listening check, someone can hear the product (the test music plays quietly).

## How to run it

1. Put the product in pairing mode.
2. Open the BluForge page in a browser and go to the **Bluetooth Classic** tab.
3. Pick a radio, press **Scan**, and choose your product from the list. Press **Pair** the first time.
4. **Performance test:** in the A2DP section, set the number of runs (3 or more gives a fair picture), enter the firmware
   version, the distance and any pass marks, then press **Start A2DP test**.
5. **Rules check:** in section "A. Conformance", press **Start conformance run**. Questions such as "Do you hear the music?"
   appear at the top of the screen: answer them as they come.
6. When a test ends, open or download its report (PDF or web page).

A typical test takes 5 to 15 minutes. Results are saved on the unit and can be opened again at any time.

## What the test checks

**1. Does it follow the Bluetooth rules for music?**

- The product tells the phone correctly that it can play music.
- It accepts SBC, the standard Bluetooth sound format every music product must support, and reports which formats it offers.
- Music starts, pauses and stops when the phone asks.
- A person hears the music.

Each check is linked to the matching official Bluetooth test name, so your engineers can see what it corresponds to.

**2. How well does it perform?**

BluForge connects, plays and disconnects several times in a row and measures:

- **Connection time:** how long until the product is ready to play.
- **Start time:** how quickly music starts after play is pressed.
- **Smoothness:** whether the sound arrives steadily or in bursts that can cause stutter.
- **Drop-outs:** whether the music ever stops, cuts out or disconnects.

You can set pass marks for drop-outs, disconnections, delay and smoothness; the report then marks those pass or fail.
Connection and start times are reported for comparison.

**3. Does it hold up in real life?**

- **A crowded radio:** BluForge can add other Bluetooth traffic around the product, as in a busy office or train, and show
  whether the music still holds. This fits alongside your LANforge Wi-Fi tests.
- **New firmware against old:** test both versions in the same place. BluForge says plainly whether the new one is better,
  worse, or shows no clear change.

## What you get back

Every report opens with a short summary in plain words, then the charts and tables your engineers need. A real example
(earbuds, 3 runs):

> **Music plays well on this earbud.**
> OK: It connected and played music in 3 of 3 tries.
> INFO: It was ready to play 2.2 s after the phone started connecting.
> OK: No drop-outs: the music never stopped or disconnected.
> INFO: Sound reached the earbud in about 8 ms; even the slowest pieces took 36 ms.
> **What to do:** Nothing to fix.

Each line is marked **OK**, **PROBLEM**, **NOT SURE** or **NOT CHECKED**. Anything the test could not measure is shown as not
measured, never as a pass. The result files carry the date, the BluForge version and a checksum, so a report can be traced
back to its run.

## What it does not do

- **It is not the official Bluetooth certification.** It is a pre-check that finds problems early, before you pay a
  certification lab and before your customers find them.
- **It does not grade sound quality.** It confirms the sound arrives correctly and that a person heard it, not how good it
  sounds.
- **It does not measure the delay a listener hears** (for example lip-sync with video), only the delay across the wireless link.
- **It tests the standard SBC format in detail.** Higher-quality formats such as AAC are used and reported when both sides
  agree on them, but cannot be forced one by one.
- **It does not send deliberately broken commands** to see whether the product crashes (robustness testing).

Calls (HFP) and the product's buttons and volume (AVRCP) are tested the same way, with their own reports.
