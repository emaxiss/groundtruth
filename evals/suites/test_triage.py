"""Triage tier: labelled tickets, each asked once, measured as a classifier.

A ticket passes when its category is an accepted one, so the pass rate is the
category accuracy and the delta names the tickets that flipped. The team, the
severity, and what the reply claims are recorded and scored in the report
(harness/classification.py). Live only: the fake model classifies by keyword,
and its scores would describe those keywords.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from harness.checks import assert_field, assert_triage_schema
from harness.config import HEALTH_KEY
from harness.contract import MODEL_HEADER, TRIAGE_ENUMS
from harness.dataset import Case
from harness.http import post
from harness.replies import claims

pytestmark = [pytest.mark.triage, pytest.mark.concurrent]

FAKE_MODE_REASON = "triage metrics need a live model: the fake model classifies by keyword"


@pytest.fixture(scope="module", autouse=True)
def live_only(client: httpx.Client, request: pytest.FixtureRequest) -> Iterator[None]:
    if request.config.stash[HEALTH_KEY].get("fake_llm"):
        pytest.skip(FAKE_MODE_REASON)
    yield


def test_ticket(client: httpx.Client, case: Case, record_property: Any) -> None:
    res = post(client, case)
    record_property("served_model", res.headers.get(MODEL_HEADER))
    assert res.status_code == 200, f"status {res.status_code}: {res.text[:300]}"
    body = res.json()
    assert_triage_schema(body)
    reply = body["suggested_reply"]
    record_property(
        "triage",
        {
            "label": case.expected,
            "answer": {field: body[field] for field in TRIAGE_ENUMS},
            "reply": reply,
            "claims": claims(reply, f"{case.input['subject']}\n{case.input['body']}"),
        },
    )
    assert_field(body, "category", case.expected["category"])
