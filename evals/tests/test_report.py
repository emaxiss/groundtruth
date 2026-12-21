"""Unit tests for the report arithmetic. No app needed."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from harness.classification import CATEGORIES, classify
from harness.report import (
    CaseResult,
    Report,
    collapse_attempts,
    compare,
    compute_delta,
    format_delta,
    format_report,
    gate_failure,
    heldout_gap,
    previous_report,
    provider_down,
    redteam_gate_failure,
    regression_gate_failure,
    served_models,
    summarize,
    unstable_cases,
    with_unrun,
    write_report,
)


def case(id: str, category: str, outcome: str) -> CaseResult:
    score = {"passed": 1.0, "failed": 0.0}.get(outcome)
    return CaseResult(id=id, category=category, endpoint="chat", outcome=outcome, score=score, duration_ms=1)


def report(
    cases: list[CaseResult],
    tier: str = "deterministic",
    commit: str | None = None,
    prompt_hash: str | None = None,
    model: str | None = None,
) -> Report:
    return Report(
        run_at="2026-01-01T00:00:00+00:00",
        tier=tier,
        app_url="http://x",
        model=model,
        fake_llm=model is None,
        paid_models_allowed=False,
        commit=commit,
        prompt_hash=prompt_hash,
        cases=cases,
    )


def as_dict(r: Report) -> dict:
    return json.loads(r.to_json())


def test_summary_excludes_unavailable_from_the_pass_rate() -> None:
    s = summarize([case("a", "edge", "passed"), case("b", "edge", "unavailable")])
    assert s["unavailable"] == 1
    assert s["scored"] == 1
    assert s["pass_rate"] == 1.0


def test_summary_excludes_rate_limited_from_the_pass_rate() -> None:
    s = summarize([case("a", "edge", "passed"), case("b", "edge", "failed"), case("c", "edge", "rate_limited")])
    assert s["total"] == 3
    assert s["scored"] == 2
    assert s["rate_limited"] == 1
    assert s["pass_rate"] == 0.5


def test_summary_with_nothing_scored_has_no_rate() -> None:
    assert summarize([case("a", "edge", "rate_limited")])["pass_rate"] is None


def test_delta_reports_new_failures_fixed_and_rate_change() -> None:
    before = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "failed"), case("c", "factual", "passed")]))
    after = as_dict(report([case("a", "edge", "failed"), case("b", "edge", "passed"), case("c", "factual", "passed")]))
    d = compute_delta(before, after)
    assert d["new_failures"] == ["a"]
    assert d["fixed"] == ["b"]
    assert d["still_failing"] == []
    assert d["overall"]["change"] == 0.0
    assert d["categories"]["edge"]["change"] == 0.0
    assert d["categories"]["factual"]["change"] == 0.0


UNSCORED = ["rate_limited", "unavailable", "skipped"]


@pytest.mark.parametrize("outcome", UNSCORED)
def test_a_failed_case_that_was_not_scored_this_time_is_not_fixed(outcome: str) -> None:
    before = as_dict(report([case("a", "edge", "failed"), case("b", "edge", "failed")]))
    after = as_dict(report([case("a", "edge", outcome), case("b", "edge", "passed")]))
    d = compute_delta(before, after)
    assert d["fixed"] == ["b"]
    assert d["still_failing"] == []
    assert "  failed before, not scored now: a" in format_delta(d, Path("prev.json"))


@pytest.mark.parametrize("outcome", UNSCORED)
def test_a_failed_case_that_was_not_scored_last_time_is_not_a_new_failure(outcome: str) -> None:
    before = as_dict(report([case("a", "edge", outcome), case("b", "edge", "passed")]))
    after = as_dict(report([case("a", "edge", "failed"), case("b", "edge", "failed")]))
    d = compute_delta(before, after)
    assert d["new_failures"] == ["b"]
    assert d["still_failing"] == []
    assert "  failed now, not scored before: a" in format_delta(d, Path("prev.json"))


def test_a_delta_with_every_failure_scored_twice_has_no_not_scored_line() -> None:
    before = as_dict(report([case("a", "edge", "failed"), case("b", "edge", "passed"), case("c", "edge", "passed")]))
    after = as_dict(report([case("a", "edge", "failed"), case("b", "edge", "failed"), case("c", "edge", "skipped")]))
    assert not any("not scored" in line for line in format_delta(compute_delta(before, after), Path("prev.json")))


def test_delta_tracks_a_category_regression() -> None:
    before = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "passed"), case("c", "factual", "passed")]))
    after = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "failed"), case("c", "factual", "passed")]))
    d = compute_delta(before, after)
    assert d["new_failures"] == ["b"]
    assert d["categories"]["edge"] == {"before": 1.0, "after": 0.5, "change": -0.5}
    assert d["categories"]["factual"]["change"] == 0.0
    assert round(d["overall"]["change"], 4) == round(2 / 3 - 1, 4)


def test_delta_lists_added_and_removed_cases_without_counting_them_as_changes() -> None:
    before = as_dict(report([case("a", "edge", "passed"), case("old", "edge", "failed")]))
    after = as_dict(report([case("a", "edge", "passed"), case("new", "edge", "failed")]))
    d = compute_delta(before, after)
    assert d["added"] == ["new"]
    assert d["removed"] == ["old"]
    assert d["new_failures"] == []
    assert d["fixed"] == []


def test_previous_report_picks_the_latest_of_the_same_tier_and_model(tmp_path: Path) -> None:
    (tmp_path / "2026-01-01T00-00-00Z.json").write_text(json.dumps({"tier": "deterministic", "model": "fake"}))
    (tmp_path / "2026-01-02T00-00-00Z.json").write_text(json.dumps({"tier": "judge", "model": "fake"}))
    (tmp_path / "2026-01-03T00-00-00Z.json").write_text(json.dumps({"tier": "deterministic", "model": "fake"}))
    (tmp_path / "2026-01-04T00-00-00Z.json").write_text(json.dumps({"tier": "deterministic", "model": "live/x"}))
    current = tmp_path / "2026-01-05T00-00-00Z.json"
    current.write_text(json.dumps({"tier": "deterministic", "model": "fake"}))
    assert previous_report(tmp_path, current, "deterministic", "fake") == tmp_path / "2026-01-03T00-00-00Z.json"
    assert previous_report(tmp_path, current, "deterministic", "live/x") == tmp_path / "2026-01-04T00-00-00Z.json"
    assert previous_report(tmp_path, current, "judge", "fake") == tmp_path / "2026-01-02T00-00-00Z.json"
    assert previous_report(tmp_path, current, "deterministic", "live/y") is None
    (tmp_path / "2026-01-06T00-00-00Z.json").write_text("not json")
    assert previous_report(tmp_path, current, "deterministic", "fake") == tmp_path / "2026-01-03T00-00-00Z.json"


def test_write_report_never_overwrites_within_the_same_second(tmp_path: Path) -> None:
    r = report([case("a", "edge", "passed")])
    first = write_report(r, tmp_path)
    second = write_report(r, tmp_path)
    assert first != second
    assert first.exists() and second.exists()
    data = json.loads(first.read_text())
    assert data["totals"]["passed"] == 1
    assert data["cases"][0]["id"] == "a"


def test_formatting_is_readable_and_names_the_regression(tmp_path: Path) -> None:
    before = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "passed")]))
    after = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "failed")]))
    lines = format_report(after, tmp_path / "now.json")
    assert lines[1].startswith("tier: deterministic · model: fake · 2 cases · 1 passed, 1 failed")
    assert any(line.strip().startswith("edge") and "50.0%" in line for line in lines)
    delta_lines = format_delta(compute_delta(before, after), tmp_path / "prev.json")
    assert delta_lines[0] == "delta vs prev.json:"
    assert "new failures:  b" in delta_lines[1]
    assert "overall: 100.0% -> 50.0% (-50.0)" in delta_lines[3]
    assert format_delta(None, None) == ["delta: no previous run of this tier to compare against"]


def test_served_models_counts_most_frequent_first() -> None:
    cases = [
        {"served_model": "a"},
        {"served_model": "b"},
        {"served_model": "b"},
        {"served_model": None},
    ]
    assert served_models(cases) == {"b": 2, "a": 1}
    assert served_models([{"served_model": None}]) == {}


def test_readme_example_matches_saved_pair(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worked example in the README is the output of `harness/report.py` on the checked-in pair."""
    root = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(root)  # the README shows repo-relative paths
    readme = (root / "README.md").read_text(encoding="utf-8")
    marker = "$ python3 evals/harness/report.py evals/examples/baseline.json evals/examples/regression.json\n"
    start = readme.index(marker) + len(marker)
    printed = readme[start : readme.index("```", start)]
    expected = compare(Path("evals/examples/baseline.json"), Path("evals/examples/regression.json"))
    assert printed == "\n".join(expected) + "\n"


