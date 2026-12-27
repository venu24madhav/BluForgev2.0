#!/usr/bin/env python3
"""
hfp_voice.py - voice quality estimate and audio delay of an HFP call, from what BluForge sends and receives on the voice link.

Audio delay (round trip through the device). BluForge sends short sweeps on the voice link and looks for them in the
microphone audio that comes back: phone -> headset speaker -> air -> headset microphone -> phone. This needs the
microphone to pick up some of the speaker. A headset whose echo canceller removes all of it gives no result, and that is
reported as not measured, never as a number. The figure contains the headset's receive and send delay, the radio link both
ways and BluForge's own sound path; ITU-T P.383 limits only the headset's share, so the total is an upper bound for it.

Voice quality (estimate). The headset's real sound can only be scored with a microphone at its speaker and a sound source
at its microphone. Without those, BluForge can still tell what the voice codec and the radio link do to speech: known
speech goes through the same codec, the packets the link lost in this call are removed from it, and the result is scored
against the original with ViSQOL (Google, Apache 2.0). The headset's microphone, speaker and noise reduction are NOT in the
score. ViSQOL is an optional package (vq-venv, see docs/HFP_VOICE_QUALITY.md); without it there is no score.

Standard library only; ffmpeg does the mSBC coding, as in hfp_audio.py.
"""
import array
import cmath
import functools
import json
import math
import os
import subprocess
import sys

import hfp_audio

HERE = os.path.dirname(os.path.abspath(__file__))
SPEECH = os.path.join(HERE, "assets", "voice_reference_16k.wav")      # synthetic speech (flite), mono, 16 kHz

# ---- the delay probe: sweeps at uneven intervals, so that a wrong match cannot repeat from one to the next
SWEEP_S = 0.120
SWEEP_F = (300.0, 3400.0)
STARTS_S = (0.30, 1.03, 1.71, 2.48, 3.19, 3.95, 4.62, 5.40)
PROBE_S = 6.15
MAX_DELAY_S = 0.60
AGREE_S = 0.003              # sweeps whose delays lie this close together count as the same echo
MIN_AGREE = 5                # of len(STARTS_S)
# BluForge's own part of the round trip (its sound path, both radios, the link both ways, the codec), measured between two
# radios of one unit (docs/HFP_VOICE_QUALITY.md). It changes from call to call, so it is a range (lowest, highest) and the delay
# of the device is given as a range too. A codec that is not listed: the report gives the total as an upper bound.
OWN_SHARE_MS = {"CVSD": (45, 75)}
RATE = 8000                  # the analysis rate; the sweep fits below 4 kHz


def _sweep(rate, up):
    n = int(SWEEP_S * rate)
    f0, f1 = SWEEP_F if up else SWEEP_F[::-1]
    k = (f1 - f0) / SWEEP_S
    return [cmath.exp(2j * math.pi * (f0 * t + 0.5 * k * t * t)) * math.sin(math.pi * i / n) ** 0.5
            for i in range(n) for t in (i / rate,)]


def probe_pcm(rate, level=10):
    """The probe as 16-bit mono PCM. level as in hfp_audio.tone_pcm (100 = 0.3 of full scale)."""
    amp = 0.3 * max(1, min(100, int(level))) / 100.0 * 32767
    out = array.array("h", bytes(2 * int(PROBE_S * rate)))
    for i, s in enumerate(STARTS_S):
        at = int(s * rate)
        for j, v in enumerate(_sweep(rate, i % 2 == 0)):
            out[at + j] = int(amp * v.imag)
    return out.tobytes()


@functools.lru_cache(maxsize=4)
def probe_stream(codec, level=10):
    """The bytes to send on the voice link for the probe."""
    if codec == "mSBC":
        return hfp_audio.h2_stream(hfp_audio.encode_msbc(probe_pcm(16000, level)))
    return probe_pcm(8000, level)


