"""Where the held-out cases run: the weekly live workflow, report only, and `pnpm evals:heldout`. Nowhere else."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from harness.dataset import HELDOUT_CASES
from harness.regression import ATTEMPTS, MAX_CASES

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS: dict[str, str] = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]
TIER_SCRIPTS = sorted(name for name, cmd in SCRIPTS.items() if cmd.startswith("python3 -m pytest evals"))


HELDOUT_IDS = {c.id for c in HELDOUT_CASES}


def case_id(test_id: str) -> str | None:
    """The case a parametrised test id runs, without a repeat suffix; None for any other test."""
    m = re.search(r"\[([^\]#]+)(#\d+)?\]$", test_id)
    return m.group(1) if m else None


def collected(script: str, results: Path, **env: str) -> list[str]:
    """The test ids a package.json script selects, by asking pytest to collect them."""
    args = shlex.split(SCRIPTS[script])[1:]
    out = subprocess.run(
        [sys.executable, *args, "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "GROUNDTRUTH_RESULTS_DIR": str(results), **env},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    return [line for line in out.stdout.splitlines() if "::" in line]


def test_the_tier_scripts_are_found() -> None:
    assert {"evals:cases", "evals:deterministic", "evals:heldout", "evals:judge"} <= set(TIER_SCRIPTS)


@pytest.mark.parametrize("script", [s for s in TIER_SCRIPTS if s != "evals:heldout"])
def test_no_other_tier_selects_a_heldout_case(script: str, tmp_path: Path) -> None:
    ids = collected(script, tmp_path)
    assert ids, f"{script} collected nothing"
    assert not [i for i in ids if case_id(i) in HELDOUT_IDS], f"{script} selects held-out cases"


def test_the_heldout_script_selects_exactly_the_heldout_cases(tmp_path: Path) -> None:
    assert sorted(case_id(i) for i in collected("evals:heldout", tmp_path)) == sorted(HELDOUT_IDS)


def test_the_cases_script_runs_exactly_the_named_cases(tmp_path: Path) -> None:
    ids = collected("evals:cases", tmp_path, GROUNDTRUTH_EVAL_CASES="multi-004,edge-001", GROUNDTRUTH_EVAL_REPEATS="5")
    assert sorted(ids) == sorted(
        f"suites/test_deterministic.py::test_case[{id}#{n}]" for id in ("edge-001", "multi-004") for n in range(1, 6)
    )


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


def step(workflow: str, name: str) -> str:
    return dict(steps(workflow))[name]


def condition(block: str) -> str:
    m = re.search(r"^        if: (.+)$", block, re.MULTILINE)
    return m.group(1) if m else ""


TIERS_WITHOUT_A_JUDGE = ("Deterministic tier", "Held-out set", "Adversarial suite", "Triage adversarial suite")


@pytest.mark.parametrize("workflow", ["live-evals.yml", "prompt-evals.yml"])
def test_a_missing_agent_route_stops_the_run(workflow: str) -> None:
    block = step(workflow, "Check the agent models are still offered")
    assert "run: pnpm evals:models agent" in runs(block)
    assert "continue-on-error" not in runs(block)


# The pull request comparison has no judge tier, so it must not ask about one.
def test_only_the_weekly_run_checks_the_judge_route() -> None:
    for workflow in WORKFLOW_FILES:
        checked = re.findall(r"evals:models(.*)", "\n".join(runs(block) for _, block in steps(workflow)))
        want = {"live-evals.yml": [" agent", " judge"], "prompt-evals.yml": [" agent"]}
        assert checked == want.get(workflow, []), workflow


ASK_AGAIN = {side: f"Ask the new failures again on the {side}" for side in ("base", "head")}


@pytest.mark.parametrize("side", ["base", "head"])
def test_a_new_failure_is_asked_again_on_both_builds(side: str) -> None:
    first, again = (
        step("prompt-evals.yml", f"Deterministic tier on the {side}"),
        step("prompt-evals.yml", ASK_AGAIN[side]),
    )
    assert condition(again) == "steps.again.outputs.cases != ''"
    assert "pnpm evals:cases" in runs(again)
    assert "GROUNDTRUTH_EVAL_CASES: ${{ steps.again.outputs.cases }}" in again
    assert "GROUNDTRUTH_EVAL_REPEATS: ${{ steps.again.outputs.attempts }}" in again
    # The same app as the first run, and a folder of its own: the summary and
    # the artifact read the first run's report from results/<side>.
    [url] = re.findall(r"GROUNDTRUTH_APP_URL: (\S+)", first)
    assert f"GROUNDTRUTH_APP_URL: {url}" in again
    assert f"/results/{side}\n" in first and f"/results/{side}-again\n" in again


def test_both_apps_stay_up_until_the_new_failures_are_asked_again() -> None:
    assert "kill" not in "\n".join(runs(block) for _, block in steps("prompt-evals.yml"))


def minutes(block: str, indent: int) -> int:
    [value] = re.findall(rf"^ {{{indent}}}timeout-minutes: (\d+)$", block, re.MULTILINE)
    return int(value)


# A live case takes 10 to 30 s plus the 3.5 s delay.
def test_the_time_limits_cover_asking_the_most_cases_again() -> None:
    for name in ASK_AGAIN.values():
        block = step("prompt-evals.yml", name)
        [inner] = re.findall(r"timeout -s INT -k 30s (\d+)m", block)
        assert int(inner) * 60 >= MAX_CASES * ATTEMPTS * 33.5
        assert minutes(block, 8) > int(inner)
    tiers = [block for _, block in steps("prompt-evals.yml") if re.search(r"^ {8}timeout-minutes:", block, re.M)]
    assert len(tiers) == 4
    job = (WORKFLOWS / "prompt-evals.yml").read_text(encoding="utf-8")
    assert minutes(job, 4) >= sum(minutes(block, 8) for block in tiers) + 5, "no room left to install and build"


# The weekly gate asks whether a case fails, not whether a change caused it.
def test_only_the_pull_request_comparison_asks_a_failed_case_again() -> None:
    for workflow in WORKFLOW_FILES:
        asks = any("evals:cases" in runs(block) for _, block in steps(workflow))
        assert asks is (workflow == "prompt-evals.yml"), workflow


def test_only_the_steps_that_start_an_app_get_the_key() -> None:
    holders = [name for name, block in steps("prompt-evals.yml") if "secrets.GROUNDTRUTH_API_KEY" in block]
    assert holders == [
        "Skip when no key is configured",
        "Start the base app against the live provider",
        "Start the head app against the live provider",
    ]


def test_a_missing_judge_route_skips_only_the_judge_tier_and_fails_the_run() -> None:
    check = step("live-evals.yml", "Check the judge models are still offered")
    assert "id: judge-models" in check
    assert "continue-on-error: true" in runs(check), "a missing judge must not stop the tiers that need none"
    assert condition(step("live-evals.yml", "Judge tier")) == "steps.judge-models.outcome == 'success'"
    for name in TIERS_WITHOUT_A_JUDGE:
        assert "judge" not in condition(step("live-evals.yml", name)), name
    assert "steps.judge-models.outcome" in step("live-evals.yml", "Summarise")
    gate = step("live-evals.yml", "Fail on a missing judge")
    assert condition(gate) == "always() && steps.judge-models.outcome == 'failure'"
    assert "exit 1" in runs(gate) and "continue-on-error" not in runs(gate)


# Without this the gate reported "no results were written" on a run that an
# earlier step had stopped before either suite started.
def test_the_adversarial_gate_only_judges_suites_that_started() -> None:
    gate = step("live-evals.yml", "Fail on an adversarial suite finding")
    assert condition(gate) == "always() && steps.redteam.outcome != 'skipped'"


def summarise(tmp_path: Path, logs: dict[str, str], judge_models: str) -> str:
    """Run the weekly run's summary step on these logs, as GitHub does: bash -e."""
    for name, text in logs.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    script = textwrap.dedent(step("live-evals.yml", "Summarise").split("run: |\n", 1)[1])
    summary = tmp_path / "summary.md"
    out = subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary), "JUDGE_MODELS": judge_models},
    )
    assert out.returncode == 0, out.stderr
    return summary.read_text(encoding="utf-8")