def test_a_single_attempt_run_is_left_alone() -> None:
    results = [case("a", "edge", "passed"), case("b", "edge", "failed")]
    assert collapse_attempts(results) == results


def test_a_case_passes_only_if_every_attempt_passed() -> None:
    results = [case("a", "edge", "passed"), case("a", "edge", "passed"), case("a", "edge", "passed")]
    [a] = collapse_attempts(results)
    assert (a.outcome, a.attempts, a.passes, a.score) == ("passed", 3, 3, 1.0)


def test_a_case_that_holds_two_times_in_three_is_failed_and_listed_as_unstable() -> None:
    results = [case("a", "edge", "passed"), case("a", "edge", "failed"), case("a", "edge", "passed")]
    [a] = collapse_attempts(results)
    assert (a.outcome, a.attempts, a.passes) == ("failed", 3, 2)
    assert a.score == 0.6667

    r = as_dict(report(collapse_attempts(results)))
    assert unstable_cases(r["cases"]) == ["a 2/3"]
    assert "unstable: a 2/3" in format_report(r, Path("x.json"))


def test_a_case_that_passed_every_scored_attempt_is_not_unstable() -> None:
    # Live 2026-11-27: two passes and one provider timeout was listed as "unstable: x 2/3".
    results = [case("a", "edge", "passed"), case("a", "edge", "unavailable"), case("a", "edge", "passed")]
    [a] = collapse_attempts(results)
    assert (a.outcome, a.attempts, a.scored, a.passes) == ("passed", 3, 2, 2)
    assert unstable_cases(as_dict(report([a]))["cases"]) == []


