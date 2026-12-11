from __future__ import annotations

import base64
import json

import pytest

import handler as scoring
from pfp.profiles import DynamoProfileStore, ProfileStore
from pfp.storage import DecisionWriter
from tests.conftest import T0, make_payment


def kafka_record(value: bytes, offset: int, ts_ms: int | None = None) -> dict:
    return {
        "topic": "payments.raw",
        "partition": 0,
        "offset": offset,
        "timestamp": ts_ms if ts_ms is not None else int(T0.timestamp() * 1000),
        "timestampType": "CREATE_TIME",
        "key": base64.b64encode(b"card-1").decode(),
        "value": base64.b64encode(value).decode(),
    }


def msk_event(records: list[dict]) -> dict:
    """Shape of an Amazon MSK event source mapping batch."""
    return {
        "eventSource": "aws:kafka",
        "eventSourceArn": "arn:aws:kafka:us-east-1:111122223333:cluster/example/abc",
        "records": {"payments.raw-0": records},
    }


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    """Each test starts like a new Lambda instance with no AWS configured."""
    monkeypatch.setattr(scoring, "STORE", ProfileStore())
    monkeypatch.setattr(scoring, "WRITER", None)


def test_scores_every_record_in_the_batch():
    records = [
        kafka_record(make_payment(n=i, minutes=-180 * (5 - i)).model_dump_json().encode(), i)
        for i in range(5)
    ]
    result = scoring.handler(msk_event(records))
    assert len(result["decisions"]) == 5
    assert result["rejected"] == []
    assert result["summary"] == {"APPROVE": 5, "REVIEW": 0, "BLOCK": 0}
    assert result["decisions"][0]["decision"] == "APPROVE"
    assert isinstance(result["decisions"][0]["latency_ms"], int)


def test_bad_record_is_rejected_without_failing_the_batch():
    good = kafka_record(make_payment().model_dump_json().encode(), 1)
    not_json = kafka_record(b"not json", 2)
    breaks_contract = kafka_record(json.dumps({"payment_id": "p-x", "amount": -5}).encode(), 3)
    result = scoring.handler(msk_event([good, not_json, breaks_contract]))
    assert len(result["decisions"]) == 1
    assert [r["offset"] for r in result["rejected"]] == [2, 3]
    assert all(r["error"] == "ValidationError" for r in result["rejected"])


def test_unknown_fields_are_ignored():
    record = json.loads(make_payment().model_dump_json())
    record["_fraud_pattern"] = "spike"
    result = scoring.handler(msk_event([kafka_record(json.dumps(record).encode(), 1)]))
    assert len(result["decisions"]) == 1
    assert "_fraud_pattern" not in result["decisions"][0]


def test_empty_batch():
    assert scoring.handler({"eventSource": "aws:kafka", "records": {}})["decisions"] == []


def test_sample_event_used_by_the_image_smoke_test():
    """The pipeline's smoke test expects exactly these numbers from this file."""
    from pathlib import Path

    sample = Path(__file__).parents[1] / "services" / "scoring" / "sample-event.json"
    result = scoring.handler(json.loads(sample.read_text()))
    assert len(result["decisions"]) == 3
    assert len(result["rejected"]) == 1


def test_without_aws_settings_nothing_is_saved(monkeypatch):
    for var in ("PROFILES_TABLE", "DECISIONS_TABLE", "DATALAKE_BUCKET"):
        monkeypatch.delenv(var, raising=False)
    assert isinstance(scoring.build_store(), ProfileStore)
    assert DecisionWriter.from_env() is None
    result = scoring.handler(
        msk_event([kafka_record(make_payment().model_dump_json().encode(), 0)])
    )
    assert result["saved"] == []


def test_with_aws_settings_profiles_and_decisions_are_saved(monkeypatch, aws):
    monkeypatch.setenv("PROFILES_TABLE", "pfp-test-fraud-profiles")
    monkeypatch.setenv("DECISIONS_TABLE", "pfp-test-fraud-decisions")
    monkeypatch.setenv("DATALAKE_BUCKET", aws["bucket"])
    monkeypatch.setattr(scoring, "STORE", scoring.build_store())
    monkeypatch.setattr(scoring, "WRITER", DecisionWriter.from_env())
    assert isinstance(scoring.STORE, DynamoProfileStore)

    records = [
        kafka_record(make_payment(n=i, minutes=i * 180).model_dump_json().encode(), i)
        for i in range(3)
    ]
    records.append(kafka_record(b"not json", 3))
    result = scoring.handler(msk_event(records))

    assert len(result["saved"]) == 1 and result["saved"][0].startswith("decisions/dt=")
    assert aws["decisions"].scan()["Count"] == 3  # the rejected record is not saved
    profile = aws["profiles"].get_item(Key={"card_id": "card-1"})["Item"]
    assert profile["payment_count"] == 3


def test_a_failed_save_fails_the_batch(monkeypatch, aws):
    monkeypatch.setattr(
        scoring, "WRITER", DecisionWriter(aws["decisions"], aws["s3"], "bucket-that-does-not-exist")
    )
    with pytest.raises(Exception, match="NoSuchBucket"):
        scoring.handler(msk_event([kafka_record(make_payment().model_dump_json().encode(), 0)]))


def test_a_record_without_kafka_position_is_still_scored():
    record = kafka_record(make_payment().model_dump_json().encode(), 0)
    del record["partition"], record["offset"]
    assert scoring.handler(msk_event([record]))["summary"]["APPROVE"] == 1
