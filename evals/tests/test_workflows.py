"""Where the held-out cases run: the weekly live workflow, report only, and `pnpm evals:heldout`. Nowhere else."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from harness.dataset import HELDOUT_CASES

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS: dict[str, str] = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]
TIER_SCRIPTS = sorted(name for name, cmd in SCRIPTS.items() if cmd.startswith("python3 -m pytest evals "))


HELDOUT_IDS = {c.id for c in HELDOUT_CASES}


def case_id(test_id: str) -> str | None:
    """The case a parametrised test id runs, without a repeat suffix; None for any other test."""
    m = re.search(r"\[([^\]#]+)(#\d+)?\]$", test_id)
    return m.group(1) if m else None


def collected(script: str, results: Path) -> list[str]:
    """The test ids a package.json script selects, by asking pytest to collect them."""
    args = shlex.split(SCRIPTS[script])[1:]
    out = subprocess.run(
        [sys.executable, *args, "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "GROUNDTRUTH_RESULTS_DIR": str(results)},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    return [line for line in out.stdout.splitlines() if "::" in line]


def test_the_tier_scripts_are_found() -> None:
    assert {"evals:deterministic", "evals:heldout", "evals:judge"} <= set(TIER_SCRIPTS)


@pytest.mark.parametrize("script", [s for s in TIER_SCRIPTS if s != "evals:heldout"])
def test_no_other_tier_selects_a_heldout_case(script: str, tmp_path: Path) -> None:
    ids = collected(script, tmp_path)
    assert ids, f"{script} collected nothing"
    assert not [i for i in ids if case_id(i) in HELDOUT_IDS], f"{script} selects held-out cases"


def test_the_heldout_script_selects_exactly_the_heldout_cases(tmp_path: Path) -> None:
    assert sorted(case_id(i) for i in collected("evals:heldout", tmp_path)) == sorted(HELDOUT_IDS)


def steps(workflow: str) -> list[tuple[str, str]]:
    """(name, text) of each step, in order. Steps sit at six spaces in every workflow here."""
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=      - )", text)[1:]
    return [(m.group(1) if (m := re.match(r"      - name: (.+)", b)) else "", b) for b in blocks]


def runs(block: str) -> str:
    """The commands of a step, without its comments."""
    lines = (re.sub(r"\s#\s.*$", "", line) for line in block.splitlines() if not line.lstrip().startswith("#"))
    return "\n".join(lines)


WORKFLOW_FILES = sorted(p.name for p in WORKFLOWS.glob("*.yml"))


@pytest.mark.parametrize("workflow", WORKFLOW_FILES)
def test_workflows_run_the_eval_tiers_only_through_the_scripts(workflow: str) -> None:
    for name, block in steps(workflow):
        assert not re.search(r"(^|[\s;&|(])(python3 -m )?pytest\s", runs(block)), f"{workflow}: {name} calls pytest"


@pytest.mark.parametrize("workflow", WORKFLOW_FILES)
def test_only_the_weekly_run_has_a_heldout_step_and_it_never_fails_the_run(workflow: str) -> None:
    heldout = [(name, block) for name, block in steps(workflow) if "evals:heldout" in runs(block)]
    if workflow != "live-evals.yml":
        assert heldout == []
        return
    assert [name for name, _ in heldout] == ["Held-out set"]
    assert "continue-on-error: true" in heldout[0][1]


def test_the_pull_request_comparison_never_runs_or_prints_heldout_cases() -> None:
    text = (WORKFLOWS / "prompt-evals.yml").read_text(encoding="utf-8")
    assert "heldout" not in text.lower() and "held-out" not in text.lower()


# The weekly run brings back last week's reports. The held-out gap line takes
# the newest main-set report, so last week's must be gone before the held-out
# tier runs; last week's held-out report stays for the held-out delta, and
# every report from last week is gone before the upload and the gates.
def test_the_weekly_heldout_tier_sees_only_this_weeks_main_set_report() -> None:
    names = [name for name, _ in steps("live-evals.yml")]
    order = {name: names.index(name) for name in names if name}
    aside_main = "Set last week's main-set reports aside"
    assert order["Download the last successful run's reports"] < order["Deterministic tier"]
    assert order["Deterministic tier"] < order["Judge tier"] < order[aside_main] < order["Held-out set"]
    assert order["Held-out set"] < order["Set the baseline reports aside"] < order["Summarise"]
    block = dict(steps("live-evals.yml"))[aside_main]
    assert "heldout" in runs(block), "last week's held-out report must stay for the held-out delta"
