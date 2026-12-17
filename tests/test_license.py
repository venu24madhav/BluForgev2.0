"""Per-radio Bluetooth license (APortsBT) read from btserver's `licenses` answer: parsing, the start check, and how
server.py uses it."""
import socket
import threading
import unittest
from unittest import mock
import _path  # noqa: F401
import bt_license
import server

NOW = 1797500000.0


def answer(bt=8, version="5.5.4", days=280):
    """A btserver `licenses` answer as LANforge 5.5.4 prints it (bt=None: an older build without the Bluetooth field)."""
    bt_field = "" if bt is None else " Bluetooth-Radios: %d" % bt
    return ("Version: %s  Compiled on: Wed Dec 16 12:45:42 PM PST 2026\n"
            "By: greearb On machine: Linux vb-f39-64 6.11.9-100.fc39.x86_64 x86_64 unknown\n"
            "Platform: Linux 64-bit\n\n"
            "Licenses: Shelves: 2  Cards: 999  Ports: 20000  Active Ports: 9999  Fire-CX: 9999\n"
            "  WanLinks: 0  Wl-2m: 9999  Wl-45m: 9999  WL-OEM100: 0 Wl-155m: 9999  Wl-1g: 9999  Wl-10g: 9999\n"
            "  80211AC-Radios: 9999 80211BE-Radios: 9999 TR-398: 1 TR-527 1\n"
            "  WEBGUI-ROBOT: 0 LF-WEBGUI: 1 WEBGUI-FRAMEGEN: 0%s\n"
            "LANforge Licenses expire in: %d days.\n"
            "Current use: Ports: 0  IPs: 0 Fire-CX: 0  Armageddon: 0  VOIP: 0\n"
            " >>RSLT: 0  Cmd: 'licenses' \n\ndefault@btbits>> " % (version, bt_field, days))


def lic(text=None, mode="enforce", error=None, clock=lambda: NOW):
    def fetch():
        if error:
            raise OSError(error)
        return text
    return bt_license.LicenseCheck(mode=mode, fetch=fetch, clock=clock)


class Parse(unittest.TestCase):
    def test_554_answer(self):
        got = bt_license.parse_licenses_answer(answer(8))
        self.assertEqual(got, {"version": (5, 5, 4), "has_licenses": True, "bt_radios": 8, "expire_days": 280})

    def test_553_answer_has_no_bluetooth_field(self):
        got = bt_license.parse_licenses_answer(answer(None, version="5.5.3.1"))
        self.assertIsNone(got["bt_radios"])
        self.assertEqual(got["version"], (5, 5, 3, 1))

    def test_garbage(self):
        for t in ("", None, "hello"):
            got = bt_license.parse_licenses_answer(t)
            self.assertFalse(got["has_licenses"])
            self.assertIsNone(got["bt_radios"])

    def test_parse_version(self):
        self.assertEqual(bt_license.parse_lf_version("5.5.3.1  64bit"), (5, 5, 3, 1))
        self.assertIsNone(bt_license.parse_lf_version(None))

    def test_host_of(self):
        self.assertEqual(bt_license.host_of("http://127.0.0.1:8080"), "127.0.0.1")
        self.assertEqual(bt_license.host_of("http://192.168.204.10:8080/"), "192.168.204.10")
        self.assertEqual(bt_license.host_of("http://lf-mgr"), "lf-mgr")


class LanforgeBuild(unittest.TestCase):
    """APortsBT keys work from LANforge 5.5.4 on; a build without the Bluetooth field must say so."""

    def test_553_refuses_with_upgrade_reason(self):
        c = lic(answer(None, version="5.5.3.1"))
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
        c = lic(answer(None, version="5.5.3.1"), mode="warn")
        self.assertEqual(c.check_start(0, []), (True, ""))
        self.assertIn("not supported", c.warnings()[0])
        self.assertNotIn("no Bluetooth job can start", c.warnings()[0])

    def test_newer_build_without_the_field_is_still_refused(self):
        ok, msg = lic(answer(None, version="5.6.0")).check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("does not report a Bluetooth radio license", msg)

    def test_554_reads_the_key(self):
        c = lic(answer(8))
        self.assertEqual(c.check_start(0, []), (True, ""))
        st = c.status()
        self.assertEqual(st["licensed_radios"], 8)
        self.assertTrue(st["supported"])
        self.assertEqual(st["lanforge_version"], "5.5.4")
        self.assertEqual(c.warnings(), [])

    def test_expiry_soon_is_a_note(self):
        self.assertTrue(any("expire in 10 day" in w for w in lic(answer(8, days=10)).warnings()))