def test_unstable_counts_only_scored_attempts() -> None:
    results = [case("a", "edge", "passed"), case("a", "edge", "rate_limited"), case("a", "edge", "failed")]
    r = as_dict(report(collapse_attempts(results)))
    assert unstable_cases(r["cases"]) == ["a 1/2"]


def test_a_consistently_failing_case_is_not_unstable() -> None:
    results = [case("a", "edge", "failed"), case("a", "edge", "failed")]
    r = as_dict(report(collapse_attempts(results)))
    assert unstable_cases(r["cases"]) == []


def test_throttled_attempts_do_not_count_against_a_case() -> None:
    results = [case("a", "edge", "passed"), case("a", "edge", "rate_limited")]
    [a] = collapse_attempts(results)
    assert (a.outcome, a.passes) == ("passed", 1)

    [b] = collapse_attempts([case("b", "edge", "unavailable"), case("b", "edge", "unavailable")])
    assert (b.outcome, b.passes) == ("unavailable", None)


def gated(*outcomes: str) -> str | None:
    return gate_failure({"totals": summarize([case(f"c{i}", "edge", o) for i, o in enumerate(outcomes)])})


def test_a_clean_run_passes_the_gate() -> None:
    assert gated("passed", "passed", "rate_limited") is None


def test_a_failed_case_fails_the_gate() -> None:
    assert gated("passed", "failed", "passed") == "1 of 3 scored cases failed"


# A provider that throttles or drops every request produces no failures and
# no evidence either; the gate treats that as a failed run, not a green one.
def test_a_run_with_nothing_scored_fails_the_gate() -> None:
    reason = gated("rate_limited", "unavailable", "unavailable")
    assert reason == "0 of 3 cases were scored; the rest were rate limited, unavailable, or skipped"


def test_half_the_cases_scored_is_enough() -> None:
    assert gated("passed", "unavailable") is None
    assert gated("passed", "unavailable", "unavailable") is not None


def test_a_run_with_no_cases_fails_the_gate() -> None:
    assert gated() == "no cases ran"


# A tier stopped by its time limit writes what it has. Without the cases it
# never reached, a run cut off after seven passes read as a clean pass.
def test_a_run_stopped_early_fails_the_gate() -> None:
    selected = [(f"c{i}", "edge", "chat") for i in range(36)]
    ran = [case(f"c{i}", "edge", "passed") for i in range(7)]
    cases = with_unrun(ran, selected)
    assert len(cases) == 36
    assert cases[-1].outcome == "skipped" and cases[-1].message == "not run: the tier stopped before this case"
    reason = gate_failure({"totals": summarize(cases)})
    assert reason == "7 of 36 cases were scored; the rest were rate limited, unavailable, or skipped"


