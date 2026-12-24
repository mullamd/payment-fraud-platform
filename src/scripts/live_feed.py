"""Live view of fraud decisions, for demos: follows the scoring Lambda's CloudWatch logs.

    python src/scripts/live_feed.py                  # dev, from now on
    python src/scripts/live_feed.py --since 10       # include the last 10 minutes

Prints one line per payment, the reasons when a rule fired, and running totals:

    14:32:07  BLOCK    0.95  card-r1211143000-1042   $1,840.22  RO  crypto  amount_spike, new_device

Needs read access to CloudWatch Logs (logs:FilterLogEvents) for the function's log group.
Stop with Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

COLORS = {"APPROVE": "\033[32m", "REVIEW": "\033[33m", "BLOCK": "\033[31m"}
RESET = "\033[0m"
# Lambda copies send their logs a few seconds apart (9 s seen with 1,000 payments), so
# every poll also reads the last 30 seconds again. Lines already shown are skipped.
LATE_MS = 30_000


def parse(message: str) -> dict[str, Any] | None:
    """The JSON part of a Lambda log line ("[INFO] <time> <request id> {...}"), or None."""
    start = message.find("{")
    if start < 0:
        return None
    try:
        data = json.loads(message[start:])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def format_decision(d: dict[str, Any], when: datetime, color: bool) -> str:
    decision = str(d.get("decision", "?"))
    rules = ", ".join(d.get("rules") or []) or "-"
    amount = d.get("amount")
    text = (
        f"{when:%H:%M:%S}  {decision:<7}  {float(d.get('risk_score', 0)):.2f}  "
        f"{str(d.get('card_id', '?')):<24}  "
        f"{'$' + format(amount, ',.2f') if isinstance(amount, int | float) else '?':>11}  "
        f"{str(d.get('country', '?')):<2}  {str(d.get('category', '?')):<12}  {rules}"
    )
    if color and decision in COLORS:
        return f"{COLORS[decision]}{text}{RESET}"
    return text


def format_totals(totals: Counter, latencies: list[int]) -> str:
    total = sum(totals[d] for d in ("APPROVE", "REVIEW", "BLOCK"))
    line = (
        f"--- {total} scored: {totals['APPROVE']} approved, {totals['REVIEW']} review, "
        f"{totals['BLOCK']} blocked, {totals['rejected']} rejected"
    )
    if latencies:
        ordered = sorted(latencies)
        line += f" | latency p50 {ordered[len(ordered) // 2]} ms, max {ordered[-1]} ms"
    return line + " ---"


def events(
    logs: Any,
    group: str,
    start_ms: int,
    sleep: Callable[[float], None] = time.sleep,
    polls: int | None = None,
) -> Iterator[dict[str, Any]]:
    """New log events, oldest first; polls every 2 seconds (`polls` limits it, for tests)."""
    seen: set[str] = set()
    first_ms = start_ms
    done = 0
    while polls is None or done < polls:
        kwargs: dict[str, Any] = {
            "logGroupName": group,
            "startTime": max(first_ms, start_ms - LATE_MS),
        }
        while True:
            page = logs.filter_log_events(**kwargs)
            for e in page.get("events", []):
                if e["eventId"] not in seen:
                    seen.add(e["eventId"])
                    start_ms = max(start_ms, e["timestamp"])
                    yield e
            if not page.get("nextToken"):
                break
            kwargs["nextToken"] = page["nextToken"]
        done += 1
        if polls is None or done < polls:
            sleep(2)


def follow(
    logs: Any,
    group: str,
    start_ms: int,
    out: Any,
    color: bool,
    polls: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Counter:
    totals: Counter = Counter()
    latencies: list[int] = []
    for e in events(logs, group, start_ms, sleep=sleep, polls=polls):
        data = parse(e["message"])
        if not data:
            continue
        when = datetime.fromtimestamp(e["timestamp"] / 1000, tz=UTC).astimezone()
        if "decision" in data:
            totals[data["decision"]] += 1
            if isinstance(data.get("latency_ms"), int):
                latencies.append(data["latency_ms"])
            out.write(format_decision(data, when, color) + "\n")
        elif "batch" in data:
            totals["rejected"] += int(data.get("rejected", 0))
            out.write(format_totals(totals, latencies) + "\n")
        out.flush()
    return totals


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - needs AWS
    parser = argparse.ArgumentParser(description="Follow fraud decisions live.")
    parser.add_argument("--env", default="dev")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--since", type=float, default=0, help="minutes of history to include")
    parser.add_argument("--function", default=None, help="default: pfp-<env>-fraud-scoring")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    import boto3

    group = f"/aws/lambda/{args.function or f'pfp-{args.env}-fraud-scoring'}"
    start_ms = int((time.time() - args.since * 60) * 1000)
    sys.stdout.write(f"Following {group} (Ctrl+C to stop)\n")
    try:
        logs = boto3.client("logs", region_name=args.region)
        follow(logs, group, start_ms, sys.stdout, color=not args.no_color)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
