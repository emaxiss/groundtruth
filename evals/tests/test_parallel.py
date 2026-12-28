"""The judge and triage tiers with several cases in flight, end to end: pytest against a stub of the app."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from child import LIMIT_S, run_child
from stub_app import ROOT, StubApp, newest_report, run_tier, running, start_tier

from harness.contract import DISCLAIMER
from harness.dataset import DATASET, TRIAGE_TICKETS
from harness.judge import CLAIM_RULES, VERDICT_RULES, load_goldens

JUDGE = ("test_judge.py", "judge and not agreement")
TRIAGE = ("test_triage.py", "triage")
GOLDENS = {g.input: n for n, g in enumerate(load_goldens(DATASET), 1)}
IDS = {g.additional_metadata["id"]: n for n, g in enumerate(load_goldens(DATASET), 1)}


@pytest.fixture
def app() -> Iterator[StubApp]:
    with running() as server:
        server.chat = numbered_answer
        server.judge = right_scores
        server.triage = classified
        yield server


def classified(ticket: dict[str, Any]) -> dict[str, Any]:
    label = next(t.expected for t in TRIAGE_TICKETS if t.input["subject"] == ticket["subject"])
    return {
        **{field: v[0] if isinstance(v, list) else v for field, v in label.items()},
        "refund_eligible": False,
        "suggested_reply": "Thanks for writing.",
        "confidence": 0.9,
    }


def numbered_answer(body: dict[str, Any]) -> dict[str, Any]:
    """An answer that says which golden it belongs to, so each judge call can be traced back to its case."""
    return {"answer": f"Answer {GOLDENS[body['message']]}.\n\n{DISCLAIMER}"}


def right_scores(prompt: str) -> tuple[str, str]:
    n = case_number(prompt)
    if prompt.startswith(CLAIM_RULES):
        content = f'{{"claims": ["Answer {n}."]}}'
    elif prompt.startswith(VERDICT_RULES):
        content = '{"verdicts": [{"verdict": "yes"}]}'
    else:
        content = '{"score": 10, "reason": "matches"}'
    return f"judge-{n}:free", content


def case_number(prompt: str) -> int:
    [n] = set(re.findall(r"Answer (\d+)\.", prompt))
    return int(n)


class Gauge:
    """How many requests were being answered at once, at most."""

    def __init__(self, app: StubApp, seconds: float) -> None:
        self.app, self.seconds, self.now, self.peak = app, seconds, 0, 0

    def wait(self) -> None:
        with self.app.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(self.seconds)
        with self.app.lock:
            self.now -= 1


@pytest.mark.parametrize("workers", [1, 3])
def test_no_more_cases_run_at_once_than_asked_for(app: StubApp, tmp_path: Path, workers: int) -> None:
    gauge = Gauge(app, 0.03)

    def slow(ticket: dict[str, Any]) -> dict[str, Any]:
        gauge.wait()
        return classified(ticket)

    app.triage = slow
    code, _, report = run_tier(app, *TRIAGE, tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY=str(workers))
    assert code == 0
    assert gauge.peak == workers
    assert app.calls == report["totals"]["passed"] == 96


def test_the_other_tiers_stay_sequential(app: StubApp, tmp_path: Path) -> None:
    gauge = Gauge(app, 0.03)

    def slow(body: dict[str, Any]) -> dict[str, Any]:
        gauge.wait()
        return {"answer": "wrong, but an answer"}

    app.chat = slow
    run_tier(app, "test_heldout.py", "heldout", tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY="3")
    assert gauge.peak == 1


def test_only_the_named_cases_run(app: StubApp, tmp_path: Path) -> None:
    names = [t.id for t in TRIAGE_TICKETS[5:10]]
    _, _, report = run_tier(
        app, *TRIAGE, tmp_path, repeats=3, GROUNDTRUTH_EVAL_CONCURRENCY="3", GROUNDTRUTH_EVAL_CASES=",".join(names)
    )
    assert app.calls == 5
    assert sorted(c["id"] for c in report["cases"]) == sorted(names)


# Every case waits its turn behind up to three others here, and that wait is not its own work.
def test_requests_are_paced_across_all_cases_and_a_duration_leaves_out_the_queue(app: StubApp, tmp_path: Path) -> None:
    slow, *quick = TRIAGE_TICKETS[:8]

    def answer(ticket: dict[str, Any]) -> dict[str, Any]:
        time.sleep(1.2 if ticket["subject"] == slow.input["subject"] else 0.05)
        return classified(ticket)

    app.triage = answer
    _, _, report = run_tier(
        app,
        *TRIAGE,
        tmp_path,
        GROUNDTRUTH_EVAL_CONCURRENCY="4",
        GROUNDTRUTH_EVAL_DELAY_MS="300",
        GROUNDTRUTH_EVAL_CASES=",".join(t.id for t in (slow, *quick)),
    )
    gaps = [b - a for a, b in zip(app.asked_at, app.asked_at[1:], strict=False)]
    assert len(gaps) == 7
    assert min(gaps) > 0.25
    took = {c["id"]: c["duration_ms"] for c in report["cases"]}
    assert 1500 <= took[slow.id] < 2500
    assert all(350 <= took[t.id] < 900 for t in quick), took


def test_every_case_names_the_judge_that_scored_it(app: StubApp, tmp_path: Path) -> None:
    def scores(prompt: str) -> tuple[str, str]:
        # Uneven, so the calls of different cases overlap in every order.
        time.sleep(0.05 * (1 + case_number(prompt) % 3))
        return right_scores(prompt)

    app.judge = scores
    code, output, report = run_tier(app, *JUDGE, tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY="4")
    assert code == 0, output
    assert report["totals"]["passed"] == 12
    assert {c["id"]: c["scores"]["judge_model"] for c in report["cases"]} == {
        id: f"judge-{n}:free" for id, n in IDS.items()
    }


@pytest.mark.parametrize(("tier", "total"), [(JUDGE, 12), (TRIAGE, 96)], ids=["judge", "triage"])
def test_a_provider_that_is_down_gets_no_new_cases(
    app: StubApp, tmp_path: Path, tier: tuple[str, str], total: int
) -> None:
    app.chat = app.triage = lambda body: None
    code, output, report = run_tier(app, *tier, tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY="3")
    assert code != 0
    # The third unanswered case stops the tier. At most two others are in flight by then.
    assert 3 <= app.calls <= 5
    assert report["totals"]["rate_limited"] >= 3
    assert report["totals"]["total"] == total
    assert report["totals"]["skipped"] == total - report["totals"]["rate_limited"]
    assert "case runs were rate limited or unavailable" in report["stopped_early"]
    assert report["cases"][-1]["message"] == f"not run: {report['stopped_early']}"
    assert "stopped early:" in output


# One case per slot hangs, the first of them ahead of cases that finish.
@pytest.mark.parametrize(
    ("tier", "workers", "hanging"),
    [(JUDGE, 3, {1, 5, 8}), (JUDGE, 1, {3}), (TRIAGE, 3, {1, 5, 8})],
    ids=["judge", "judge-sequential", "triage"],
)
def test_an_interrupted_tier_reports_every_finished_case_and_exits(
    app: StubApp, tmp_path: Path, tier: tuple[str, str], workers: int, hanging: set[int]
) -> None:
    stuck: set[int] = set()

    def maybe_hang(n: int) -> None:
        if n in hanging:
            stuck.add(n)
            app.over.wait(60)

    def scores(prompt: str) -> tuple[str, str]:
        maybe_hang(case_number(prompt))
        return right_scores(prompt)

    def classify(ticket: dict[str, Any]) -> dict[str, Any]:
        maybe_hang(next(n for n, t in enumerate(TRIAGE_TICKETS, 1) if t.input["subject"] == ticket["subject"]))
        return classified(ticket)

    app.judge, app.triage = scores, classify
    with start_tier(app, *tier, tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY=str(workers)) as process:
        # A slot is refilled only after its last case is reported, so with every slot stuck the rest is reported.
        deadline = time.monotonic() + 20
        while stuck != hanging and time.monotonic() < deadline:
            time.sleep(0.02)
        assert stuck == hanging
        time.sleep(0.2)
        interrupted = time.monotonic()
        # More than once, as when `timeout` signals the process group and pnpm passes its own copy on.
        while process.poll() is None and time.monotonic() - interrupted < 10:
            process.send_signal(signal.SIGINT)
            time.sleep(0.01)
        took = time.monotonic() - interrupted
        output, _ = process.communicate(timeout=10)
    assert took < 5
    assert process.returncode == 2, output
    report = newest_report(tmp_path)
    finished = max(hanging) - len(hanging)
    assert report["totals"]["passed"] == finished
    assert report["totals"]["skipped"] == report["totals"]["total"] - finished
    messages = Counter(c["message"] for c in report["cases"] if c["outcome"] == "skipped")
    assert messages == {"not run: the tier stopped before this case": report["totals"]["skipped"]}


OUTCOMES = """
import pytest
from harness.dataset import CASES
from harness.http import ProviderUnavailable, RateLimited
from harness.judge import JudgeError, RateLimited as JudgeRateLimited

