"""Handing a radio back to BlueZ (hci_raw.force_recover) when the power-on is slow or answered Busy, and stopping
several jobs at once. No hardware: the mgmt calls are replaced by a fake controller with a clock."""
import threading
import time
import unittest
from unittest import mock
import _path  # noqa: F401
import hci_raw
import server


class FakeController:
    """Powers up `delay` seconds after the first power-on request. Requests made while one is pending are answered
    Busy, as the kernel's mgmt does; the first one gets no reply within its timeout when the power-on is slow."""

    def __init__(self, delay, powered=False):
        self.t = 0.0
        self.delay = delay
        self.powered_at = 0.0 if powered else None
        self.requests = 0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def powered(self, index, timeout=2.0):
        return self.powered_at is not None and self.t >= self.powered_at

    def power(self, index, on, timeout=5.0):
        self.requests += 1
        if self.powered(index):
            return True, "mgmt status 0x00"
        if self.powered_at is not None:          # a power-on is already pending
            return False, "mgmt status 0x0a (status event)"
        self.powered_at = self.t + self.delay
        if self.delay <= timeout:
            self.t = self.powered_at
            return True, "mgmt status 0x00"
        self.t += timeout
        return False, "timeout waiting for mgmt reply (index %d)" % index


def run(fake, timeout=hci_raw.RESTORE_TIMEOUT_S):
    with mock.patch.object(hci_raw, "btmgmt_power", fake.power), \
            mock.patch.object(hci_raw, "mgmt_powered", fake.powered), \
            mock.patch.object(hci_raw.time, "time", fake.time), \
            mock.patch.object(hci_raw.time, "sleep", fake.sleep):
        return hci_raw.force_recover(1, timeout=timeout)


class ForceRecover(unittest.TestCase):
    def test_fast_power_on(self):
        f = FakeController(delay=0.2)
        ok, msg = run(f)
        self.assertTrue(ok, msg)
        self.assertEqual(f.requests, 1)

    def test_already_powered_sends_nothing(self):
        f = FakeController(delay=0, powered=True)
        self.assertTrue(run(f)[0])
        self.assertEqual(f.requests, 0)

    def test_slow_power_on_as_measured_on_204_24(self):
        """12.5 s: the old 5 s loop reported this radio as NOT restored."""
        f = FakeController(delay=12.5)
        ok, msg = run(f)
        self.assertTrue(ok, msg)
        self.assertEqual(f.requests, 1, "must wait for the pending power-on, not pile up requests that get Busy")
        self.assertGreaterEqual(f.t, 12.5)

    def test_never_powers_gives_up_with_reason(self):
        f = FakeController(delay=1000)
        ok, msg = run(f, timeout=25)
        self.assertFalse(ok)
        self.assertIn("still not powered", msg)
        self.assertLessEqual(f.t, 26)

    def test_busy_from_bluetoothd_then_powered(self):
        """bluetoothd's own power-on is pending when ours arrives: Busy, then the radio comes up."""
        f = FakeController(delay=3)
        f.powered_at = 3.0                       # someone else's power-on, due at t=3
        ok, msg = run(f)
        self.assertTrue(ok, msg)
        self.assertEqual(f.requests, 1)


class StopAllInParallel(unittest.TestCase):
    def test_jobs_are_stopped_together(self):
        jobs = server.Jobs()
        for jid in ("job1", "job2", "job3"):
            j = mock.Mock()
            j.proc.poll.return_value = None
            jobs.jobs[jid] = j
        started = []

        def slow_stop(jid, timeout=5.0):
            started.append((jid, time.time()))
            time.sleep(0.3)
            return (jid != "job2"), "msg %s" % jid
        with mock.patch.object(jobs, "stop", side_effect=slow_stop):
            t0 = time.time()
            failed = jobs.stop_all()
            took = time.time() - t0
        self.assertEqual(failed, [("job2", "msg job2")])
        self.assertLess(took, 0.8, "stops ran one after another")
        self.assertEqual(len(started), 3)

    def test_finished_jobs_are_skipped(self):
        jobs = server.Jobs()
        done = mock.Mock()
        done.proc.poll.return_value = 0
        jobs.jobs["old"] = done
        with mock.patch.object(jobs, "stop") as st:
            self.assertEqual(jobs.stop_all(), [])
        st.assert_not_called()


if __name__ == "__main__":
    unittest.main()
