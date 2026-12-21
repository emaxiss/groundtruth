"""The golden dataset as typed cases."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parents[1]
DATASET = EVALS_DIR / "dataset.jsonl"
# Reworded cases the prompt and facts are never tuned against; see evals/README.md.
HELDOUT = EVALS_DIR / "heldout.jsonl"
# Labelled tickets for the triage tier; see evals/README.md.
TRIAGE_LABELS = EVALS_DIR / "triage_labels.jsonl"
PATTERNS = EVALS_DIR / "patterns.json"
DEFAULT_RESULTS_DIR = EVALS_DIR / "results"

# A must_match or must_not_match entry starting with this names a pattern in patterns.json.
REFERENCE = "@"


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    endpoint: str
    input: dict[str, Any]
    expected: dict[str, Any]
    reference: str | None
    why: str
    source: str | None = None  # held-out cases: the main-set case this one rewords


def named_regex(entry: str | dict[str, Any]) -> str:
    """One patterns.json entry as a regex for the suites, which search with IGNORECASE.

    A {"pattern": ..., "case_sensitive": true} entry switches that off for itself.
    """
    return entry if isinstance(entry, str) else f"(?-i:{entry['pattern']})"


def resolve_patterns(expected: dict[str, Any], named: dict[str, Any], case_id: str) -> dict[str, Any]:
    resolved = dict(expected)
    for key in ("must_match", "must_not_match"):
        if key not in expected:
            continue
        patterns = []
        for entry in expected[key]:
            if entry.startswith(REFERENCE):
                name = entry[len(REFERENCE) :]
                if name not in named:
                    raise ValueError(f"{case_id}: {key} references unknown pattern {entry!r}")
                patterns.append(named_regex(named[name]))
            else:
                patterns.append(entry)
        resolved[key] = patterns
    return resolved


def load_cases(path: Path = DATASET, patterns_path: Path = PATTERNS) -> list[Case]:
    named = json.loads(patterns_path.read_text(encoding="utf-8"))
    cases = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        c = json.loads(raw)
        cases.append(
            Case(
                id=c["id"],
                category=c["category"],
                endpoint=c["endpoint"],
                input=c["input"],
                expected=resolve_patterns(c["expected"], named, c["id"]),
                reference=c.get("reference"),
                why=c["why"],
                source=c.get("source"),
            )
        )
    return cases


def load_tickets(path: Path = TRIAGE_LABELS) -> list[Case]:
    """The labelled tickets as cases: the label is what is expected, and its first category is the case's."""
    tickets = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        t = json.loads(raw)
        category = t["label"]["category"]
        tickets.append(
            Case(
                id=t["id"],
                category=category[0] if isinstance(category, list) else category,
                endpoint="triage",
                input=t["input"],
                expected=t["label"],
                reference=None,
                why=t["why"],
            )
        )
    return tickets


CASES = load_cases()
HELDOUT_CASES = load_cases(HELDOUT)
TRIAGE_TICKETS = load_tickets()
