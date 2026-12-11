"""Customer profiles: what is normal for each card.

The rules compare a payment with its card's profile. Two stores with the same interface:
ProfileStore keeps profiles in memory (tests, local runs); DynamoProfileStore keeps them in the
DynamoDB `profiles` table (key `card_id`) so they survive Lambda restarts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from pfp.models import SCHEMA_VERSION, Payment, to_utc_z

RECENT_TIMES_KEPT = 10
AVERAGE_WEIGHT_NEW = 0.2  # exponential moving average: 20% new payment, 80% history


@dataclass
class Profile:
    card_id: str
    home_country: str
    avg_amount: float
    known_devices: list[str] = field(default_factory=list)
    last_country: str | None = None
    last_payment_at: datetime | None = None
    recent_payment_times: list[datetime] = field(default_factory=list)
    payment_count: int = 0

    @classmethod
    def first_seen(cls, payment: Payment) -> Profile:
        """A new card: its first payment defines what is normal."""
        return cls(card_id=payment.card_id, home_country=payment.country, avg_amount=payment.amount)

    def update(self, payment: Payment, learn: bool) -> None:
        """Record a payment. If `learn` is False (REVIEW or BLOCK), only its time is kept.

        Suspicious payments must not teach the profile: otherwise, after the first flagged
        payment, a fraudster's device, country and amounts would start to look normal.
        """
        times = [*self.recent_payment_times, payment.timestamp]
        self.recent_payment_times = sorted(times)[-RECENT_TIMES_KEPT:]
        if not learn:
            return
        if self.payment_count == 0:
            self.avg_amount = payment.amount
        else:
            self.avg_amount = round(
                (1 - AVERAGE_WEIGHT_NEW) * self.avg_amount + AVERAGE_WEIGHT_NEW * payment.amount, 2
            )
        if payment.device_id not in self.known_devices:
            self.known_devices.append(payment.device_id)
        self.last_country = payment.country
        self.last_payment_at = payment.timestamp
        self.payment_count += 1

    def to_item(self) -> dict[str, Any]:
        """DynamoDB item (docs/DATA-CONTRACT.md section 3): numbers as Decimal, times as UTC
        strings with a Z suffix, and no attribute for a value that is not known yet."""
        item: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "card_id": self.card_id,
            "home_country": self.home_country,
            "avg_amount": Decimal(str(self.avg_amount)),
            "known_devices": list(self.known_devices),
            "recent_payment_times": [to_utc_z(t) for t in self.recent_payment_times],
            "payment_count": self.payment_count,
        }
        if self.last_country is not None:
            item["last_country"] = self.last_country
        if self.last_payment_at is not None:
            item["last_payment_at"] = to_utc_z(self.last_payment_at)
        return item

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> Profile:
        last = item.get("last_payment_at")
        return cls(
            card_id=item["card_id"],
            home_country=item["home_country"],
            avg_amount=float(item["avg_amount"]),
            known_devices=list(item.get("known_devices", [])),
            last_country=item.get("last_country"),
            last_payment_at=datetime.fromisoformat(last) if last else None,
            recent_payment_times=[
                datetime.fromisoformat(t) for t in item.get("recent_payment_times", [])
            ],
            payment_count=int(item.get("payment_count", 0)),
        )


class Store(Protocol):
    """What the rules need from a profile store."""

    def get(self, card_id: str) -> Profile | None: ...
    def put(self, profile: Profile) -> None: ...


class ProfileStore:
    """In-memory profile store (tests and local runs)."""

    def __init__(self) -> None:
        self._profiles: dict[str, Profile] = {}

    def get(self, card_id: str) -> Profile | None:
        return self._profiles.get(card_id)

    def put(self, profile: Profile) -> None:
        self._profiles[profile.card_id] = profile

    def __len__(self) -> int:
        return len(self._profiles)


class DynamoProfileStore:
    """Profiles in the DynamoDB `profiles` table. Same interface as ProfileStore.

    No cache: each card's payments arrive in order on one Kafka partition, and one poller
    handles a partition at a time, so a read always sees the card's latest write.
    """

    def __init__(self, table: Any) -> None:
        self._table = table  # a boto3 DynamoDB Table resource

    def get(self, card_id: str) -> Profile | None:
        item = self._table.get_item(Key={"card_id": card_id}, ConsistentRead=True).get("Item")
        return Profile.from_item(item) if item else None

    def put(self, profile: Profile) -> None:
        self._table.put_item(Item=profile.to_item())
