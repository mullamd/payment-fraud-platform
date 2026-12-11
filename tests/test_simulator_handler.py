from __future__ import annotations

import pytest

import simulator_handler as sim


class FakeKafka:
    """Stands in for the pfp.producer functions that need a real cluster."""

    def __init__(self) -> None:
        self.topics: list[str] = []
        self.producer = sim.MemoryProducer()

    def ensure_topic(self, bootstrap: str) -> bool:
        self.topics.append(bootstrap)
        return True

    def make_producer(self, bootstrap: str) -> sim.MemoryProducer:
        return self.producer


@pytest.fixture
def brokers(monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_SERVERS", "b-1.example:9098,b-2.example:9098")


def test_dry_run_sends_nothing_and_needs_no_kafka(monkeypatch):
    monkeypatch.delenv("BOOTSTRAP_SERVERS", raising=False)
    report = sim.handler({"count": 3, "rate": 100, "dry_run": True})
    assert report["sent"] == 3 and report["dry_run"] is True
    assert report["run_id"].startswith("r")


def test_sends_to_kafka_after_making_sure_the_topic_exists(brokers):
    kafka = FakeKafka()
    report = sim.handler({"count": 20, "rate": 100}, kafka=kafka)
    assert kafka.topics == ["b-1.example:9098,b-2.example:9098"]
    assert report["sent"] == 20 and len(kafka.producer.messages) == 20
    topic, key, _ = kafka.producer.messages[0]
    assert topic == "payments.raw" and key.startswith(b"card-" + report["run_id"].encode())


def test_create_topic_only_sends_nothing(brokers):
    kafka = FakeKafka()
    assert sim.handler({"create_topic_only": True}, kafka=kafka) == {
        "topic": "payments.raw",
        "created": True,
    }
    assert kafka.producer.messages == []


def test_defaults_are_the_demo_settings():
    assert sim.settings({}) == {"count": 1000, "rate": 15.0, "seed": 7, "fraud_rate": 0.03}


@pytest.mark.parametrize(
    ("event", "message"),
    [
        ({"count": 0}, "count"),
        ({"count": 5001}, "count"),
        ({"rate": 0}, "rate"),
        ({"rate": 101}, "rate"),
        ({"count": 5000, "rate": 5}, "seconds"),  # 1,000 s: longer than a run may take
        ({"fraud_rate": 0.9}, "fraud_rate"),
    ],
)
def test_unsafe_settings_are_refused(event, message):
    with pytest.raises(ValueError, match=message):
        sim.settings(event)


def test_missing_broker_addresses_give_a_clear_error(monkeypatch):
    monkeypatch.delenv("BOOTSTRAP_SERVERS", raising=False)
    with pytest.raises(RuntimeError, match="BOOTSTRAP_SERVERS"):
        sim.handler({"count": 1}, kafka=FakeKafka())
