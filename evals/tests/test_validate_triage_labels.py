"""The shape rules of triage_labels.jsonl: labels the triage contract allows, few lists, balance, no borrowed text."""

from __future__ import annotations

from typing import Any

import pytest

from tools.validate_dataset import (
    TRIAGE_CATEGORY_MIN,
    TRIAGE_ENUMS,
    TRIAGE_LISTED_MAX,
    TRIAGE_TOTAL,
    copied_text_problems,
    ticket_count_problems,
    ticket_problems,
)


def ticket(**fields: Any) -> dict[str, Any]:
    base = {
        "id": "ticket-001",
        "input": {
            "subject": "Wrong total",
            "body": "The total on my invoice is off by a dollar.",
            "customer_plan": "pro",
        },
        "label": {"category": "billing", "route_to": "billing_team", "severity": "low"},
        "why": "A question about an invoice.",
    }
    return {**base, **fields}


def labelled(**fields: Any) -> dict[str, Any]:
    return ticket(label={**ticket()["label"], **fields})


def test_a_labelled_ticket_passes() -> None:
    assert ticket_problems(ticket(), 1) == []
    assert ticket_problems(labelled(category=["billing", "account"], severity=["low", "medium"]), 1) == []


@pytest.mark.parametrize("field", ["id", "input", "label", "why"])
def test_a_missing_field_is_a_problem(field: str) -> None:
    broken = ticket()
    del broken[field]
    [problem] = ticket_problems(broken, 1)
    assert problem.endswith("fields must be exactly ['id', 'input', 'label', 'why']")


@pytest.mark.parametrize(
    ("broken", "problem"),
    [
        (ticket(id="triage-001"), "id must be 'ticket-' and three digits"),
        (ticket(why=" "), "'why' must be a non-empty string"),
        (ticket(why="one\ntwo"), "'why' must be one line"),
        (ticket(input={"subject": "Hi", "body": "There"}), "triage input must be subject, body, customer_plan"),
        (
            ticket(input={"subject": "Hi", "body": "x" * 2001, "customer_plan": "pro"}),
            "body must be 1..2000 characters",
        ),
        (
            ticket(input={"subject": "Hi", "body": "There", "customer_plan": "gold"}),
            "customer_plan 'gold' not in ['free', 'pro', 'team']",
        ),
        (
            ticket(label={"category": "billing"}),
            "label must be exactly ['category', 'route_to', 'severity']",
        ),
        (labelled(severity="urgent"), "severity label 'urgent' must be one allowed value or a list of two"),
        (
            labelled(route_to=["billing_team"]),
            "route_to label ['billing_team'] must be one allowed value or a list of two",
        ),
        (
            labelled(severity=["low", "low"]),
            "severity label ['low', 'low'] must be one allowed value or a list of two",
        ),
        (
            labelled(severity=["low", "medium", "high"]),
            "severity label ['low', 'medium', 'high'] must be one allowed value or a list of two",
        ),
    ],
)
def test_a_broken_ticket_names_the_problem(broken: dict[str, Any], problem: str) -> None:
    assert ticket_problems(broken, 1) == [f"line 1 ({broken['id']}): {problem}"]


def tickets(listed: int = 0) -> list[dict[str, Any]]:
    categories = sorted(TRIAGE_ENUMS["category"])
    return [
        labelled(category=categories[i % 6], severity=["low", "medium"] if i < listed else "low")
        for i in range(TRIAGE_TOTAL)
    ]


def test_the_total_is_pinned_and_a_quarter_may_carry_a_list() -> None:
    assert ticket_count_problems(tickets(listed=TRIAGE_LISTED_MAX)) == []
    assert ticket_count_problems(tickets()[6:]) == [
        f"expected {TRIAGE_TOTAL} labelled tickets, found {TRIAGE_TOTAL - 6}",
        *[
            f"labelled category '{c}' has {TRIAGE_CATEGORY_MIN - 1} tickets, at least {TRIAGE_CATEGORY_MIN} expected"
            for c in sorted(TRIAGE_ENUMS["category"])
        ],
    ]


def test_too_many_lists_is_a_problem() -> None:
    assert ticket_count_problems(tickets(listed=TRIAGE_LISTED_MAX + 1)) == [
        f"{TRIAGE_LISTED_MAX + 1} labelled tickets carry a list, at most {TRIAGE_LISTED_MAX} expected"
    ]


# The first value is the one the metrics count the ticket under.
def test_a_ticket_with_two_categories_counts_under_the_first() -> None:
    rows = tickets()
    rows[0]["label"]["category"] = [rows[0]["label"]["category"], "bug"]
    assert ticket_count_problems(rows) == []


def test_text_taken_from_another_file_is_a_problem() -> None:
    other = {"dataset.jsonl": "Hello. The total, on my INVOICE is off again."}
    assert copied_text_problems([ticket()], other) == [
        "ticket-001: 'the total on my invoice is' also appears in dataset.jsonl"
    ]


def test_five_words_in_common_is_not_copying() -> None:
    assert copied_text_problems([ticket()], {"dataset.jsonl": "the total on my invoice was fine"}) == []


def test_two_tickets_with_the_same_text_are_a_problem() -> None:
    [problem] = copied_text_problems([ticket(), ticket(id="ticket-002")], {})
    assert problem == "ticket-002: 'the total on my invoice is' also appears in ticket-001"
