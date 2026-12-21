"""A tier stops asking a provider that is down, end to end: pytest against a stub of the app."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from stub_app import StubApp, run_tier, running


@pytest.fixture
def app() -> Iterator[StubApp]:
    with running() as server:
        yield server


@pytest.mark.parametrize(
    ("suite", "marker", "tier"),
    [
        ("test_deterministic.py", "not judge and not heldout and not triage", "deterministic"),
        ("test_heldout.py", "heldout", "heldout"),
        ("test_triage.py", "triage", "triage"),
        ("test_judge.py", "judge and not agreement", "judge"),
    ],
)
def test_every_tier_stops_after_three_unanswered_cases(
    app: StubApp, suite: str, marker: str, tier: str, tmp_path: Path
) -> None:
    code, output, report = run_tier(app, suite, marker, tmp_path)
    assert code != 0
    assert app.calls == 3
    assert report["tier"] == tier
    assert report["totals"]["rate_limited"] == 3
    assert report["totals"]["skipped"] == report["totals"]["total"] - 3 > 0
    reason = "3 case runs were rate limited or unavailable with nothing scored in between"
    assert report["stopped_early"] == reason
    assert report["cases"][-1]["message"] == f"not run: {reason}"
    assert f"stopped early: {reason}" in output


def test_a_scored_case_keeps_the_tier_going(app: StubApp, tmp_path: Path) -> None:
    app.scored = {3}
    _, _, report = run_tier(app, "test_deterministic.py", "not judge and not heldout and not triage", tmp_path)
    assert app.calls == 6
    assert report["totals"]["scored"] == 1


# Repeats run back to back, so the fourth run is the first of another case.
def test_repeats_count_as_runs_but_one_case_is_not_enough(app: StubApp, tmp_path: Path) -> None:
    _, _, report = run_tier(
        app, "test_deterministic.py", "not judge and not heldout and not triage", tmp_path, repeats=3
    )
    assert app.calls == 4
    assert report["totals"]["rate_limited"] == 2


def test_a_provider_down_only_for_the_last_cases_cuts_nothing(app: StubApp, tmp_path: Path) -> None:
    app.scored = set(range(1, 28))
    _, _, report = run_tier(app, "test_heldout.py", "heldout", tmp_path)
    assert app.calls == report["totals"]["total"] == 30
    assert report["totals"]["skipped"] == 0
    assert report["stopped_early"] is None
