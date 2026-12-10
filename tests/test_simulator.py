from __future__ import annotations

import json
from collections import Counter

from pfp.profiles import ProfileStore
from pfp.rules import score_payment
from pfp.simulator import Simulator, main


def test_same_seed_gives_the_same_payments():
    a = [p.model_dump_json() for p, _ in Simulator(seed=3).take(50)]
    b = [p.model_dump_json() for p, _ in Simulator(seed=3).take(50)]
    assert a == b


def test_injects_every_fraud_pattern():
    patterns = Counter(label for _, label in Simulator(seed=1, fraud_rate=0.2).take(2000))
    assert {"spike", "travel", "burst"} <= set(patterns)
    assert patterns[None] > 1000


def test_rules_catch_injected_fraud_and_pass_normal_traffic():
    store = ProfileStore()
    outcome: dict[str, Counter] = {"fraud": Counter(), "normal": Counter()}
    for payment, label in Simulator(seed=11, fraud_rate=0.05).take(5000):
        decision = score_payment(payment, store, now=payment.timestamp).decision
        outcome["fraud" if label else "normal"][decision] += 1

    fraud_total = sum(outcome["fraud"].values())
    normal_total = sum(outcome["normal"].values())
    flagged = outcome["fraud"]["REVIEW"] + outcome["fraud"]["BLOCK"]
    false_alarms = outcome["normal"]["REVIEW"] + outcome["normal"]["BLOCK"]

    assert fraud_total > 100
    assert flagged / fraud_total >= 0.90  # at least 90% of injected fraud is flagged
    assert false_alarms / normal_total <= 0.02  # at most 2% of normal payments flagged


def test_cli_prints_json_lines(capsys):
    assert main(["--count", "3", "--seed", "5"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    first = json.loads(lines[0])
    assert first["schema_version"] == "1.0"
    assert first["timestamp"].endswith("Z")
    assert "_fraud_pattern" not in first
