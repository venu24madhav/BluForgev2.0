"""A device without buttons or a speaker: its actions are commands (over SSH or on its console), and the verdict still comes from
what it sends over Bluetooth. A stand-in `ssh` program on PATH plays the remote side; nothing leaves this machine."""
import os
import shlex
import stat
import tempfile
import time
import unittest

import _path  # noqa: F401
import avrcp_conf as av
import conf_runner as cr
import dut_control as dc
import hfp_conf as hf
import server
import test_avrcp_conformance as ta
import test_conformance_runner as t2
import test_hfp_conformance as th

TESTER = "80:84:89:08:E2:0A"
SSH = {"type": "board", "control": "ssh", "host": "192.0.2.7", "user": "root", "adapter": "hci1"}


class Parse(unittest.TestCase):
    def test_defaults_and_placeholders(self):
        c = dc.Control(dc.parse(SSH), TESTER)
        self.assertIn("/org/bluez/hci1/dev_80_84_89_08_E2_0A org.bluez.MediaControl1.Next", c.command("next"))
        self.assertEqual(c.command("answer"), "")                   # no standard command exists for calls
        self.assertTrue(c.board)

    def test_connect_asks_for_the_service_of_the_profile(self):
        c = dc.Control(dc.parse(SSH), TESTER)
        self.assertTrue(c.command("connect").endswith("org.bluez.Device1.Connect"))
        c.connect_uuid = "0000110a-0000-1000-8000-00805f9b34fb"
        self.assertTrue(c.command("connect").endswith("Device1.ConnectProfile string:0000110a-0000-1000-8000-00805f9b34fb"))

    def test_own_command_and_removed_command(self):
        c = dc.Control(dc.parse(dict(SSH, commands={"answer": "phonectl answer {tester}", "next": ""})), TESTER)
        self.assertEqual(c.command("answer"), "phonectl answer " + TESTER)
        self.assertEqual(c.command("next"), "")

    def test_bad_input_is_refused(self):
        for bad in ({"host": "-oProxyCommand=x"}, {"host": "a b"}, {"host": ""}, {"user": "-l"}, {"user": "a;b"}, {"port": 0}, {"port": "x"},
                    {"adapter": "hci0;id"}, {"commands": {"boom": "x"}}, {"commands": {"next": "a\nb"}}, {"commands": {"next": "x" * 500}},
                    {"commands": []}, {"type": "phone"}, {"control": "telnet"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                dc.parse(dict(SSH, **bad))
        self.assertIsNone(dc.parse(None))

    def test_ssh_never_uses_a_local_shell_or_asks_for_a_password(self):
        a = dc.ssh_argv(dc.parse(SSH), "id; reboot")
        self.assertEqual(a[0], "ssh")
        self.assertEqual(a[-3:], ["--", "192.0.2.7", "id; reboot"])
        self.assertIn("BatchMode=yes", a)

    def test_server_arguments(self):
        a = server.build_classic_argv("c_avrcp_conformance", 0, {"addr": ta.DUT, "dut": SSH})
        self.assertEqual(dc.parse(a[a.index("--dut") + 1]), dc.parse(SSH))
        for tool in ("c_conformance", "c_hfp_conformance"):
            self.assertIn("--dut", server.build_classic_argv(tool, 0, {"addr": ta.DUT, "dut": SSH}))
            self.assertNotIn("--dut", server.build_classic_argv(tool, 0, {"addr": ta.DUT}))
        with self.assertRaises(ValueError):
            server.build_classic_argv("c_hfp_conformance", 0, {"addr": ta.DUT, "dut": dict(SSH, host="$(id)")})


class FakeSsh(unittest.TestCase):
    """PATH has an `ssh` that runs the remote command as this test decides."""
    script = "exit 0"

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.old = {k: os.environ.get(k) for k in ("PATH", "BLUFORGE_KEYS")}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None) for k, v in self.old.items()])
        os.environ["PATH"] = self.d.name + ":" + self.old["PATH"]
        os.environ["BLUFORGE_KEYS"] = os.path.join(self.d.name, "keys")
        self.calls = os.path.join(self.d.name, "calls")
        self.ssh(self.script)

    def ssh(self, body):
        p = os.path.join(self.d.name, "ssh")
        with open(p, "w") as f:
            f.write('#!/bin/bash\nfor c; do :; done\necho "$c" >> %s\n%s\n' % (shlex.quote(self.calls), body))
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)

    def called(self):
        try:
            with open(self.calls) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def op(self, **kw):
        return cr.Operator(None, control=dc.Control(dc.parse(dict(SSH, **kw)), TESTER))


