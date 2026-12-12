"""The audio level of the A2DP test ('quiet test'): scales the signal, never the Bluetooth data rate."""
import os, struct, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import bluforge_classic as C
import server


def peak(pcm):
    return max(abs(x) for x in struct.unpack("<%dh" % (len(pcm) // 2), pcm))


class Level(unittest.TestCase):
    def test_factor(self):
        self.assertEqual(C.level_factor(100), 1.0)
        self.assertAlmostEqual(C.level_factor(3), 0.03)
        self.assertEqual(C.level_factor(None), 1.0)
        self.assertEqual(C.level_factor(0), 1.0)
        self.assertEqual(C.level_factor(500), 1.0)

    def test_generated_signal_is_quieter(self):
        full = C.gen_pcm("tone", seconds=1)
        low = C.gen_pcm("tone", seconds=1, level=3)
        self.assertLess(peak(low), peak(full) * 0.04)
        self.assertGreater(peak(low), 100)          # quiet, not silent

    def test_wav_scaling(self):
        pcm = struct.pack("<4h", 1000, -1000, 20000, -20000)
        self.assertEqual(struct.unpack("<4h", C.scale_pcm(pcm, 0.1)), (100, -100, 2000, -2000))
        self.assertEqual(C.scale_pcm(pcm, 1.0), pcm)

    def test_cli_and_server(self):
        argv = server.build_classic_argv("c_a2dp", 0, {"addr": "6A:EA:C1:BE:24:EB", "level": 3, "runs": 3})
        self.assertEqual(argv[argv.index("--level") + 1], "3")
        self.assertNotIn("--level", server.build_classic_argv("c_a2dp", 0, {"addr": "6A:EA:C1:BE:24:EB"}))
        with self.assertRaises(ValueError):
            server.build_classic_argv("c_a2dp", 0, {"addr": "6A:EA:C1:BE:24:EB", "level": 0})


if __name__ == "__main__":
    unittest.main()
