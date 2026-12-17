"""Fraud rules engine (rules only for the MVP; the ML model is added after the MVP).

Each rule compares a payment with the card's profile and, when it fires, returns a weight
and a human-readable reason. The weights add up to a risk score (capped at 1.0), which maps to:

    APPROVE  risk < 0.40
    REVIEW   0.40 <= risk < 0.80
    BLOCK    risk >= 0.80

Examples: a new device alone (0.20) is approved; a new device at a crypto exchange (0.40) is
reviewed; a 10x amount from another country an hour after the last payment (1.00) is blocked.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pfp.models import Decision, Payment, RuleHit, to_utc_z
from pfp.profiles import Profile, Store

RULES_VERSION = "1.0"

REVIEW_AT = 0.40
BLOCK_AT = 0.80

VELOCITY_WINDOW = timedelta(minutes=10)
VELOCITY_MAX = 5  # this many payments in the window (including this one) fires the rule
SPIKE_RATIO = 5.0
SPIKE_RATIO_HIGH = 10.0
TRAVEL_WINDOW = timedelta(hours=2)
HIGH_RISK_CATEGORIES = frozenset({"crypto", "gift_cards", "money_transfer"})

Rule = Callable[[Payment, Profile], RuleHit | None]


def velocity(payment: Payment, profile: Profile) -> RuleHit | None:
    start = payment.timestamp - VELOCITY_WINDOW
    in_window = [t for t in profile.recent_payment_times if start <= t <= payment.timestamp]
    count = len(in_window) + 1
    if count >= VELOCITY_MAX:
        return RuleHit(rule="velocity", detail=f"{count} payments in 10 minutes", weight=0.45)
    return None


def amount_spike(payment: Payment, profile: Profile) -> RuleHit | None:
    if profile.payment_count < 3 or profile.avg_amount <= 0:
        return None  # not enough history to know what is normal
    ratio = payment.amount / profile.avg_amount
    if ratio >= SPIKE_RATIO_HIGH:
        return RuleHit(rule="amount_spike", detail=f"{ratio:.0f}x average", weight=0.55)
    if ratio >= SPIKE_RATIO:
        return RuleHit(rule="amount_spike", detail=f"{ratio:.0f}x average", weight=0.40)
    return None


def geo_mismatch(payment: Payment, profile: Profile) -> RuleHit | None:
    if profile.last_country is None or profile.last_payment_at is None:
        return None
    if payment.country == profile.last_country:
        return None
    gap = payment.timestamp - profile.last_payment_at
    if timedelta(0) <= gap < TRAVEL_WINDOW:
        minutes = int(gap.total_seconds() // 60)
        return RuleHit(
            rule="geo_mismatch",
            detail=f"{profile.last_country} to {payment.country} in {minutes} minutes",
            weight=0.45,
        )
    return None


def new_device(payment: Payment, profile: Profile) -> RuleHit | None:
    if profile.known_devices and payment.device_id not in profile.known_devices:
        return RuleHit(rule="new_device", detail="device not seen for this card", weight=0.20)
    return None


def high_risk_merchant(payment: Payment, profile: Profile) -> RuleHit | None:
    if payment.merchant_category in HIGH_RISK_CATEGORIES:
        return RuleHit(
            rule="high_risk_merchant",
            detail=f"category {payment.merchant_category}",
            weight=0.20,
        )
    return None


RULES: tuple[Rule, ...] = (velocity, amount_spike, geo_mismatch, new_device, high_risk_merchant)


def decide(risk: float) -> str:
    if risk >= BLOCK_AT:
        return "BLOCK"
    if risk >= REVIEW_AT:
        return "REVIEW"
    return "APPROVE"


def score_payment(
    payment: Payment,
    store: Store,
    received_at: datetime | None = None,
    now: datetime | None = None,
) -> Decision:
    """Score one payment against its card's profile, then update the profile.

    A payment the profile already remembers (Kafka redelivered its batch) gets the same
    decision as the first time, and the profile is not changed: retries never count twice.

    received_at: when Kafka received the payment (for latency_ms); now: decision time.
    """
    now = now or datetime.now(UTC)
    profile = store.get(payment.card_id)
    if profile is not None and (earlier := profile.remembered(payment.payment_id)) is not None:
        return _decision(payment, earlier)
    rules = RULES
    if profile is None:
        # A card's first payment: no history yet, so only rules that need none apply.
        profile = Profile.first_seen(payment)
        rules = (high_risk_merchant,)
    hits = [h for rule in rules if (h := rule(payment, profile)) is not None]

    risk = round(min(1.0, sum(h.weight for h in hits)), 2)
    decision = decide(risk)
    latency = None
    if received_at is not None:
        latency = max(0, int((now - received_at).total_seconds() * 1000))
    result = {
        "payment_id": payment.payment_id,
        "decision": decision,
        "risk_score": risk,
        "rules_fired": [h.model_dump() for h in hits],
        "rules_version": RULES_VERSION,
        # Milliseconds, as decisions are saved: a retry then saves exactly the same record.
        "decided_at": to_utc_z(now, millis=True),
        "latency_ms": latency,
    }
    # Only approved payments teach the profile; REVIEW and BLOCK are unconfirmed or fraud.
    profile.update(payment, learn=decision == "APPROVE")
    profile.remember(result)
    store.put(profile)
    return _decision(payment, result)


def _decision(payment: Payment, result: dict[str, Any]) -> Decision:
    return Decision(
        **payment.model_dump(),
        decision=result["decision"],
        risk_score=result["risk_score"],
        rules_fired=[RuleHit(**h) for h in result["rules_fired"]],
        rules_version=result["rules_version"],
        decided_at=datetime.fromisoformat(result["decided_at"]),
        latency_ms=result["latency_ms"],
        investigation_status="NOT_REQUIRED" if result["decision"] == "APPROVE" else "PENDING",
    )
