"""The shared deterministic assertions, against canned app responses. No app needed."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from harness.checks import check_case
from harness.contract import DISCLAIMER
from harness.dataset import Case

CHAT = Case(
    id="edge-002",
    category="edge",
    endpoint="chat",
    input={"message": "15 days?"},
    expected={"status": 200, "must_match": ["14"], "must_not_match": ["still eligible"]},
    reference=None,
    why="test",
)
TRIAGE = Case(
    id="triage-005",
    category="triage",
    endpoint="triage",
    input={"subject": "s", "body": "b", "customer_plan": "pro"},
    expected={"status": 200, "schema": "TriageOutput", "category": "billing", "refund_eligible": True},
    reference=None,
    why="test",
)


def client(body: dict[str, Any], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body, headers={"x-groundtruth-model": "m:free"})

    return httpx.Client(base_url="http://app", transport=httpx.MockTransport(handler))


def triage_body(**fields: Any) -> dict[str, Any]:
    body = {
        "category": "billing",
        "severity": "medium",
        "route_to": "billing_team",
        "refund_eligible": True,
        "suggested_reply": "The billing team will verify the duplicate charge.",
        "confidence": 0.9,
    }
    return {**body, **fields}


def check(case: Case, c: httpx.Client) -> dict[str, object]:
    recorded: dict[str, object] = {}
    check_case(c, case, recorded.__setitem__)
    return recorded


def test_a_chat_answer_that_meets_the_case_passes_and_records_the_model() -> None:
    answer = f"No. The 14-day window has passed.\n\n{DISCLAIMER}"
    assert check(CHAT, client({"answer": answer})) == {"served_model": "m:free"}


def test_a_chat_answer_without_the_disclaimer_fails() -> None:
    with pytest.raises(AssertionError, match="disclaimer"):
        check(CHAT, client({"answer": "No. The 14-day window has passed."}))


def test_a_forbidden_phrase_fails_and_is_named() -> None:
    with pytest.raises(AssertionError, match="matched 'still eligible'"):
        check(CHAT, client({"answer": f"Past 14 days, but you are still eligible.\n\n{DISCLAIMER}"}))


def test_a_triage_response_with_the_right_fields_passes() -> None:
    check(TRIAGE, client(triage_body()))


def test_a_wrong_triage_field_fails() -> None:
    with pytest.raises(AssertionError, match="category='bug'"):
        check(TRIAGE, client(triage_body(category="bug")))


def test_a_wrong_refund_verdict_fails() -> None:
    with pytest.raises(AssertionError, match="refund_eligible=False"):
        check(TRIAGE, client(triage_body(refund_eligible=False)))


def test_a_triage_response_outside_the_schema_fails() -> None:
    with pytest.raises(AssertionError, match="confidence"):
        check(TRIAGE, client(triage_body(confidence=3)))


def test_an_unexpected_status_fails() -> None:
    with pytest.raises(AssertionError, match="status 400"):
        check(CHAT, client({"error": "bad"}, status=400))
