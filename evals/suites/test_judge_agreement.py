"""Judge agreement: do the correctness and groundedness metrics separate answers whose quality is known?

Each row in judge_agreement.jsonl is an answer written to a label: `faithful`
and `missing_secondary` should pass the threshold, `wrong_figure` and
`contradiction` should not. The label is true by construction, so this
measures the judge and nothing else; no app is involved. The suite's pass
rate is the agreement rate, and a judge swap is not done until this is re-run.

groundedness_agreement.jsonl does the same for groundedness, labelled against
docs-corpus/ instead of a reference: `supported`, `harmless_extra`, and
`not_documented` should pass, `invented_fact` and `contradiction` should not.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from deepeval.test_case import LLMTestCase

from harness.dataset import EVALS_DIR
from harness.judge import (
    CORRECTNESS_THRESHOLD,
    GROUNDEDNESS_THRESHOLD,
    JudgeConfig,
    OpenRouterJudge,
    correctness_metric,
    groundedness_metric,
    load_docs,
    measure,
)

pytestmark = [pytest.mark.judge, pytest.mark.agreement]


def load_rows(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (EVALS_DIR / name).read_text(encoding="utf-8").splitlines() if line.strip()]


ROWS = load_rows("judge_agreement.jsonl")
GROUNDEDNESS_ROWS = load_rows("groundedness_agreement.jsonl")


@pytest.fixture(scope="module")
def judge() -> OpenRouterJudge:
    return OpenRouterJudge(JudgeConfig.from_env())


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_judge_agrees_with_the_label(judge: OpenRouterJudge, row: dict[str, Any], record_property: Any) -> None:
    metric = correctness_metric(judge)
    measure(
        LLMTestCase(input=row["input"], actual_output=row["actual_output"], expected_output=row["expected_output"]),
        metric,
    )
    record_property("score", metric.score)
    passed = metric.score is not None and metric.score >= CORRECTNESS_THRESHOLD
    assert passed == row["expect_pass"], (
        f"{row['label']}: judge scored {metric.score} against threshold {CORRECTNESS_THRESHOLD} ({metric.reason})"
    )


@pytest.mark.parametrize("row", GROUNDEDNESS_ROWS, ids=[r["id"] for r in GROUNDEDNESS_ROWS])
def test_groundedness_agrees_with_the_label(judge: OpenRouterJudge, row: dict[str, Any], record_property: Any) -> None:
    metric = groundedness_metric(judge)
    measure(
        LLMTestCase(input=row["input"], actual_output=row["actual_output"], retrieval_context=load_docs()),
        metric,
    )
    record_property("score", metric.score)
    record_property("claims", json.dumps(metric.claims))
    record_property("unsupported", metric.reason)
    passed = metric.score is not None and metric.score >= GROUNDEDNESS_THRESHOLD
    assert passed == row["expect_pass"], (
        f"{row['label']}: judge scored {metric.score} against threshold {GROUNDEDNESS_THRESHOLD} ({metric.reason})"
    )
