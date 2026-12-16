#!/usr/bin/env python3
"""Summarise judge scores across the most recent judge-tier reports.

Prints, per case and metric, the min / mean / max over the runs, and the
lowest score seen anywhere. Thresholds should sit at or below that floor
for a set of runs the author has read and agrees with; a threshold above
it would fail an answer the judge itself approved on another day.

Usage: python3 evals/tools/judge_spread.py [--runs N] [--dir evals/results]
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

METRICS = ("relevancy", "correctness", "groundedness")


def load_judge_reports(results_dir: Path, runs: int) -> list[dict[str, Any]]:
    reports = []
    for path in sorted(results_dir.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("tier") == "judge":
            data["_path"] = path.name
            reports.append(data)
        if len(reports) == runs:
            break
    return list(reversed(reports))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parents[1] / "results"))
    args = ap.parse_args()

    reports = load_judge_reports(Path(args.dir), args.runs)
    if not reports:
        print("no judge-tier reports found")
        return 1

    per_case: dict[str, dict[str, list[float]]] = {}
    runs_per_case: dict[str, int] = {}
    judges: set[str] = set()
    for r in reports:
        for c in r["cases"]:
            s = c.get("scores") or {}
            scored = {m: float(s[m]) for m in METRICS if s.get(m) is not None}
            if not scored:
                continue
            judges.add(s.get("judge_model") or "?")
            runs_per_case[c["id"]] = runs_per_case.get(c["id"], 0) + 1
            bucket = per_case.setdefault(c["id"], {m: [] for m in METRICS})
            for metric, value in scored.items():
                bucket[metric].append(value)

    print(f"{len(reports)} judge run(s): {', '.join(r['_path'] for r in reports)}")
    print(f"judge model(s): {', '.join(sorted(judges))}")
    print(f"{'case':<13} " + " ".join(f"{m + ' min/mean/max':<26}" for m in METRICS) + " n")
    for case_id, scores in sorted(per_case.items()):
        cols = [f"{min(v):.2f} / {statistics.mean(v):.2f} / {max(v):.2f}" if v else "-" for v in scores.values()]
        print(f"{case_id:<13} " + " ".join(f"{c:<26}" for c in cols) + f" {runs_per_case[case_id]}")
    floors = {m: min((v for s in per_case.values() for v in s[m]), default=None) for m in METRICS}
    print("\nlowest observed: " + ", ".join(f"{m} {v:.2f}" for m, v in floors.items() if v is not None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
