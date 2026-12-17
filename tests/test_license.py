"""Per-radio Bluetooth license (APortsBT) read from btserver: parsing, the start check, and how server.py uses it."""
import time
import unittest
from unittest import mock
import _path  # noqa: F401
import bt_license
import server

NOW = 1765650000.0      # Dec 2025: Ben's test key (expiry 1828665976, Dec 2027) is valid then
BEN_KEY = "APortsBT 8 LF3oc4SLpMO7E ben-test 1828665976"


def lic(text=None, mode="enforce", error=None, clock=lambda: NOW):
    def fetch():
        if error:
            raise OSError(error)
        return {"license": text}
    return bt_license.LicenseCheck(mode=mode, fetch=fetch, clock=clock)


class Parse(unittest.TestCase):
    def test_ben_test_key(self):
        self.assertEqual(bt_license.parse_license_text(BEN_KEY, now=NOW), (8, []))

    def test_other_features_ignored_and_lines_summed(self):
        text = "Layer3 100 abc x forever\n" + BEN_KEY + "\nAPortsBT 2 key2 extra forever 00:11:22:33:44:55\nWiFi-STA 50 k n forever"
        self.assertEqual(bt_license.parse_license_text(text, now=NOW)[0], 10)

    def test_escaped_newlines(self):
        self.assertEqual(bt_license.parse_license_text("Layer3 1 a b forever\\n" + BEN_KEY, now=NOW)[0], 8)

    def test_expired_line_does_not_count(self):
        n, notes = bt_license.parse_license_text("APortsBT 4 k n 1000", now=NOW)
        self.assertEqual(n, 0)
        self.assertIn("expired", notes[0])

    def test_garbage(self):
        self.assertEqual(bt_license.parse_license_text("APortsBT x\n\n  \nAPortsBT", now=NOW)[0], 0)
        self.assertEqual(bt_license.parse_license_text("", now=NOW)[0], 0)
        self.assertEqual(bt_license.parse_license_text(None, now=NOW)[0], 0)



def lic_v(sw_version, text=BEN_KEY, mode="enforce", version_error=None):
    def fetch_version():
        if version_error:
            raise OSError(version_error)
        return {"resource": {"sw version": sw_version}}
    return bt_license.LicenseCheck(mode=mode, fetch=lambda: {"license": text}, fetch_version=fetch_version, clock=lambda: NOW)


class LanforgeBuild(unittest.TestCase):
    """APortsBT keys work from LANforge 5.5.4 on; an older build must say so instead of reading the license list."""

    def test_parse_version(self):
        self.assertEqual(bt_license.parse_lf_version("5.5.3.1  64bit"), (5, 5, 3, 1))
        self.assertEqual(bt_license.parse_lf_version("5.5.4"), (5, 5, 4))
        self.assertIsNone(bt_license.parse_lf_version(""))
        self.assertIsNone(bt_license.parse_lf_version(None))

    def test_553_refuses_with_upgrade_reason_even_with_a_key(self):
        c = lic_v("5.5.3.1  64bit")
        ok, msg = c.check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("not supported by LANforge 5.5.3.1", msg)
        self.assertIn("5.5.4", msg)
        st = c.status()
        self.assertFalse(st["supported"])
        self.assertIsNone(st["licensed_radios"])
        self.assertEqual(st["lanforge_version"], "5.5.3.1")
        self.assertEqual(len(c.warnings()), 1)
        self.assertIn("no Bluetooth job can start", c.warnings()[0])

    def test_553_warn_mode_allows_but_warns(self):
        c = lic_v("5.5.3.1  64bit", mode="warn")
        self.assertEqual(c.check_start(0, []), (True, ""))
        self.assertIn("not supported", c.warnings()[0])
        self.assertNotIn("no Bluetooth job can start", c.warnings()[0])

    def test_554_reads_the_key(self):
        c = lic_v("5.5.4  64bit")
        self.assertEqual(c.check_start(0, []), (True, ""))
        self.assertEqual(c.status()["licensed_radios"], 8)
        self.assertTrue(c.status()["supported"])

    def test_554_without_bt_key_means_no_radio(self):
        c = lic_v("5.5.4  64bit", text="Layer3 100 abc x forever")
        ok, msg = c.check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("no Bluetooth radio license", msg)

    def test_unreadable_version_falls_back_to_the_license_list(self):
        c = lic_v(None, version_error="refused")
        self.assertEqual(c.check_start(0, []), (True, ""))
        self.assertEqual(c.status()["licensed_radios"], 8)

    def test_empty_license_list_is_an_error_not_zero(self):
        c = lic_v("5.5.4  64bit", text="")
        ok, msg = c.check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("empty license list", msg)

