from __future__ import annotations

import io
import json
from collections import Counter
from datetime import UTC, datetime

from scripts.live_feed import LATE_MS, events, follow, format_decision, format_totals, parse

WHEN = datetime(2026, 12, 11, 14, 32, 7, tzinfo=UTC)


def lambda_line(data: dict) -> str:
    return f"[INFO]\t2026-12-11T14:32:07.084Z\tabc-123\t{json.dumps(data)}\n"


DECISION = {
    "payment_id": "p-r1-0000042",
    "card_id": "card-r1-1042",
    "amount": 1840.22,
    "country": "RO",
    "category": "crypto",
    "decision": "BLOCK",
    "risk_score": 0.95,
    "rules": ["amount_spike", "new_device"],
    "latency_ms": 84,
}


class FakeLogs:
    def __init__(self, pages: list[dict]) -> None:
        self.pages, self.calls = pages, []

    def filter_log_events(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages.pop(0) if self.pages else {"events": []}


def test_parse_reads_the_json_part_of_a_lambda_log_line():
    assert parse(lambda_line(DECISION)) == DECISION
    assert parse("START RequestId: abc Version: $LATEST") is None
    assert parse("[INFO] {not json") is None
    assert parse("[INFO] [1, 2]") is None


def test_a_decision_line_shows_the_reasons():
    line = format_decision(DECISION, WHEN, color=False)
    assert line.startswith("14:32:07  BLOCK    0.95  card-r1-1042")
    assert "$1,840.22" in line and line.endswith("amount_spike, new_device")


def test_colors_only_when_asked():
    assert format_decision(DECISION, WHEN, color=True).startswith("\033[31m")
    approve = {**DECISION, "decision": "APPROVE", "rules": []}
    assert format_decision(approve, WHEN, color=False).endswith("  -")


def test_totals_include_latency():
    text = format_totals(Counter(APPROVE=8, REVIEW=1, BLOCK=1, rejected=2), [40, 84, 120])
    assert text == (
        "--- 10 scored: 8 approved, 1 review, 1 blocked, 2 rejected"
        " | latency p50 84 ms, max 120 ms ---"
    )


def test_events_follow_pages_and_skip_duplicates():
    e1 = {"eventId": "1", "timestamp": 1000, "message": "a"}
    e2 = {"eventId": "2", "timestamp": 2000, "message": "b"}
    logs = FakeLogs([{"events": [e1], "nextToken": "t"}, {"events": [e2]}, {"events": [e2]}])
    got = list(events(logs, "/aws/lambda/x", 0, sleep=lambda _: None, polls=2))
    assert [e["eventId"] for e in got] == ["1", "2"]
    assert logs.calls[1]["nextToken"] == "t"
    assert logs.calls[2]["startTime"] == 0  # never before the start the user asked for


def test_events_that_arrive_late_are_not_missed():
    newest = {"eventId": "1", "timestamp": 100_000, "message": "a"}
    late = {"eventId": "2", "timestamp": 95_000, "message": "b"}  # older, but arrives later
    logs = FakeLogs([{"events": [newest]}, {"events": [late, newest]}])
    got = list(events(logs, "/aws/lambda/x", 50_000, sleep=lambda _: None, polls=2))
    assert [e["eventId"] for e in got] == ["1", "2"]
    assert logs.calls[1]["startTime"] == 100_000 - LATE_MS


def test_follow_prints_decisions_and_batch_totals():
    ts = int(WHEN.timestamp() * 1000)
    batch = {"batch": 2, "APPROVE": 0, "REVIEW": 0, "BLOCK": 1, "rejected": 1}
    logs = FakeLogs(
        [
            {
                "events": [
                    {"eventId": "1", "timestamp": ts, "message": "START RequestId: abc"},
                    {"eventId": "2", "timestamp": ts, "message": lambda_line(DECISION)},
                    {"eventId": "3", "timestamp": ts, "message": lambda_line(batch)},
                ]
            }
        ]
    )
    out = io.StringIO()
    totals = follow(logs, "/aws/lambda/x", 0, out, color=False, polls=1, sleep=lambda _: None)
    lines = out.getvalue().splitlines()
    assert len(lines) == 2 and "BLOCK" in lines[0]
    assert lines[1].startswith("--- 1 scored: 0 approved, 0 review, 1 blocked, 1 rejected")
    assert totals["BLOCK"] == 1 and totals["rejected"] == 1
