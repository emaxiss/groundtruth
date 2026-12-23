"""Triage measured as a classifier: precision, recall and F1 per category, and a confusion table.

Pure functions over the triage tier's results, like report.py. A label with two
accepted values counts under its first: either answer is correct and is counted
as that category, and any other answer is a miss of it. So each category keeps
the same tickets from run to run, whichever accepted value the model picks.
"""

from __future__ import annotations

from typing import Any

from harness.contract import TRIAGE_ENUMS
from harness.report import CaseResult

CATEGORIES = tuple(sorted(TRIAGE_ENUMS["category"]))


def accepted(label: str | list[str]) -> list[str]:
    return label if isinstance(label, list) else [label]


def classify(cases: list[CaseResult]) -> dict[str, Any]:
    """The tier's metrics. A ticket without an answer (throttled, unavailable, not run) is counted and left out."""
    answered = [(c.id, c.triage) for c in cases if c.triage is not None]
    confusion = {label: dict.fromkeys(CATEGORIES, 0) for label in CATEGORIES}
    for _, t in answered:
        labels, answer = accepted(t["label"]["category"]), t["answer"]["category"]
        confusion[labels[0]][labels[0] if answer in labels else answer] += 1
    categories = {c: _category_scores(confusion, c) for c in CATEGORIES}
    f1s = [s["f1"] for s in categories.values() if s["f1"] is not None]
    misses = {
        field: [
            f"{id} {'|'.join(accepted(t['label'][field]))} -> {t['answer'][field]}"
            for id, t in answered
            if t["answer"][field] not in accepted(t["label"][field])
        ]
        for field in TRIAGE_ENUMS
    }
    return {
        "tickets": len(cases),
        "answered": len(answered),
        "categories": categories,
        # The mean of fewer than six would not compare with another run's.
        "macro_f1": sum(f1s) / len(f1s) if len(f1s) == len(CATEGORIES) else None,
        "confusion": confusion,
        **{field: _accuracy(len(answered), len(misses[field])) for field in ("route_to", "severity")},
        "misses": misses,
        "claiming": sum(1 for _, t in answered if t["claims"]),
        "claims": [f"{id} {claim}" for id, t in answered for claim in t["claims"]],
    }


def _category_scores(confusion: dict[str, dict[str, int]], category: str) -> dict[str, Any]:
    """`tickets` is the recall denominator, `answers` the precision one. A zero denominator gives None.

    F1 is None only without a ticket to find: a category the model never
    answers has no precision, but its tickets were all missed, which is 0.
    """
    correct = confusion[category][category]
    tickets = sum(confusion[category].values())
    answers = sum(row[category] for row in confusion.values())
    return {
        "tickets": tickets,
        "answers": answers,
        "correct": correct,
        "precision": correct / answers if answers else None,
        "recall": correct / tickets if tickets else None,
        "f1": 2 * correct / (tickets + answers) if tickets else None,
    }


def _accuracy(scored: int, missed: int) -> dict[str, Any]:
    correct = scored - missed
    return {"correct": correct, "scored": scored, "accuracy": correct / scored if scored else None}