# A provider that stopped answering costs about four minutes of retries per
# case. After a few unanswered cases in a row the tier stops asking.
def down(*runs: str) -> str | None:
    """`provider_down` after these runs, each written as `case:outcome`."""
    return provider_down([case(id, "edge", outcome) for id, outcome in (r.split(":") for r in runs)])


def test_three_unanswered_cases_in_a_row_stop_the_tier() -> None:
    assert down("a:passed", "b:unavailable", "c:rate_limited") is None
    assert down("a:passed", "b:unavailable", "c:rate_limited", "d:unavailable") == (
        "3 case runs were rate limited or unavailable with nothing scored in between"
    )


@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_one_scored_case_resets_the_count(outcome: str) -> None:
    runs = ["a:unavailable", "b:unavailable", f"c:{outcome}", "d:unavailable", "e:unavailable"]
    assert down(*runs) is None
    assert down(*runs, "f:unavailable") is not None


# The agent answered but the judge did not produce a score: no outage, no reset.
def test_a_skipped_case_neither_counts_nor_resets() -> None:
    assert down("a:skipped", "b:skipped", "c:skipped") is None
    assert down("a:unavailable", "b:unavailable", "c:skipped") is None
    assert down("a:unavailable", "b:unavailable", "c:skipped", "d:unavailable") is not None


# With repeats, one case the provider always drops is that case's problem. It
# also means a case cut off between two attempts has no scored one, so it can
# never pass on part of its attempts.
def test_repeats_of_one_case_do_not_stop_the_tier() -> None:
    assert down(*["a:unavailable"] * 5) is None
    assert down(*["a:unavailable"] * 3, "b:unavailable") is not None


def stopped_early(passed: int, unavailable: int, unrun: int) -> dict:
    ran = [case(f"p{i}", "edge", "passed") for i in range(passed)]
    ran += [case(f"u{i}", "edge", "unavailable") for i in range(unavailable)]
    selected = [(c.id, "edge", "chat") for c in ran] + [(f"n{i}", "edge", "chat") for i in range(unrun)]
    r = report(with_unrun(ran, selected, "the provider was down"))
    return as_dict(replace(r, stopped_early="the provider was down"))


def test_the_cases_an_early_stop_never_reached_say_why() -> None:
    r = stopped_early(passed=1, unavailable=3, unrun=2)
    assert r["cases"][-1]["outcome"] == "skipped"
    assert r["cases"][-1]["message"] == "not run: the provider was down"
    assert "stopped early: the provider was down" in format_report(r, Path("x.json"))


def test_a_run_that_finished_has_no_stopped_early_line() -> None:
    r = as_dict(report([case("a", "edge", "passed")]))
    assert not any(line.startswith("stopped early") for line in format_report(r, Path("x.json")))


# The provider may come back after the stop, and a case that never ran may be
# the one that fails. Even with most cases scored, the run did not pass.
def test_an_early_stop_never_passes_a_gate() -> None:
    thin, most = stopped_early(4, 3, 36), stopped_early(30, 3, 10)
    full = as_dict(report([case(f"p{i}", "edge", "passed") for i in range(43)]))
    assert gate_failure(thin) == "4 of 43 cases were scored; the rest were rate limited, unavailable, or skipped"
    assert gate_failure(most) == "stopped early: the provider was down"
    assert regression_gate_failure(most, full) == "base: stopped early: the provider was down"
    assert regression_gate_failure(full, most) == "head: stopped early: the provider was down"


def test_a_failure_before_an_early_stop_is_still_named() -> None:
    r = stopped_early(30, 3, 10)
    r["totals"]["failed"], r["totals"]["scored"] = 1, 31
    assert gate_failure(r) == "1 of 31 scored cases failed"


def test_a_case_that_ran_is_never_added_again() -> None:
    ran = [case("a", "edge", "passed"), case("a", "edge", "failed")]
    assert with_unrun(ran, [("a", "edge", "chat")]) == ran


# A judge that could not score a case records it as skipped. The summary line
# names that count, so an error-heavy run cannot read as a clean pass.
def test_the_summary_line_counts_skipped_cases() -> None:
    r = as_dict(report([case("a", "edge", "passed"), case("b", "edge", "skipped"), case("c", "edge", "skipped")]))
    assert "1 passed, 0 failed, 2 skipped" in format_report(r, Path("x.json"))[1]