class Actions(FakeSsh):
    def wait(self, detect, grace=0.5):
        c = dc.Control(dc.parse(SSH), TESTER)
        r = dc.wait_action(c.start("next"), detect, time.time, lambda s: time.sleep(min(s, 0.05)), lambda: False, grace=grace)
        return r, c.log[0]

    def test_seen(self):
        (seen, err), _log = self.wait(lambda: True)
        self.assertEqual((seen, err), (True, None))

    def test_command_ok_but_nothing_on_the_air(self):
        (seen, err), log = self.wait(lambda: False)
        self.assertEqual((seen, err, log["exit_code"]), (False, None, 0))

    def test_failures_are_explained(self):
        for body, word in (("echo 'Permission denied (publickey).'; exit 255", "authorized_keys"),
                           ("echo 'connect to host x: No route to host'; exit 255", "no SSH connection"),
                           ("echo 'dbus-send: command not found'; exit 127", "does not exist"),
                           ("echo 'Error org.bluez.Error.Failed'; exit 1", "org.bluez.Error.Failed"),
                           ("echo 'Host key verification failed.'; exit 255", "re-flashed")):
            self.ssh(body)
            (seen, err), _log = self.wait(lambda: False)
            self.assertFalse(seen)
            self.assertIn(word, err)

    def test_lost_connection_is_not_success(self):
        (seen, err), _log = self.wait(lambda: "lost")
        self.assertEqual((seen, err), (False, None))

    def test_a_hanging_command_is_ended(self):
        self.ssh("exec sleep 60")
        c = dc.Control(dc.parse(SSH), TESTER)
        t0 = time.time()
        dc.wait_action(c.start("next"), lambda: False, time.time, lambda s: time.sleep(0.02), lambda: False, limit=0.3)
        self.assertLess(time.time() - t0, 5)
        self.assertIsNotNone(c.log[0]["error"])

    def test_check_names_the_wrong_device(self):
        self.ssh("echo 'Linux 6.1 aarch64'; echo ==; echo yes; echo ==; echo '   variant       string 24:EB:16:38:25:D3'")
        self.assertTrue(dc.check(dc.parse(SSH), "24:EB:16:38:25:D3")["ok"])
        r = dc.check(dc.parse(SSH), "00:11:22:33:44:55")
        self.assertFalse(r["ok"])
        self.assertIn("another device", r["error"])

    def test_check_without_bluez(self):
        self.ssh("echo Linux; echo ==; echo no; echo ==; echo 'not found'")
        self.assertIn("own commands", dc.check(dc.parse(SSH))["warning"])

    def test_key_is_made_once_and_private(self):
        k = dc.public_key()
        self.assertTrue(k.startswith("ssh-ed25519 "))
        self.assertEqual(k, dc.public_key())
        self.assertEqual(stat.S_IMODE(os.stat(dc.key_path()).st_mode), 0o600)


