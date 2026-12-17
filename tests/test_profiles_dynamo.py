from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from pfp.profiles import DynamoProfileStore, Profile, ProfileStore
from pfp.rules import score_payment
from pfp.simulator import Simulator
from tests.conftest import T0


def test_profile_round_trips_through_a_dynamodb_item():
    profile = Profile(
        card_id="card-9",
        home_country="GB",
        avg_amount=42.37,
        known_devices=["dev-a", "dev-b"],
        last_country="GB",
        last_payment_at=T0,
        recent_payment_times=[T0, datetime(2026, 1, 5, 9, 30, tzinfo=UTC)],
        payment_count=7,
    )
    item = profile.to_item()
    assert item["avg_amount"] == Decimal("42.37")  # DynamoDB needs Decimal, not float
    assert Profile.from_item(item) == profile


def test_a_new_profile_has_no_empty_attributes():
    item = Profile(card_id="card-1", home_country="US", avg_amount=10.0).to_item()
    assert "last_country" not in item and "last_payment_at" not in item


def test_dynamo_store_get_and_put(aws):
    store = DynamoProfileStore(aws["profiles"])
    assert store.get("card-404") is None
    profile = Profile(card_id="card-1", home_country="US", avg_amount=50.0, payment_count=1)
    store.put(profile)
    assert store.get("card-1") == profile


def test_rules_decide_the_same_with_dynamodb_as_in_memory(aws):
    """The store must not change any decision: 600 simulated payments, both stores."""
    payments = [p for p, _ in Simulator(seed=11, cards=40).take(600)]
    memory, dynamo = ProfileStore(), DynamoProfileStore(aws["profiles"])
    seen = set()
    for p in payments:
        a = score_payment(p, memory, now=p.timestamp)
        b = score_payment(p, dynamo, now=p.timestamp)
        assert (a.decision, a.risk_score, a.rules_fired) == (
            b.decision,
            b.risk_score,
            b.rules_fired,
        )
        seen.add(a.decision)
    assert seen == {"APPROVE", "REVIEW", "BLOCK"}  # the comparison covered every outcome


def test_remembered_decisions_round_trip_through_dynamodb(aws):
    store = DynamoProfileStore(aws["profiles"])
    p = Simulator(seed=3, cards=1).take(1)[0][0]
    first = score_payment(p, store, now=T0)
    item = aws["profiles"].get_item(Key={"card_id": p.card_id})["Item"]
    assert item["recent_decisions"][0]["payment_id"] == p.payment_id
    assert score_payment(p, store, now=T0.replace(hour=23)) == first


def test_a_profile_saved_before_remembered_decisions_still_loads():
    item = Profile(card_id="card-1", home_country="US", avg_amount=10.0).to_item()
    assert "recent_decisions" not in item
    assert Profile.from_item(item).recent_decisions == []
