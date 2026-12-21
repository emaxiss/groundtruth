"""Unit tests for the run-level settings. No app needed."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from harness import config
from harness.dataset import CASES, HELDOUT_CASES, TRIAGE_TICKETS, Case


@pytest.fixture
def no_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv("GROUNDTRUTH_COMMIT", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    return monkeypatch


def test_the_commit_comes_from_the_override_first(no_env: pytest.MonkeyPatch) -> None:
    no_env.setenv("GITHUB_SHA", "merge")
    no_env.setenv("GROUNDTRUTH_COMMIT", "base")
    assert config.commit() == "base"


def test_then_from_github(no_env: pytest.MonkeyPatch) -> None:
    no_env.setenv("GITHUB_SHA", "abc123")
    assert config.commit() == "abc123"


def test_then_from_the_checkout(no_env: pytest.MonkeyPatch) -> None:
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert config.commit() == head


@pytest.mark.parametrize("error", [FileNotFoundError("git"), subprocess.CalledProcessError(128, "git")])
def test_no_commit_never_fails_a_run(no_env: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise error

    no_env.setattr(subprocess, "run", fail)
    assert config.commit() is None


def ids(cases: list[Case]) -> list[str]:
    return [c.id for c in cases]


def test_every_case_runs_when_none_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROUNDTRUTH_EVAL_CASES", raising=False)
    assert config.selected(CASES) == CASES
    monkeypatch.setenv("GROUNDTRUTH_EVAL_CASES", "")
    assert config.selected(CASES) == CASES


def test_named_cases_match_the_whole_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROUNDTRUTH_EVAL_CASES", "edge-002, multi-004")
    assert sorted(ids(config.selected(CASES))) == ["edge-002", "multi-004"]
    assert config.selected(HELDOUT_CASES) == []
    monkeypatch.setenv("GROUNDTRUTH_EVAL_CASES", "ticket-007")
    assert ids(config.selected(TRIAGE_TICKETS)) == ["ticket-007"]


@pytest.mark.parametrize("name", ["edge-00", "edge-0021", "EDGE-002", "edge"])
def test_a_name_that_is_no_case_stops_the_run(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("GROUNDTRUTH_EVAL_CASES", f"edge-002,{name}")
    with pytest.raises(pytest.UsageError, match=f"no such case: {name}$"):
        config.selected(CASES)