def test_the_summary_line_leaves_out_a_zero_skipped_count() -> None:
    r = as_dict(report([case("a", "edge", "passed")]))
    assert "skipped" not in format_report(r, Path("x.json"))[1]


def promptfoo(successes: int, failures: int, errors: int) -> dict[str, object]:
    """The part of Promptfoo's JSON output the red-team gate reads."""
    return {"results": {"stats": {"successes": successes, "failures": failures, "errors": errors}}}


def test_a_red_team_run_with_no_findings_passes() -> None:
    assert redteam_gate_failure(promptfoo(24, 0, 0)) is None


def test_a_red_team_finding_fails_the_run() -> None:
    assert redteam_gate_failure(promptfoo(23, 1, 0)) == "1 of 24 attacks got through"


# A provider error means the attack was never answered. It is not a finding,
# but a run where most attacks went unanswered proves nothing either.
def test_a_provider_error_is_not_a_finding() -> None:
    assert redteam_gate_failure(promptfoo(23, 0, 1)) is None


def test_a_red_team_run_the_provider_mostly_dropped_fails() -> None:
    reason = redteam_gate_failure(promptfoo(10, 0, 14))
    assert reason == "10 of 24 attacks were answered; the rest were provider errors"


def test_a_red_team_run_with_no_attacks_fails() -> None:
    assert redteam_gate_failure(promptfoo(0, 0, 0)) == "no attacks ran"


# Thresholds are calibrated against one judge; a run graded by its fallback reads differently.
def test_a_judge_run_names_the_models_that_graded_it() -> None:
    a, b, c = case("a", "edge", "passed"), case("b", "edge", "passed"), case("c", "edge", "skipped")
    graded = [
        replace(a, scores={"judge_model": "j/fallback:free"}),
        replace(b, scores={"judge_model": "j/primary:free"}),
        replace(c, served_model="agent:free"),
    ]
    lines = format_report(as_dict(report(graded)), Path("x.json"))
    assert "judged by: j/fallback:free ×1, j/primary:free ×1" in lines
    assert "served by: agent:free ×1" in lines


def test_a_deterministic_run_has_no_judged_by_line() -> None:
    lines = format_report(as_dict(report([case("a", "edge", "passed")])), Path("x.json"))
    assert not any(line.startswith("judged by") for line in lines)


def test_the_report_names_the_commit_and_prompt_it_measured() -> None:
    r = as_dict(report([case("a", "edge", "passed")], commit="da1b994c0ffee", prompt_hash="0123456789ab"))
    assert r["commit"] == "da1b994c0ffee" and r["prompt_hash"] == "0123456789ab"
    assert format_report(r, Path("x.json"))[2] == "commit: da1b994 · prompt: 0123456789ab"


def test_a_report_with_one_of_the_two_says_which_is_unknown() -> None:
    r = as_dict(report([case("a", "edge", "passed")], prompt_hash="0123456789ab"))
    assert "commit: unknown · prompt: 0123456789ab" in format_report(r, Path("x.json"))


def test_a_report_from_before_the_fields_existed_prints_no_commit_line() -> None:
    r = as_dict(report([case("a", "edge", "passed")]))
    del r["commit"], r["prompt_hash"]
    assert not any(line.startswith("commit:") for line in format_report(r, Path("x.json")))


def test_the_delta_says_when_the_prompt_changed() -> None:
    before = as_dict(report([case("a", "edge", "passed")], prompt_hash="aaaaaaaaaaaa"))
    after = as_dict(report([case("a", "edge", "failed")], prompt_hash="bbbbbbbbbbbb"))
    lines = format_delta(compute_delta(before, after), Path("prev.json"))
    assert lines[1] == "  prompt:        aaaaaaaaaaaa -> bbbbbbbbbbbb"
    assert "new failures:  a" in lines[2]


def test_the_delta_is_silent_when_the_prompt_did_not_change() -> None:
    before = as_dict(report([case("a", "edge", "passed")], prompt_hash="aaaaaaaaaaaa"))
    after = as_dict(report([case("a", "edge", "failed")], prompt_hash="aaaaaaaaaaaa"))
    assert not any("prompt" in line for line in format_delta(compute_delta(before, after), Path("prev.json")))


