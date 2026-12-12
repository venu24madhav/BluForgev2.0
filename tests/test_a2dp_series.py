"""The A2DP test series (the customer KPIs): several runs from a disconnected device, each saved, and one series file with the
KPIs of every run, their median and spread. Runs on fake hardware (tests/test_classic_load.py) with a fake HCI meter
(tests/test_delay.py); the KPI arithmetic is checked against figures worked out by hand."""
import json
import os
import unittest

import _path  # noqa: F401
import a2dp_kpis as K
import bluforge_classic as bc
import test_classic_load as tcl
from test_delay import INTERVAL, REPORT, fake_module

START = {"accepted": True, "answer_ms": 41.0, "first_packet_ms": 12.0, "first_audio_ms": 80.0, "host_ms": 27.0, "restarts": 0,
         "restart_answer_ms": [], "rejected": 0, "unanswered": 0, "basis": "test"}


def run_series(extra=(), start=START, report=REPORT):
    mod = fake_module(report=report, interval=INTERVAL, start=start)
    tail = ["a2dp", tcl.ADDR, "-t", "1", "--interval", "0.05", "--runs", "3", "--dut-firmware", "FW 1.2.3",
            "--distance-m", "1.5"] + list(extra)
    return tcl.run_job_ctx(tail, [None], drop_at=10 ** 6, acl_module=mod, entry=bc.job_a2dp_entry)


