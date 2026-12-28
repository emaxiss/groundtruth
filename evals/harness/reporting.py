"""pytest plugin: records one outcome per case and writes the run report at session end."""

from __future__ import annotations

import os
import signal
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from harness.classification import classify
from harness.config import HEALTH_KEY, app_url, commit
from harness.dataset import CASES, DEFAULT_RESULTS_DIR, Case
from harness.report import (
    CaseResult,
    Report,
    collapse_attempts,
    compute_delta,
    format_delta,
    format_report,
    heldout_gap,
    load_report,
    previous_report,
    provider_down,
    with_unrun,
    write_report,
)

# Every parametrised case records an outcome. At session end the outcomes are
# written to evals/results/<timestamp>.json and compared with the previous run
# of the same tier and model. When the provider stops answering, the session
# stops early and the cases it never reached are written as not run.

RESULTS_KEY = pytest.StashKey[list[CaseResult]]()
REPORT_KEY = pytest.StashKey[list[str]]()
STOPPED_KEY = pytest.StashKey[str]()


def pytest_configure(config: pytest.Config) -> None:
    config.stash[RESULTS_KEY] = []
    config.stash[REPORT_KEY] = []


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, Any, None]:
    outcome = yield
    rep: pytest.TestReport = outcome.get_result()
    case = _case_of(item)
    if case is None:
        return
    if rep.when == "setup" and rep.skipped:
        # A fixture skipped the case before it ran (the held-out tier in fake mode).
        item.config.stash[RESULTS_KEY].append(
            CaseResult(
                id=case.id,
                category=case.category,
                endpoint=case.endpoint,
                outcome="skipped",
                score=None,
                duration_ms=0,
                message=_skip_reason(rep),
            )
        )
        return
    if rep.when != "call":
        return
    if call.excinfo is not None and call.excinfo.typename in ("JudgeError", "TimeoutError"):
        # The judge failed to score (or timed out), which says nothing about the agent.
        item.config.stash[RESULTS_KEY].append(
            CaseResult(
                id=case.id,
                category=case.category,
                endpoint=case.endpoint,
                outcome="skipped",
                score=None,
                duration_ms=int(rep.duration * 1000),
                message=f"judge error: {call.excinfo.value}"[:300],
                served_model=_text(dict(rep.user_properties).get("served_model")),
            )
        )
        return

    props: dict[str, Any] = dict(rep.user_properties)
    recorded = props.get("score")
    if rep.passed:
        result, message = "passed", props.get("rationale")
        score = float(recorded) if recorded is not None else 1.0
    elif rep.skipped:
        result, score, message = "skipped", None, _first_line(rep.longreprtext)
    elif call.excinfo is not None and call.excinfo.typename == "RateLimited":
        result, score, message = "rate_limited", None, str(call.excinfo.value)
    elif call.excinfo is not None and call.excinfo.typename == "ProviderUnavailable":
        result, score, message = "unavailable", None, str(call.excinfo.value)
    else:
        result, message = "failed", _failure_message(rep)
        # A judge-tier failure may have stopped before the correctness metric
        # ran; an unknown score on a failed case is recorded as 0.0.
        score = float(recorded) if recorded is not None else 0.0

    item.config.stash[RESULTS_KEY].append(
        CaseResult(
            id=case.id,
            category=case.category,
            endpoint=case.endpoint,
            outcome=result,
            score=score,
            duration_ms=int(rep.duration * 1000),
            message=message,
            served_model=props.get("served_model"),
            scores=props.get("scores"),
            triage=props.get("triage"),
        )
    )
    reason = provider_down(item.config.stash[RESULTS_KEY])
    if reason:
        item.config.stash[STOPPED_KEY] = reason
        item.session.shouldstop = f"stopped early: {reason}"


def _case_of(item: pytest.Item) -> Case | None:
    if not hasattr(item, "callspec"):
        return None
    case = item.callspec.params.get("case")
    golden = item.callspec.params.get("golden")
    if case is None and golden is not None:
        meta = getattr(golden, "additional_metadata", None) or {}
        case = next((c for c in CASES if c.id == meta.get("id")), None)
    return case if isinstance(case, Case) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _skip_reason(rep: pytest.TestReport) -> str | None:
    if isinstance(rep.longrepr, tuple):
        return str(rep.longrepr[2]).removeprefix("Skipped: ")[:300]
    return _first_line(rep.longreprtext)


def _first_line(text: str) -> str | None:
    return text.strip().splitlines()[0][:300] if text.strip() else None


def _failure_message(rep: pytest.TestReport) -> str | None:
    crash = getattr(rep.longrepr, "reprcrash", None)
    if crash is not None and crash.message:
        return str(crash.message).splitlines()[0][:300]
    return _first_line(rep.longreprtext) or "failed"


@pytest.hookimpl(tryfirst=True)
def pytest_keyboard_interrupt() -> None:
    # `timeout` signals the whole process group and pnpm passes its own copy on, so the same cut can arrive
    # again while the report is being written. One is enough.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    config = session.config
    items = [i for i in session.items if _case_of(i) is not None]
    cases = [c for c in map(_case_of, items) if c is not None]
    selected = [(c.id, c.category, c.endpoint) for c in cases]
    ran = config.stash.get(RESULTS_KEY, [])
    stopped = config.stash.get(STOPPED_KEY, None)
    results = with_unrun(ran, selected, stopped) if stopped else with_unrun(ran, selected)
    if not results:
        return
    health = config.stash.get(HEALTH_KEY, {})
    if all(c.source for c in cases):
        tier = "heldout"
    elif all(i.get_closest_marker("triage") for i in items):
        tier = "triage"
    elif "judge" in (config.option.markexpr or "") and "not judge" not in (config.option.markexpr or ""):
        tier = "judge"
    else:
        tier = "deterministic"
    results_dir = Path(os.environ.get("GROUNDTRUTH_RESULTS_DIR", DEFAULT_RESULTS_DIR))

    outcomes = collapse_attempts(results)
    report = Report(
        run_at=datetime.now(UTC).isoformat(timespec="seconds"),
        tier=tier,
        app_url=app_url(),
        model=health.get("model"),
        fake_llm=health.get("fake_llm"),
        paid_models_allowed=health.get("paid_models_allowed"),
        commit=commit(),
        prompt_hash=health.get("prompt_hash"),
        cases=outcomes,
        classification=classify(outcomes) if tier == "triage" else None,
        # A provider down only for the last cases cut nothing.
        stopped_early=stopped if len(results) > len(ran) else None,
    )
    path = write_report(report, results_dir)
    current = load_report(path)
    prev_path = previous_report(results_dir, path, tier, current.get("model"))
    delta = compute_delta(load_report(prev_path), current) if prev_path else None

    lines = config.stash[REPORT_KEY]
    lines.extend(format_report(current, _display_path(path)))
    if tier == "heldout":
        # Held-out runs are compared with each other; this line puts them next to the main set.
        main_path = previous_report(results_dir, path, "deterministic", current.get("model"))
        gap = heldout_gap(load_report(main_path) if main_path else None, current)
        if gap:
            lines.append(gap)
    lines.extend(format_delta(delta, prev_path))


def _display_path(path: Path) -> Path:
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path


def pytest_terminal_summary(terminalreporter: Any, exitstatus: int, config: pytest.Config) -> None:
    lines = config.stash.get(REPORT_KEY, [])
    if not lines:
        return
    terminalreporter.section("groundtruth run report")
    for line in lines:
        terminalreporter.write_line(line)
