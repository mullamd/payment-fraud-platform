"""Customer profiles: what is normal for each card.

The rules compare a payment with its card's profile. Profiles live in memory for now;
Step 17 moves them to the DynamoDB `profiles` table with the same fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from pfp.models import Payment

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


class ProfileStore:
    """In-memory profile store. Same interface the DynamoDB store will have in Step 17."""

    def __init__(self) -> None:
        self._profiles: dict[str, Profile] = {}

    def get(self, card_id: str) -> Profile | None:
        return self._profiles.get(card_id)

    def put(self, profile: Profile) -> None:
        self._profiles[profile.card_id] = profile

    def __len__(self) -> int:
        return len(self._profiles)