class BoardAvrcp(FakeSsh):
    def go(self, st, procs, **kw):
        st.connect_device()
        pump = st.pump                                # simulated time runs ahead of a real process: slow it down a little

        def slow(s):
            pump(s)
            time.sleep(0.005)
        st.pump = slow
        return av.run(st, self.op(**kw), procs)

    def test_buttons_by_command_judged_on_the_air(self):
        st = ta.FakeStation()
        real = st.pump

        def pump(s):                                  # the "device" reacts to each command that reached it
            n = len(self.called())
            if n > getattr(st, "handled", 0):
                st.handled = n
                last = self.called()[-1]
                op = next((o for k, o in ((".Play", 0x44), (".Next", 0x4B), (".Previous", 0x4C)) if last.endswith(k)), None)
                if op:
                    st.dut.buttons = [op]
                    st.press_buttons()
            real(s)
            time.sleep(0.01)
        st.pump = pump
        res = self.go(st, ["buttons_ct"])
        p = res["procedures"]["buttons_ct"]
        got = {g["button"]: g["result"] for g in p["evidence"]["guided"]}
        self.assertEqual([got[k] for k in ("Play / Pause", "Next track", "Previous track")], ["received"] * 3, p)
        self.assertEqual(ta.tc(res, "AVRCP/CT/PTT/BV-01-C")["verdict"], cr.PASS)

    def test_no_ssh_connection_is_not_run_never_fail(self):
        self.ssh("echo 'No route to host'; exit 255")
        res = self.go(ta.FakeStation(), ["buttons_ct", "dut_initiated_connect", "dut_initiated_release"])
        for p in ("buttons_ct", "dut_initiated_connect", "dut_initiated_release"):
            self.assertEqual(res["procedures"][p]["verdict"], cr.NOT_RUN, res["procedures"][p])
            self.assertIn("no SSH connection", res["procedures"][p]["reason"])


class BoardHfp(FakeSsh):
    def test_call_steps_without_a_command_are_not_run(self):
        res = hf.run(th.FakeStation(), self.op(), None)
        for p in ("incoming_answer", "incoming_reject", "outgoing_redial"):
            self.assertEqual(res["procedures"][p]["verdict"], cr.NOT_RUN)
            self.assertIn("no command is set", res["procedures"][p]["reason"])
        self.assertFalse([p for p, r in res["procedures"].items() if r["verdict"] in (cr.FAIL, cr.ERROR)])

    def test_answer_by_command(self):
        st = th.FakeStation()
        real = st.pump

        def pump(s):
            if self.called() and not getattr(st, "sent", False):
                st.sent = True
                st.current().push("ATA")
            real(s)
            time.sleep(0.01)
        st.pump = pump
        res = hf.run(st, self.op(commands={"answer": "myphone answer"}), ["incoming_answer"])
        self.assertEqual(self.called(), ["myphone answer"])
        self.assertEqual(th.tc(res, "HFP/HF/ICA/BV-04-C")["verdict"], cr.PASS)
        self.assertIn("no command is set", " ".join(res["procedures"]["incoming_answer"]["notes"]))      # for ending the call

    def test_no_microphone_is_not_a_failure_of_a_board(self):
        for board in (True, False):
            st = th.FakeStation()
            ex = st.sco_exchange
            st.sco_exchange = lambda *a, **k: dict(ex(*a, **k), rx_bytes=0, msbc_frames_ok=0)
            op = self.op() if board else cr.Operator(None)
            v = hf.run(st, op, ["audio_cvsd", "audio_msbc"])["procedures"]
            self.assertEqual({v[p]["verdict"] for p in ("audio_cvsd", "audio_msbc")}, {cr.PASS if board else cr.FAIL})


class BoardA2dp(FakeSsh):
    def test_listening_does_not_apply(self):
        r = cr.run(t2.FakeStation(), self.op(), None)
        self.assertEqual(r["procedures"]["audio_listening"]["verdict"], cr.NA)
        self.assertEqual(r["procedures"]["media_transport"]["verdict"], cr.PASS)


class Console(unittest.TestCase):
    def test_the_command_is_shown(self):
        st, shown = ta.FakeStation(), []
        st.connect_device()

        def ask(p):
            shown.append(p)
            return "start" if "start" in p["choices"] else "no such button"
        op = cr.Operator(ask, control=dc.Control(dc.parse({"type": "board", "control": "console"}), TESTER))
        res = av.run(st, op, ["buttons_ct"])
        self.assertIn("terminal", shown[0]["text"])
        self.assertIn("MediaControl1.Play", shown[1]["command"])
        self.assertEqual(shown[1]["labels"]["no such button"], "Not supported by the device")
        self.assertEqual(res["procedures"]["buttons_ct"]["verdict"], cr.NA)


if __name__ == "__main__":
    unittest.main()