class StartCheck(unittest.TestCase):
    def test_off_allows_everything_and_never_fetches(self):
        c = bt_license.LicenseCheck(mode="off", fetch=mock.Mock(side_effect=AssertionError("fetched")))
        self.assertEqual(c.check_start(5, range(20)), (True, ""))
        self.assertEqual(c.warnings([1, 2]), [])

    def test_within_and_past_the_count(self):
        c = lic(answer(2))
        self.assertTrue(c.check_start(0, [])[0])
        self.assertTrue(c.check_start(1, [0])[0])
        ok, msg = c.check_start(2, [0, 1])
        self.assertFalse(ok)
        self.assertIn("licensed for 2 Bluetooth radios", msg)

    def test_the_radio_itself_does_not_count_twice(self):
        self.assertTrue(lic(answer(1)).check_start(0, [0])[0])

    def test_zero_means_no_radio(self):
        ok, msg = lic(answer(0)).check_start(0, [])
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
        c = lic(answer(1), mode="warn")
        self.assertTrue(c.check_start(1, [0])[0])
        self.assertTrue(any("licensed for 1" in w for w in c.warnings([0, 1])))

    def test_answer_without_license_list(self):
        ok, msg = lic("Unknown command\n >>RSLT: 1  Cmd: 'licenses'").check_start(0, [])
        self.assertFalse(ok)
        self.assertIn("no license list", msg)

    def test_last_good_count_kept_through_an_outage_then_dropped(self):
        t = [NOW]
        state = {"fail": False}

        def fetch():
            if state["fail"]:
                raise OSError("down")
            return answer(3)
        c = bt_license.LicenseCheck(mode="enforce", fetch=fetch, clock=lambda: t[0])
        self.assertEqual(c.licensed(), 3)
        state["fail"] = True
        t[0] += bt_license.REFRESH_S + 1
        self.assertEqual(c.licensed(), 3)                       # within the grace period
        self.assertTrue(any("using the count read earlier" in w for w in c.warnings()))
        t[0] += bt_license.GRACE_S
        self.assertIsNone(c.licensed())                         # grace over
        self.assertFalse(c.check_start(0, [])[0])

    def test_upgrade_clears_unsupported(self):
        t = [NOW]
        text = [answer(None, version="5.5.3.1")]
        c = bt_license.LicenseCheck(mode="enforce", fetch=lambda: text[0], clock=lambda: t[0])
        self.assertFalse(c.check_start(0, [])[0])
        text[0] = answer(8)
        t[0] += bt_license.REFRESH_S + 1
        self.assertEqual(c.check_start(0, []), (True, ""))

    def test_reads_are_cached(self):
        f = mock.Mock(return_value=answer(8))
        c = bt_license.LicenseCheck(mode="enforce", fetch=f, clock=lambda: NOW)
        for _ in range(5):
            c.check_start(0, [])
        self.assertEqual(f.call_count, 1)

    def test_bad_mode(self):
        with self.assertRaises(ValueError):
            bt_license.LicenseCheck(mode="maybe")


class CliReader(unittest.TestCase):
    """read_btserver_licenses against a tiny fake btserver CLI."""

    def _serve(self, reply):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)

        def run():
            conn, _ = srv.accept()
            with conn:
                conn.recv(100)
                conn.sendall(reply.encode())
            srv.close()
        threading.Thread(target=run, daemon=True).start()
        return srv.getsockname()[1]

    def test_reads_until_result_line(self):
        port = self._serve(answer(8))
        text = bt_license.read_btserver_licenses("127.0.0.1", port, timeout=3)
        self.assertEqual(bt_license.parse_licenses_answer(text)["bt_radios"], 8)

    def test_no_result_line_is_an_error(self):
        port = self._serve("Welcome\n")
        with self.assertRaises(RuntimeError):
            bt_license.read_btserver_licenses("127.0.0.1", port, timeout=1)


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
        server.LICENSE = lic(answer(1))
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

    def test_start_refused_on_553(self):
        server.LICENSE = lic(answer(None, version="5.5.3.1"))
        jobs, proc = self._jobs()
        with mock.patch.object(server, "all_hci", return_value=[0, 1]), \
                mock.patch.object(server.subprocess, "Popen", return_value=proc):
            ok, msg, jid = jobs.start("adv", 0, ["x"])
        self.assertFalse(ok)
        self.assertIn("not supported by LANforge 5.5.3.1", msg)

    def test_snapshot_and_health_carry_license(self):
        server.LICENSE = lic(answer(0))
        server.LICENSE.refresh()
        snap = server.JOBS.snapshot()
        self.assertEqual(snap["license"]["licensed_radios"], 0)
        self.assertTrue(any("no Bluetooth radio license" in w for w in snap["health"]["warnings"]))
        self.assertIn("license", server.health_report(detail=True)["checks"])


if __name__ == "__main__":
    unittest.main()