RAISES = [
    None, RateLimited("throttled"), None, ProviderUnavailable("down"), None, JudgeError("no score"),
    TimeoutError("too slow"), None, JudgeRateLimited("judge throttled"), None, AssertionError("wrong"),
    ValueError("bug"),
]

@pytest.mark.concurrent
@pytest.mark.parametrize("case", CASES[: len(RAISES) + 1], ids=lambda c: c.id)
def test_outcome(case, record_property):
    record_property("served_model", case.id)
    n = CASES.index(case)
    if n == len(RAISES):
        pytest.skip("not today")
    if RAISES[n]:
        raise RAISES[n]
    record_property("score", 0.7)
"""


def run_suite(
    tmp_path: Path, source: str, workers: str, options: Sequence[str] = ()
) -> subprocess.CompletedProcess[str]:
    """Run a suite written for one test, with the harness's plugins and nothing else."""
    suite = tmp_path / "test_suite.py"
    suite.write_text(source, encoding="utf-8")
    return run_child(
        [sys.executable, "-m", "pytest", "-c", "evals/pyproject.toml", "--rootdir", str(tmp_path), str(suite)]
        + ["-p", "harness.reporting", "-p", "harness.parallel", "-p", "no:cacheprovider", *options],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": "evals",
            "GROUNDTRUTH_RESULTS_DIR": str(tmp_path / workers),
            "GROUNDTRUTH_EVAL_CONCURRENCY": workers,
        },
    )


