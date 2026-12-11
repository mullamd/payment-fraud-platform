"""Synthetic card payment generator. All data is fake.

Normal traffic: each card has a home country, usual devices and a typical amount, and pays
every few hours. Fraud is injected at a small rate, after a card has some history:

    spike    a very large amount at a high-risk merchant from a new device
    travel   a payment from another country minutes after the last one, new device
    burst    card testing: several small payments within a few minutes

Run locally (prints one JSON payment per line):
    python -m pfp.simulator --count 20 --seed 7
Sending to Kafka: pfp.producer, which uses live_payments() below.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from pfp.models import Payment

HOME_COUNTRIES = ["US"] * 6 + ["GB", "DE", "IN", "CA"]
FOREIGN_COUNTRIES = ["RO", "NG", "BR", "RU", "VN"]
NORMAL_MERCHANTS = [
    ("FreshMart", "grocery"),
    ("CornerCafe", "restaurants"),
    ("FuelStop", "fuel"),
    ("CityTransit", "transport"),
    ("BookNook", "retail"),
    ("QuickElectronics", "electronics"),
]
RISKY_MERCHANTS = [("CoinSwapNow", "crypto"), ("GiftCardHub", "gift_cards")]
FRAUD_PATTERNS = ("spike", "travel", "burst")
MIN_HISTORY_FOR_FRAUD = 3


@dataclass
class Card:
    card_id: str
    customer_id: str
    home_country: str
    typical_amount: float
    devices: list[str]
    next_time: datetime
    payments: int = 0
    last_time: datetime | None = None


@dataclass
class Simulator:
    seed: int = 7
    cards: int = 100
    fraud_rate: float = 0.03
    start: datetime = field(default_factory=lambda: datetime(2026, 1, 5, 8, 0, tzinfo=UTC))
    run_id: str = ""  # when set, card, customer and payment IDs include it (see live_payments)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self._counter = 0
        self._cards = [self._new_card(i) for i in range(self.cards)]

    def _new_card(self, i: int) -> Card:
        rng = self.rng
        tag = f"{self.run_id}-" if self.run_id else ""
        return Card(
            card_id=f"card-{tag}{1000 + i}",
            customer_id=f"cust-{tag}{1000 + i}",
            home_country=rng.choice(HOME_COUNTRIES),
            typical_amount=round(rng.uniform(15, 120), 2),
            devices=[f"dev-{rng.randrange(16**4):04x}" for _ in range(rng.choice((1, 2)))],
            next_time=self.start + timedelta(minutes=rng.uniform(0, 240)),
        )

    def _payment(
        self,
        card: Card,
        when: datetime,
        amount: float,
        merchant: tuple[str, str],
        country: str,
        device: str,
    ) -> Payment:
        self._counter += 1
        card.payments += 1
        card.last_time = when
        return Payment(
            payment_id=f"p-{self.run_id or self.seed}-{self._counter:07d}",
            card_id=card.card_id,
            customer_id=card.customer_id,
            amount=round(max(1.0, amount), 2),
            currency="USD",
            merchant=merchant[0],
            merchant_category=merchant[1],
            country=country,
            device_id=device,
            channel=self.rng.choice(("online", "in_store")),
            timestamp=when,
        )

    def _normal(self, card: Card, when: datetime) -> Payment:
        amount = card.typical_amount * self.rng.uniform(0.5, 1.8)
        return self._payment(
            card,
            when,
            amount,
            self.rng.choice(NORMAL_MERCHANTS),
            card.home_country,
            self.rng.choice(card.devices),
        )

    def _fraud(self, card: Card, when: datetime, pattern: str) -> list[Payment]:
        rng = self.rng
        stolen_device = f"dev-x{rng.randrange(16**4):04x}"
        if pattern == "spike":
            amount = card.typical_amount * rng.uniform(15, 40)
            return [
                self._payment(
                    card,
                    when,
                    amount,
                    rng.choice(RISKY_MERCHANTS),
                    card.home_country,
                    stolen_device,
                )
            ]
        if pattern == "travel":
            when = (card.last_time or when) + timedelta(minutes=rng.uniform(5, 60))
            amount = card.typical_amount * rng.uniform(3, 8)
            return [
                self._payment(
                    card,
                    when,
                    amount,
                    rng.choice(NORMAL_MERCHANTS),
                    rng.choice(FOREIGN_COUNTRIES),
                    stolen_device,
                )
            ]
        # burst: card testing, small amounts within a few minutes
        return [
            self._payment(
                card,
                when + timedelta(seconds=40 * k),
                rng.uniform(1, 5),
                rng.choice(RISKY_MERCHANTS),
                card.home_country,
                stolen_device,
            )
            for k in range(rng.randint(5, 7))
        ]

    def stream(self) -> Iterator[tuple[Payment, str | None]]:
        """Endless, time-ordered payments as (payment, fraud pattern or None)."""
        while True:
            card = min(self._cards, key=lambda c: c.next_time)
            when = card.next_time
            card.next_time = when + timedelta(hours=self.rng.uniform(2, 12))
            if card.payments >= MIN_HISTORY_FOR_FRAUD and self.rng.random() < self.fraud_rate:
                pattern = self.rng.choice(FRAUD_PATTERNS)
                for p in self._fraud(card, when, pattern):
                    yield p, pattern
            else:
                yield self._normal(card, when), None

    def take(self, count: int) -> list[tuple[Payment, str | None]]:
        out: list[tuple[Payment, str | None]] = []
        for item in self.stream():
            out.append(item)
            if len(out) >= count:
                return out
        return out


def live_payments(
    count: int,
    run_id: str,
    now: datetime,
    seed: int = 7,
    cards: int = 100,
    fraud_rate: float = 0.03,
) -> list[tuple[Payment, str | None]]:
    """Payments for a live run: fresh IDs, and a timeline that ends now.

    The simulated timeline covers days (each card pays every few hours), because the rules need
    realistic gaps: sending every card's payments seconds apart would trip the velocity rule on
    all of them. A live run replays those days in about a minute, shifted so the last payment
    is `now`. The run ID keeps each run's cards and payments apart from earlier runs, whose
    profiles and decisions are already in DynamoDB.
    """
    sim = Simulator(seed=seed, cards=cards, fraud_rate=fraud_rate, run_id=run_id)
    items = sim.take(count)
    if not items:
        return []
    shift = now - max(p.timestamp for p, _ in items)
    return [(p.model_copy(update={"timestamp": p.timestamp + shift}), label) for p, label in items]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print synthetic card payments as JSON lines.")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--cards", type=int, default=100)
    parser.add_argument("--fraud-rate", type=float, default=0.03)
    parser.add_argument(
        "--with-labels",
        action="store_true",
        help="add the injected fraud pattern (for testing only; not in the contract)",
    )
    args = parser.parse_args(argv)

    sim = Simulator(seed=args.seed, cards=args.cards, fraud_rate=args.fraud_rate)
    for payment, pattern in sim.take(args.count):
        record = payment.model_dump(mode="json")
        if args.with_labels:
            record["_fraud_pattern"] = pattern
        sys.stdout.write(json.dumps(record) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
