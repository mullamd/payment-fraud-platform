"""Simulator Lambda: sends simulated payments to Kafka for live demos (pfp.producer).

Same container image as the scoring Lambda, started with a different command:
    CMD ["simulator_handler.handler"]

It runs in the VPC because MSK Serverless has no public access. The pipeline looks up the
broker addresses (MSK Serverless does not return them to CloudFormation) and the
fraud-processing stack passes them in BOOTSTRAP_SERVERS, so this function makes no AWS API
calls: it only talks Kafka, signed in with its own IAM role (write-only on the topic).

Event (all optional):
    {"count": 1000, "rate": 15, "seed": 7, "fraud_rate": 0.03}
    {"create_topic_only": true}   creates payments.raw and sends nothing
    {"dry_run": true}             builds and "sends" to a list in memory (smoke test)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

from pfp import producer
from pfp.simulator import live_payments

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MAX_COUNT = 5000
MAX_SECONDS = 600  # the function's timeout is longer; a run must finish well inside it
DEFAULTS = {"count": 1000, "rate": 15.0, "seed": 7, "fraud_rate": 0.03}


class MemoryProducer:
    """dry_run: keeps messages in memory instead of sending them."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes, bytes]] = []

    def send(self, topic: str, value: bytes, key: bytes) -> None:
        self.messages.append((topic, key, value))

    def flush(self, timeout: float | None = None) -> None:
        return None


def settings(event: dict[str, Any]) -> dict[str, Any]:
    """Event values with defaults, checked against the safety limits."""
    s = {**DEFAULTS, **{k: event[k] for k in DEFAULTS if k in event}}
    count, rate = int(s["count"]), float(s["rate"])
    if not 1 <= count <= MAX_COUNT:
        raise ValueError(f"count must be between 1 and {MAX_COUNT}")
    if not 0 < rate <= producer.MAX_RATE:
        raise ValueError(f"rate must be between 0 and {producer.MAX_RATE} per second")
    if count / rate > MAX_SECONDS:
        raise ValueError(f"count / rate must be at most {MAX_SECONDS} seconds")
    if not 0 <= float(s["fraud_rate"]) <= 0.5:
        raise ValueError("fraud_rate must be between 0 and 0.5")
    return {**s, "count": count, "rate": rate}


def bootstrap() -> str:
    value = os.environ.get("BOOTSTRAP_SERVERS", "")
    if not value:
        raise RuntimeError("BOOTSTRAP_SERVERS is not set (the fraud-processing stack sets it)")
    return value


def handler(event: dict[str, Any] | None, context: Any = None, kafka: Any = None) -> dict[str, Any]:
    """`kafka` replaces the real producer module in tests."""
    event = event or {}
    kafka = kafka or producer

    if event.get("create_topic_only"):
        created = kafka.ensure_topic(bootstrap())
        result = {"topic": producer.TOPIC, "created": created}
        logger.info(json.dumps(result))
        return result

    s = settings(event)
    now = datetime.now(UTC)
    run_id = producer.new_run_id(now)
    items = live_payments(s["count"], run_id, now, seed=s["seed"], fraud_rate=s["fraud_rate"])

    if event.get("dry_run"):
        sink: Any = MemoryProducer()
    else:
        servers = bootstrap()
        kafka.ensure_topic(servers)
        sink = kafka.make_producer(servers)

    logger.info(json.dumps({"run_id": run_id, "sending": s["count"], "rate": s["rate"]}))
    report = producer.send_payments(items, sink, s["rate"], run_id).as_dict()
    report["dry_run"] = bool(event.get("dry_run"))
    logger.info(json.dumps(report))
    return report
