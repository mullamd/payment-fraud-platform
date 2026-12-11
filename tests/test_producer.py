from __future__ import annotations

import io
import json
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from pfp.producer import (
    TOPIC,
    PrintProducer,
    encode,
    kafka_config,
    main,
    new_run_id,
    send_payments,
)
from pfp.profiles import ProfileStore
from pfp.rules import score_payment
from pfp.simulator import Simulator, live_payments

NOW = datetime(2026, 12, 11, 15, 0, tzinfo=UTC)


class FakeProducer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, bytes]] = []
        self.flushed = False

    def send(self, topic, value, key):
        self.sent.append((topic, key, value))

    def flush(self, timeout=None):
        self.flushed = True


class FakeClock:
    """Time that moves only when the code sleeps (plus 1 ms per send)."""

    def __init__(self) -> None:
        self.t = 100.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        self.t += 0.001
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def test_live_payments_end_now_and_use_the_run_id():
    items = live_payments(300, "r1211150000", NOW)
    times = [p.timestamp for p, _ in items]
    # 100 cards each paying every few hours: 300 payments replay about a day of activity.
    assert max(times) == NOW and min(times) < NOW - timedelta(hours=12)
    assert all(p.card_id.startswith("card-r1211150000-") for p, _ in items)
    assert all(p.payment_id.startswith("p-r1211150000-") for p, _ in items)


def test_two_runs_never_share_cards_or_payments():
    a = {p.card_id for p, _ in live_payments(100, "run-a", NOW)}
    b = {p.card_id for p, _ in live_payments(100, "run-b", NOW)}
    assert not a & b


def test_shifting_the_timeline_does_not_change_any_decision():
    """The rules look only at gaps between payments, so a live run scores like the original."""
    original = [p for p, _ in Simulator(seed=7, run_id="x").take(800)]
    live = [p for p, _ in live_payments(800, "x", NOW)]
    a, b = ProfileStore(), ProfileStore()
    for p, q in zip(original, live, strict=True):
        da = score_payment(p, a, now=p.timestamp)
        db = score_payment(q, b, now=q.timestamp)
        assert (da.decision, da.rules_fired) == (db.decision, db.rules_fired)


def test_message_key_is_the_card_and_value_is_the_contract_json():
    payment, _ = live_payments(1, "r1", NOW)[0]
    key, value = encode(payment)
    assert key == payment.card_id.encode()
    assert json.loads(value)["timestamp"].endswith("Z")


def test_sends_every_payment_at_the_requested_rate():
    items = live_payments(150, "r1", NOW)
    producer, clock = FakeProducer(), FakeClock()
    report = send_payments(
        items, producer, rate=15, run_id="r1", clock=clock.now, sleep=clock.sleep
    )
    assert report.sent == 150 and producer.flushed
    assert {t for t, _, _ in producer.sent} == {TOPIC}
    assert report.seconds == pytest.approx(149 / 15, abs=0.5)  # 150 payments at 15/s
    assert report.as_dict()["rate_per_second"] == pytest.approx(15, abs=0.8)
    assert report.injected_fraud == Counter(label for _, label in items if label)


@pytest.mark.parametrize("rate", [0, -1, 101])
def test_rejects_unsafe_rates(rate):
    with pytest.raises(ValueError, match="rate"):
        send_payments([], FakeProducer(), rate=rate, run_id="r1")


def test_kafka_sign_in_is_iam_over_tls():
    config = kafka_config("b-1.example:9098,b-2.example:9098")
    assert config["security_protocol"] == "SASL_SSL"
    assert config["sasl_mechanism"] == "AWS_MSK_IAM"
    assert config["bootstrap_servers"] == ["b-1.example:9098", "b-2.example:9098"]


def test_run_ids_are_short_and_readable():
    assert new_run_id(NOW) == "r1211150000"


def test_dry_run_prints_instead_of_sending(capsys):
    assert main(["--count", "5", "--rate", "100", "--dry-run"]) == 0
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert len(lines) == 5 and lines[0].startswith('{"topic": "payments.raw", "key": "card-r')
    assert json.loads(err)["sent"] == 5


def test_print_producer_writes_one_line_per_message():
    buf = io.StringIO()
    PrintProducer(buf).send(TOPIC, value=b'{"a": 1}', key=b"card-1")
    assert buf.getvalue() == '{"topic": "payments.raw", "key": "card-1"} {"a": 1}\n'
