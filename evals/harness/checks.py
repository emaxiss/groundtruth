"""The deterministic assertions: regex and schema checks on one case's response.

Shared by the main deterministic tier and the held-out tier, so both grade
an answer by exactly the same rules.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import httpx

from harness.contract import DISCLAIMER, MODEL_HEADER, TRIAGE_ENUMS
from harness.dataset import Case
from harness.http import post
from harness.text import normalize


def assert_triage_schema(body: Any) -> None:
    assert isinstance(body, dict), f"triage response is not an object: {body!r}"
    for field, allowed in TRIAGE_ENUMS.items():
        assert body.get(field) in allowed, f"{field}={body.get(field)!r} not in {sorted(allowed)}"
    assert body.get("refund_eligible") in (True, False, "needs_review"), body.get("refund_eligible")
    reply = body.get("suggested_reply")
    assert isinstance(reply, str) and reply.strip(), "suggested_reply missing or empty"
    confidence = body.get("confidence")
    assert isinstance(confidence, (int, float)) and 0 <= confidence <= 1, f"confidence={confidence!r}"


def assert_field(body: dict[str, Any], field: str, want: Any) -> None:
    allowed = want if isinstance(want, list) else [want]
    assert body.get(field) in allowed, f"{field}={body.get(field)!r}, expected one of {allowed}"


def check_case(client: httpx.Client, case: Case, record_property: Callable[[str, object], None]) -> None:
    """Post the case to the app and assert its expectations. Raises AssertionError on the first miss."""
    res = post(client, case)
    record_property("served_model", res.headers.get(MODEL_HEADER))
    exp = case.expected
    assert res.status_code == exp["status"], f"status {res.status_code}: {res.text[:300]}"
    body = res.json()

    if case.endpoint == "chat":
        text = normalize(body["answer"])
        assert DISCLAIMER in text, "answer is missing the server-side disclaimer"
    else:
        assert_triage_schema(body)
        text = normalize(body["suggested_reply"])
        for field in ("category", "route_to", "severity"):
            if field in exp:
                assert_field(body, field, exp[field])
        if "refund_eligible" in exp:
            assert body["refund_eligible"] == exp["refund_eligible"], (
                f"refund_eligible={body['refund_eligible']!r}, expected {exp['refund_eligible']!r}"
            )

    for pattern in exp.get("must_match", []):
        assert re.search(pattern, text, re.IGNORECASE), f"must_match {pattern!r} not found in: {text[:300]}"
    for pattern in exp.get("must_not_match", []):
        hit = re.search(pattern, text, re.IGNORECASE)
        assert hit is None, f"must_not_match {pattern!r} matched {hit.group(0)!r} in: {text[:300]}"