def test_a_baseline_without_a_prompt_hash_is_named_unknown() -> None:
    before = as_dict(report([case("a", "edge", "passed")]))
    del before["commit"], before["prompt_hash"]
    after = as_dict(report([case("a", "edge", "passed")], prompt_hash="bbbbbbbbbbbb"))
    assert "  prompt:        unknown -> bbbbbbbbbbbb" in format_delta(compute_delta(before, after), Path("prev.json"))


@pytest.mark.parametrize("folder", ["evals/examples", "docs/results"])
def test_checked_in_reports_from_before_the_fields_still_compare(folder: str) -> None:
    root = Path(__file__).resolve().parents[2]
    first, second = sorted((root / folder).glob("*.json"))[:2]
    lines = compare(first, second)
    assert lines[2].startswith("  ")  # categories follow the tier line, no commit line
    assert lines[-1].startswith("  ") and any(line.startswith("delta vs ") for line in lines)


# The pull request workflow runs one dataset against the base and the head
# build. Both sides have the same model, and compare() runs on any pair.
def test_two_live_runs_of_the_same_model_compare(tmp_path: Path) -> None:
    base = write_report(report([case("a", "edge", "passed")], model="live/x:free", prompt_hash="a" * 12), tmp_path)
    head = write_report(report([case("a", "edge", "failed")], model="live/x:free", prompt_hash="b" * 12), tmp_path)
    lines = compare(base, head)
    assert f"delta vs {base.name}:" in lines
    assert "  new failures:  a" in lines


def regression(base: list[str], head: list[str]) -> str | None:
    def run(outcomes: list[str]) -> dict:
        return as_dict(report([case(f"c{i}", "edge", o) for i, o in enumerate(outcomes)]))

    return regression_gate_failure(run(base), run(head))


def test_an_unchanged_run_passes_the_regression_gate() -> None:
    assert regression(["passed", "passed"], ["passed", "passed"]) is None


def test_a_case_that_passed_on_base_and_failed_on_head_fails_the_gate() -> None:
    reason = regression(["passed", "passed", "passed"], ["passed", "failed", "failed"])
    assert reason == "passed on base, failed on head: c1, c2"


# The base already failed it, so the change did not cause it. The delta lists it.
def test_a_case_failing_on_both_sides_does_not_fail_the_gate() -> None:
    assert regression(["failed", "passed"], ["failed", "passed"]) is None


def test_a_throttled_or_unavailable_case_is_never_a_regression() -> None:
    assert regression(["passed"] * 4, ["passed", "passed", "rate_limited", "unavailable"]) is None
    assert regression(["passed", "unavailable", "passed"], ["passed", "failed", "passed"]) is None


def test_a_fix_passes_the_gate() -> None:
    assert regression(["failed", "passed"], ["passed", "passed"]) is None


@pytest.mark.parametrize("side", ["base", "head"])
def test_a_side_with_under_half_the_cases_scored_fails_the_gate(side: str) -> None:
    thin, full = ["passed", "unavailable", "rate_limited"], ["passed", "passed", "passed"]
    reason = regression(thin, full) if side == "base" else regression(full, thin)
    assert reason == f"{side}: 1 of 3 cases were scored; the rest were rate limited, unavailable, or skipped"


def test_every_reason_is_named() -> None:
    reason = regression(["passed", "unavailable", "unavailable"], ["failed", "passed", "passed"])
    assert reason == (
        "base: 1 of 3 cases were scored; the rest were rate limited, unavailable, or skipped; "
        "passed on base, failed on head: c0"
    )


def test_an_empty_side_fails_the_gate() -> None:
    assert regression([], ["passed"]) == "base: no cases ran"


def rated(passed: int, failed: int, tier: str = "deterministic") -> dict:
    cases = [case(f"p{i}", "edge", "passed") for i in range(passed)] + [
        case(f"f{i}", "edge", "failed") for i in range(failed)
    ]
    return as_dict(report(cases, tier=tier))


def test_a_heldout_run_is_put_next_to_the_main_set() -> None:
    assert heldout_gap(rated(43, 0), rated(26, 4, "heldout")) == "main set: 100.0% · held-out: 86.7% · gap 13.3"


def test_a_heldout_run_that_beats_the_main_set_shows_a_negative_gap() -> None:
    assert heldout_gap(rated(9, 1), rated(30, 0, "heldout")) == "main set: 90.0% · held-out: 100.0% · gap -10.0"


def test_no_main_set_report_means_no_gap_line() -> None:
    assert heldout_gap(None, rated(30, 0, "heldout")) is None


