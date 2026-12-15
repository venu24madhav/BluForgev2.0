#!/usr/bin/env python3
"""
hfp_audio.py - the audio carried on the HFP voice link, and checks on what comes back.

CVSD: the host sends and receives 16-bit linear PCM at 8 kHz (the controller does the CVSD air coding):
16000 bytes per second.

mSBC (HFP v1.10 section 6.7.4 and Appendix A): mono, 16 kHz, 8 subbands, 15 blocks, loudness, bitpool 26 ->
57-byte frames of 120 samples (7.5 ms). Each frame goes on the transparent eSCO link with the 2-octet H2
synchronisation header (0x01 then 0x08 / 0x38 / 0xC8 / 0xF8, cycling) and one padding octet: 60 bytes per
7.5 ms = 8000 bytes per second. Frames are encoded with ffmpeg's SBC encoder in mSBC mode.
"""
import math
import shutil
import struct
import subprocess

MSBC_FRAME = 57
MSBC_SYNC = 0xAD
H2_SEQ = (0x08, 0x38, 0xC8, 0xF8)
H2_FRAME = 60
BYTES_PER_S = {"CVSD": 16000, "mSBC": 8000}


def tone_pcm(rate, seconds=2.0, level=100, freq=440.0):
    """16-bit mono PCM tone. level 1-100 scales the amplitude (100 = 0.3 of full scale)."""
    amp = 0.3 * max(1, min(100, int(level))) / 100.0
    n = int(rate * seconds)
    return b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n))


def encode_msbc(pcm16k):
    """Encode 16 kHz mono PCM to raw mSBC frames (57 bytes each) with ffmpeg. Raises RuntimeError on failure."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is missing: it is needed to encode mSBC")
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", "16000", "-ac", "1",
                        "-i", "pipe:0", "-c:a", "sbc", "-msbc", "1", "-f", "sbc", "pipe:1"],
                       input=pcm16k, capture_output=True, timeout=30)
    data = p.stdout
    if p.returncode or not data or len(data) % MSBC_FRAME or any(data[i] != MSBC_SYNC for i in range(0, len(data), MSBC_FRAME)):
        raise RuntimeError("ffmpeg did not produce mSBC frames: %s" % (p.stderr.decode(errors="replace").strip()[-200:] or "bad output"))
    return [data[i:i + MSBC_FRAME] for i in range(0, len(data), MSBC_FRAME)]


def h2_stream(frames):
    """mSBC frames -> the byte stream sent on the link: H2 header + frame + 1 padding octet each."""
    return b"".join(bytes((0x01, H2_SEQ[i % 4])) + f + b"\x00" for i, f in enumerate(frames))


def parse_h2(data):
    """Count well-formed H2 + mSBC frames in a received byte stream. Returns (frames, bytes_not_in_a_frame).
    A frame is well formed when it starts 0x01, a valid H2 sequence octet, then the mSBC sync word 0xAD."""
    good, junk, i, n = 0, 0, 0, len(data)
    while i + H2_FRAME <= n:
        if data[i] == 0x01 and data[i + 1] in H2_SEQ and data[i + 2] == MSBC_SYNC:
            good += 1
            i += H2_FRAME
        else:
            junk += 1
            i += 1
    return good, junk


def h2_stats(data):
    """Frame-level quality of a received H2 + mSBC stream (the microphone side of an HD voice call).
    Before the first good frame the HF may send silence or padding; that lead-in is counted apart and not as errors.
    Returns frames_ok, frames_lost (H2 sequence gaps: the 2-bit sequence detects up to 3 missing frames in a row),
    frames_bad (an H2 header without the mSBC sync word: a corrupted frame), lead_in_bytes and stray_bytes."""
    out = {"frames_ok": 0, "frames_lost": 0, "frames_bad": 0, "lead_in_bytes": 0, "stray_bytes": 0}
    i, n, prev = 0, len(data), None
    while i + H2_FRAME <= n:
        if data[i] == 0x01 and data[i + 1] in H2_SEQ:
            seq = H2_SEQ.index(data[i + 1])
            if data[i + 2] == MSBC_SYNC:
                out["frames_ok"] += 1
            elif prev is not None:
                out["frames_bad"] += 1
            if prev is not None:
                out["frames_lost"] += (seq - prev - 1) % 4
            if data[i + 2] == MSBC_SYNC or prev is not None:
                prev = seq
                i += H2_FRAME
                continue
        out["lead_in_bytes" if prev is None else "stray_bytes"] += 1
        i += 1
    total = out["frames_ok"] + out["frames_lost"] + out["frames_bad"]
    out["frame_error_pct"] = round(100.0 * (out["frames_lost"] + out["frames_bad"]) / total, 2) if total else None
    return out


DROPOUT_S = 0.020       # a pause in the received audio longer than this is counted as a dropout (an audible gap)


def gap_stats(gaps, first_s):
    """Continuity of the microphone audio received from the HF: the first packet's delay, the longest pause between two
    packets, and how many pauses were longer than DROPOUT_S (measured at the tester's socket)."""
    return {"first_rx_ms": round(1000 * first_s) if first_s is not None else None,
            "max_gap_ms": round(1000 * max(gaps), 1) if gaps else None,
            "dropouts": sum(1 for g in gaps if g > DROPOUT_S) if gaps else None}


def rms_dbfs(pcm):
    """RMS level of 16-bit PCM in dBFS (None for no audio; -inf for pure digital silence is reported as -120)."""
    n = len(pcm) // 2
    if not n:
        return None
    s = struct.unpack("<%dh" % n, pcm[:n * 2])
    ms = sum(x * x for x in s) / n
    return round(20 * math.log10(math.sqrt(ms) / 32768.0), 1) if ms else -120.0


class RmsMeter:
    """Running RMS over a PCM stream received in pieces (handles a piece that ends mid-sample)."""

    def __init__(self):
        self.sumsq, self.n, self._odd = 0, 0, b""

    def add(self, data):
        data = self._odd + data
        k = len(data) // 2
        self._odd = data[k * 2:]
        if k:
            s = struct.unpack("<%dh" % k, data[:k * 2])
            self.sumsq += sum(x * x for x in s)
            self.n += k

    def dbfs(self):
        if not self.n:
            return None
        ms = self.sumsq / self.n
        return round(20 * math.log10(math.sqrt(ms) / 32768.0), 1) if ms else -120.0
