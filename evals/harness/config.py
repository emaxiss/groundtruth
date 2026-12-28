"""Run-level settings shared by the fixtures and the reporting plugin."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from harness.dataset import CASES, HELDOUT_CASES, TRIAGE_TICKETS, Case

DEFAULT_APP_URL = "http://localhost:3000"

# The app's /api/health payload, captured once per session by the client fixture.
HEALTH_KEY = pytest.StashKey[dict[str, Any]]()


def repeats() -> int:
    """How many times each case runs. Above 1, the report lists cases that did not hold every time."""
    return max(1, int(os.environ.get("GROUNDTRUTH_EVAL_REPEATS", "1")))


def concurrency() -> int:
    """How many cases of the judge and triage tiers run at once. 1, the default, runs them one after another."""
    value = os.environ.get("GROUNDTRUTH_EVAL_CONCURRENCY", "").strip() or "1"
    if not value.isdecimal() or int(value) < 1:
        raise pytest.UsageError(f"GROUNDTRUTH_EVAL_CONCURRENCY must be a whole number of at least 1, not {value!r}")
    return int(value)


def selected(cases: list[Case]) -> list[Case]:
    """The cases named in GROUNDTRUTH_EVAL_CASES, comma separated and matched by whole id; all of them when unset."""
    names = {name.strip() for name in os.environ.get("GROUNDTRUTH_EVAL_CASES", "").split(",") if name.strip()}
    unknown = names - {c.id for c in (*CASES, *HELDOUT_CASES, *TRIAGE_TICKETS)}
    if unknown:
        raise pytest.UsageError(f"GROUNDTRUTH_EVAL_CASES: no such case: {', '.join(sorted(unknown))}")
    return [c for c in cases if not names or c.id in names]


def app_url() -> str:
    return os.environ.get("GROUNDTRUTH_APP_URL", DEFAULT_APP_URL).rstrip("/")


def commit() -> str | None:
    """The commit a run measured, or None when it cannot be told.

    `GROUNDTRUTH_COMMIT` wins, for a job that runs this harness against an app
    built from another checkout. Then `GITHUB_SHA`, then the harness checkout's
    HEAD. A missing commit never fails a run.
    """
    for key in ("GROUNDTRUTH_COMMIT", "GITHUB_SHA"):
        if value := os.environ.get(key, "").strip():
            return value
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None