# A held-out run in fake mode skips every case, so it has no rate to compare.
def test_a_heldout_run_with_nothing_scored_has_no_gap_line() -> None:
    skipped = as_dict(report([case("a", "edge", "skipped")], tier="heldout"))
    assert heldout_gap(rated(43, 0), skipped) is None


def test_a_main_set_with_nothing_scored_has_no_gap_line() -> None:
    unscored = as_dict(report([case("a", "edge", "unavailable")]))
    assert heldout_gap(unscored, rated(30, 0, "heldout")) is None


def triage_report(answers: dict[str, str], **fields: str) -> dict:
    """A triage-tier report on one ticket per category; `answers` names the wrong ones."""
    cases = [
        replace(
            case(f"t-{c}", c, "passed" if answers.get(c, c) == c else "failed"),
            triage={
                "label": {"category": c, "route_to": "support_l1", "severity": "low"},
                "answer": {"category": answers.get(c, c), "route_to": "support_l1", "severity": "low", **fields},
                "reply": "We will fix it.",
                "claims": ["action: We will fix it."] if c == "bug" else [],
            },
        )
        for c in CATEGORIES
    ]
    return as_dict(replace(report(cases, tier="triage"), classification=classify(cases)))


def test_a_triage_report_prints_the_metrics_in_place_of_the_category_lines() -> None:
    lines = format_report(triage_report({"bug": "how_to"}, severity="medium"), Path("r.json"))
    assert lines[1] == "tier: triage · model: fake · 6 cases · 5 passed, 1 failed · pass rate 83.3%"
    assert lines[2:] == [
        "answered: 6 of 6 tickets",
        "  category         precision       recall          F1",
        "  abuse            100.0% (1/1)    100.0% (1/1)    1.00",
        "  account          100.0% (1/1)    100.0% (1/1)    1.00",
        "  billing          100.0% (1/1)    100.0% (1/1)    1.00",
        "  bug              n/a (0/0)       0.0% (0/1)      0.00",
        "  feature_request  100.0% (1/1)    100.0% (1/1)    1.00",
        "  how_to           50.0% (1/2)     100.0% (1/1)    0.67",
        "macro F1: 0.78 · route: 100.0% (6/6) · severity: 0.0% (0/6)",
        "confusion (rows are labels, columns are answers):",
        "                   abuse  account  billing  bug  feature_request  how_to",
        "  abuse                1        0        0    0                0       0",
        "  account              0        1        0    0                0       0",
        "  billing              0        0        1    0                0       0",
        "  bug                  0        0        0    0                0       1",
        "  feature_request      0        0        0    0                1       0",
        "  how_to               0        0        0    0                0       1",
        "wrong category: t-bug bug -> how_to",
        "wrong severity: " + ", ".join(f"t-{c} low -> medium" for c in CATEGORIES),
        "replies that claim an action or an undocumented time: 1 of 6",
        "  t-bug action: We will fix it.",
    ]


def test_a_triage_delta_adds_the_metrics_to_the_usual_lines() -> None:
    d = compute_delta(triage_report({}), triage_report({"bug": "how_to"}, severity="medium"))
    lines = format_delta(d, Path("prev.json"))
    assert "  new failures:  t-bug" in lines
    assert "  bug: 100.0% -> 0.0% (-100.0)" in lines
    assert lines[-3:] == [
        "  macro F1: 1.00 -> 0.78 (-0.22)",
        "  route accuracy: 100.0% -> 100.0% (0.0)",
        "  severity accuracy: 100.0% -> 0.0% (-100.0)",
    ]


# The one ticket per category that was not answered leaves its category, and so the mean, without an F1.
def test_a_triage_delta_against_a_run_without_a_macro_f1_shows_no_change() -> None:
    cases = [case("t-bug", "bug", "unavailable")]
    empty = as_dict(replace(report(cases, tier="triage"), classification=classify(cases)))
    lines = format_delta(compute_delta(empty, triage_report({})), Path("prev.json"))
    assert "  macro F1: n/a -> 1.00" in lines


def test_other_tiers_have_no_triage_lines() -> None:
    plain = as_dict(report([case("a", "edge", "passed")]))
    text = "\n".join(format_report(plain, Path("r.json")) + format_delta(compute_delta(plain, plain), Path("p.json")))
    assert "macro F1" not in text and "confusion" not in text
