import shutil
import struct
import unittest
import _path  # noqa: F401
import hfp_audio as A
import sco_watch as W

ONLY_2EV3 = W.PT_NO_3EV3 | W.PT_NO_2EV5 | W.PT_NO_3EV5


class SettingsNames(unittest.TestCase):
    """HFP v1.10 tables 6.11, 6.12 and 6.14."""

    def test_cvsd_sets(self):
        self.assertEqual(W.settings_name(12, ONLY_2EV3, 2, False), "S4")
        self.assertEqual(W.settings_name(10, ONLY_2EV3, 1, False), "S3")
        self.assertEqual(W.settings_name(7, ONLY_2EV3, 1, False), "S2")
        self.assertEqual(W.settings_name(7, W.PT_EV3 | 0x3C0, 1, False), "S1")
        self.assertEqual(W.settings_name(5, W.PT_HV3 | 0x3C0, 0xFF, False), "D1")

    def test_msbc_sets(self):
        self.assertEqual(W.settings_name(13, ONLY_2EV3, 2, True), "T2")
        self.assertEqual(W.settings_name(8, W.PT_EV3 | 0x3C0, 2, True), "T1")
        self.assertIsNone(W.settings_name(10, ONLY_2EV3, 1, True))

    def test_packet_type_names(self):
        self.assertEqual(W.packet_types(ONLY_2EV3), ["2-EV3"])

    def test_parse_setup_command(self):
        params = struct.pack("<HIIHHBH", 0x0B, 8000, 8000, 12, 0x0060, 2, ONLY_2EV3)
        pkt = bytes([W.HCI_COMMAND_PKT]) + struct.pack("<HB", W.OP_SETUP_SYNC, len(params)) + params
        r = W.parse_packet(pkt)
        self.assertEqual((r["settings"], r["air_coding"], r["max_latency_ms"]), ("S4", "CVSD", 12))

    def test_parse_enhanced_setup_command(self):
        p = bytearray(59)
        p[10] = 0x03                                    # transmit coding format: transparent
        struct.pack_into("<HHB", p, 54, 13, ONLY_2EV3, 2)
        pkt = bytes([W.HCI_COMMAND_PKT]) + struct.pack("<HB", W.OP_ENH_SETUP_SYNC, 59) + bytes(p)
        r = W.parse_packet(pkt)
        self.assertEqual((r["settings"], r["air_coding"]), ("T2", "transparent"))

    def test_parse_sync_complete_event(self):
        body = struct.pack("<BH", 0, 0x101) + bytes([0x93, 0x55, 0xB4, 0x89, 0x35, 0x5C]) + struct.pack("<BBBHHB", 2, 12, 4, 60, 60, 3)
        r = W.parse_packet(bytes([W.HCI_EVENT_PKT, W.EV_SYNC_COMPLETE, len(body)]) + body)
        self.assertEqual((r["addr"], r["link_type"], r["tx_interval_slots"], r["retrans_window_slots"], r["air_mode"]),
                         ("5C:35:89:B4:55:93", "eSCO", 12, 4, "transparent"))

    def test_other_packets_ignored(self):
        self.assertIsNone(W.parse_packet(bytes([W.HCI_EVENT_PKT, 0x0E, 1, 0])))
        self.assertIsNone(W.parse_packet(b""))


class Audio(unittest.TestCase):
    def test_h2_round_trip(self):
        frames = [bytes([A.MSBC_SYNC]) + bytes(56) for _ in range(8)]
        stream = A.h2_stream(frames)
        self.assertEqual(len(stream), 8 * A.H2_FRAME)
        self.assertEqual([stream[i * 60 + 1] for i in range(4)], list(A.H2_SEQ))
        self.assertEqual(A.parse_h2(stream), (8, 0))
        self.assertEqual(A.parse_h2(b"\x00\x00" + stream)[0], 8)

    def test_garbage_has_no_frames(self):
        self.assertEqual(A.parse_h2(bytes(600))[0], 0)

    def test_level_scales_tone(self):
        loud, quiet = A.rms_dbfs(A.tone_pcm(8000, 0.5, 100)), A.rms_dbfs(A.tone_pcm(8000, 0.5, 1))
        self.assertAlmostEqual(loud - quiet, 40.0, delta=0.5)

    def test_rms_meter_handles_split_samples(self):
        pcm = A.tone_pcm(8000, 0.2, 50)
        m = A.RmsMeter()
        for i in range(0, len(pcm), 7):
            m.add(pcm[i:i + 7])
        self.assertAlmostEqual(m.dbfs(), A.rms_dbfs(pcm), delta=0.1)
        self.assertIsNone(A.RmsMeter().dbfs())
        self.assertEqual(A.rms_dbfs(bytes(100)), -120.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_msbc_encode(self):
        frames = A.encode_msbc(A.tone_pcm(16000, 0.5, 1))
        self.assertTrue(frames)
        self.assertTrue(all(len(f) == A.MSBC_FRAME and f[0] == A.MSBC_SYNC for f in frames))


if __name__ == "__main__":
    unittest.main()
