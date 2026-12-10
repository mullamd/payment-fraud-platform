"""Typed records from docs/DATA-CONTRACT.md (version 1.0).

Payment: the Kafka `payments.raw` event. Decision: what the scoring Lambda writes.
All values are synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer

SCHEMA_VERSION = "1.0"

DecisionType = Literal["APPROVE", "REVIEW", "BLOCK"]
InvestigationStatus = Literal["NOT_REQUIRED", "PENDING", "COMPLETED", "SKIPPED_CAP", "FAILED"]


def to_utc_z(value: datetime, millis: bool = False) -> str:
    """ISO 8601 in UTC with a Z suffix, as the data contract requires."""
    value = value.astimezone(UTC)
    if millis:
        return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class Payment(BaseModel):
    """A card payment event (Kafka `payments.raw`, key = card_id)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    schema_version: str = SCHEMA_VERSION
    payment_id: str = Field(min_length=1)
    card_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    amount: float = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    merchant: str = Field(min_length=1, max_length=200)  # untrusted text
    merchant_category: str = Field(min_length=1)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    device_id: str = Field(min_length=1)
    channel: Literal["online", "in_store"]
    timestamp: datetime

    @field_serializer("timestamp", when_used="json")
    def _ts(self, value: datetime) -> str:
        return to_utc_z(value)


class RuleHit(BaseModel):
    """One rule that fired, with a human-readable reason (for auditability)."""

    model_config = ConfigDict(frozen=True)

    rule: str
    detail: str
    weight: float = Field(ge=0, le=1)


class Decision(Payment):
    """Scoring result for one payment (DynamoDB / S3 `decisions`, Kafka `payments.decisions`)."""

    decision: DecisionType
    risk_score: float = Field(ge=0, le=1)
    model_score: float | None = None  # null until the ML model is added (model_version "none")
    rules_fired: list[RuleHit] = Field(default_factory=list)
    model_version: str = "none"
    rules_version: str
    decided_at: datetime
    latency_ms: int | None = None
    investigation_status: InvestigationStatus

    @field_serializer("decided_at", when_used="json")
    def _decided(self, value: datetime) -> str:
        return to_utc_z(value, millis=True)
