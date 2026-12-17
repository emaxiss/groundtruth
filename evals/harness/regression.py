"""The pull request gate: which new failures to ask again on both builds, and what the answers settle.

Usage, from evals/: python3 -m harness.regression plan|summary|gate <results dir>

The results dir holds the first run's reports in base/ and head/, and those of
the second asking in base-again/ and head-again/.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.report import compute_delta, load_report, measured_too_little, regression_gate_failure

# How often each new failure is asked again on each side, and how many of those
# the head must fail, and fail more often than the base, to confirm it. The odds
# are in DECISIONS.md.
ATTEMPTS = 5
CONFIRMED_AT = 2
# More new failures than this at once is not noise.
MAX_CASES = 5


@dataclass(frozen=True)
class Verdict:
    id: str
    kind: str  # confirmed, unconfirmed, or unsettled; only unconfirmed passes the gate
    line: str


def new_failures_to_ask(base: dict[str, Any], head: dict[str, Any]) -> list[str]:
    """Cases that passed on the base and failed on the head; none when the run fails whatever they answer."""
    new: list[str] = compute_delta(base, head)["new_failures"]
    return [] if len(new) > MAX_CASES or measured_too_little(base, head) else new


def confirmed(base_failed: int, head_failed: int) -> bool:
    return head_failed >= CONFIRMED_AT and head_failed > base_failed


def tally(report: dict[str, Any] | None, id: str) -> tuple[int, int]:
    """(failed, scored) attempts of one case."""
    case = next((c for c in report["cases"] if c["id"] == id), None) if report else None
    if case is None or case["outcome"] not in ("passed", "failed"):
        return 0, 0
    if case["attempts"] == 1:
        return int(case["outcome"] == "failed"), 1
    return case["scored"] - case["passes"], case["scored"]


def settle(id: str, base: dict[str, Any] | None, head: dict[str, Any] | None) -> Verdict:
    """What the second asking says about one new failure.

    An attempt that was not scored could have gone either way. The case is
    settled only when the verdict would be the same whichever way it went;
    otherwise the first failure stands.
    """
    base_failed, base_scored = tally(base, id)
    head_failed, head_scored = tally(head, id)
    counts = f"base {base_failed} of {base_scored} failed, head {head_failed} of {head_scored}"
    if confirmed(base_failed + ATTEMPTS - base_scored, head_failed):
        return Verdict(id, "confirmed", f"{id}: confirmed, {counts}")
    if not confirmed(base_failed, head_failed + ATTEMPTS - head_scored):
        return Verdict(id, "unconfirmed", f"{id}: unconfirmed, {counts}")
    why = ", ".join(
        f"{ATTEMPTS - scored} of {ATTEMPTS} {side} attempts not scored{_cut_short(report)}"
        for side, report, scored in (("base", base, base_scored), ("head", head, head_scored))
        if scored < ATTEMPTS
    )
    return Verdict(id, "unsettled", f"{id}: unsettled, {counts}; the first failure stands: {why}")


def _cut_short(report: dict[str, Any] | None) -> str:
    if report is None:
        return " (no report was written)"
    return f" (stopped early: {report['stopped_early']})" if report.get("stopped_early") else ""


def gate(
    base: dict[str, Any],
    head: dict[str, Any],
    base_again: dict[str, Any] | None,
    head_again: dict[str, Any] | None,
) -> tuple[str | None, list[Verdict]]:
    """Why a change should fail against its base, or None, and the verdict on every case asked again."""
    verdicts = [settle(id, base_again, head_again) for id in new_failures_to_ask(base, head)]
    if verdicts:
        return "; ".join(v.line for v in verdicts if v.kind != "unconfirmed") or None, verdicts
    reason = regression_gate_failure(base, head)
    if reason and len(compute_delta(base, head)["new_failures"]) > MAX_CASES:
        reason += f"; more than {MAX_CASES}, so none was asked again"
    return reason, []


def latest(folder: Path) -> dict[str, Any] | None:
    found = sorted(folder.glob("*.json"))
    return load_report(found[-1]) if found else None


def main(args: list[str]) -> int:
    if len(args) != 2 or args[0] not in ("plan", "summary", "gate"):
        sys.exit("usage: python3 -m harness.regression plan|summary|gate <results dir>")
    command, results = args[0], Path(args[1])
    base, head = latest(results / "base"), latest(results / "head")
    if command == "plan":
        # Step outputs. With a report missing there is nothing to ask, and the gate says so.
        cases = new_failures_to_ask(base, head) if base and head else []
        print(f"cases={','.join(cases)}\nattempts={ATTEMPTS}")
        return 0
    if base is None or head is None:
        missing = f"{'base' if base is None else 'head'}: no report was written"
        if command == "gate":
            sys.exit(missing)
        print(f"gate: failed, {missing}")
        return 0
    reason, verdicts = gate(base, head, latest(results / "base-again"), latest(results / "head-again"))
    if command == "summary":
        if verdicts:
            print(f"new failures, asked again {ATTEMPTS} times on each side:")
        for v in verdicts:
            print(f"  {v.line}")
        print("gate: passed" if reason is None else "gate: failed" if verdicts else f"gate: failed, {reason}")
        return 0
    for v in verdicts:
        if v.kind == "unconfirmed":
            print(f"::warning title=Unconfirmed new failure::{v.line}")
    if reason:
        sys.exit(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