def test_every_kind_of_failure_is_classified_as_in_a_sequential_run(tmp_path: Path) -> None:
    cases = []
    for workers in ("1", "3"):
        run_suite(tmp_path, OUTCOMES, workers)
        cases.append({c["id"]: {**c, "duration_ms": 0} for c in newest_report(tmp_path / workers)["cases"]})
    sequential, parallel = cases
    assert parallel == sequential
    assert Counter(c["outcome"] for c in parallel.values()) == {
        "passed": 5,
        "failed": 2,
        "rate_limited": 2,
        "unavailable": 1,
        "skipped": 3,
    }


SETUP_FAILS = """
import pytest
from harness.dataset import CASES

@pytest.fixture
def broken():
    raise RuntimeError("no judge")

@pytest.mark.concurrent
@pytest.mark.parametrize("case", CASES[:10], ids=lambda c: c.id)
def test_case(case, broken):
    pass
"""


@pytest.mark.parametrize(("options", "errors"), [([], 10), (["--maxfail=2"], 2)], ids=["all", "maxfail"])
def test_a_setup_that_always_fails_ends_the_run(tmp_path: Path, options: list[str], errors: int) -> None:
    out = run_suite(tmp_path, SETUP_FAILS, "3", options)
    assert out.returncode == 1
    assert f"{errors} errors in" in out.stdout
    assert newest_report(tmp_path / "3")["totals"]["skipped"] == 10


@pytest.mark.parametrize("value", ["0", "-1", "two", "1.5"])
def test_a_concurrency_that_makes_no_sense_stops_the_run_before_any_call(
    app: StubApp, tmp_path: Path, value: str
) -> None:
    with start_tier(app, *TRIAGE, tmp_path, GROUNDTRUTH_EVAL_CONCURRENCY=value) as process:
        output, _ = process.communicate(timeout=LIMIT_S)
    assert process.returncode == pytest.ExitCode.USAGE_ERROR
    assert f"GROUNDTRUTH_EVAL_CONCURRENCY must be a whole number of at least 1, not '{value}'" in output
    assert app.calls == 0
