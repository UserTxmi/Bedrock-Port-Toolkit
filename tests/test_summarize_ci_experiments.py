from copy import deepcopy
import unittest

from tools.summarize_ci_experiments import summarize


class SummarizeCIExperimentsTests(unittest.TestCase):
    def setUp(self):
        self.run = dict(id=14, status="completed", run_attempt=1, conclusion="success",
                        head_sha="abc", created_at="2026-01-01T12:00:00Z")
        self.jobs = {"total_count": 2, "jobs": [
            dict(id=i, run_id=14, run_attempt=1, status="completed", conclusion="success",
                 name=name, started_at=f"2026-01-01T12:{start}:00Z",
                 completed_at=f"2026-01-01T12:{end}:00Z")
            for i, name, start, end in [(1, "python", "01", "05"), (2, "minecraft", "02", "07")]
        ]}

    def test_overlapping_jobs_separate_queue_wall_and_runner_time(self):
        row = summarize(self.run, self.jobs, "warm")
        self.assertEqual((row["initial_queue_seconds"], row["elapsed_seconds"], row["runner_seconds"]),
                         (60, 420, 540))
        self.assertEqual(row["executed_jobs"], 2)
        self.assertEqual(row["label"], "warm")

    def test_preserves_failure_and_skipped_coverage(self):
        self.run["conclusion"] = self.jobs["jobs"][0]["conclusion"] = "failure"
        self.jobs["jobs"][1].update(conclusion="skipped", started_at=None, completed_at=None)
        self.jobs["jobs"][0]["steps"] = [dict(conclusion="failure", completed_at="2026-01-01T12:04:00Z")]
        row = summarize(self.run, self.jobs)
        self.assertEqual(row["first_failed_step_seconds"], 240)
        self.assertEqual(row["conclusion"], "failure")
        self.assertEqual(row["failed_jobs"], ["python"])
        self.assertEqual(row["skipped_jobs"], ["minecraft"])
        self.assertEqual(row["runner_seconds"], 240)

    def test_rejects_partial_or_ambiguous_metadata(self):
        for changes in [{"run_attempt": 2}, {"run_id": 23}, {"status": "in_progress"},
                        {"id": 1}, {"started_at": None}, {"started_at": "2026-01-01T12:10:00Z"},
                        {"started_at": "2026-01-01T12:00:00"}]:
            with self.subTest(changes=changes):
                jobs = deepcopy(self.jobs)
                jobs["jobs"][1].update(changes)
                with self.assertRaises(ValueError):
                    summarize(self.run, jobs)
        with self.assertRaises(ValueError):
            summarize(self.run, dict(self.jobs, total_count=101))
        with self.assertRaises(ValueError):
            summarize(dict(self.run, run_attempt=2), self.jobs)
