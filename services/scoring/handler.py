"""Scoring Lambda: entry point for the MSK event source mapping (topic `payments.raw`).

MSK delivers a batch: {"eventSource": "aws:kafka", "records": {"<topic>-<partition>": [record]}},
where each record's `key` and `value` are base64-encoded and `timestamp` is in epoch milliseconds.

For each payment: validate it against the data contract, score it with the rules, then save
the batch's decisions to DynamoDB and S3 (pfp.storage). A record that can't be parsed is
logged as rejected (without its content) and does not fail the batch. A failed save does fail
it, so Kafka redelivers the batch. The retry is safe: a payment its card profile already
remembers gets the same decision and is not counted again (pfp.rules), and the writes are
idempotent (pfp.storage).

Configuration (environment variables, set by the fraud-processing stack in Step 17c):
    PROFILES_TABLE   profiles in DynamoDB; when unset, profiles are kept in memory
    DECISIONS_TABLE, DATALAKE_BUCKET   where decisions are saved; when unset, nothing is saved
Unset is how the unit tests and the CI image smoke test run: no AWS calls at all.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from pfp.models import Decision, Payment
from pfp.profiles import DynamoProfileStore, ProfileStore, Store
from pfp.rules import score_payment
from pfp.storage import DecisionWriter, batch_id

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def build_store() -> Store:
    table = os.environ.get("PROFILES_TABLE")
    if not table:
        return ProfileStore()
    import boto3

    return DynamoProfileStore(boto3.resource("dynamodb").Table(table))


# Created once per Lambda instance and reused while it stays warm.
STORE: Store = build_store()
WRITER: DecisionWriter | None = DecisionWriter.from_env()


def _records(event: dict[str, Any]) -> list[dict[str, Any]]:
    batches = event.get("records") or {}
    return [r for _, records in sorted(batches.items()) for r in records]


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    decisions: list[Decision] = []
    positions: list[tuple[str, int, int]] = []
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
        decisions.append(decision)
        # Kafka position for the batch's S3 file name. MSK always sets these; the defaults keep
        # an odd record from failing the batch on every retry.
        positions.append(
            (str(where["topic"]), int(where["partition"] or 0), int(where["offset"] or 0))
        )
        logger.info(
            json.dumps(
                {
                    # One line per decision, read by src/scripts/live_feed.py. No merchant
                    # name: it is free text from the payment (untrusted).
                    "payment_id": decision.payment_id,
                    "card_id": decision.card_id,
                    "amount": decision.amount,
                    "country": decision.country,
                    "category": decision.merchant_category,
                    "decision": decision.decision,
                    "risk_score": decision.risk_score,
                    "rules": [h.rule for h in decision.rules_fired],
                    "latency_ms": decision.latency_ms,
                }
            )
        )

    saved: list[str] = []
    if WRITER is not None:
        saved = WRITER.write(decisions, batch_id(positions))  # raises: the batch is retried

    summary = {
        d: sum(1 for x in decisions if x.decision == d) for d in ("APPROVE", "REVIEW", "BLOCK")
    }
    logger.info(
        json.dumps(
            {
                "batch": len(decisions) + len(rejected),
                **summary,
                "rejected": len(rejected),
                "saved_files": len(saved),
            }
        )
    )
    return {
        "decisions": [d.model_dump(mode="json") for d in decisions],
        "rejected": rejected,
        "summary": summary,
        "saved": saved,
    }
