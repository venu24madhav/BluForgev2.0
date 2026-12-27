"""conf_station.sdp_raw(): a DUT that does not answer gives an instruction, never a raw tool error."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import conf_station as cs  # noqa: E402


def owner():
    return next(c for c in vars(cs).values() if isinstance(c, type) and "sdp_raw" in vars(c))


class SdpRaw(unittest.TestCase):
    def read(self, answers):
        st = mock.Mock(hci=1, addr="6A:EA:C1:BE:24:EB")
        with mock.patch.object(cs.shutil, "which", return_value="/usr/bin/sdptool"), \
                mock.patch.object(cs.bc, "_run", side_effect=[(1, a) for a in answers]) as run:
            ok, txt = owner().sdp_raw(st)
        return ok, txt, run.call_count

    def test_silent_dut(self):
        for a in ("Failed to connect to SDP server: Host is down", "Command 'sdptool' timed out after 45 seconds"):
            ok, txt, n = self.read([a] * 3)
            self.assertEqual((ok, n), (False, 3))
            self.assertIn("switch it on", txt)
            self.assertNotIn("sdptool", txt)

    def test_answer_after_one_miss(self):
        self.assertEqual(self.read(["Host is down", "Attribute 0x0001"])[::2], (True, 2))


if __name__ == "__main__":
    unittest.main()
