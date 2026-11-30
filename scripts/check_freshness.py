#!/usr/bin/env python3
"""Check collection and ongoing-event freshness, optionally comparing the deployed data."""
import argparse
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

LIMITS = {"events": 2, "threats": 10}
SITE = "https://guillearria.github.io/global-observatory/"


def check_data(kind, data, now):
    errors = []
    limit = LIMITS[kind]
    records = [(kind, data)]
    if kind == "events":
        records += [(r["id"], r) for r in data["published"]
                    if r.get("event", {}).get("status") == "ongoing"]
    for name, record in records:
        try:
            stamp = datetime.fromisoformat((record.get("last_updated") or "").replace("Z", "+00:00"))
            age = (now - stamp).total_seconds() / 86400
        except (ValueError, TypeError):
            errors.append(f"{name}: missing or invalid refresh date")
            continue
        if age > limit or age < -1:
            errors.append(f"{name}: refresh age {age:.1f} days (limit {limit})")
    return errors


def collect_errors(live=False):
    now = datetime.now(UTC)
    errors = []
    for kind in LIMITS:
        data = json.loads(Path(f"frontend/data/{kind}.json").read_text())
        errors.extend(check_data(kind, data, now))
        if live:
            try:
                # Cache-bust like frontend/app.js does, so a stale CDN copy cannot pass for the deploy.
                url = f"{SITE}data/{kind}.json?t={int(now.timestamp())}"
                request = Request(url, headers={"Cache-Control": "no-cache"})
                with urlopen(request, timeout=30) as response:
                    deployed = json.load(response)
                errors.extend(check_data(kind, deployed, now))
                if deployed != data:
                    errors.append(f"{kind}: deployed aggregate differs from checked commit; inspect Pages"
                                  f" (deployed last_updated {deployed.get('last_updated')},"
                                  f" commit {data.get('last_updated')})")
            except (OSError, ValueError) as error:
                errors.append(f"{kind}: cannot verify deployed data: {error}")
    return errors


def review_queue(data, now, hours):
    """Plan source reviews before the next run, without changing the strict freshness check."""
    horizon = now + timedelta(hours=hours)
    due = []
    for record in data["published"]:
        if record.get("event", {}).get("status") != "ongoing":
            continue
        name = record["id"]
        try:
            stamp = datetime.fromisoformat((record.get("last_updated") or "").replace("Z", "+00:00"))
            if stamp.tzinfo is None or stamp > now + timedelta(days=1):
                raise ValueError("invalid refresh date")
            deadline = stamp + timedelta(days=LIMITS["events"])
        except (ValueError, TypeError):
            due.append((datetime.min.replace(tzinfo=UTC), name,
                        f"{name}: invalid refresh date; inspect the record"))
            continue
        if deadline <= horizon:
            stamp_text = deadline.astimezone(UTC).isoformat().replace("+00:00", "Z")
            state = "overdue" if deadline < now else "due within review window"
            due.append((deadline, name, f"{name}: review by {stamp_text} ({state})"))
    return [message for _, _, message in sorted(due)]


def report_review_queue(hours):
    data = json.loads(Path("frontend/data/events.json").read_text())
    rows = review_queue(data, datetime.now(UTC), hours)
    heading = f"Source review queue: next {hours} hours"
    body = "\n".join(rows) if rows else "No ongoing events are due in this review window."
    note = "Read-only planning queue; successful source reads are required before changing dates."
    print(f"\n{heading}\n{body}\n{note}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a") as handle:
            handle.write(f"\n## {heading}\n\n```text\n{body}\n```\n\n{note}\n")


def report(errors, report_only=False):
    message = "\n".join(errors) if errors else "Collection and ongoing-event refresh checks passed"
    print(message)
    if errors and not report_only:
        # Annotations reach the run page and the failure email; plain stdout does not.
        for error in errors:
            print(f"::error::{error}")
    if errors and report_only:
        print("::warning::Refresh incomplete: valid updates may publish, but stale records remain. "
              "See the freshness summary and the independent staleness check.")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        heading = "Freshness: incomplete" if errors else "Freshness: passed"
        with Path(summary).open("a") as handle:
            handle.write(f"## {heading}\n\n```text\n{message}\n```\n")
            if errors and report_only:
                handle.write("\nThis advisory does not block valid data publication or establish "
                             "complete research coverage. The post-deploy and daily staleness "
                             "checks remain strict.\n")
    return int(bool(errors) and not report_only)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Compare deployed and committed data")
    parser.add_argument("--report-only", action="store_true",
                        help="Report incomplete freshness without blocking valid data publication")
    parser.add_argument("--review-window-hours", type=int, metavar="HOURS",
                        help="Also list ongoing events due for source review within HOURS")
    args = parser.parse_args(argv)
    if args.review_window_hours is not None and args.review_window_hours <= 0:
        parser.error("--review-window-hours must be positive")
    result = report(collect_errors(live=args.live), report_only=args.report_only)
    if args.review_window_hours is not None:
        report_review_queue(args.review_window_hours)
    raise SystemExit(result)


if __name__ == "__main__":
    main()
