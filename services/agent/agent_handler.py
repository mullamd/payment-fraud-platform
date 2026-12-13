"""Investigation agent Lambda: investigates the riskiest payments that are still waiting.

Event (all fields optional):
    {"limit": 3}                  how many cases; never more than MAX_CASES
    {"payment_id": "p-..."}       one case; also retries a FAILED one
    {"dry_run": true}             only list the cases: no Claude call, nothing saved

Configuration (environment variables, set by the fraud-agent stack in Step 19b):
    DECISIONS_TABLE, PROFILES_TABLE   the fraud tables
    MODEL_ID                          Bedrock model or inference profile ID
    MAX_CASES                         cost limit: most cases per run (default 10)
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from pfp.agent import CaseStore, Investigator

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Don't start another case with less time than this left in the Lambda.
MIN_TIME_LEFT_MS = 120_000


def build() -> tuple[CaseStore, Investigator]:
    import boto3
    from botocore.config import Config

    dynamodb = boto3.resource("dynamodb")
    store = CaseStore(
        dynamodb.Table(os.environ["DECISIONS_TABLE"]), dynamodb.Table(os.environ["PROFILES_TABLE"])
    )
    bedrock = boto3.client(
        "bedrock-runtime",
        config=Config(read_timeout=60, retries={"mode": "standard", "max_attempts": 3}),
    )
    return store, Investigator(bedrock, os.environ["MODEL_ID"], store)


def _cases(event: dict[str, Any], store: CaseStore) -> list[str]:
    if event.get("payment_id"):
        return [str(event["payment_id"])]
    most = int(os.environ.get("MAX_CASES", "10"))
    limit = int(event.get("limit", most))
    if limit < 1:
        raise ValueError("limit must be 1 or more")
    return store.waiting_cases(min(limit, most))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    store, investigator = build()
    cases = _cases(event, store)
    if event.get("dry_run"):
        return {"dry_run": True, "cases": cases}

    results: list[dict[str, Any]] = []
    for payment_id in cases:
        if context is not None and context.get_remaining_time_in_millis() < MIN_TIME_LEFT_MS:
            logger.info(json.dumps({"stopped": "time limit", "left": len(cases) - len(results)}))
            break
        case = store.get_case(payment_id)
        if case is None or case["investigation_status"] not in ("PENDING", "FAILED"):
            results.append({"payment_id": payment_id, "status": "SKIPPED"})
            continue

        status, investigation = investigator.investigate(case)
        saved = store.save(payment_id, status, investigation)
        line = {
            # One line per case. The report's text stays in DynamoDB: it can quote free text
            # from the payment (untrusted).
            "payment_id": payment_id,
            "decision": case["decision"],
            "status": status if saved else "SKIPPED",
            "verdict": investigation.get("verdict"),
            "confidence": investigation.get("confidence"),
            "error": investigation.get("error"),
            "tools": [t["tool"] for t in investigation["tools_used"]],
            "input_tokens": investigation["input_tokens"],
            "output_tokens": investigation["output_tokens"],
        }
        logger.info(json.dumps(line))
        results.append(line)
    return {"dry_run": False, "cases": results}
