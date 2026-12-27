"""The question waiting for the operator is part of the job status, so a refreshed page can show it again."""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import server  # noqa: E402


class OpenPrompts(unittest.TestCase):
    def setUp(self):
        self.job = server.Job("job1", "c_avrcp_conformance", 1, ["python3"])

    def test_open_until_answered(self):
        self.job.track_prompt(json.dumps({"m": "prompt", "id": "p1", "title": "Next track", "timeout": 60}))
        p = self.job.open_prompts()
        self.assertEqual([(x["id"], x["title"]) for x in p], [("p1", "Next track")])
        self.assertTrue(58 <= p[0]["left"] <= 60)
        self.job.track_prompt('{"m":"prompt_done","id":"p1","answer":"detected"}')
        self.assertEqual(self.job.open_prompts(), [])

    def test_time_left_counts_down_and_never_goes_below_zero(self):
        self.job.track_prompt(json.dumps({"m": "prompt", "id": "p1", "timeout": 60}))
        self.job.prompts["p1"]["asked"] = time.time() - 100
        self.assertEqual(self.job.open_prompts()[0]["left"], 0)

    def test_other_output_is_ignored(self):
        for line in ("not json", "[1]", '{"m":"check","name":"prompt"}'):
            self.job.track_prompt(line)
        self.assertEqual(self.job.open_prompts(), [])


if __name__ == "__main__":
    unittest.main()
