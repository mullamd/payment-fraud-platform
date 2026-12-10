from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pfp.models import Payment
from pfp.profiles import ProfileStore
from pfp.rules import score_payment

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


def make_payment(n: int = 1, minutes: float = 0, **overrides) -> Payment:
    fields = {
        "payment_id": f"p-test-{n}",
        "card_id": "card-1",
        "customer_id": "cust-1",
        "amount": 50.0,
        "currency": "USD",
        "merchant": "FreshMart",
        "merchant_category": "grocery",
        "country": "US",
        "device_id": "dev-a",
        "channel": "in_store",
        "timestamp": T0 + timedelta(minutes=minutes),
    }
    fields.update(overrides)
    return Payment(**fields)


@pytest.fixture
def store_with_history() -> ProfileStore:
    """card-1: four normal $50 payments in the US from dev-a, three hours apart."""
    store = ProfileStore()
    for i in range(4):
        score_payment(make_payment(n=i, minutes=-180 * (4 - i)), store, now=T0)
    return store
