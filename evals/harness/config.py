"""Run-level settings shared by the fixtures and the reporting plugin."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

DEFAULT_APP_URL = "http://localhost:3000"

# The app's /api/health payload, captured once per session by the client fixture.
HEALTH_KEY = pytest.StashKey[dict[str, Any]]()


def repeats() -> int:
    """How many times each case runs. Above 1, the report lists cases that did not hold every time."""
    return max(1, int(os.environ.get("GROUNDTRUTH_EVAL_REPEATS", "1")))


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
