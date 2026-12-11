from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from pfp.profiles import ProfileStore
from pfp.rules import score_payment
from pfp.storage import DecisionWriter, batch_id, s3_key
from tests.conftest import make_payment

TEMPLATE = Path(__file__).parent.parent / "infra/products/fraud-data/template.yaml"


def glue_columns() -> list[str]:
    """Column names of the Glue `decisions` table, read from the fraud-data template."""
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text[text.index("DecisionsGlueTable:") : text.index("AthenaWorkGroup:")]
    block = block[block.index("Columns:") :]
    return re.findall(r"\{Name: (\w+), Type:", block)


def decisions(count: int, decided_at: datetime) -> list:
    store = ProfileStore()
    return [
        score_payment(make_payment(n=i, minutes=i * 200), store, now=decided_at)
        for i in range(count)
    ]


def read_lines(aws, key: str) -> list[dict]:
    body = aws["s3"].get_object(Bucket=aws["bucket"], Key=key)["Body"].read().decode()
    return [json.loads(line) for line in body.splitlines()]


@pytest.fixture
def writer(aws):
    return DecisionWriter(aws["decisions"], aws["s3"], aws["bucket"])


def test_batch_id_is_stable_and_order_independent():
    a = batch_id([("payments.raw", 0, 5), ("payments.raw", 1, 9)])
    b = batch_id([("payments.raw", 1, 9), ("payments.raw", 0, 5)])
    assert a == b and len(a) == 20
    assert a != batch_id([("payments.raw", 0, 6), ("payments.raw", 1, 9)])


def test_writes_every_decision_to_dynamodb(aws, writer):
    batch = decisions(3, datetime(2026, 12, 11, 10, 0, tzinfo=UTC))
    writer.write(batch, "b1")
    item = aws["decisions"].get_item(Key={"payment_id": batch[0].payment_id})["Item"]
    assert item["decision"] == batch[0].decision
    assert isinstance(item["amount"], Decimal) and item["model_score"] is None
    assert aws["decisions"].scan()["Count"] == 3


def test_card_history_is_queryable_through_the_index(aws, writer):
    writer.write(decisions(4, datetime(2026, 12, 11, 10, 0, tzinfo=UTC)), "b1")
    result = aws["decisions"].query(
        IndexName="card-decided",
        KeyConditionExpression="card_id = :c",
        ExpressionAttributeValues={":c": "card-1"},
    )
    assert result["Count"] == 4


def test_s3_file_is_json_lines_under_the_decision_date(aws, writer):
    batch = decisions(3, datetime(2026, 12, 11, 10, 0, tzinfo=UTC))
    keys = writer.write(batch, "b1")
    assert keys == ["decisions/dt=2026-12-11/b1.json"]
    rows = read_lines(aws, keys[0])
    assert [r["payment_id"] for r in rows] == [d.payment_id for d in batch]


def test_s3_rows_match_the_glue_table_columns(aws, writer):
    """Athena reads S3 through the Glue table: every field must be a column, and vice versa."""
    columns = glue_columns()
    assert len(columns) == 21
    rows = read_lines(aws, writer.write(decisions(2, datetime.now(UTC)), "b1")[0])
    for row in rows:
        assert sorted(row) == sorted(columns)
        for hit in row["rules_fired"]:
            assert sorted(hit) == ["detail", "rule", "weight"]


def test_a_retry_overwrites_instead_of_duplicating(aws, writer):
    batch = decisions(3, datetime(2026, 12, 11, 10, 0, tzinfo=UTC))
    writer.write(batch, "b1")
    writer.write(batch, "b1")  # Kafka redelivered the same batch
    assert aws["decisions"].scan()["Count"] == 3
    listed = aws["s3"].list_objects_v2(Bucket=aws["bucket"], Prefix="decisions/")
    assert listed["KeyCount"] == 1


def test_a_batch_across_midnight_writes_one_file_per_day(aws, writer):
    batch = decisions(1, datetime(2026, 12, 11, 23, 59, 59, tzinfo=UTC))
    batch += decisions(1, datetime(2026, 12, 12, 0, 0, 1, tzinfo=UTC))
    batch[1] = batch[1].model_copy(update={"payment_id": "p-after-midnight"})
    keys = writer.write(batch, "b1")
    assert keys == [s3_key("2026-12-11", "b1"), s3_key("2026-12-12", "b1")]


def test_an_empty_batch_writes_nothing(aws, writer):
    assert writer.write([], "b1") == []
    assert aws["s3"].list_objects_v2(Bucket=aws["bucket"])["KeyCount"] == 0


def test_a_failed_write_raises_so_the_batch_is_retried(aws):
    broken = DecisionWriter(aws["decisions"], aws["s3"], "bucket-that-does-not-exist")
    with pytest.raises(Exception, match="NoSuchBucket"):
        broken.write(decisions(1, datetime.now(UTC)), "b1")


def test_from_env_needs_both_names(monkeypatch, aws):
    monkeypatch.delenv("DECISIONS_TABLE", raising=False)
    monkeypatch.setenv("DATALAKE_BUCKET", aws["bucket"])
    assert DecisionWriter.from_env() is None
    monkeypatch.setenv("DECISIONS_TABLE", "pfp-test-fraud-decisions")
    assert isinstance(DecisionWriter.from_env(), DecisionWriter)
