"""Server side of the conformance run: argument validation, operator answers reaching the job, catalogue payload and
safe report serving. Hardware-free."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import _path  # noqa: F401
import server

ADDR = "5C:35:89:B4:55:93"


class Argv(unittest.TestCase):
    def test_defaults(self):
        a = server.build_classic_argv("c_conformance", 2, {"addr": ADDR.lower()})
        self.assertEqual(a[a.index("conformance") + 1], ADDR)
        self.assertEqual(a[a.index("--operator") + 1], "gui")
        self.assertNotIn("--procedures", a)
        self.assertNotIn("--no-trace", a)

    def test_values_pass_through(self):
        a = server.build_classic_argv("c_conformance", 2, {
            "addr": ADDR, "procedures": ["sdp_record", "avdtp_tester_setup"], "operator": "none",
            "declare": {"mono": True, "listener": False, "dut_can_connect": None}, "no_trace": True, "latency": "150"})
        self.assertEqual(a[a.index("--procedures") + 1], "sdp_record,avdtp_tester_setup")
        self.assertEqual(a[a.index("--operator") + 1], "none")
        decl = [a[i + 1] for i, x in enumerate(a) if x == "--declare"]
        self.assertEqual(decl, ["mono=yes", "listener=no"])
        self.assertIn("--no-trace", a)
        self.assertEqual(a[a.index("--latency") + 1], "150")

    def test_bad_input_is_refused(self):
        for bad in ({"addr": "nope"}, {"addr": ADDR, "procedures": ["rm -rf"]}, {"addr": ADDR, "procedures": "sdp_record"},
                    {"addr": ADDR, "operator": "tty"}, {"addr": ADDR, "declare": {"volume": True}},
                    {"addr": ADDR, "declare": {"mono": "yes"}}, {"addr": ADDR, "declare": []},
                    {"addr": ADDR, "latency": "5"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                server.build_classic_argv("c_conformance", 2, bad)

    def test_no_trace_needs_a_real_true(self):
        a = server.build_classic_argv("c_conformance", 2, {"addr": ADDR, "no_trace": "false"})
        self.assertNotIn("--no-trace", a)

    def test_it_is_a_classic_job(self):
        self.assertIn("c_conformance", server.CLASSIC_JOB_KINDS)
        st = server.Job("j", "c_conformance", 1, ["p", "-u", "c", "--hci", "1", "conformance", ADDR]).status()
        self.assertEqual(st["addr"], ADDR)

    def test_cli_accepts_what_the_server_builds(self):
        import bluforge_classic as bc
        a = server.build_classic_argv("c_conformance", 2, {"addr": ADDR, "procedures": ["sdp_record"],
                                                            "declare": {"mono": True}, "no_trace": True})
        ns = bc.build_parser().parse_args(a[3:])
        self.assertEqual((ns.cmd, ns.addr, ns.procedures, ns.operator, ns.declare, ns.no_trace),
                         ("conformance", ADDR, "sdp_record", "gui", ["mono=yes"], True))


class Answers(unittest.TestCase):
    def test_answer_reaches_the_job_stdin(self):
        jobs = server.Jobs()
        job = server.Job("job9", "c_conformance", 1, [sys.executable])
        job.proc = subprocess.Popen([sys.executable, "-c", "import sys; print(sys.stdin.readline().strip())"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        jobs.jobs["job9"] = job
        ok, msg = jobs.answer("job9", "p3", "yes")
        self.assertTrue(ok, msg)
        out, _ = job.proc.communicate(timeout=10)
        self.assertEqual(json.loads(out), {"prompt": "p3", "answer": "yes"})
        ok, msg = jobs.answer("job9", "p4", "no")                 # finished now
        self.assertFalse(ok)

    def test_only_conformance_jobs_take_answers(self):
        jobs = server.Jobs()
        jobs.jobs["j1"] = server.Job("j1", "c_a2dp", 1, [])
        self.assertFalse(jobs.answer("j1", "p1", "yes")[0])
        self.assertFalse(jobs.answer("nope", "p1", "yes")[0])

    def test_answer_format_is_strict(self):
        self.assertTrue(server.PROMPT_ID_RE.match("p12"))
        self.assertTrue(server.ANSWER_RE.match("single speaker"))
        for bad in ("p", "x1", "p1; rm", "../p1"):
            self.assertFalse(server.PROMPT_ID_RE.match(bad), bad)
        for bad in ("", "Yes", "yes\n{", "a" * 30, "1"):
            self.assertFalse(server.ANSWER_RE.match(bad), bad)


class CatalogAndFiles(unittest.TestCase):
    def test_catalog_payload(self):
        c = server.conformance_catalog()
        self.assertEqual(c["order"][0], "sdp_record")
        self.assertIn("not a Bluetooth SIG Validated Test System", c["disclaimer"])
        self.assertTrue(any(t["id"] == "AVDTP/SNK/ACP/SIG/SMG/BV-18-C" for t in c["testcases"]))
        self.assertTrue(all(set(p["testcases"]) for p in c["procedures"].values() if not p.get("extra")))
        self.assertEqual(c["summary"]["total"], len(c["testcases"]))
        self.assertEqual(sum(c["summary"]["coverage"].values()), c["summary"]["total"])
        self.assertTrue(all("coverage" in t for t in c["testcases"]))
        json.dumps(c)                                          # must be serialisable as-is

    def test_report_file_lookup_is_confined(self):
        with tempfile.TemporaryDirectory() as d:
            saved = server.CONF_DIR
            server.CONF_DIR = d
            try:
                folder = "20261206-120000_5C3589B45593"
                os.makedirs(os.path.join(d, folder))
                with open(os.path.join(d, folder, "report.html"), "w") as f:
                    f.write("<html></html>")
                hit = server.conformance_file(folder, "report.html")
                self.assertEqual(hit[1], "text/html; charset=utf-8")
                for f_, n in ((folder, "report.htm"), ("..", "report.html"), ("../x", "report.html"),
                              (folder, "../report.html"), ("20261206-120000_5c3589b45593", "report.html"),
                              (folder, "trace.btsnoop")):
                    self.assertIsNone(server.conformance_file(f_, n), (f_, n))
            finally:
                server.CONF_DIR = saved


if __name__ == "__main__":
    unittest.main()
