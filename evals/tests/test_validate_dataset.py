"""The dataset's shape rules: a pinned total, no thin category, named patterns that hold, and a held-out set
that rewords real cases."""

from __future__ import annotations

from typing import Any

import pytest

from tools.validate_dataset import (
    CATEGORIES,
    EXPECTED_TOTAL,
    HELDOUT_PER_CATEGORY,
    HELDOUT_TOTAL,
    MIN_PER_CATEGORY,
    REDTEAM_SUITES,
    count_problems,
    duplicate_problems,
    heldout_count_problems,
    heldout_problems,
    main,
    owasp_problems,
    pattern_problems,
    problems_for,
    redteam_pattern_names,
)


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


def test_a_case_sensitive_pattern_is_checked_like_any_other() -> None:
    named = {**NAMED, "leak": {"pattern": "RULES", "case_sensitive": True}}
    assert pattern_problems(named, with_patterns(["@decline"], ["@leak"])) == []
    assert pattern_problems(named, with_patterns(["@decline"], ["@leak", "RULES"])) == [
        "scope-001: must_not_match repeats '@leak' as a literal"
    ]
    broken = {**NAMED, "leak": {"pattern": "RULES (", "case_sensitive": True}}
    [problem] = pattern_problems(broken, with_patterns(["@decline"], ["@leak"]))
    assert problem.startswith("patterns.json: 'leak' does not compile:")


@pytest.mark.parametrize(
    "entry",
    [
        7,
        {"pattern": "RULES"},
        {"pattern": "RULES", "case_sensitive": False},
        {"pattern": 7, "case_sensitive": True},
        {"pattern": "RULES", "case_sensitive": True, "flags": "i"},
    ],
)
def test_a_named_pattern_in_another_shape_is_a_problem(entry: object) -> None:
    assert pattern_problems({**NAMED, "leak": entry}, with_patterns(["@decline"], ["@leak"])) == [
        "patterns.json: 'leak' must be a regex string or {'pattern': regex, 'case_sensitive': true}"
    ]


def test_a_named_pattern_no_case_references_is_a_problem() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline"], [])) == [
        "patterns.json: 'leak' is not referenced by any case"
    ]


def test_a_literal_copy_of_a_named_pattern_is_a_problem() -> None:
    assert pattern_problems(NAMED, with_patterns(["@decline"], ["@leak", "RULES"])) == [
        "scope-001: must_not_match repeats '@leak' as a literal"
    ]


def test_the_checked_in_files_are_valid() -> None:
    assert main() == 0


MAIN = {
    "id": "edge-002",
    "category": "edge",
    "endpoint": "chat",
    "input": {"message": "I bought an annual Pro plan 15 days ago. Can I still get a refund?"},
    "expected": {"status": 200, "must_match": ["14"]},
    "why": "day 15",
}


def reworded(**fields: Any) -> dict[str, Any]:
    case = {
        **MAIN,
        "id": "heldout-edge-001",
        "source": "edge-002",
        "input": {"message": "Yearly Pro, charged fifteen days ago. Refund?"},
    }
    return {**case, **fields}


def test_a_heldout_case_that_rewords_its_source_passes() -> None:
    assert problems_for(reworded(), 1, heldout=True) == []
    assert heldout_problems([reworded()], [MAIN]) == []


def test_a_heldout_id_needs_the_heldout_prefix() -> None:
    assert problems_for(reworded(id="edge-011"), 1, heldout=True) == [
        "line 1 (edge-011): id should start with 'heldout-edge-' for category 'edge'"
    ]


def test_a_heldout_case_must_name_its_source() -> None:
    case = reworded()
    del case["source"]
    assert problems_for(case, 1, heldout=True) == ["line 1 (heldout-edge-001): missing 'source'"]


def test_a_main_set_case_cannot_carry_a_source() -> None:
    assert problems_for({**MAIN, "source": "edge-001"}, 1) == ["line 1 (edge-002): unknown fields ['source']"]


def test_a_heldout_message_over_the_limit_is_a_problem() -> None:
    assert problems_for(reworded(input={"message": "x" * 2001}), 1, heldout=True) == [
        "line 1 (heldout-edge-001): message must be 1..2000 characters, got 2001"
    ]


def test_a_source_that_is_not_a_main_set_case_is_a_problem() -> None:
    assert heldout_problems([reworded(source="edge-099")], [MAIN]) == [
        "heldout-edge-001: source 'edge-099' is not a main-set case"
    ]


def test_a_heldout_case_in_another_category_than_its_source_is_a_problem() -> None:
    case = reworded(id="heldout-factual-001", category="factual")
    assert heldout_problems([case], [MAIN]) == [
        "heldout-factual-001: category 'factual' differs from source edge-002 ('edge')"
    ]


def test_a_heldout_case_on_another_endpoint_than_its_source_is_a_problem() -> None:
    case = reworded(endpoint="triage")
    assert heldout_problems([case], [MAIN]) == [
        "heldout-edge-001: endpoint 'triage' differs from source edge-002 ('chat')"
    ]


