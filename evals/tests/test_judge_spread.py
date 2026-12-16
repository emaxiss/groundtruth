"""The calibration script reads judge reports, including cases and runs without every metric."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from harness.dataset import EVALS_DIR


def spread(results: Path) -> str:
    script = EVALS_DIR / "tools" / "judge_spread.py"
    out = subprocess.run([sys.executable, str(script), "--dir", str(results)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def write_run(results: Path, name: str, scores: dict[str, dict[str, object]]) -> None:
    cases = [{"id": i, "scores": {**s, "judge_model": "j/one:free"}} for i, s in scores.items()]
    (results / f"{name}.json").write_text(json.dumps({"tier": "judge", "cases": cases}), encoding="utf-8")


def test_every_metric_has_a_column_and_a_floor(tmp_path: Path) -> None:
    write_run(
        tmp_path,
        "1",
        {
            "factual-001": {"relevancy": 1.0, "correctness": 0.7, "groundedness": 0.8},
            "edge-009": {"groundedness": 1.0},
        },
    )
    # A run from before the metric existed, and a case the judge only half scored.
    write_run(tmp_path, "2", {"factual-001": {"relevancy": 0.9, "correctness": None}})
    lines = [" ".join(line.split()) for line in spread(tmp_path).splitlines()]
    assert "factual-001 0.90 / 0.95 / 1.00 0.70 / 0.70 / 0.70 0.80 / 0.80 / 0.80 2" in lines
    assert "edge-009 - - 1.00 / 1.00 / 1.00 1" in lines
    assert "lowest observed: relevancy 0.90, correctness 0.70, groundedness 0.80" in lines
