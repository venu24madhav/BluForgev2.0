"""Audio delay and voice quality estimate of an HFP call (hfp_voice.py), against a simulated headset. No radio, no ViSQOL."""
import array
import random
import shutil
import unittest

import _path  # noqa: F401
import conf_runner as cr
import hfp_audio as A
import hfp_conf as hf
import hfp_voice as V

FFMPEG = shutil.which("ffmpeg")


def capture(codec, delay, gain=0.05, noise=5, until=None, drop=()):
    """What the phone receives when the headset's microphone hears its speaker `delay` seconds later."""
    r, rate, br = random.Random(1), 16000 if codec == "mSBC" else 8000, A.BYTES_PER_S[codec]
    p = array.array("h")
    p.frombytes(V.probe_pcm(rate))
    d = int(delay * rate)
    out = array.array("h", [int((gain * p[i - d] if i >= d and (until is None or i < until * rate) else 0) + r.gauss(0, noise))
                            for i in range(len(p))])
    n = 60 if codec == "mSBC" else 48
    raw = A.h2_stream(A.encode_msbc(out.tobytes())) if codec == "mSBC" else out.tobytes()
    pk = [raw[i:i + n] for i in range(0, len(raw), n)]
    cap = {"rx": bytearray(), "rx_marks": [], "flags": [],
           "tx_marks": [(i, 100 + i / br + r.random() * 0.001) for i in range(0, int(V.PROBE_S * br), n)]}
    for i, b in enumerate(pk):
        if i in drop:
            continue
        cap["flags"].append((len(cap["rx"]), len(cap["rx"]) + len(b), 0))
        cap["rx"] += b
        cap["rx_marks"].append((len(cap["rx"]), 100 + (i + 1) * n / br + r.random() * 0.003))
    return cap


class Delay(unittest.TestCase):
    def test_normal_voice(self):
        r = V.round_trip("CVSD", capture("CVSD", 0.120))
        self.assertAlmostEqual(r["ms"], 120, delta=4)
        self.assertEqual(r["matched"], 8)

    @unittest.skipUnless(FFMPEG, "ffmpeg")
    def test_hd_voice_with_lost_packets(self):
        r = V.round_trip("mSBC", capture("mSBC", 0.150, drop=set(range(40, 800, 37))))
        self.assertAlmostEqual(r["ms"], 155, delta=6)              # 5 ms: the codec's own delay

    def test_no_echo_gives_no_number(self):
        r = V.round_trip("CVSD", capture("CVSD", 0.1, gain=0, noise=40))
        self.assertIsNone(r["ms"])
        self.assertIn("echo canceller", r["reason"])

    def test_echo_canceller_that_starts_late_gives_no_number(self):
        self.assertIsNone(V.round_trip("CVSD", capture("CVSD", 0.1, until=V.STARTS_S[3]))["ms"])

    def test_silence_and_nothing(self):
        self.assertIn("silent", V.round_trip("CVSD", capture("CVSD", 0.1, gain=0, noise=0))["reason"])
        self.assertIn("no microphone audio", V.round_trip("CVSD", {})["reason"])


class Quality(unittest.TestCase):
    def test_loss_pattern(self):
        cap = capture("CVSD", 0.1)
        self.assertEqual(sum(V.loss_pattern("CVSD", cap)), 0)
        s, e, _f = cap["flags"][100]
        cap["flags"][100] = (s, e, 2)
        self.assertEqual(sum(V.loss_pattern("CVSD", cap)), 1)
        self.assertIsNone(V.loss_pattern("CVSD", dict(cap, flags=[])))       # no status from the radio: no claim

    @unittest.skipUnless(FFMPEG, "ffmpeg")
    def test_msbc_loss_counted_and_scored(self):
        cap = capture("mSBC", 0.1, drop={100, 200, 300, 301})
        self.assertEqual(sum(V.loss_pattern("mSBC", cap)), 4)
        speech = A.tone_pcm(16000, 6.0, 100)
        seen = []

        def score(ref, versions, _py):
            seen.extend(versions)
            self.assertTrue(all(abs(len(v) - len(ref)) < 1000 for v in versions))
            return [4.1] + [3.8, 3.9, 4.0]
        q = V.quality("mSBC", cap, speech, score)
        self.assertEqual((q["mos"], q["mos_no_loss"]), (3.9, 4.1))
        self.assertEqual(len(set(seen)), 4)

    @unittest.skipUnless(FFMPEG, "ffmpeg")
    def test_cvsd_codec_follows_the_speech(self):
        pcm = A.tone_pcm(8000, 0.5, 100)
        a, b = array.array("h", pcm), array.array("h")
        b.frombytes(V.cvsd(pcm))
        n = min(len(a), len(b))
        best = min(sum((a[i] - b[i + k]) ** 2 for i in range(400, n - 40)) for k in range(0, 12))
        self.assertLess(best, 0.05 * sum(a[i] ** 2 for i in range(400, n - 40)))

    def test_without_the_package_no_score(self):
        old, V.scorer = V.scorer, lambda: None
        try:
            q = V.quality("CVSD", capture("CVSD", 0.1))
        finally:
            V.scorer = old
        self.assertIsNone(q["mos"])
        self.assertIn("not installed", q["reason"])


class Silent(unittest.TestCase):
    def test_idle_link_is_reported_as_silent(self):
        cap = {"rx": bytearray(b"\x01\x00\xff\xff" * 24000), "rx_marks": [(96000, 6.0)], "tx_marks": [(0, 0.0)], "flags": []}
        r = V.round_trip("CVSD", cap)
        self.assertEqual((r["ms"], r["reason"]), (None, "the microphone audio is silent"))


class Kpis(unittest.TestCase):
    def rows(self, delay, quality, own=None):
        if own:
            delay = dict(delay, own_ms=own)
        res = {"audio_msbc": {"verdict": cr.PASS, "checks": [], "evidence": {"delay": delay, "quality": quality}}}
        rows = hf.kpis(res, {})
        return [next(x for x in rows if x["area"] == "HD voice (mSBC)" and x["kpi"].startswith(k))
                for k in ("Audio delay of the device", "Voice quality estimate")]

    def test_verdicts(self):
        q = {"mos": 4.0, "mos_no_loss": 4.1, "lost_pct": 0.5}
        d, m = self.rows({"ms": 80.0}, q)
        self.assertEqual((d["verdict"], m["verdict"]), (cr.PASS, cr.PASS))
        self.assertIn("P.383", d["source"])
        self.assertEqual(self.rows({"ms": 130.0}, q)[0]["verdict"], hf.NOT_CHECKED)       # an upper bound proves no miss
        self.assertEqual(self.rows({"ms": 130.0}, q, [45, 75])[0]["verdict"], cr.PASS)
        self.assertEqual(self.rows({"ms": 230.0}, q, [45, 75])[0]["verdict"], hf.BELOW)
        self.assertEqual(self.rows({"ms": 150.0}, q, [45, 75])[0]["verdict"], cr.INCONC)   # 75 to 105 ms: on both sides of 90
        d, m = self.rows({"ms": None, "reason": "no echo"}, dict(q, mos=3.2))
        self.assertEqual((d["verdict"], m["verdict"]), (hf.NOT_CHECKED, hf.BELOW))
        self.assertIn("no echo", d["measured"])


if __name__ == "__main__":
    unittest.main()
