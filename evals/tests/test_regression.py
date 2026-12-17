"""Unit tests for the pull request gate. No app needed."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from harness.regression import ATTEMPTS, MAX_CASES, gate, main, new_failures_to_ask, settle
from harness.report import CaseResult, Report, collapse_attempts, write_report

CODES = {"p": "passed", "f": "failed", "r": "rate_limited", "u": "unavailable", "s": "skipped"}


def run(outcomes: dict[str, str], stopped_early: str | None = None) -> Report:
    """A report with one case per entry, one attempt per letter of its value."""
    attempts = [
        CaseResult(id=id, category="edge", endpoint="chat", outcome=CODES[c], score=None, duration_ms=1)
        for id, codes in outcomes.items()
        for c in codes
    ]
    return Report(
        run_at="2026-01-01T00:00:00+00:00",
        tier="deterministic",
        app_url="http://x",
        model="live/x:free",
        fake_llm=False,
        paid_models_allowed=False,
        commit=None,
        prompt_hash=None,
        cases=collapse_attempts(attempts),
        stopped_early=stopped_early,
    )


def saved(outcomes: dict[str, str], stopped_early: str | None = None) -> dict[str, Any]:
    return asdict(run(outcomes, stopped_early))


BASE = {"a": "p", "b": "p", "c": "p"}
HEAD = {"a": "p", "b": "f", "c": "p"}


def test_only_the_new_failures_are_asked_again() -> None:
    base = {"new-2": "p", "new-1": "p", "both": "f", "fixed": "f", "throttled": "r", "fine": "p"}
    head = {"new-2": "f", "new-1": "f", "both": "f", "fixed": "p", "throttled": "f", "fine": "p"}
    assert new_failures_to_ask(saved(base), saved(head)) == ["new-1", "new-2"]


def test_no_new_failure_asks_nothing_and_passes() -> None:
    assert new_failures_to_ask(saved(BASE), saved(BASE)) == []
    assert gate(saved(BASE), saved(BASE), None, None) == (None, [])


@pytest.mark.parametrize(("failures", "asked"), [(MAX_CASES, MAX_CASES), (MAX_CASES + 1, 0)])
def test_too_many_new_failures_fail_without_asking_again(failures: int, asked: int) -> None:
    ids = [f"c{i}" for i in range(failures)]
    base, head = saved(dict.fromkeys(ids, "p")), saved(dict.fromkeys(ids, "f"))
    assert len(new_failures_to_ask(base, head)) == asked
    reason, verdicts = gate(base, head, None, None)
    assert reason and len(verdicts) == asked
    if not asked:
        assert reason == "passed on base, failed on head: c0, c1, c2, c3, c4, c5; more than 5, so none was asked again"


# The run fails anyway, so asking again would only spend quota.
def test_a_side_that_measured_too_little_asks_nothing_and_still_fails() -> None:
    thin = saved({"a": "p", "b": "u", "c": "u"})
    assert new_failures_to_ask(thin, saved({"a": "f", "b": "p", "c": "p"})) == []
    reason, _ = gate(thin, saved({"a": "f", "b": "p", "c": "p"}), None, None)
    assert reason == (
        "base: 1 of 3 cases were scored; the rest were rate limited, unavailable, or skipped; "
        "passed on base, failed on head: a"
    )
    stopped = saved(HEAD, stopped_early="the provider was down")
    assert new_failures_to_ask(saved(BASE), stopped) == []
    reason, _ = gate(saved(BASE), stopped, None, None)
    assert reason == "head: stopped early: the provider was down; passed on base, failed on head: b"


@pytest.mark.parametrize(
    ("base", "head", "kind"),
    [
        ("ppppp", "fffff", "confirmed"),
        ("ppppp", "ffppp", "confirmed"),
        ("fpppp", "ffppp", "confirmed"),
        ("ppppp", "ppppp", "unconfirmed"),
        ("ppppp", "fpppp", "unconfirmed"),
        ("ffppp", "ffppp", "unconfirmed"),
        ("fffpp", "ffppp", "unconfirmed"),
        # Unscored attempts that could not change the answer.
        ("ppppp", "ffuuu", "confirmed"),
        ("uuppp", "fffpp", "confirmed"),
        ("ppppp", "ppppu", "unconfirmed"),
        ("ppuuu", "ppppp", "unconfirmed"),
        # Unscored attempts that could: one more head failure confirms it, or
        # one more base failure clears it.
        ("ppppp", "fpppu", "unsettled"),
        ("ppppp", "pppuu", "unsettled"),
        ("ppppp", "rrrrr", "unsettled"),
        ("ppuuu", "ffppp", "unsettled"),
        ("uuuuu", "ffppp", "unsettled"),
        # A step cut short leaves fewer attempts than were asked for, or none.
        ("ppppp", "p", "unsettled"),
        ("ppppp", "f", "unsettled"),
        ("ppppp", "s", "unsettled"),
    ],
)
def test_what_the_second_asking_settles(base: str, head: str, kind: str) -> None:
    assert settle("b", saved({"b": base}), saved({"b": head})).kind == kind


def test_the_verdict_gives_both_counts() -> None:
    again = saved({"b": "ppppp"})
    assert settle("b", again, saved({"b": "fpppp"})).line == "b: unconfirmed, base 0 of 5 failed, head 1 of 5"
    assert settle("b", again, saved({"b": "fffff"})).line == "b: confirmed, base 0 of 5 failed, head 5 of 5"


def test_an_unsettled_case_says_why() -> None:
    again = saved({"b": "ppppp"})
    assert settle("b", again, saved({"b": "fpppr"})).line == (
        "b: unsettled, base 0 of 5 failed, head 1 of 4; the first failure stands: 1 of 5 head attempts not scored"
    )
    assert settle("b", None, saved({"b": "ffppp"})).line == (
        "b: unsettled, base 0 of 0 failed, head 2 of 5; the first failure stands: "
        "5 of 5 base attempts not scored (no report was written)"
    )
    stopped = saved({"b": "u"}, stopped_early="the provider was down")
    assert settle("b", again, stopped).line.endswith(
        "5 of 5 head attempts not scored (stopped early: the provider was down)"
    )


def test_an_unconfirmed_case_passes_the_gate_and_is_still_returned() -> None:
    reason, verdicts = gate(saved(BASE), saved(HEAD), saved({"b": "ppppp"}), saved({"b": "fpppp"}))
    assert reason is None
    assert [v.line for v in verdicts] == ["b: unconfirmed, base 0 of 5 failed, head 1 of 5"]


def test_one_confirmed_case_fails_the_gate_and_only_it_is_the_reason() -> None:
    base, head = saved({"b": "p", "c": "p"}), saved({"b": "f", "c": "f"})
    again = saved({"b": "ppppp", "c": "ppppp"}), saved({"b": "fpppp", "c": "fffff"})
    reason, verdicts = gate(base, head, *again)
    assert reason == "c: confirmed, base 0 of 5 failed, head 5 of 5"
    assert [v.kind for v in verdicts] == ["unconfirmed", "confirmed"]


def test_a_second_asking_that_never_ran_fails_the_gate() -> None:
    reason, _ = gate(saved(BASE), saved(HEAD), None, None)
    assert reason is not None and reason.startswith("b: unsettled")


@pytest.fixture
def results(tmp_path: Path) -> Path:
    write_report(run(BASE), tmp_path / "base")
    write_report(run(HEAD), tmp_path / "head")
    return tmp_path


def test_plan_writes_the_step_outputs(results: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["plan", str(results)]) == 0
    assert capsys.readouterr().out == f"cases=b\nattempts={ATTEMPTS}\n"


def test_plan_asks_nothing_when_a_side_wrote_no_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_report(run(HEAD), tmp_path / "head")
    assert main(["plan", str(tmp_path)]) == 0
    assert capsys.readouterr().out.startswith("cases=\n")
    with pytest.raises(SystemExit, match="base: no report was written"):
        main(["gate", str(tmp_path)])


def test_an_unconfirmed_case_is_a_warning_and_in_the_summary(results: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_report(run({"b": "ppppp"}), results / "base-again")
    write_report(run({"b": "fpppp"}), results / "head-again")
    line = "b: unconfirmed, base 0 of 5 failed, head 1 of 5"
    assert main(["gate", str(results)]) == 0
    assert capsys.readouterr().out == f"::warning title=Unconfirmed new failure::{line}\n"
    assert main(["summary", str(results)]) == 0
    assert capsys.readouterr().out == (f"new failures, asked again 5 times on each side:\n  {line}\ngate: passed\n")


def test_a_confirmed_case_exits_with_the_reason(results: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_report(run({"b": "ppppp"}), results / "base-again")
    write_report(run({"b": "fffff"}), results / "head-again")
    with pytest.raises(SystemExit, match="b: confirmed, base 0 of 5 failed, head 5 of 5"):
        main(["gate", str(results)])
    assert main(["summary", str(results)]) == 0
    assert capsys.readouterr().out.endswith("  b: confirmed, base 0 of 5 failed, head 5 of 5\ngate: failed\n")