@pytest.mark.parametrize(("judge_models", "said"), [("failure", True), ("success", False), ("skipped", False)])
def test_the_summary_says_when_a_missing_judge_skipped_its_tier(tmp_path: Path, judge_models: str, said: bool) -> None:
    text = summarise(tmp_path, {"deterministic.log": ""}, judge_models)
    assert ("Not run: the judge model check failed" in text) is said


# A suite cut off by its time limit prints no result line. The summary step
# must survive that, or the upload and the deterministic gate never run.
def test_a_suite_with_no_result_line_does_not_stop_the_summary(tmp_path: Path) -> None:
    logs = {"deterministic.log": "", "redteam.log": "Running...\n", "redteam-triage.log": "", "judge.log": "x\n"}
    text = summarise(tmp_path, logs, "success")
    assert text.count("no result lines") == 2
    assert "### Judge tier" in text


# GitHub's default limit is six hours. A browser download once hung for 24
# minutes in a job that takes two.
@pytest.mark.parametrize("workflow", WORKFLOW_FILES)
def test_every_job_has_a_time_limit(workflow: str) -> None:
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    jobs = re.split(r"^  (?=[\w-]+:\n)", text, flags=re.MULTILINE)[1:]
    assert jobs
    unlimited = [
        job.split(":", 1)[0] for job in jobs if not re.search(r"^    timeout-minutes: \d+$", job, re.MULTILINE)
    ]
    assert unlimited == [], f"{workflow}: no timeout-minutes"