# ---- received audio with its time ------------------------------------------------------------------------------------
def _time_at(marks):
    """marks: [(bytes so far, time)] -> function(byte offset) = time, smoothed over the neighbouring packets so that the
    scheduling jitter of single packets does not move the result."""
    offs = [m[0] for m in marks]

    def at(off, rate):
        lo, hi = 0, len(offs)
        while lo < hi:
            mid = (lo + hi) // 2
            if offs[mid] < off:
                lo = mid + 1
            else:
                hi = mid
        near = marks[max(0, lo - 15):lo + 16]
        d = sorted(t - o / float(rate) for o, t in near)
        return d[len(d) // 2] + off / float(rate)
    return at


def _damaged(flags, a, b):
    """True when a packet the radio marked as damaged or lost overlaps the bytes a..b. flags: [(start, end, flag)]"""
    return any(f and s < b and e > a for s, e, f in flags)


def msbc_slots(data, flags=()):
    """The received H2 + mSBC stream as one entry per 7.5 ms: (byte offset or None, frame or None). None as the frame = lost."""
    out, i, prev, n = [], 0, None, len(data)
    fl = sorted(f for f in flags if f[2])
    while i + hfp_audio.H2_FRAME <= n:
        if data[i] == 0x01 and data[i + 1] in hfp_audio.H2_SEQ:
            ok = data[i + 2] == hfp_audio.MSBC_SYNC
            if ok or prev is not None:
                seq = hfp_audio.H2_SEQ.index(data[i + 1])
                if prev is not None:
                    out += [(None, None)] * ((seq - prev - 1) % 4)
                prev = seq
                good = ok and not _damaged(fl, i, i + hfp_audio.H2_FRAME)
                out.append((i, bytes(data[i + 2:i + 2 + hfp_audio.MSBC_FRAME]) if good else None))
                i += hfp_audio.H2_FRAME
                continue
        i += 1
    return out


def _ffmpeg(args, data):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error"] + args, input=data, capture_output=True, timeout=30)
    if p.returncode or not p.stdout:
        raise RuntimeError("ffmpeg: %s" % (p.stderr.decode(errors="replace").strip()[-200:] or "no output"))
    return p.stdout


def decode_msbc(frames):
    """mSBC frames -> 16 kHz PCM. A lost frame (None) becomes silence; the length stays 120 samples per frame."""
    quiet = hfp_audio.encode_msbc(bytes(240 * 4))[-1]
    pcm = _ffmpeg(["-f", "sbc", "-i", "pipe:0", "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"],
                  b"".join(f or quiet for f in frames))
    want = 240 * len(frames)
    if abs(len(pcm) - want) > 240 * 2:
        raise RuntimeError("ffmpeg decoded %d of %d mSBC bytes" % (len(pcm), want))
    return pcm[:want].ljust(want, b"\0")


def resample(pcm, src, dst):
    return pcm if src == dst else _ffmpeg(["-f", "s16le", "-ar", str(src), "-ac", "1", "-i", "pipe:0", "-f", "s16le", "-ar",
                                           str(dst), "-ac", "1", "pipe:1"], pcm)


# ---- delay -------------------------------------------------------------------------------------------------------------
def _fft(x, inv=False):
    n = len(x)
    x = list(x)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            x[i], x[j] = x[j], x[i]
    size = 2
    while size <= n:
        half = size // 2
        w = [cmath.exp((2j if inv else -2j) * math.pi * k / size) for k in range(half)]
        for s in range(0, n, size):
            for k in range(half):
                a, b = x[s + k], x[s + k + half] * w[k]
                x[s + k], x[s + k + half] = a + b, a - b
        size *= 2
    return x


_TEMPLATE = {}


def _find(seg, up):
    """Best match of one sweep in seg (8 kHz samples): (offset in samples, share of the local energy it explains, 0-1)."""
    n = 8192
    if up not in _TEMPLATE:
        s = _sweep(RATE, up)
        _TEMPLATE[up] = (len(s), math.sqrt(sum(abs(v) ** 2 for v in s)), [v.conjugate() for v in _fft(s + [0] * (n - len(s)))])
    m, norm, tf = _TEMPLATE[up]
    f = _fft([complex(v) for v in seg] + [0j] * (n - len(seg)))
    c = _fft([a * b for a, b in zip(f, tf)], inv=True)
    cum = [0.0]
    for v in seg:
        cum.append(cum[-1] + v * v)
    last = len(seg) - m
    e = [cum[k + m] - cum[k] for k in range(last)]
    floor = max(e) * 1e-3 + 1.0
    best = max(range(last), key=lambda k: abs(c[k]) ** 2 / (e[k] + floor))
    # abs() of the analytic correlation; a real sweep has half the analytic energy
    return best, min(1.0, 2.0 * (abs(c[best]) / n / norm) ** 2 / (e[best] + floor))


def round_trip(codec, cap):
    """Delay of the probe through the device. cap: what HfpStation.sco_exchange recorded ("rx", "rx_marks", "tx_marks",
    "flags"). Returns {"ms", "matched", "of", "spread_ms", "reason"}; ms is None when no echo was found."""
    out = {"ms": None, "matched": 0, "of": len(STARTS_S), "spread_ms": None, "reason": None}
    if not cap.get("rx") or not cap.get("rx_marks") or not cap.get("tx_marks"):
        out["reason"] = "no microphone audio came back"
        return out
    brate = hfp_audio.BYTES_PER_S[codec]
    rx_at, tx_at = _time_at(cap["rx_marks"]), _time_at(cap["tx_marks"])
    if codec == "mSBC":
        slots = msbc_slots(cap["rx"], cap.get("flags") or ())
        if not slots:
            out["reason"] = "no valid HD voice frames came back"
            return out
        pcm = resample(decode_msbc([f for _o, f in slots]), 16000, RATE)
        # start of each frame's audio; a frame lost without a trace has no offset of its own
        starts = [None if o is None else rx_at(o + hfp_audio.H2_FRAME, brate) - 0.0075 for o, _f in slots]
        known = [i for i, t in enumerate(starts) if t is not None]

        def when(k):                                 # sample -> arrival time
            i = min(len(starts) - 1, k // 60)
            j = i
            while j > known[0] and starts[j] is None:
                j -= 1
            return starts[j] + (k - 60 * j) / float(RATE)
    else:
        pcm = bytes(cap["rx"][:len(cap["rx"]) & ~1])

        def when(k):
            return rx_at(2 * k, brate)
    s = array.array("h")
    s.frombytes(pcm)
    if max(map(abs, s)) <= 8:                        # an idle CVSD link decodes to a few counts, never to exact zeros
        out["reason"] = "the microphone audio is silent"
        return out
    t0 = when(0)
    delays = []
    for i, st in enumerate(STARTS_S):
        sent = tx_at(int(round(st * brate)), brate)
        a = int((sent - t0) * RATE) - 80
        a = max(0, a)
        seg = s[a:a + int((MAX_DELAY_S + SWEEP_S) * RATE)]
        if len(seg) < int(2 * SWEEP_S * RATE) or not any(seg):
            continue
        k, share = _find(seg, i % 2 == 0)
        d = when(a + k) - sent
        if d > 0:
            delays.append((d, share))
    best = []
    for d, _q in delays:
        near = [x for x in delays if d <= x[0] <= d + AGREE_S]
        if len(near) > len(best):
            best = near
    out["matched"] = len(best)
    out["sweeps_ms"] = [round(1000 * d, 1) for d, _q in delays]
    if len(best) < MIN_AGREE:
        out["reason"] = ("the test sound was not found in the microphone audio (%d of %d sweeps agree, %d needed): the "
                         "device's echo canceller removes it, or the microphone cannot hear the speaker" % (
                             len(best), len(STARTS_S), MIN_AGREE))
        return out
    v = sorted(d for d, _q in best)
    out["ms"] = round(1000 * v[len(v) // 2], 1)
    out["spread_ms"] = round(1000 * (v[-1] - v[0]), 1)
    return out


# ---- voice quality estimate --------------------------------------------------------------------------------------------
def loss_pattern(codec, cap):
    """One bool per 7.5 ms of microphone audio, True = lost or damaged on the way. None when nothing usable came."""
    if codec == "mSBC":
        p = [f is None for _o, f in msbc_slots(cap.get("rx") or b"", cap.get("flags") or ())]
        return p if len(p) >= 100 else None
    n, step = len(cap.get("rx") or b""), 120         # CVSD arrives as 16-bit PCM at 8 kHz: 120 bytes per 7.5 ms
    if not cap.get("flags"):
        return None                                  # without the radio's packet status a CVSD loss cannot be seen
    p = [False] * (n // step)
    for s, e, f in cap["flags"]:
        if f:
            for i in range(s // step, min(len(p), (e - 1) // step + 1)):
                p[i] = True
    return p if len(p) >= 100 else None


def cvsd(pcm8k):
    """16-bit PCM at 8 kHz through a Bluetooth CVSD coder and decoder (Core specification, Baseband, CVSD: 64 kbit/s, 4-bit
    run, step 10 to 1280, step decay 1/1024, accumulator decay 1/32)."""
    x = array.array("h")
    x.frombytes(resample(pcm8k, 8000, 64000))
    out = array.array("h", bytes(2 * len(x)))
    acc, step, run, last = 0.0, 10.0, 0, 0
    for i, v in enumerate(x):
        bit = 1 if v >= acc else -1
        run = run + 1 if bit == last else 1
        last = bit
        step = min(step + 10.0, 1280.0) if run >= 4 else max(step * (1 - 1 / 1024.0), 10.0)
        y = acc + bit * step
        y = 32767.0 if y > 32767 else -32768.0 if y < -32768 else y
        out[i] = int(y)
        acc = y * (1 - 1 / 32.0)
    return resample(out.tobytes(), 64000, 8000)


def _conceal(s, lost, n):
    """Lost blocks of n samples repeat the last good block, 6 dB quieter each time: simple concealment."""
    gain = 1.0
    for i in range(min(len(lost), len(s) // n)):
        if not lost[i]:
            gain = 1.0
        elif i:
            gain *= 0.5
            for k in range(n):
                s[i * n + k] = int(0.5 * s[(i - 1) * n + k]) if gain > 0.01 else 0
        else:
            s[0:n] = array.array("h", bytes(2 * n))
    return s


def coded_speech(codec, speech16k):
    """The reference speech after the codec alone, as (samples, samples per 7.5 ms, sample rate)."""
    s = array.array("h")
    if codec == "mSBC":
        s.frombytes(decode_msbc(hfp_audio.encode_msbc(speech16k)))
        return s, 120, 16000
    s.frombytes(cvsd(resample(speech16k, 16000, 8000)))
    return s, 60, 8000


def read_wav(path):
    import wave
    with wave.open(path, "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
            raise RuntimeError("the reference speech must be 16-bit mono at 16 kHz")
        return w.readframes(w.getnframes())


def scorer():
    """The Python that has ViSQOL, or None: BLUFORGE_VQ_PYTHON, else vq-venv next to src."""
    for p in (os.environ.get("BLUFORGE_VQ_PYTHON"), os.path.join(HERE, "..", "vq-venv", "bin", "python")):
        if p and os.access(p, os.X_OK):
            return p
    return None


def visqol(ref16k, versions, python):
    """MOS-LQO (1-5) of each version (16 kHz PCM bytes) against ref16k, by hfp_mos.py in the ViSQOL environment."""
    import tempfile
    import wave
    with tempfile.TemporaryDirectory(prefix="bluforge-vq-") as d:
        names = []
        for i, pcm in enumerate([ref16k] + versions):
            names.append(os.path.join(d, "%d.wav" % i))
            with wave.open(names[-1], "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(pcm)
        p = subprocess.run([python, os.path.join(HERE, "hfp_mos.py")] + names, capture_output=True, text=True, timeout=120)
    try:
        return [float(v) for v in json.loads(p.stdout.strip().splitlines()[-1])["mos"]]
    except (ValueError, KeyError, IndexError):
        raise RuntimeError("ViSQOL gave no score: %s" % ((p.stderr or p.stdout).strip()[-200:] or "no output"))


def quality(codec, cap, speech=None, score=visqol):
    """The estimate: {"mos", "mos_no_loss", "lost_pct", "blocks", "reason"}. mos is None when it could not be made."""
    out = {"mos": None, "mos_no_loss": None, "lost_pct": None, "blocks": 0, "reason": None}
    lost = loss_pattern(codec, cap)
    if lost is None:
        out["reason"] = "too little microphone audio" if codec == "mSBC" or cap.get("flags") else \
            "this radio does not report lost packets for normal voice"
        return out
    out["blocks"], out["lost_pct"] = len(lost), round(100.0 * sum(lost) / len(lost), 2)
    py = scorer()
    if py is None and score is visqol:
        out["reason"] = "the scoring package (ViSQOL) is not installed on this unit"
        return out
    try:
        ref = speech or read_wav(SPEECH)
        base, n, rate = coded_speech(codec, ref)
        clean = resample(base.tobytes(), rate, 16000)
        blocks = len(base) // n
        vers = [clean]
        if any(lost):
            # the same losses laid over the speech at three different places: one position alone could hit only pauses
            for q in range(3):
                sh = q * len(lost) // 3
                pat = [lost[(i + sh) % len(lost)] for i in range(blocks)]
                vers.append(resample(_conceal(array.array("h", base), pat, n).tobytes(), rate, 16000))
        m = score(ref, vers, py)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        out["reason"] = str(e)
        return out
    out["mos_no_loss"] = round(m[0], 2)
    out["mos"] = round(sum(m[1:]) / len(m[1:]), 2) if len(m) > 1 else out["mos_no_loss"]
    return out


if __name__ == "__main__":
    print("scorer: %s" % (scorer() or "not installed"), file=sys.stderr)