class StartCheck(unittest.TestCase):
    def test_off_allows_everything_and_never_fetches(self):
        c = bt_license.LicenseCheck(mode="off", fetch=mock.Mock(side_effect=AssertionError("fetched")))
        self.assertEqual(c.check_start(5, range(20)), (True, ""))
        self.assertEqual(c.warnings([1, 2]), [])

    def test_within_and_past_the_count(self):
        c = lic("APortsBT 2 k n forever")
        self.assertTrue(c.check_start(0, [])[0])
        self.assertTrue(c.check_start(1, [0])[0])
        ok, msg = c.check_start(2, [0, 1])
        self.assertFalse(ok)
        self.assertIn("licensed for 2 Bluetooth radios", msg)

    def test_the_radio_itself_does_not_count_twice(self):
        self.assertTrue(lic("APortsBT 1 k n forever").check_start(0, [0])[0])

    def test_no_bt_license_means_no_radio(self):
        ok, msg = lic("Layer3 100 k n forever").check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("no Bluetooth radio license", msg)

    def test_unreachable_enforce_refuses_with_reason(self):
        ok, msg = lic(error="Connection refused").check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("Connection refused", msg)

    def test_unreachable_warn_allows_and_warns(self):
        c = lic(error="Connection refused", mode="warn")
        self.assertEqual(c.check_start(0, []), (True, ""))
        self.assertTrue(any("could not be read" in w for w in c.warnings()))

    def test_warn_mode_over_count_allows(self):
        c = lic("APortsBT 1 k n forever", mode="warn")
        self.assertTrue(c.check_start(1, [0])[0])
        self.assertTrue(any("licensed for 1" in w for w in c.warnings([0, 1])))

    def test_answer_without_license_field(self):
        c = bt_license.LicenseCheck(mode="enforce", fetch=lambda: {"other": 1}, clock=lambda: NOW)
        ok, msg = c.check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("no 'license' field", msg)

    def test_last_good_count_kept_through_an_outage_then_dropped(self):
        t = [NOW]
        state = {"fail": False}

        def fetch():
            if state["fail"]:
                raise OSError("down")
            return {"license": "APortsBT 3 k n forever"}
        c = bt_license.LicenseCheck(mode="enforce", fetch=fetch, clock=lambda: t[0])
        self.assertEqual(c.licensed(), 3)
        state["fail"] = True
        t[0] += bt_license.REFRESH_S + 1
        self.assertEqual(c.licensed(), 3)                       # within the grace period
        self.assertTrue(any("using the count read earlier" in w for w in c.warnings()))
        t[0] += bt_license.GRACE_S
        self.assertIsNone(c.licensed())                         # grace over
        self.assertFalse(c.check_start(0, [])[0])

    def test_reads_are_cached(self):
        f = mock.Mock(return_value={"license": BEN_KEY})
        c = bt_license.LicenseCheck(mode="enforce", fetch=f, clock=lambda: NOW)
        for _ in range(5):
            c.check_start(0, [])
        self.assertEqual(f.call_count, 1)

    def test_bad_mode(self):
        with self.assertRaises(ValueError):
            bt_license.LicenseCheck(mode="maybe")


class ServerUsesLicense(unittest.TestCase):
    """Jobs.start refuses past the licensed count; the default (import) mode changes nothing."""
    def setUp(self):
        self.saved = server.LICENSE

    def tearDown(self):
        server.LICENSE = self.saved

    def _jobs(self):
        jobs = server.Jobs()
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdout = iter(())
        return jobs, proc

    def test_import_default_is_off(self):
        self.assertEqual(server.LICENSE.mode, "off")

    def test_start_refused_past_count(self):
        server.LICENSE = lic("APortsBT 1 k n forever")
        jobs, proc = self._jobs()
        with mock.patch.object(server, "all_hci", return_value=[0, 1]), \
                mock.patch.object(server.subprocess, "Popen", return_value=proc), \
                mock.patch.object(server.threading, "Thread"):
            ok, _, _ = jobs.start("adv", 0, ["x"])
            self.assertTrue(ok)
            ok, msg, jid = jobs.start("adv", 1, ["x"])
        self.assertFalse(ok)
        self.assertIsNone(jid)
        self.assertIn("licensed for 1 Bluetooth radio ", msg)

    def test_snapshot_and_health_carry_license(self):
        server.LICENSE = lic("Layer3 1 k n forever")
        server.LICENSE.refresh()
        snap = server.JOBS.snapshot()
        self.assertEqual(snap["license"]["licensed_radios"], 0)
        self.assertTrue(any("no Bluetooth radio license" in w for w in snap["health"]["warnings"]))
        self.assertIn("license", server.health_report(detail=True)["checks"])


if __name__ == "__main__":
    unittest.main()
