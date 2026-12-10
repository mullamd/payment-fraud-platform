from __future__ import annotations

import base64
import json

import pytest

import handler as scoring
from pfp.profiles import ProfileStore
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
    monkeypatch.setattr(scoring, "STORE", ProfileStore())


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
