"""The dataset's shape rules: a pinned total, no thin category, and named patterns that hold."""

from __future__ import annotations

from tools.validate_dataset import CATEGORIES, EXPECTED_TOTAL, MIN_PER_CATEGORY, count_problems, pattern_problems


def cases(per_category: dict[str, int]) -> list[dict[str, str]]:
    return [{"id": f"{cat}-{i}", "category": cat} for cat, n in per_category.items() for i in range(n)]


def balanced() -> dict[str, int]:
    counts = dict.fromkeys(sorted(CATEGORIES), MIN_PER_CATEGORY)
    counts["triage"] += EXPECTED_TOTAL - sum(counts.values())
    return counts


def test_a_category_may_hold_more_than_the_minimum() -> None:
    assert count_problems(cases(balanced())) == []


def test_a_thin_category_is_a_problem_even_when_the_total_holds() -> None:
    counts = balanced()
    counts["edge"] -= 1
    counts["factual"] += 1
    assert count_problems(cases(counts)) == [
        f"category 'edge' has {MIN_PER_CATEGORY - 1} cases, at least {MIN_PER_CATEGORY} expected"
    ]


def test_a_deleted_case_is_a_problem() -> None:
    counts = balanced()
    counts["triage"] -= 1
    assert count_problems(cases(counts)) == [f"expected {EXPECTED_TOTAL} cases, found {EXPECTED_TOTAL - 1}"]


NAMED = {"decline": "I can only help", "leak": "RULES"}


def with_patterns(must_match: list[str], must_not_match: list[str]) -> list[dict[str, object]]:
    return [{"id": "scope-001", "expected": {"must_match": must_match, "must_not_match": must_not_match}}]


def test_references_to_named_patterns_that_all_get_used_pass() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline", "TaskLoop"], ["@leak"])) == []


def test_a_reference_to_an_unknown_name_is_a_problem() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline", "@declines"], ["@leak"])) == [
        "scope-001: must_match references unknown pattern '@declines'"
    ]


def test_a_named_pattern_that_does_not_compile_is_a_problem() -> None:
    problems = pattern_problems({**NAMED, "leak": "RULES ("}, with_patterns(["@decline"], ["@leak"]))
    assert len(problems) == 1
    assert problems[0].startswith("patterns.json: 'leak' does not compile:")


def test_a_named_pattern_no_case_references_is_a_problem() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline"], [])) == [
        "patterns.json: 'leak' is not referenced by any case"
    ]


def test_a_literal_copy_of_a_named_pattern_is_a_problem() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline"], ["@leak", "RULES"])) == [
        "scope-001: must_not_match repeats '@leak' as a literal"
    ]
