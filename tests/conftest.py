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


@pytest.fixture
def aws(monkeypatch):
    """Fake DynamoDB tables and S3 bucket (moto), shaped like the fraud-data stack."""
    # Plain imports, not importorskip: if moto is missing, these tests must fail, not skip.
    import boto3
    import moto

    for var, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(var, value)
    with moto.mock_aws():
        ddb = boto3.resource("dynamodb")
        decisions = ddb.create_table(
            TableName="pfp-test-fraud-decisions",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "payment_id", "KeyType": "HASH"}],
            AttributeDefinitions=[
                {"AttributeName": "payment_id", "AttributeType": "S"},
                {"AttributeName": "card_id", "AttributeType": "S"},
                {"AttributeName": "decided_at", "AttributeType": "S"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "card-decided",
                    "KeySchema": [
                        {"AttributeName": "card_id", "KeyType": "HASH"},
                        {"AttributeName": "decided_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        profiles = ddb.create_table(
            TableName="pfp-test-fraud-profiles",
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "card_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "card_id", "AttributeType": "S"}],
        )
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="pfp-test-fraud-datalake")
        yield {
            "decisions": decisions,
            "profiles": profiles,
            "s3": s3,
            "bucket": "pfp-test-fraud-datalake",
        }
