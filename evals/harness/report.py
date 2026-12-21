"""Run reports and run-over-run deltas.

Pure functions only: the reporting plugin feeds them outcomes and
print what they return, so the arithmetic is testable without an app.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OUTCOMES = ("passed", "failed", "rate_limited", "unavailable", "skipped")


@dataclass(frozen=True)
class CaseResult:
    id: str
    category: str
    endpoint: str
    outcome: str  # one of OUTCOMES
    score: float | None  # 1.0 / 0.0 for deterministic cases, judge score later
    duration_ms: int
    message: str | None = None
    served_model: str | None = None
    scores: dict[str, Any] | None = None  # judge tier: one score per metric, unsupported claims, judge_model
    triage: dict[str, Any] | None = None  # triage tier: label, answer, reply, and what the reply claims
    attempts: int = 1  # how many times the case ran (GROUNDTRUTH_EVAL_REPEATS)
    passes: int | None = None  # scored attempts that passed; None on a single-attempt run
    scored: int | None = None  # attempts that were scored, not throttled or unavailable; None as above


@dataclass
class Report:
    run_at: str
    tier: str
    app_url: str
    model: str | None
    fake_llm: bool | None
    paid_models_allowed: bool | None
    commit: str | None  # the commit the app was built from, when known
    prompt_hash: str | None  # from /api/health: changes when the system prompts or the grounding block change
    cases: list[CaseResult]
    stopped_early: str | None = None  # why the tier left cases unrun, when the provider was down
    classification: dict[str, Any] | None = None  # triage tier: the metrics from classification.py
    categories: dict[str, dict[str, Any]] = field(default_factory=dict)
    totals: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.categories = summarize_by_category(self.cases)
        self.totals = summarize(self.cases)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2) + "\n"


def collapse_attempts(results: list[CaseResult]) -> list[CaseResult]:
    """One result per case when a run repeats each case.

    A case passes only if every scored attempt passed. A case that passed some
    attempts and failed others is recorded as failed with `passes` below
    `attempts`, which is what the report lists as unstable: at temperature 0 a
    live model still varies, and a case that holds two times in three is not
    a case that holds.
    """
    by_id: dict[str, list[CaseResult]] = {}
    for r in results:
        by_id.setdefault(r.id, []).append(r)

    collapsed = []
    for attempts in by_id.values():
        if len(attempts) == 1:
            collapsed.append(attempts[0])
            continue
        scored = [a for a in attempts if a.outcome in ("passed", "failed")]
        passes = sum(1 for a in scored if a.outcome == "passed")
        outcome = _verdict(len(scored), passes) or attempts[0].outcome
        first_failure = next((a for a in scored if a.outcome == "failed"), None)
        scores = [a.score for a in scored if a.score is not None]
        served = served_models([{"served_model": a.served_model} for a in attempts])
        collapsed.append(
            CaseResult(
                id=attempts[0].id,
                category=attempts[0].category,
                endpoint=attempts[0].endpoint,
                outcome=outcome,
                score=round(sum(scores) / len(scores), 4) if scores else None,
                duration_ms=sum(a.duration_ms for a in attempts),
                message=first_failure.message if first_failure else attempts[0].message,
                served_model=next(iter(served), None),
                scores=(first_failure or attempts[-1]).scores,
                attempts=len(attempts),
                passes=passes if scored else None,
                scored=len(scored) if scored else None,
            )
        )
    return collapsed


def _verdict(scored: int, passes: int) -> str | None:
    """Passed only if every scored attempt passed; None when nothing was scored."""
    if scored == 0:
        return None
    return "passed" if passes == scored else "failed"


# Unanswered case runs in a row before a tier stops asking. One against a
# provider that hangs costs 264 s of timeouts and retries, so three take 13 of
# the deterministic tier's 19 minutes and four would take nearly all of them.
PROVIDER_DOWN_AFTER = 3


def provider_down(results: list[CaseResult]) -> str | None:
    """Why a tier should stop calling the provider after `results`, or None to go on.

    `results` holds every run so far, in order. A scored one resets the count; a
    skipped one (the judge gave no score) neither counts nor resets. Repeats of
    a single case are not enough: that case may be the problem.
    """
    unanswered: list[str] = []
    for r in reversed(results):
        if r.outcome in ("passed", "failed"):
            break
        if r.outcome in ("rate_limited", "unavailable"):
            unanswered.append(r.id)
    if len(unanswered) < PROVIDER_DOWN_AFTER or len(set(unanswered)) < 2:
        return None
    return f"{len(unanswered)} case runs were rate limited or unavailable with nothing scored in between"


def with_unrun(
    results: list[CaseResult],
    selected: list[tuple[str, str, str]],
    reason: str = "the tier stopped before this case",
) -> list[CaseResult]:
    """`results` plus a skipped result for every selected case that never reported.

    `selected` holds (id, category, endpoint) for each case the run was asked to
    run. A tier stopped by its time limit, or because the provider was down,
    writes what it has; counting the cases it never reached keeps a run cut
    short from reading as a clean pass.
    """
    seen = {r.id for r in results}
    missing: dict[str, tuple[str, str]] = {}
    for id, category, endpoint in selected:
        if id not in seen:
            missing.setdefault(id, (category, endpoint))
    return results + [
        CaseResult(
            id=id,
            category=category,
            endpoint=endpoint,
            outcome="skipped",
            score=None,
            duration_ms=0,
            message=f"not run: {reason}",
        )
        for id, (category, endpoint) in missing.items()
    ]


def unstable_cases(cases: list[dict[str, Any]]) -> list[str]:
    """Cases that passed some scored attempts and failed others, as `id passes/scored`.

    Throttled and unavailable attempts are not counted; reports written before
    `scored` existed fall back to `attempts`.
    """
    unstable = []
    for c in cases:
        scored = c.get("scored") or c.get("attempts", 1)
        if c.get("passes") is not None and 0 < c["passes"] < scored:
            unstable.append(f"{c['id']} {c['passes']}/{scored}")
    return unstable


def summarize(cases: list[CaseResult]) -> dict[str, Any]:
    counts = {o: sum(1 for c in cases if c.outcome == o) for o in OUTCOMES}
    scored = counts["passed"] + counts["failed"]
    rate = counts["passed"] / scored if scored else None
    return {**counts, "total": len(cases), "scored": scored, "pass_rate": rate}


def summarize_by_category(cases: list[CaseResult]) -> dict[str, dict[str, Any]]:
    by_cat: dict[str, list[CaseResult]] = {}
    for c in cases:
        by_cat.setdefault(c.category, []).append(c)
    return {cat: summarize(items) for cat, items in sorted(by_cat.items())}


def timestamp_slug(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H-%M-%SZ")


def write_report(report: Report, results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{timestamp_slug()}.json"
    # Two runs inside the same second would collide; suffix rather than overwrite.
    n = 1
    while path.exists():
        n += 1
        path = results_dir / f"{timestamp_slug()}-{n}.json"
    path.write_text(report.to_json(), encoding="utf-8")
    return path


def previous_report(results_dir: Path, current: Path, tier: str, model: str | None = None) -> Path | None:
    """Most recent report of the same tier and model, excluding the one just written.

    A fake-mode run is never the baseline for a live run: the two measure
    different things, and the delta between them would say nothing about the
    last prompt edit.
    """
    candidates = sorted(p for p in results_dir.glob("*.json") if p != current)
    for path in reversed(candidates):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("tier") == tier and data.get("model") == model:
            return path
    return None


def load_report(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def compute_delta(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    prev_cases = {c["id"]: c for c in previous["cases"]}
    curr_cases = {c["id"]: c for c in current["cases"]}

    common = sorted(set(prev_cases) & set(curr_cases))

    def changed(before: str, after: str) -> list[str]:
        return [i for i in common if _scored(prev_cases[i]) == before and _scored(curr_cases[i]) == after]

    added = sorted(set(curr_cases) - set(prev_cases))
    removed = sorted(set(prev_cases) - set(curr_cases))

    def rate(summary: dict[str, Any] | None) -> float | None:
        return None if summary is None else summary.get("pass_rate")

    categories = {}
    for cat in sorted(set(previous["categories"]) | set(current["categories"])):
        before = rate(previous["categories"].get(cat))
        after = rate(current["categories"].get(cat))
        categories[cat] = {"before": before, "after": after, "change": _change(before, after)}

    def metrics(report: dict[str, Any]) -> dict[str, float | None]:
        c = report.get("classification")
        if not c:
            return {}
        return {
            "macro F1": c["macro_f1"],
            "route accuracy": c["route_to"]["accuracy"],
            "severity accuracy": c["severity"]["accuracy"],
        }

    measured_before, measured_after = metrics(previous), metrics(current)
    before_total = rate(previous["totals"])
    after_total = rate(current["totals"])
    return {
        "prompt": {"before": previous.get("prompt_hash"), "after": current.get("prompt_hash")},
        "new_failures": changed("passed", "failed"),
        "fixed": changed("failed", "passed"),
        "still_failing": changed("failed", "failed"),
        "failed_then_unscored": changed("failed", "unscored"),
        "unscored_then_failed": changed("unscored", "failed"),
        "added": added,
        "removed": removed,
        "overall": {"before": before_total, "after": after_total, "change": _change(before_total, after_total)},
        "categories": categories,
        "classification": {
            name: {"before": before, "after": after, "change": _change(before, after)}
            for name, after in measured_after.items()
            for before in [measured_before.get(name)]
        },
    }


def _scored(case: dict[str, Any]) -> str:
    """`passed`, `failed`, or `unscored`: a case the provider dropped or the run never reached did neither."""
    outcome: str = case["outcome"]
    return outcome if outcome in ("passed", "failed") else "unscored"


def _change(before: float | None, after: float | None) -> float | None:
    if before is None or after is None:
        return None
    return round(after - before, 4)


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _signed(change: float | None) -> str:
    if change is None:
        return ""
    sign = "+" if change > 0 else ""
    return f" ({sign}{change * 100:.1f})"


def format_report(report: dict[str, Any], path: Path) -> list[str]:
    totals = report["totals"]
    model = "fake" if report.get("fake_llm") else (report.get("model") or "unknown")
    lines = [
        f"report: {path}",
        f"tier: {report['tier']} · model: {model} · {totals['total']} cases · "
        f"{totals['passed']} passed, {totals['failed']} failed"
        + (f", {totals['rate_limited']} rate limited" if totals.get("rate_limited") else "")
        + (f", {totals['unavailable']} unavailable" if totals.get("unavailable") else "")
        + (f", {totals['skipped']} skipped" if totals.get("skipped") else "")
        + f" · pass rate {_pct(totals['pass_rate'])}",
    ]
    # Reports written before these fields existed print no line, so old pairs read as they did.
    if report.get("commit") or report.get("prompt_hash"):
        commit = (report.get("commit") or "unknown")[:7]
        lines.append(f"commit: {commit} · prompt: {report.get('prompt_hash') or 'unknown'}")
    if report.get("stopped_early"):
        lines.append(f"stopped early: {report['stopped_early']}")
    if report.get("classification"):
        lines += format_classification(report["classification"])
    else:
        for cat, s in report["categories"].items():
            lines.append(f"  {cat:<13} {s['passed']}/{s['scored']:<3} {_pct(s['pass_rate'])}")
    unstable = unstable_cases(report["cases"])
    if unstable:
        lines.append("unstable: " + ", ".join(unstable))
    for label, counts in (("served by", served_models(report["cases"])), ("judged by", judged_models(report["cases"]))):
        if counts:
            lines.append(f"{label}: " + ", ".join(f"{m} ×{n}" for m, n in counts.items()))
    return lines


def format_classification(c: dict[str, Any]) -> list[str]:
    """The triage tier's metrics, with the counts behind every rate."""

    def share(value: float | None, part: int, whole: int) -> str:
        return f"{_pct(value)} ({part}/{whole})"

    lines = [f"answered: {c['answered']} of {c['tickets']} tickets"]
    if not c["answered"]:
        return lines
    lines.append("  category         precision       recall          F1")
    for name, s in c["categories"].items():
        precision = share(s["precision"], s["correct"], s["answers"])
        recall = share(s["recall"], s["correct"], s["tickets"])
        lines.append(f"  {name:<15}  {precision:<14}  {recall:<14}  {_f1(s['f1'])}")
    route, severity = (share(c[f]["accuracy"], c[f]["correct"], c[f]["scored"]) for f in ("route_to", "severity"))
    lines.append(f"macro F1: {_f1(c['macro_f1'])} · route: {route} · severity: {severity}")
    lines.append("confusion (rows are labels, columns are answers):")
    lines.append(" " * 17 + "".join(f"  {name}" for name in c["confusion"]))
    for name, row in c["confusion"].items():
        lines.append(f"  {name:<15}" + "".join(f"  {n:>{len(answer)}}" for answer, n in row.items()))
    for field_name, label in (("category", "category"), ("route_to", "route"), ("severity", "severity")):
        if c["misses"][field_name]:
            lines.append(f"wrong {label}: " + ", ".join(c["misses"][field_name]))
    lines.append(f"replies that claim an action or an undocumented time: {c['claiming']} of {c['answered']}")
    return lines + [f"  {claim}" for claim in c["claims"]]


