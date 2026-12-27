# HFP: audio delay and voice quality estimate

Both figures come from one recording of about 7 s per codec, made right after the test tone (`src/hfp_voice.py`).

| Figure | What it is | What it is not |
|---|---|---|
| Audio delay of the device | Quiet sweeps go phone -> headset speaker -> headset microphone -> phone. At least 5 of 8 sweeps must agree within 3 ms, else "not measured" | Not available when the echo canceller removes the sweeps, or when the microphone cannot hear the speaker |
| Voice quality estimate | Known speech through the same codec with this call's lost packets taken out, scored by ViSQOL (MOS, 1-5) | Not the sound of the headset's microphone or speaker; the speaker direction is not covered |

Targets: delay < 90 ms, ITU-T P.383 (03/2023) clause 9.1.2.1, the sum of the headset's send and receive delay. Quality: BluForge's
own industry targets, 3.8 (mSBC) and 3.1 (CVSD). ViSQOL gives 4.1 and 3.3 for the codecs without loss.

`OWN_SHARE_MS` in `hfp_voice.py` is BluForge's own part of the round trip. It changes from call to call, so it is a range, 45 to 75 ms
for normal voice, and the delay of the device is a range too. The target is judged only when the whole range is on one side of it.
HD voice (mSBC) has no measured share yet: its report gives the round trip as "at most", which can show a pass, never a miss.

## Scoring package (optional)
ViSQOL is Apache 2.0 (Google; Python port `visqol-python`). PESQ and POLQA are not used: they need a paid licence. It is the only
part of BluForge that is not standard library, and lives in its own environment. Without it the report says "not measured".

    python3 -m venv --system-site-packages vq-venv        # next to src/
    vq-venv/bin/pip install "visqol-python[lattice]==3.8.0"

The reference speech (`src/assets/voice_reference_16k.wav`) is synthetic, made with flite (voices slt and rms).

## A full score of the headset
Needs a measurement microphone in an ear coupler at the headset's speaker and a small loudspeaker at its microphone, connected to
the unit's sound card. Not built yet.

## Two-radio check, 2026-12-23

- hci1 as the phone, hci2 as the headset, normal voice (CVSD): 8 of 8 sweeps found in all 6 calls, spread within one call 1 ms or less.
- BluForge's own share changes from call to call (94 to 140 ms), so an added 60 ms is not recovered within the 15 ms tolerance. The
  check FAILS as a single number; that is why the report gives a range.
- HD voice (mSBC): no valid result yet. After the mSBC runs hci3 receives call audio but what it sends arrives as silence, with every
  partner radio and in both roles; a radio restart and a USB reset do not help. Do not repeat the mSBC loop before hci3 is recovered.
- One way (both ends share this unit's clock), hci1 to hci2: 49 to 73 ms in 6 calls with the current sending. Holding the sending back until
  the first packet arrives made it worse (57 to 94 ms), so it was not adopted. The variation looks like it sits in the radios' own buffers.
