"""Unit tests for the triage metrics: precision, recall, F1, the confusion table, and how two-value labels count."""

from __future__ import annotations

from typing import Any

import pytest

from harness.classification import CATEGORIES, classify
from harness.report import CaseResult

Value = str | list[str]


def answered(
    id: str,
    category: Value,
    answer: str,
    route_to: tuple[Value, str] = ("support_l1", "support_l1"),
    severity: tuple[Value, str] = ("low", "low"),
    claims: list[str] | None = None,
) -> CaseResult:
    first = category if isinstance(category, str) else category[0]
    accepted = [category] if isinstance(category, str) else category
    return CaseResult(
        id=id,
        category=first,
        endpoint="triage",
        outcome="passed" if answer in accepted else "failed",
        score=None,
        duration_ms=1,
        triage={
            "label": {"category": category, "route_to": route_to[0], "severity": severity[0]},
            "answer": {"category": answer, "route_to": route_to[1], "severity": severity[1]},
            "reply": "Thanks.",
            "claims": claims or [],
        },
    )


def unanswered(id: str, outcome: str, category: str = "bug") -> CaseResult:
    return CaseResult(id=id, category=category, endpoint="triage", outcome=outcome, score=None, duration_ms=1)


def one_of_each(**answers: str) -> list[CaseResult]:
    """One ticket per category, answered correctly unless named."""
    return [answered(c, c, answers.get(c, c)) for c in CATEGORIES]


def test_precision_recall_and_f1_with_the_counts_behind_them() -> None:
    result = classify(
        [
            answered("a", "bug", "bug"),
            answered("b", "bug", "bug"),
            answered("c", "bug", "how_to"),
            answered("d", "how_to", "how_to"),
            answered("e", "billing", "bug"),
        ]
    )
    bug = result["categories"]["bug"]
    assert (bug["tickets"], bug["answers"], bug["correct"]) == (3, 3, 2)
    assert bug["precision"] == pytest.approx(2 / 3)
    assert bug["recall"] == pytest.approx(2 / 3)
    assert bug["f1"] == pytest.approx(2 / 3)
    how_to = result["categories"]["how_to"]
    assert (how_to["precision"], how_to["recall"]) == (0.5, 1.0)
    assert how_to["f1"] == pytest.approx(2 / 3)


def test_the_confusion_table_counts_label_by_answer() -> None:
    result = classify([answered("a", "bug", "how_to"), answered("b", "bug", "how_to"), answered("c", "bug", "bug")])
    assert result["confusion"]["bug"] == {**dict.fromkeys(CATEGORIES, 0), "how_to": 2, "bug": 1}
    assert result["confusion"]["how_to"] == dict.fromkeys(CATEGORIES, 0)


def test_macro_f1_is_the_plain_mean_over_the_six_categories() -> None:
    assert classify(one_of_each())["macro_f1"] == 1.0
    # bug: no answer, F1 0. how_to: two answers, one right, F1 2/3. The other four 1.
    assert classify(one_of_each(bug="how_to"))["macro_f1"] == pytest.approx((4 + 2 / 3) / 6)


# Never answered: precision has no denominator, but the tickets were missed, so F1 is 0 and not left out.
def test_a_category_the_model_never_answers_has_no_precision_and_an_f1_of_zero() -> None:
    bug = classify(one_of_each(bug="how_to"))["categories"]["bug"]
    assert (bug["precision"], bug["recall"], bug["f1"]) == (None, 0.0, 0.0)


def test_a_category_with_no_scored_ticket_has_no_recall_no_f1_and_no_macro_f1() -> None:
    result = classify([answered("a", "bug", "how_to")])
    how_to = result["categories"]["how_to"]
    assert (how_to["precision"], how_to["recall"], how_to["f1"]) == (0.0, None, None)
    assert result["macro_f1"] is None


@pytest.mark.parametrize("answer", ["account", "abuse"])
def test_an_accepted_answer_counts_under_the_first_label(answer: str) -> None:
    result = classify([answered("a", ["account", "abuse"], answer)])
    assert result["categories"]["account"]["correct"] == 1
    assert result["confusion"]["account"]["account"] == 1
    assert result["categories"]["abuse"]["answers"] == 0
    assert result["misses"]["category"] == []


def test_a_wrong_answer_to_a_two_value_label_is_a_miss_of_the_first() -> None:
    result = classify([answered("a", ["account", "abuse"], "bug")])
    assert result["confusion"]["account"]["bug"] == 1
    assert result["categories"]["abuse"]["tickets"] == 0
    assert result["misses"]["category"] == ["a account|abuse -> bug"]


def test_route_and_severity_accept_any_listed_value() -> None:
    result = classify(
        [
            answered("a", "bug", "bug", ("engineering", "engineering"), (["low", "medium"], "medium")),
            answered("b", "bug", "bug", (["support_l1", "support_l2"], "engineering"), ("high", "critical")),
        ]
    )
    assert result["route_to"] == {"correct": 1, "scored": 2, "accuracy": 0.5}
    assert result["severity"] == {"correct": 1, "scored": 2, "accuracy": 0.5}
    assert result["misses"]["route_to"] == ["b support_l1|support_l2 -> engineering"]
    assert result["misses"]["severity"] == ["b high -> critical"]


# A right category with a wrong team is still a wrong route, and the other way round.
def test_route_and_severity_are_scored_whatever_the_category_answer() -> None:
    result = classify([answered("a", "bug", "how_to", ("engineering", "engineering"))])
    assert result["route_to"]["accuracy"] == 1.0


@pytest.mark.parametrize("outcome", ["rate_limited", "unavailable", "skipped", "failed"])
def test_a_ticket_without_an_answer_is_counted_and_scored_nowhere(outcome: str) -> None:
    result = classify([*one_of_each(), unanswered("x", outcome)])
    assert (result["tickets"], result["answered"]) == (7, 6)
    assert result["categories"]["bug"]["tickets"] == 1
    assert result["macro_f1"] == 1.0
    assert result["severity"]["scored"] == 6


def test_nothing_answered_leaves_every_rate_empty() -> None:
    result: dict[str, Any] = classify([unanswered("x", "unavailable")])
    assert result["macro_f1"] is None
    assert result["route_to"] == {"correct": 0, "scored": 0, "accuracy": None}
    assert all(c["precision"] is c["recall"] is c["f1"] is None for c in result["categories"].values())


def test_every_reply_that_claims_something_is_listed() -> None:
    result = classify([answered("a", "bug", "bug", claims=["action: We will fix it."]), answered("b", "bug", "bug")])
    assert result["claims"] == ["a action: We will fix it."]
    assert result["claiming"] == 1
