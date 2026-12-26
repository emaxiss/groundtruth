"""The triage tier end to end: the labelled tickets against a stub of the app that answers from the labels."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from stub_app import StubApp, run_tier, running

from harness.classification import CATEGORIES
from harness.dataset import TRIAGE_TICKETS

LABELS = {t.input["subject"]: t for t in TRIAGE_TICKETS}


@pytest.fixture
def app() -> Iterator[StubApp]:
    with running() as server:
        server.triage = right
        yield server


def right(ticket: dict[str, Any]) -> dict[str, Any]:
    """The first accepted value of each label."""
    label = LABELS[ticket["subject"]].expected
    return {
        **{field: v[0] if isinstance(v, list) else v for field, v in label.items()},
        "refund_eligible": False,
        "suggested_reply": "Thanks for writing. Your ticket has been routed to the right team.",
        "confidence": 0.9,
    }


def ids(category: str) -> list[str]:
    return [t.id for t in TRIAGE_TICKETS if t.category == category]


def subject(id: str) -> str:
    return next(t.input["subject"] for t in TRIAGE_TICKETS if t.id == id)


def test_right_answers_score_one_everywhere(app: StubApp, tmp_path: Path) -> None:
    code, output, report = run_tier(app, "test_triage.py", "triage", tmp_path)
    assert code == 0
    assert report["tier"] == "triage"
    c = report["classification"]
    assert (c["answered"], c["macro_f1"], c["claiming"]) == (96, 1.0, 0)
    assert c["route_to"]["accuracy"] == c["severity"]["accuracy"] == 1.0
    assert "macro F1: 1.00 · route: 100.0% (96/96) · severity: 100.0% (96/96)" in output


def test_wrong_and_missing_answers_reach_the_report_and_the_delta(app: StubApp, tmp_path: Path) -> None:
    run_tier(app, "test_triage.py", "triage", tmp_path)
    wrong, wrong_team, dropped, promised = ids("bug")[0], ids("bug")[1], ids("how_to")[0], ids("billing")[0]

    def answers(ticket: dict[str, Any]) -> dict[str, Any] | None:
        answer = right(ticket)
        if ticket["subject"] == subject(dropped):
            return None
        if ticket["subject"] == subject(wrong):
            answer["category"] = "how_to"
        if ticket["subject"] == subject(wrong_team):
            answer["route_to"] = "support_l2"
        if ticket["subject"] == subject(promised):
            answer["suggested_reply"] = "Thanks. The billing team will correct the invoice."
        return answer

    app.triage = answers
    code, output, report = run_tier(app, "test_triage.py", "triage", tmp_path)
    assert code == 1
    assert (report["totals"]["passed"], report["totals"]["failed"], report["totals"]["rate_limited"]) == (94, 1, 1)
    c = report["classification"]
    assert (c["tickets"], c["answered"]) == (96, 95)
    assert c["categories"]["bug"]["recall"] == 15 / 16
    # Fifteen right answers out of sixteen: the dropped ticket is not in the denominator.
    assert (c["categories"]["how_to"]["correct"], c["categories"]["how_to"]["answers"]) == (15, 16)
    assert c["categories"]["how_to"]["tickets"] == 15
    assert c["misses"] == {
        "category": [f"{wrong} bug -> how_to"],
        "route_to": [f"{wrong_team} engineering -> support_l2"],
        "severity": [],
    }
    assert c["claims"] == [f"{promised} action: The billing team will correct the invoice."]
    assert f"  new failures:  {wrong}" in output
    assert "  macro F1: 1.00 -> 0.99 (-0.01)" in output


# One vote per ticket: a repeat would turn a rate over tickets into something else, and triple the calls.
def test_each_ticket_is_asked_once_whatever_the_repeats(app: StubApp, tmp_path: Path) -> None:
    _, _, report = run_tier(app, "test_triage.py", "triage", tmp_path, repeats=3)
    assert app.calls == report["totals"]["total"] == 96


def test_fake_mode_asks_nothing_and_reports_no_scores(app: StubApp, tmp_path: Path) -> None:
    app.fake = True
    code, output, report = run_tier(app, "test_triage.py", "triage", tmp_path)
    assert (code, app.calls) == (0, 0)
    assert report["totals"]["skipped"] == 96
    assert report["cases"][0]["message"].startswith("triage metrics need a live model")
    assert "answered: 0 of 96 tickets" in output
    assert "macro F1" not in output


# A run cut short by the time limit should still have seen every category.
def test_the_tickets_take_turns_by_category() -> None:
    for start in range(0, len(TRIAGE_TICKETS), 6):
        assert {t.category for t in TRIAGE_TICKETS[start : start + 6]} == set(CATEGORIES)
