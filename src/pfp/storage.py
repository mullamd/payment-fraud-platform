"""Save scoring decisions: one item per payment in DynamoDB, one file per batch in S3.

DynamoDB `decisions` (key `payment_id`) serves lookups: one payment, or a card's history
through the `card-decided` index. S3 keeps every decision for Athena:

    s3://<bucket>/decisions/dt=YYYY-MM-DD/<batch-id>.json   (JSON lines, dt = decision date)

Retries are safe. If a write fails, the error fails the Lambda batch and Kafka redelivers it.
Items are keyed by payment_id and the file name comes from the batch's Kafka positions, so a
retry overwrites what was already written instead of adding duplicates.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from pfp.models import Decision

DECISIONS_PREFIX = "decisions"


def batch_id(positions: Iterable[tuple[str, int, int]]) -> str:
    """Stable name for a batch from its (topic, partition, offset) list: same batch, same name."""
    text = ",".join(f"{t}:{p}:{o}" for t, p, o in sorted(positions))
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def to_dynamo_item(decision: Decision) -> dict[str, Any]:
    """The decision as a DynamoDB item (floats become Decimal, as DynamoDB requires)."""
    return json.loads(decision.model_dump_json(), parse_float=Decimal)


def s3_key(dt: str, batch: str) -> str:
    return f"{DECISIONS_PREFIX}/dt={dt}/{batch}.json"


class DecisionWriter:
    def __init__(self, table: Any, s3: Any, bucket: str) -> None:
        self._table = table  # boto3 DynamoDB Table resource
        self._s3 = s3  # boto3 S3 client
        self._bucket = bucket

    @classmethod
    def from_env(cls) -> DecisionWriter | None:
        """Built from DECISIONS_TABLE and DATALAKE_BUCKET; None when they are not set."""
        table, bucket = os.environ.get("DECISIONS_TABLE"), os.environ.get("DATALAKE_BUCKET")
        if not (table and bucket):
            return None
        import boto3  # in the Lambda base image; imported here so local runs don't need it

        return cls(boto3.resource("dynamodb").Table(table), boto3.client("s3"), bucket)

    def write(self, decisions: list[Decision], batch: str) -> list[str]:
        """Save the batch; returns the S3 keys written. Raises if any write fails."""
        if not decisions:
            return []
        with self._table.batch_writer(overwrite_by_pkeys=["payment_id"]) as writer:
            for d in decisions:
                writer.put_item(Item=to_dynamo_item(d))

        by_day: dict[str, list[str]] = defaultdict(list)
        for d in decisions:
            by_day[d.decided_at.strftime("%Y-%m-%d")].append(d.model_dump_json())
        keys = []
        for dt, lines in sorted(by_day.items()):
            key = s3_key(dt, batch)
            # The bucket's default encryption (the fraud KMS key) applies; no override here.
            self._s3.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=("\n".join(lines) + "\n").encode(),
                ContentType="application/x-ndjson",
            )
            keys.append(key)
        return keys
