from __future__ import annotations

import json

import pytest

from pfp.models import Decision
from pfp.profiles import RECENT_DECISIONS_KEPT, ProfileStore
from pfp.rules import RULES_VERSION, decide, score_payment
from tests.conftest import T0, make_payment


def rules_of(decision: Decision) -> set[str]:
    return {h.rule for h in decision.rules_fired}


def test_normal_payment_is_approved(store_with_history):
    d = score_payment(make_payment(n=10, amount=60.0), store_with_history, now=T0)
    assert d.decision == "APPROVE"
    assert d.rules_fired == []
    assert d.investigation_status == "NOT_REQUIRED"


def test_first_payment_of_a_card_has_no_history_rules():
    d = score_payment(make_payment(amount=5000.0, device_id="dev-new"), ProfileStore(), now=T0)
    assert d.decision == "APPROVE"
    assert rules_of(d) == set()


@pytest.mark.parametrize(
    ("amount", "fires", "weight"),
    [(200.0, False, None), (260.0, True, 0.40), (600.0, True, 0.55)],
)
def test_amount_spike(store_with_history, amount, fires, weight):
    d = score_payment(make_payment(n=10, amount=amount), store_with_history, now=T0)
    hit = next((h for h in d.rules_fired if h.rule == "amount_spike"), None)
    assert (hit is not None) == fires
    if fires:
        assert hit.weight == weight
        assert "x average" in hit.detail


def test_new_device_alone_is_approved(store_with_history):
    d = score_payment(make_payment(n=10, device_id="dev-z"), store_with_history, now=T0)
    assert rules_of(d) == {"new_device"}
    assert d.decision == "APPROVE"


def test_new_device_at_high_risk_merchant_is_reviewed(store_with_history):
    p = make_payment(n=10, device_id="dev-z", merchant="CoinSwapNow", merchant_category="crypto")
    d = score_payment(p, store_with_history, now=T0)
    assert rules_of(d) == {"new_device", "high_risk_merchant"}
    assert d.decision == "REVIEW"
    assert d.investigation_status == "PENDING"


def test_geo_mismatch_needs_a_short_gap(store_with_history):
    # Last payment was at T0 - 180 min in the US.
    soon = score_payment(make_payment(n=10, minutes=-120, country="RO"), ProfileStore(), now=T0)
    assert "geo_mismatch" not in rules_of(soon)  # no history in that store

    far = score_payment(make_payment(n=11, minutes=0, country="RO"), store_with_history, now=T0)
    assert "geo_mismatch" not in rules_of(far)  # 3 hours later: plausible travel


def test_impossible_travel_with_big_amount_is_blocked(store_with_history):
    p = make_payment(n=10, minutes=-150, country="RO", amount=600.0, device_id="dev-z")
    d = score_payment(p, store_with_history, now=T0)
    assert {"geo_mismatch", "amount_spike", "new_device"} <= rules_of(d)
    assert d.risk_score == 1.0
    assert d.decision == "BLOCK"
    hit = next(h for h in d.rules_fired if h.rule == "geo_mismatch")
    assert hit.detail == "US to RO in 30 minutes"


def test_velocity_fires_on_the_fifth_payment_in_ten_minutes(store_with_history):
    results = [
        score_payment(make_payment(n=20 + k, minutes=k, amount=2.0), store_with_history, now=T0)
        for k in range(5)
    ]
    assert ["velocity" in rules_of(d) for d in results] == [False, False, False, False, True]
    assert results[-1].rules_fired[0].detail == "5 payments in 10 minutes"


def test_blocked_payment_does_not_teach_the_profile(store_with_history):
    p = make_payment(n=10, minutes=-150, country="RO", amount=600.0, device_id="dev-z")
    assert score_payment(p, store_with_history, now=T0).decision == "BLOCK"
    profile = store_with_history.get("card-1")
    assert "dev-z" not in profile.known_devices
    assert profile.last_country == "US"
    assert profile.avg_amount == 50.0


@pytest.mark.parametrize(
    ("risk", "expected"),
    [(0.0, "APPROVE"), (0.39, "APPROVE"), (0.40, "REVIEW"), (0.79, "REVIEW"), (0.80, "BLOCK")],
)
def test_thresholds(risk, expected):
    assert decide(risk) == expected


def test_decision_matches_the_data_contract(store_with_history):
    d = score_payment(make_payment(n=10), store_with_history, now=T0)
    record = json.loads(d.model_dump_json())
    assert record["schema_version"] == "1.0"
    assert record["rules_version"] == RULES_VERSION
    assert record["model_version"] == "none"
    assert record["model_score"] is None
    assert record["timestamp"] == "2026-01-05T09:00:00Z"
    assert record["decided_at"] == "2026-01-05T09:00:00.000Z"
    for field in (
        "payment_id",
        "card_id",
        "amount",
        "decision",
        "risk_score",
        "rules_fired",
        "investigation_status",
    ):
        assert field in record


def test_reviewed_payment_does_not_teach_the_profile(store_with_history):
    p = make_payment(n=10, device_id="dev-z", merchant="CoinSwapNow", merchant_category="crypto")
    assert score_payment(p, store_with_history, now=T0).decision == "REVIEW"
    again = make_payment(
        n=11, minutes=1, device_id="dev-z", merchant="CoinSwapNow", merchant_category="crypto"
    )
    d = score_payment(again, store_with_history, now=T0)
    assert "new_device" in {h.rule for h in d.rules_fired}  # still unknown
    assert "dev-z" not in store_with_history.get("card-1").known_devices


def test_a_redelivered_batch_gets_the_same_decisions_and_is_not_counted_twice(store_with_history):
    """Kafka redelivers a batch after a failed save: same answers, profile unchanged."""
    batch = [make_payment(n=10 + i, minutes=i, amount=50.0) for i in range(3)]
    first = [score_payment(p, store_with_history, now=T0) for p in batch]
    profile_after_first = store_with_history.get("card-1").to_item()

    retry = [score_payment(p, store_with_history, now=T0.replace(hour=23)) for p in batch]

    assert [d.model_dump() for d in retry] == [d.model_dump() for d in first]
    assert store_with_history.get("card-1").to_item() == profile_after_first
    assert [d.decision for d in retry] == ["APPROVE", "APPROVE", "APPROVE"]


def test_a_card_remembers_only_its_last_decisions():
    store = ProfileStore()
    for i in range(RECENT_DECISIONS_KEPT + 5):
        score_payment(make_payment(n=i, minutes=-600 + 20 * i), store, now=T0)
    remembered = [d["payment_id"] for d in store.get("card-1").recent_decisions]
    assert len(remembered) == RECENT_DECISIONS_KEPT
    assert remembered[-1] == make_payment(n=RECENT_DECISIONS_KEPT + 4).payment_id
