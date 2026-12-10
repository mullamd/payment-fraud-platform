"""Scoring Lambda: entry point for the MSK event source mapping (topic `payments.raw`).

MSK delivers a batch: {"eventSource": "aws:kafka", "records": {"<topic>-<partition>": [record]}},
where each record's `key` and `value` are base64-encoded and `timestamp` is in epoch milliseconds.

For each payment: validate it against the data contract, score it with the rules, return the
decision. A record that can't be parsed is reported as rejected and does not fail the batch
(Step 17 sends those to `payments.dlq` and saves decisions to DynamoDB and S3).

Profiles are kept in memory for now, so they last only as long as one Lambda instance;
Step 17 moves them to DynamoDB.
"""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from pfp.models import Payment
from pfp.profiles import ProfileStore
from pfp.rules import score_payment

logger = logging.getLogger()
logger.setLevel(logging.INFO)

STORE = ProfileStore()  # reused while the Lambda instance stays warm


def _records(event: dict[str, Any]) -> list[dict[str, Any]]:
    batches = event.get("records") or {}
    return [r for _, records in sorted(batches.items()) for r in records]


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    decisions: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for record in _records(event):
        where = {k: record.get(k) for k in ("topic", "partition", "offset")}
        try:
            payment = Payment.model_validate_json(base64.b64decode(record["value"]))
        except (KeyError, ValueError, ValidationError) as err:
            # Log only where it came from and the error type, never the raw payload.
            logger.warning(json.dumps({"rejected": where, "error": type(err).__name__}))
            rejected.append({**where, "error": type(err).__name__})
            continue

        received_at = None
        if isinstance(record.get("timestamp"), int | float):
            received_at = datetime.fromtimestamp(record["timestamp"] / 1000, tz=UTC)

        decision = score_payment(payment, STORE, received_at=received_at)
        decisions.append(decision.model_dump(mode="json"))
        logger.info(
            json.dumps(
                {
                    "payment_id": decision.payment_id,
                    "decision": decision.decision,
                    "risk_score": decision.risk_score,
                    "rules": [h.rule for h in decision.rules_fired],
                    "latency_ms": decision.latency_ms,
                }
            )
        )

    summary = {
        d: sum(1 for x in decisions if x["decision"] == d) for d in ("APPROVE", "REVIEW", "BLOCK")
    }
    logger.info(
        json.dumps({"batch": len(decisions) + len(rejected), **summary, "rejected": len(rejected)})
    )
    return {"decisions": decisions, "rejected": rejected, "summary": summary}
