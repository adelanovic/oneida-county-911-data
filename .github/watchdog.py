"""Dispatch only a missing primary run. Failed validations and set-aside reports need human review.

A run that set a report aside ends red after publishing the others. Repeating it would give the
same result, so it is reported here and never dispatched again.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess

WORKFLOW = "dispatch.yml"
PREFIX = "Oneida "
SLOTS = [(13, 31, "daily"), (19, 49, "recovery")]


def due(now, slots):
    today = [(now.replace(hour=h, minute=m, second=0, microsecond=0), mode)
             for h, m, mode in slots]
    return max((stamp, mode) for stamp, mode in today +
               [(stamp - timedelta(days=1), mode) for stamp, mode in today]
               if stamp <= now)


def decide(runs, start, title):
    if any(r["status"] != "completed" for r in runs):
        return "busy"
    matching = [r for r in runs if r["display_title"] == title and
                datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")) >= start]
    if not matching:
        return "missing"
    last = max(matching, key=lambda r: r["id"])
    print(last["html_url"], last["conclusion"])
    return "covered" if last["conclusion"] == "success" else "review"


def check_slots(now, runs, repo):
    failures = []
    for slot in SLOTS:
        start, mode = due(now, [slot])
        if len(runs) >= 100 and min(r["created_at"] for r in runs) >= start.strftime("%Y-%m-%dT%H:%M:%SZ"):
            raise SystemExit("History truncated. Inspect runs manually.")
        status = decide(runs, start, PREFIX + mode)
        print(mode, start.isoformat(), status)
        if status == "review":
            failures.append(mode)
        if status == "missing" and now - start >= timedelta(hours=1):
            subprocess.run(["gh", "workflow", "run", WORKFLOW, "--repo", repo,
                            "--ref", "main", "-f", "mode=" + mode], check=True)
    if failures:
        raise SystemExit("Review previous failures: " + ", ".join(failures))


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    url = f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?branch=main&per_page=100"
    response = json.loads(subprocess.check_output(["gh", "api", url]))
    check_slots(datetime.now(timezone.utc), response["workflow_runs"], repo)


if __name__ == "__main__":
    main()
