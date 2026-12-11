"""Checks on our CloudFormation templates that cfn-lint does not make.

EC2 accepts only some characters in security group descriptions; anything else fails the
deploy itself (an apostrophe did once, rolling back a fraud-base update). Checking it here
catches it in the merge request instead.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATES = sorted((Path(__file__).parent.parent / "infra/products").glob("*/template.yaml"))
# From the EC2 API: a-z, A-Z, 0-9, spaces and ._-:/()#,@[]+=&;{}!$*, up to 255 characters.
ALLOWED = re.compile(r"^[a-zA-Z0-9. _\-:/()#,@\[\]+=&;{}!$*]{0,255}$")


def security_group_descriptions(text: str) -> list[tuple[int, str]]:
    """(line, value) of GroupDescription and of Description inside security group rules."""
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines):
        m = re.match(r"\s*-?\s*(GroupDescription|Description): (.*)$", line)
        if not m:
            continue
        before = "\n".join(lines[max(0, i - 12) : i])
        if m.group(1) == "Description" and not re.search(
            r"SecurityGroup(Ingress|Egress)|IpProtocol", before
        ):
            continue  # a parameter, output or other resource description
        found.append((i + 1, m.group(2).strip().strip('"')))
    return found


def test_templates_are_found():
    assert len(TEMPLATES) >= 3


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.parent.name)
def test_security_group_descriptions_use_allowed_characters(template):
    bad = [
        (line, value)
        for line, value in security_group_descriptions(template.read_text(encoding="utf-8"))
        if not ALLOWED.match(value)
    ]
    assert not bad, f"{template.parent.name}: characters EC2 rejects in {bad}"


def test_the_check_catches_an_apostrophe():
    text = "      IpProtocol: tcp\n      Description: the trigger's pollers\n"
    ((_, value),) = security_group_descriptions(text)
    assert not ALLOWED.match(value)
