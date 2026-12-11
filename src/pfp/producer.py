"""Send simulated payments to Kafka (`payments.raw`), at a steady rate, for live demos.

Each message: key = card_id (so one card's payments stay in order on one partition),
value = the payment as JSON (docs/DATA-CONTRACT.md section 1).

Sign-in is IAM (SASL/AWS_MSK_IAM on port 9098), built into kafka-python 3 and signed with
the caller's AWS credentials, so there are no Kafka passwords. MSK Serverless is reachable
only inside the VPC: real sends run from the simulator Lambda (Step 17c). From a laptop,
use --dry-run to see what would be sent.

    python -m pfp.producer --count 1000 --rate 15 --dry-run
    python -m pfp.producer --env dev --count 1000 --rate 15     # inside the VPC
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from pfp.models import Payment
from pfp.simulator import live_payments

TOPIC = "payments.raw"
TOPIC_PARTITIONS = 6
MAX_RATE = 100  # payments per second: a demo, not a load test


class Producer(Protocol):
    def send(self, topic: str, value: bytes, key: bytes) -> Any: ...
    def flush(self, timeout: float | None = None) -> None: ...


@dataclass
class SendReport:
    run_id: str
    sent: int = 0
    seconds: float = 0.0
    injected_fraud: Counter = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "sent": self.sent,
            "seconds": round(self.seconds, 1),
            "rate_per_second": round(self.sent / self.seconds, 1) if self.seconds else None,
            "injected_fraud": dict(self.injected_fraud),
        }


def encode(payment: Payment) -> tuple[bytes, bytes]:
    """(key, value) for Kafka."""
    return payment.card_id.encode(), payment.model_dump_json().encode()


def send_payments(
    items: list[tuple[Payment, str | None]],
    producer: Producer,
    rate: float,
    run_id: str,
    topic: str = TOPIC,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> SendReport:
    """Send at `rate` per second: payment i leaves at start + i / rate, not faster."""
    if not 0 < rate <= MAX_RATE:
        raise ValueError(f"rate must be between 0 and {MAX_RATE} per second")
    report = SendReport(run_id=run_id)
    start = clock()
    for i, (payment, label) in enumerate(items):
        wait = start + i / rate - clock()
        if wait > 0:
            sleep(wait)
        key, value = encode(payment)
        producer.send(topic, value=value, key=key)
        report.sent += 1
        if label:
            report.injected_fraud[label] += 1
    producer.flush(timeout=30)
    report.seconds = clock() - start
    return report


def bootstrap_servers(env: str, region: str) -> str:
    """IAM broker addresses of the environment's cluster (its ARN is in SSM)."""
    import boto3

    arn = boto3.client("ssm", region_name=region).get_parameter(
        Name=f"/pfp/{env}/fraud-streaming/msk/cluster-arn"
    )["Parameter"]["Value"]
    brokers = boto3.client("kafka", region_name=region).get_bootstrap_brokers(ClusterArn=arn)
    return brokers["BootstrapBrokerStringSaslIam"]


def kafka_config(bootstrap: str) -> dict[str, Any]:
    return {
        "bootstrap_servers": bootstrap.split(","),
        "security_protocol": "SASL_SSL",
        "sasl_mechanism": "AWS_MSK_IAM",
        "client_id": "pfp-simulator",
    }


def make_producer(bootstrap: str) -> Producer:  # pragma: no cover - needs a real cluster
    from kafka import KafkaProducer

    return KafkaProducer(**kafka_config(bootstrap), acks="all", linger_ms=20)


def ensure_topic(bootstrap: str, topic: str = TOPIC) -> bool:  # pragma: no cover - real cluster
    """Create the topic if missing (MSK Serverless does not create topics automatically)."""
    from kafka.admin import KafkaAdminClient, NewTopic
    from kafka.errors import TopicAlreadyExistsError

    admin = KafkaAdminClient(**kafka_config(bootstrap))
    try:
        admin.create_topics([NewTopic(topic, TOPIC_PARTITIONS, replication_factor=3)])
        return True
    except TopicAlreadyExistsError:
        return False
    finally:
        admin.close()


class PrintProducer:
    """--dry-run: write what would be sent to stdout instead of Kafka."""

    def __init__(self, out: Any = None) -> None:
        self._out = out or sys.stdout  # looked up now, not when the module was imported

    def send(self, topic: str, value: bytes, key: bytes) -> None:
        self._out.write(json.dumps({"topic": topic, "key": key.decode()}) + " " + value.decode())
        self._out.write("\n")

    def flush(self, timeout: float | None = None) -> None:
        self._out.flush()


def new_run_id(now: datetime) -> str:
    return "r" + now.strftime("%m%d%H%M%S")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send simulated payments to Kafka.")
    parser.add_argument("--env", default="dev")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--rate", type=float, default=15.0, help="payments per second")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--fraud-rate", type=float, default=0.03)
    parser.add_argument("--dry-run", action="store_true", help="print instead of sending")
    args = parser.parse_args(argv)

    now = datetime.now(UTC)
    run_id = new_run_id(now)
    items = live_payments(args.count, run_id, now, seed=args.seed, fraud_rate=args.fraud_rate)
    if args.dry_run:
        producer: Producer = PrintProducer()
    else:  # pragma: no cover - needs a real cluster
        bootstrap = bootstrap_servers(args.env, args.region)
        ensure_topic(bootstrap)
        producer = make_producer(bootstrap)
    report = send_payments(items, producer, args.rate, run_id)
    sys.stderr.write(json.dumps(report.as_dict()) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
