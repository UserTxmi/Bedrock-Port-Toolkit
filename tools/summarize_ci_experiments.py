"""Measure a saved first-attempt GitHub Actions run without contacting GitHub.

Pass the JSON from GET /repos/{owner}/{repo}/actions/runs/{id} and
GET /repos/{owner}/{repo}/actions/runs/{id}/attempts/1/jobs?per_page=100.
For larger runs, combine pages under "jobs" and retain "total_count".

Example: python -m tools.summarize_ci_experiments run.json jobs.json --label warm
One JSON row per invocation. Labels are operator-supplied, not proof of cache hits.
Compare only equivalent runs; confirm actual hit/miss and probe coverage in logs.
Elapsed ends at the last executed job, not workflow-status publication. Runner
seconds sum overlapping job durations; they are NOT billable minutes or dollars.
Initial queue is creation to first job start. First failed step is a proxy for
time to a useful failure; null means no such timestamp was available.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("expected timestamp with UTC offset")
    return parsed


def summarize(run, payload, label=None):
    if run["status"] != "completed" or run["run_attempt"] != 1:
        raise ValueError("a completed first attempt is required; do not mix reruns")
    jobs = payload["jobs"]
    if not jobs or len(jobs) != payload["total_count"] or len({j["id"] for j in jobs}) != len(jobs):
        raise ValueError("all job pages are required, without duplicate jobs")
    created = timestamp(run["created_at"])
    windows, skipped, failures, failed_steps = [], [], [], []
    for job in jobs:
        if (job["run_id"], job["run_attempt"], job["status"]) != (run["id"], 1, "completed"):
            raise ValueError("job belongs to a different run/attempt or is unfinished")
        if job["conclusion"] == "skipped":
            skipped.append(job["name"])
            continue
        start, finish = timestamp(job["started_at"]), timestamp(job["completed_at"])
        if not created <= start <= finish:
            raise ValueError("inconsistent run/job timestamps")
        windows.append((start, finish))
        if job["conclusion"] in {"failure", "timed_out"}:
            failures.append(job["name"])
            for step in job.get("steps", []):
                if step["conclusion"] == "failure" and step.get("completed_at"):
                    finished = timestamp(step["completed_at"])
                    if not start <= finished <= finish:
                        raise ValueError("inconsistent step completion timestamp")
                    failed_steps.append(finished)
    if not windows:
        raise ValueError("no executed job to measure")
    return {
        "id": run["id"], "attempt": 1, "sha": run["head_sha"], "label": label,
        "conclusion": run["conclusion"], "executed_jobs": len(windows),
        "skipped_jobs": skipped, "failed_jobs": failures,
        "first_failed_step_seconds": (min(failed_steps) - created).total_seconds() if failed_steps else None,
        "initial_queue_seconds": (min(s for s, _ in windows) - created).total_seconds(),
        "elapsed_seconds": (max(e for _, e in windows) - created).total_seconds(),
        "runner_seconds": sum((e - s).total_seconds() for s, e in windows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--label", help="e.g. cold, warm, or disabled")
    args = parser.parse_args()
    try:
        row = summarize(json.loads(args.run.read_text()), json.loads(args.jobs.read_text()), args.label)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"cannot summarize CI run: {exc}\n")
    print(json.dumps(row, sort_keys=True))


if __name__ == "__main__":
    main()
