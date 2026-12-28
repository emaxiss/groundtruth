"""Where the held-out cases and the labelled tickets run: the weekly live workflow, report only, and their own
scripts. Nowhere else."""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import sys
import textwrap
from pathlib import Path

import pytest
from child import run_child

from harness.dataset import DATASET, HELDOUT_CASES, TRIAGE_TICKETS
from harness.judge import load_goldens
from harness.regression import ATTEMPTS, MAX_CASES

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS: dict[str, str] = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]
TIER_SCRIPTS = sorted(name for name, cmd in SCRIPTS.items() if cmd.startswith("python3 -m pytest evals"))


HELDOUT_IDS = {c.id for c in HELDOUT_CASES}
# Live only and report only: the script, its cases, and the weekly step that runs it.
REPORT_ONLY = {
    "evals:heldout": (HELDOUT_IDS, "Held-out set"),
    "evals:triage": ({t.id for t in TRIAGE_TICKETS}, "Triage classification"),
}


def case_id(test_id: str) -> str | None:
    """The case a parametrised test id runs, without a repeat suffix; None for any other test."""
    m = re.search(r"\[([^\]#]+)(#\d+)?\]$", test_id)
    return m.group(1) if m else None


def collected(script: str, results: Path, **env: str) -> list[str]:
    """The test ids a package.json script selects, by asking pytest to collect them."""
    args = shlex.split(SCRIPTS[script])[1:]
    out = run_child(
        [sys.executable, *args, "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env={**os.environ, "GROUNDTRUTH_RESULTS_DIR": str(results), **env},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    return [line for line in out.stdout.splitlines() if "::" in line]


def test_the_tier_scripts_are_found() -> None:
    assert {"evals:cases", "evals:deterministic", "evals:judge", *REPORT_ONLY} <= set(TIER_SCRIPTS)


@pytest.mark.parametrize("script", [s for s in TIER_SCRIPTS if s not in REPORT_ONLY])
def test_no_other_tier_selects_a_report_only_case(script: str, tmp_path: Path) -> None:
    ids = collected(script, tmp_path)
    assert ids, f"{script} collected nothing"
    for name, (cases, _) in REPORT_ONLY.items():
        assert not [i for i in ids if case_id(i) in cases], f"{script} selects the cases of {name}"


@pytest.mark.parametrize("script", REPORT_ONLY)
def test_a_report_only_script_selects_exactly_its_own_cases(script: str, tmp_path: Path) -> None:
    assert sorted(str(case_id(i)) for i in collected(script, tmp_path)) == sorted(REPORT_ONLY[script][0])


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


@pytest.mark.parametrize("script", REPORT_ONLY)
@pytest.mark.parametrize("workflow", WORKFLOW_FILES)
def test_only_the_weekly_run_has_a_report_only_step_and_it_never_fails_the_run(workflow: str, script: str) -> None:
    found = [(name, block) for name, block in steps(workflow) if script in runs(block)]
    if workflow != "live-evals.yml":
        assert found == []
        return
    assert [name for name, _ in found] == [REPORT_ONLY[script][1]]
    assert "continue-on-error: true" in runs(found[0][1])
    for name, block in steps(workflow):
        if name.startswith("Fail on"):
            assert "heldout" not in runs(block) and '"triage"' not in runs(block), f"{name} reads a report-only tier"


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
    # The report-only tier with the most calls goes last, so it cannot use up the daily quota of a gated suite.
    assert order["Triage adversarial suite"] < order["Triage classification"] < order["Set the baseline reports aside"]


def step(workflow: str, name: str) -> str:
    return dict(steps(workflow))[name]


def condition(block: str) -> str:
    m = re.search(r"^        if: (.+)$", block, re.MULTILINE)
    return m.group(1) if m else ""


def run_step(name: str, cwd: Path, **env: str) -> None:
    """Run one step of the weekly run as GitHub does: bash -e."""
    script = textwrap.dedent(step("live-evals.yml", name).split("run: |\n", 1)[1])
    out = run_child(["bash", "-e", "-c", script], cwd=cwd, env={**os.environ, **env})
    assert out.returncode == 0, out.stderr


# Each delta needs last week's report of its own tier until that tier has run.
def test_only_last_weeks_main_set_reports_go_aside_before_the_report_only_tiers(tmp_path: Path) -> None:
    results = tmp_path / "evals" / "results"
    results.mkdir(parents=True)
    last_week = {f"2026-01-05T0{i}.json": t for i, t in enumerate(("deterministic", "judge", "heldout", "triage"))}
    for name, tier in {**last_week, "2026-01-12T00.json": "deterministic"}.items():
        (results / name).write_text(json.dumps({"tier": tier}), encoding="utf-8")
    (tmp_path / "baseline.txt").write_text("".join(f"{name}\n" for name in last_week), encoding="utf-8")

    run_step("Set last week's main-set reports aside", tmp_path, RUNNER_TEMP=str(tmp_path))
    left = {p.name: json.loads(p.read_text())["tier"] for p in results.glob("*.json")}
    assert left == {
        "2026-01-05T02.json": "heldout",
        "2026-01-05T03.json": "triage",
        "2026-01-12T00.json": "deterministic",
    }

    run_step("Set the baseline reports aside", tmp_path, RUNNER_TEMP=str(tmp_path))
    assert [p.name for p in results.glob("*.json")] == ["2026-01-12T00.json"]
    assert len(list((tmp_path / "baseline").glob("*.json"))) == 4


TIERS_WITHOUT_A_JUDGE = (
    "Deterministic tier",
    "Held-out set",
    "Adversarial suite",
    "Triage adversarial suite",
    "Triage classification",
)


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


# Every tier at its limit still leaves ten minutes to install, build, and upload.
def test_the_weekly_job_outlasts_all_its_tiers() -> None:
    tiers = {name: block for name, block in steps("live-evals.yml") if re.search(r"^ {8}timeout-minutes:", block, re.M)}
    assert set(tiers) == {*TIERS_WITHOUT_A_JUDGE, "Judge tier"}
    for name, block in tiers.items():
        [inner] = re.findall(r"timeout -s INT -k 30s (\d+)m", block)
        assert minutes(block, 8) == int(inner) + 1, name
    job = (WORKFLOWS / "live-evals.yml").read_text(encoding="utf-8")
    assert minutes(job, 4) >= sum(minutes(block, 8) for block in tiers.values()) + 10
    # The held-out tier has 18 s a case and has used 10 or 11 of them.
    [inner] = re.findall(r"timeout -s INT -k 30s (\d+)m", tiers["Triage classification"])
    assert int(inner) * 60 >= len(TRIAGE_TICKETS) * 18


# Measured on 2026-12-28: a judge case took 105 to 241 s, a ticket 1722 / 94 s on average.
def test_the_weekly_concurrency_fits_the_request_limit_and_the_time_limits() -> None:
    def setting(name: str) -> tuple[int, int]:
        block = runs(step("live-evals.yml", name))
        [workers] = re.findall(r"GROUNDTRUTH_EVAL_CONCURRENCY: '(\d+)'", block)
        [limit] = re.findall(r"timeout -s INT -k 30s (\d+)m", block)
        return int(workers), int(limit) * 60

    agent_models, judge_calls, requests_a_minute = 3, 3, 20
    cases = len(load_goldens(DATASET))
    workers, limit = setting("Judge tier")
    assert workers * (agent_models + judge_calls) < requests_a_minute
    assert math.ceil(cases / workers) * 241 < limit

    ticket_s = 1722 / 94
    workers, limit = setting("Triage classification")
    assert workers * 60 / ticket_s * agent_models < requests_a_minute
    assert len(TRIAGE_TICKETS) * ticket_s / workers < limit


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
    summary = tmp_path / "summary.md"
    run_step("Summarise", tmp_path, GITHUB_STEP_SUMMARY=str(summary), JUDGE_MODELS=judge_models)
    return summary.read_text(encoding="utf-8")


@pytest.mark.parametrize(("judge_models", "said"), [("failure", True), ("success", False), ("skipped", False)])
def test_the_summary_says_when_a_missing_judge_skipped_its_tier(tmp_path: Path, judge_models: str, said: bool) -> None:
    text = summarise(tmp_path, {"deterministic.log": ""}, judge_models)
    assert ("Not run: the judge model check failed" in text) is said


def test_the_summary_shows_the_whole_triage_report(tmp_path: Path) -> None:
    report = ["==== groundtruth run report ====", *(f"line {i}" for i in range(60)), "== 1 failed, 59 passed =="]
    text = summarise(tmp_path, {"deterministic.log": "", "triage.log": "\n".join(report) + "\n"}, "success")
    assert "### Triage classification" in text and "line 59" in text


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