class Series(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc, cls.sm, cls.ctx = run_series()

    def test_three_runs_each_from_a_disconnected_device(self):
        self.assertEqual(self.rc, 0, self.sm.get("fail_reasons"))
        self.assertEqual((self.sm["test"], self.sm["runs_requested"], self.sm["runs_done"]), ("a2dp_series", 3, 3))
        self.assertEqual(self.ctx["bz"].calls.count("Disconnect"), 3)                 # before every run
        for r in self.sm["runs"]:
            self.assertEqual(r["kpis"]["kpis"]["connect_ms"], 12.0)                  # every run connected afresh

    def test_each_run_is_saved_and_named_with_its_checksum(self):
        d = os.path.join(self.ctx["dir"], "classic")
        files = sorted(os.listdir(d))
        self.assertEqual(sum(1 for f in files if "_a2dp_" in f and f.endswith(".json")), 3)
        self.assertEqual(sum(1 for f in files if "_a2dpseries_" in f and f.endswith(".json")), 1)
        for r in self.sm["runs"]:
            self.assertTrue(r["file"] in files and len(r["json_sha256"]) == 64)

    def test_the_series_file_holds_every_runs_data(self):
        d = os.path.join(self.ctx["dir"], "classic")
        name = [f for f in os.listdir(d) if "_a2dpseries_" in f and f.endswith(".json")][0]
        with open(os.path.join(d, name)) as f:
            doc = json.load(f)
        self.assertEqual(len(doc["runs"]), 3)
        self.assertTrue(all(r["summary"]["test"] == "a2dp" and r["samples"] for r in doc["runs"]))

    def test_the_kpis_and_their_median(self):
        k = self.sm["kpis"]
        self.assertEqual((k["start_answer_ms"]["median"], k["first_audio_ms"]["median"]), (41.0, 80.0))
        self.assertEqual((k["delivery_p50_ms"]["median"], k["delivery_p99_ms"]["median"], k["jitter_ms"]["median"]), (13.0, 18.0, 2.3))
        self.assertEqual((k["disconnects"]["median"], k["device_suspends"]["n"]), (0.0, 3))

    def test_the_set_up_is_recorded(self):
        self.assertEqual((self.sm["dut_firmware"], self.sm["distance_m"]), ("FW 1.2.3", 1.5))

    def test_the_runs_are_not_shown_as_the_final_result(self):
        out = self.ctx["out"]
        self.assertEqual(out.count('{"m":"run_summary"'), 3)
        self.assertEqual(out.count('{"m":"summary"'), 1)


class SeriesFailures(unittest.TestCase):
    def test_a_failed_run_fails_the_series_and_says_which(self):
        rc, sm, _ = run_series(["--max-delay-ms", "15"])
        self.assertEqual(rc, 2)
        self.assertIn("run 1 failed", " ".join(sm["fail_reasons"]))
        self.assertEqual(sm["runs_done"], 3)

    def test_without_runs_the_test_is_one_run_as_before(self):
        mod = fake_module(report=REPORT, interval=INTERVAL, start=START)
        rc, sm, _ = tcl.run_job_ctx(["a2dp", tcl.ADDR, "-t", "1", "--interval", "0.05"], [None], drop_at=10 ** 6,
                                    acl_module=mod, entry=bc.job_a2dp_entry)
        self.assertEqual(sm["test"], "a2dp")
        self.assertEqual(sm["stream_start"]["answer_ms"], 41.0)

    def test_runs_out_of_range_are_refused(self):
        for bad in ("0", "11", "x"):
            with self.assertRaises(SystemExit):
                with open(os.devnull, "w") as dn:
                    import contextlib
                    with contextlib.redirect_stderr(dn):
                        bc.build_parser().parse_args(["--hci", "1", "a2dp", tcl.ADDR, "--runs", bad])


class Kpis(unittest.TestCase):
    def test_throughput_dip_skips_the_start_up_interval_and_needs_three_intervals(self):
        s = [{"state": "active", "delay_n": 5, "done_kbps": v} for v in (100, 330, 340, 170, 335)]
        self.assertEqual(K.throughput_dip(s), (332.5, 170.0, 51.1))            # median of 330, 340, 170, 335
        self.assertIsNone(K.throughput_dip(s[:3]))

    def test_intervals_without_audio_do_not_count(self):
        s = [{"state": "active", "delay_n": 5, "done_kbps": 300}] * 4 + [{"state": "idle", "delay_n": 0, "done_kbps": 0}]
        self.assertEqual(K.throughput_dip(s)[2], 100.0)

    def test_an_untrustworthy_delay_is_not_measured_not_zero(self):
        S = {"link_delay": {"available": True, "valid": False, "notes": ["only 1% kernel timestamps"],
                            "delay_ms": {"p50": 1, "p99": 2}, "jitter_ms": {"avg": 0.1}}}
        r = K.run_kpis(S, [])
        self.assertIsNone(r["kpis"]["delivery_p99_ms"])
        self.assertIn("kernel timestamps", r["not_measured"]["delivery_p99_ms"])
        self.assertIn("the delay measurement is not trustworthy", r["trust_problems"])

    def test_aggregate_median_and_range(self):
        runs = [{"kpis": dict.fromkeys(K.KPI_BY_KEY, None) | {"delivery_p99_ms": v}} for v in (20.0, 31.0, 25.0)]
        a = K.aggregate(runs + [None])
        self.assertEqual((a["delivery_p99_ms"]["median"], a["delivery_p99_ms"]["min"], a["delivery_p99_ms"]["max"], a["delivery_p99_ms"]["n"]),
                         (25.0, 20.0, 31.0, 3))
        self.assertEqual(a["connect_ms"]["n"], 0)


def agg(**vals):
    return K.aggregate([{"kpis": dict.fromkeys(K.KPI_BY_KEY, None) | {k: v[i] for k, v in vals.items()}}
                        for i in range(len(next(iter(vals.values()))))])


class Compare(unittest.TestCase):
    def test_a_clear_improvement_needs_separate_ranges(self):
        c = K.compare(agg(delivery_p99_ms=[30, 32, 35]), agg(delivery_p99_ms=[20, 22, 21]))
        self.assertEqual((c["delivery_p99_ms"]["result"], c["delivery_p99_ms"]["diff"]), ("better", -11.0))
        self.assertEqual(c["delivery_p99_ms"]["chance_by_luck"], 0.1)

    def test_overlapping_ranges_are_no_clear_change(self):
        c = K.compare(agg(delivery_p99_ms=[20, 30, 25]), agg(delivery_p99_ms=[22, 28, 24]))
        self.assertEqual(c["delivery_p99_ms"]["result"], "no clear change")

    def test_a_difference_below_the_floor_is_no_clear_change(self):
        c = K.compare(agg(delivery_p99_ms=[20.0, 20.1, 20.2]), agg(delivery_p99_ms=[20.5, 20.6, 20.7]))
        self.assertEqual(c["delivery_p99_ms"]["result"], "no clear change")

    def test_higher_is_better_for_throughput(self):
        c = K.compare(agg(worst_interval_pct=[60, 65, 70]), agg(worst_interval_pct=[95, 97, 99]))
        self.assertEqual(c["worst_interval_pct"]["result"], "better")

    def test_a_single_run_cannot_tell(self):
        c = K.compare(agg(jitter_ms=[5.0]), agg(jitter_ms=[2.0, 2.1]))
        self.assertEqual(c["jitter_ms"]["result"], "cannot tell")

    def test_chance_by_luck(self):
        self.assertEqual((K.chance_by_luck(3, 3), round(K.chance_by_luck(5, 5), 4)), (0.1, 0.0079))


if __name__ == "__main__":
    unittest.main()