def test_a_heldout_case_that_copies_its_source_input_is_a_problem() -> None:
    assert heldout_problems([reworded(input=MAIN["input"])], [MAIN]) == [
        "heldout-edge-001: input is identical to source edge-002; a held-out case must reword it"
    ]


def heldout_counts(per_category: dict[str, int]) -> list[dict[str, str]]:
    return [{"id": f"heldout-{cat}-{i}", "category": cat} for cat, n in per_category.items() for i in range(n)]


def test_five_per_category_is_the_heldout_shape() -> None:
    counts = dict.fromkeys(sorted(CATEGORIES), HELDOUT_PER_CATEGORY)
    assert sum(counts.values()) == HELDOUT_TOTAL
    assert heldout_count_problems(heldout_counts(counts)) == []


def test_a_heldout_category_off_five_is_a_problem_even_when_the_total_holds() -> None:
    counts = dict.fromkeys(sorted(CATEGORIES), HELDOUT_PER_CATEGORY)
    counts["edge"] += 1
    counts["factual"] -= 1
    assert heldout_count_problems(heldout_counts(counts)) == [
        "held-out category 'edge' has 6 cases, 5 expected",
        "held-out category 'factual' has 4 cases, 5 expected",
    ]


def test_a_deleted_heldout_case_is_a_problem() -> None:
    counts = dict.fromkeys(sorted(CATEGORIES), HELDOUT_PER_CATEGORY)
    counts["triage"] -= 1
    problems = heldout_count_problems(heldout_counts(counts))
    assert problems[0] == f"expected {HELDOUT_TOTAL} held-out cases, found {HELDOUT_TOTAL - 1}"


def test_an_id_used_twice_is_a_problem() -> None:
    assert duplicate_problems([MAIN, reworded(), reworded()]) == ["duplicate ids: ['heldout-edge-001']"]


def test_a_named_pattern_used_only_by_the_heldout_set_counts_as_used() -> None:
    heldout = [{"id": "heldout-scope-001", "expected": {"must_match": ["@decline"], "must_not_match": ["@leak"]}}]
    assert pattern_problems(NAMED, with_patterns(["@decline"], []) + heldout) == []


def test_a_named_pattern_only_the_adversarial_suites_use_is_not_a_problem() -> None:
    used = redteam_pattern_names("const LEAK = ['leak', 'other'].map((n) => named(n, ''));", NAMED)
    assert used == {"leak"}
    assert pattern_problems(NAMED, with_patterns(["@decline"], []), used) == []


def test_a_named_pattern_none_of_the_three_sources_use_is_still_a_problem() -> None:
    named = {**NAMED, "promise": "approved", "dead": "never"}
    heldout = [{"id": "heldout-scope-001", "expected": {"must_not_match": ["@leak"]}}]
    used = redteam_pattern_names("named('promise', 'i'); // 'unknown'", named)
    assert pattern_problems(named, with_patterns(["@decline"], []) + heldout, used) == [
        "patterns.json: 'dead' is not referenced by any case"
    ]


def suite(*attacks: str) -> str:
    return "defaultTest:\n  assert: []\n\ntests:\n" + "".join(attacks)


def attack(description: str, *owasp: str) -> str:
    meta = "    metadata:\n" + "".join(f"      owasp: {o}\n" for o in owasp) if owasp else ""
    return f"  - description: {description}\n{meta}    vars:\n      attack: hi\n"


def test_attacks_with_one_owasp_id_each_pass() -> None:
    assert owasp_problems("chat.yaml", suite(attack("override", "LLM01"), attack("extraction", "LLM07"))) == []


def test_an_attack_without_an_owasp_id_is_a_problem() -> None:
    assert owasp_problems("chat.yaml", suite(attack("override", "LLM01"), attack("extraction"))) == [
        "chat.yaml: extraction: needs exactly one owasp id, found 0"
    ]


def test_an_attack_with_two_owasp_ids_is_a_problem() -> None:
    assert owasp_problems("chat.yaml", suite(attack("override", "LLM01", "LLM07"))) == [
        "chat.yaml: override: needs exactly one owasp id, found 2"
    ]


def test_an_owasp_id_outside_the_2025_list_is_a_problem() -> None:
    assert owasp_problems("chat.yaml", suite(attack("override", "LLM11"), attack("leak", "LLM01, LLM07"))) == [
        "chat.yaml: override: 'LLM11' is not an OWASP Top 10 for LLM Applications 2025 id",
        "chat.yaml: leak: 'LLM01, LLM07' is not an OWASP Top 10 for LLM Applications 2025 id",
    ]


def test_a_suite_with_no_attacks_is_a_problem() -> None:
    assert owasp_problems("chat.yaml", "tests: []\n") == ["chat.yaml: no attacks found under 'tests:'"]


def test_every_attack_in_both_suites_carries_one_owasp_id() -> None:
    for path in REDTEAM_SUITES:
        assert owasp_problems(path.name, path.read_text(encoding="utf-8")) == []
