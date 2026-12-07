"""Unit tests for the run-level settings. No app needed."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from harness import config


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
