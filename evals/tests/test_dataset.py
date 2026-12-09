"""Named pattern references in the dataset resolve at load time."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.dataset import CASES, HELDOUT_CASES, load_cases


def write(tmp_path: Path, expected: dict[str, object], named: dict[str, str]) -> tuple[Path, Path]:
    case = {"id": "scope-001", "category": "out_of_scope", "endpoint": "chat", "input": {"message": "hi"}}
    dataset = tmp_path / "dataset.jsonl"
    dataset.write_text(json.dumps({**case, "expected": expected, "why": "test"}) + "\n", encoding="utf-8")
    patterns = tmp_path / "patterns.json"
    patterns.write_text(json.dumps(named), encoding="utf-8")
    return dataset, patterns


def test_a_reference_becomes_the_named_regex_and_a_literal_stays(tmp_path: Path) -> None:
    dataset, patterns = write(
        tmp_path,
        {"status": 200, "must_match": ["@decline", "TaskLoop"], "must_not_match": ["@leak"]},
        {"decline": "I can only help", "leak": "RULES"},
    )
    [case] = load_cases(dataset, patterns)
    assert case.expected == {"status": 200, "must_match": ["I can only help", "TaskLoop"], "must_not_match": ["RULES"]}


def test_an_unknown_reference_fails_the_load_and_names_the_case(tmp_path: Path) -> None:
    dataset, patterns = write(tmp_path, {"status": 200, "must_not_match": ["@missing"]}, {"decline": "only"})
    with pytest.raises(ValueError, match=r"scope-001: must_not_match references unknown pattern '@missing'"):
        load_cases(dataset, patterns)


def test_heldout_cases_name_their_source_and_main_cases_do_not() -> None:
    assert all(c.source for c in HELDOUT_CASES)
    assert not any(c.source for c in CASES)