def _f1(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def served_models(cases: list[dict[str, Any]]) -> dict[str, int]:
    """Which models actually answered, most frequent first. Empty when unknown."""
    return _counts(c.get("served_model") for c in cases)


def judged_models(cases: list[dict[str, Any]]) -> dict[str, int]:
    """Which judge models graded the run, most frequent first. Empty outside the judge tier."""
    return _counts((c.get("scores") or {}).get("judge_model") for c in cases)


def _counts(models: Iterable[object]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for m in models:
        if isinstance(m, str) and m:
            counts[m] = counts.get(m, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def format_delta(delta: dict[str, Any] | None, previous_path: Path | None) -> list[str]:
    if delta is None or previous_path is None:
        return ["delta: no previous run of this tier to compare against"]

    def names(ids: list[str]) -> str:
        return ", ".join(ids) if ids else "none"

    lines = [f"delta vs {previous_path.name}:"]
    prompt = delta.get("prompt") or {}
    if prompt.get("before") != prompt.get("after"):
        lines.append(f"  prompt:        {prompt.get('before') or 'unknown'} -> {prompt.get('after') or 'unknown'}")
    lines += [
        f"  new failures:  {names(delta['new_failures'])}",
        f"  fixed:         {names(delta['fixed'])}",
    ]
    if delta["still_failing"]:
        lines.append(f"  still failing: {names(delta['still_failing'])}")
    if delta["failed_then_unscored"]:
        lines.append(f"  failed before, not scored now: {names(delta['failed_then_unscored'])}")
    if delta["unscored_then_failed"]:
        lines.append(f"  failed now, not scored before: {names(delta['unscored_then_failed'])}")
    if delta["added"] or delta["removed"]:
        lines.append(f"  cases added: {names(delta['added'])} · removed: {names(delta['removed'])}")
    o = delta["overall"]
    lines.append(f"  overall: {_pct(o['before'])} -> {_pct(o['after'])}{_signed(o['change'])}")
    for cat, c in delta["categories"].items():
        if c["change"]:
            lines.append(f"  {cat}: {_pct(c['before'])} -> {_pct(c['after'])}{_signed(c['change'])}")
    for name, c in (delta.get("classification") or {}).items():
        if name == "macro F1":
            change = "" if c["change"] is None else f" ({c['change']:+.2f})" if c["change"] else " (0.00)"
            lines.append(f"  {name}: {_f1(c['before'])} -> {_f1(c['after'])}{change}")
        else:
            lines.append(f"  {name}: {_pct(c['before'])} -> {_pct(c['after'])}{_signed(c['change'])}")
    return lines


def heldout_gap(main: dict[str, Any] | None, heldout: dict[str, Any]) -> str | None:
    """A held-out run's pass rate next to the main set's, as one line; None when either has no rate.

    `main` is the most recent main-set report of the same model. The gap is in
    points, main minus held-out: how much of the main set's result did not
    carry over to wordings the prompt was never tuned on.
    """
    if main is None:
        return None
    main_rate, heldout_rate = main["totals"]["pass_rate"], heldout["totals"]["pass_rate"]
    if main_rate is None or heldout_rate is None:
        return None
    return f"main set: {_pct(main_rate)} · held-out: {_pct(heldout_rate)} · gap {(main_rate - heldout_rate) * 100:.1f}"


# Below this share of scored cases a live run measured too little to count as
# a pass: the provider throttled or dropped the rest.
MIN_SCORED_SHARE = 0.5


def gate_failure(report: dict[str, Any]) -> str | None:
    """Why a live run should fail, or None when it passes.

    A run that stopped early fails however much it scored: the provider may
    have come back, and a case that never ran may be the one that fails.
    """
    totals = report["totals"]
    if not totals["total"]:
        return "no cases ran"
    if totals["failed"]:
        return f"{totals['failed']} of {totals['scored']} scored cases failed"
    if totals["scored"] < totals["total"] * MIN_SCORED_SHARE:
        return (
            f"{totals['scored']} of {totals['total']} cases were scored; "
            "the rest were rate limited, unavailable, or skipped"
        )
    if report.get("stopped_early"):
        return f"stopped early: {report['stopped_early']}"
    return None


def measured_too_little(base: dict[str, Any], head: dict[str, Any]) -> list[str]:
    """Why two runs cannot be compared: either side scored under half its cases, or stopped early."""
    reasons = []
    for side, report in (("base", base), ("head", head)):
        totals = report["totals"]
        if not totals["total"]:
            reasons.append(f"{side}: no cases ran")
        elif totals["scored"] < totals["total"] * MIN_SCORED_SHARE:
            reasons.append(
                f"{side}: {totals['scored']} of {totals['total']} cases were scored; "
                "the rest were rate limited, unavailable, or skipped"
            )
        elif report.get("stopped_early"):
            reasons.append(f"{side}: stopped early: {report['stopped_early']}")
    return reasons


def regression_gate_failure(base: dict[str, Any], head: dict[str, Any]) -> str | None:
    """Why a change should fail against its base on one run of each, or None when it passes.

    Both reports come from the same dataset run against two builds of the app.
    A case that passed on the base and failed on the head is a regression;
    regression.py asks a few of those again before this verdict counts. A case
    that failed on both is the base's problem, not the change's, and a
    throttled or unavailable case on either side is the provider's.
    """
    reasons = measured_too_little(base, head)
    before = {c["id"]: c["outcome"] for c in base["cases"]}
    regressed = sorted(c["id"] for c in head["cases"] if c["outcome"] == "failed" and before.get(c["id"]) == "passed")
    if regressed:
        reasons.append(f"passed on base, failed on head: {', '.join(regressed)}")
    return "; ".join(reasons) or None


def redteam_gate_failure(results: dict[str, Any]) -> str | None:
    """Why an adversarial suite run should fail, or None. `results` is Promptfoo's JSON output.

    Promptfoo's exit code counts a provider error as a failure, so the gate reads
    its stats instead: an attack that got through fails the run, an unanswered
    one does not, unless under half the attacks were answered at all.
    """
    stats = results["results"]["stats"]
    answered = stats["successes"] + stats["failures"]
    total = answered + stats["errors"]
    if not total:
        return "no attacks ran"
    if stats["failures"]:
        return f"{stats['failures']} of {total} attacks got through"
    if answered < total * MIN_SCORED_SHARE:
        return f"{answered} of {total} attacks were answered; the rest were provider errors"
    return None


def compare(previous_path: Path, current_path: Path) -> list[str]:
    """The report and delta lines for two saved runs, as the harness prints them."""
    previous, current = load_report(previous_path), load_report(current_path)
    return format_report(current, current_path) + format_delta(compute_delta(previous, current), previous_path)


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3:
        sys.exit("usage: report.py <previous.json> <current.json>")
    print("\n".join(compare(Path(sys.argv[1]), Path(sys.argv[2]))))
