"""Stream start time (A2DP KPI 2): the host's AVDTP START -> the device's answer -> the first audio packet acknowledged by the
device's link. Monitor frames are built by hand with explicit timestamps, so every expected figure is exact by construction."""
import json
import os
import unittest

import _path  # noqa: F401
import acl_meter as m
from test_delay import MS, T0, acl, completed, l2cap, rtp

HERE = os.path.dirname(os.path.abspath(__file__))
SIG = 0x40          # AVDTP signalling channel in these tests
MEDIA = 0x41        # AVDTP media channel


def start_cmd(x, t, label=3, h=1):
    x.feed(m.MON_ACL_TX, acl(h, m.PB_START_FLUSH, l2cap(SIG, bytes([label << 4, 7, 1 << 2]))), t)
    x.feed(m.MON_EVENT_PKT, completed(h, 1), t + MS // 2)


def answer(x, t, label=3, accept=True, h=1):
    body = bytes([(label << 4) | (2 if accept else 3), 7]) + (b"" if accept else bytes([1 << 2, 0x31]))
    x.feed(m.MON_ACL_RX, acl(h, m.PB_START_FLUSH, l2cap(SIG, body)), t)


def audio(x, seq, t_sent, t_done, h=1):
    x.feed(m.MON_ACL_TX, acl(h, m.PB_START_FLUSH, l2cap(MEDIA, rtp(seq, payload=b"\0" * 588))), t_sent)
    x.feed(m.MON_EVENT_PKT, completed(h, 1), t_done)


class StreamStart(unittest.TestCase):
    def test_no_start_seen_means_not_measured(self):
        x = m.AclMeter(0)
        audio(x, 1, T0, T0 + 5 * MS)
        self.assertIsNone(x.start_report())

    def test_answer_first_packet_and_whole_start_are_exact(self):
        x = m.AclMeter(0)
        start_cmd(x, T0)
        answer(x, T0 + 42 * MS)
        audio(x, 1, T0 + 60 * MS, T0 + 71 * MS)          # host sends 18 ms after the answer, the link acknowledges 11 ms later
        audio(x, 2, T0 + 75 * MS, T0 + 90 * MS)
        r = x.start_report()
        self.assertEqual((r["accepted"], r["answer_ms"], r["host_ms"], r["first_packet_ms"], r["first_audio_ms"]),
                         (True, 42.0, 18.0, 11.0, 71.0))
        self.assertEqual((r["restarts"], r["rejected"], r["unanswered"]), (0, 0, 0))

    def test_a_rejected_start_is_counted_and_gives_no_first_audio(self):
        x = m.AclMeter(0)
        start_cmd(x, T0)
        answer(x, T0 + 9 * MS, accept=False)
        audio(x, 1, T0 + 20 * MS, T0 + 30 * MS)
        r = x.start_report()
        self.assertEqual((r["accepted"], r["rejected"], r["first_audio_ms"]), (False, 1, None))

    def test_an_answer_with_another_transaction_label_is_not_paired(self):
        x = m.AclMeter(0)
        start_cmd(x, T0, label=3)
        answer(x, T0 + 10 * MS, label=4)
        r = x.start_report()
        self.assertEqual((r["answer_ms"], r["unanswered"]), (None, 1))

    def test_an_answer_after_the_timeout_is_not_paired(self):
        x = m.AclMeter(0)
        start_cmd(x, T0)
        answer(x, T0 + int((m.START_ANSWER_S + 1) * 1000) * MS)
        self.assertIsNone(x.start_report()["answer_ms"])

    def test_a_start_from_the_device_itself_is_not_timed(self):
        x = m.AclMeter(0)
        x.feed(m.MON_ACL_RX, acl(1, m.PB_START_FLUSH, l2cap(SIG, bytes([5 << 4, 7, 1 << 2]))), T0)
        self.assertIsNone(x.start_report())

    def test_a_later_start_after_a_suspend_is_a_restart_with_its_own_answer_time(self):
        x = m.AclMeter(0)
        start_cmd(x, T0, label=1)
        answer(x, T0 + 30 * MS, label=1)
        audio(x, 1, T0 + 40 * MS, T0 + 52 * MS)
        start_cmd(x, T0 + 5000 * MS, label=2)
        answer(x, T0 + 5025 * MS, label=2)
        audio(x, 2, T0 + 5030 * MS, T0 + 5044 * MS)
        r = x.start_report()
        self.assertEqual((r["answer_ms"], r["first_audio_ms"], r["restarts"], r["restart_answer_ms"]), (30.0, 52.0, 1, [25.0]))

    def test_only_the_handles_asked_for_are_reported(self):
        x = m.AclMeter(0)
        start_cmd(x, T0, h=2)
        answer(x, T0 + 30 * MS, h=2)
        self.assertIsNone(x.start_report([1]))
        self.assertEqual(x.start_report([2])["answer_ms"], 30.0)

    def test_the_avdtp_counts_and_delay_still_work_alongside(self):
        x = m.AclMeter(0)
        start_cmd(x, T0)
        answer(x, T0 + 20 * MS)
        audio(x, 1, T0 + 30 * MS, T0 + 42 * MS)
        self.assertEqual(x.avdtp_report()["counts"], {"host_start": 1})
        self.assertEqual(x.accs[(1, MEDIA)].n, 1)                                 # the audio packet's delay is still recorded
        self.assertEqual(x.integrity()["unmatched_completions"], 0)

    def test_the_real_pulseaudio_capture_shows_the_host_start(self):
        """tests/data/a2dp_restart_pulse.jsonl keeps only what the sending radio sent, not what it received, so the device's
        answer is not in it: the START is found and honestly left unanswered."""
        x = m.AclMeter(0)
        with open(os.path.join(HERE, "data", "a2dp_restart_pulse.jsonl")) as f:
            for ts, index, op, hx in (json.loads(line) for line in f):
                if index == 0:
                    x.feed(op, bytes.fromhex(hx), ts)
        r = x.start_report()
        self.assertEqual((r["unanswered"], r["answer_ms"], r["first_audio_ms"]), (1, None, None))


if __name__ == "__main__":
    unittest.main()
