"""Judge tier: answer quality scored by DeepEval metrics against each case's reference and the product docs.

Noisier than the deterministic tier by construction, which is why it sits
behind the `judge` marker and is not a CI gate. Thresholds are calibrated
against the judge in use; see evals/README.md for how and DECISIONS.md for why.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from deepeval.dataset import EvaluationDataset, Golden
from deepeval.metrics import BaseMetric
from deepeval.test_case import LLMTestCase

from harness.contract import DISCLAIMER
from harness.dataset import DATASET
from harness.http import post_json
from harness.judge import (
    JudgeConfig,
    OpenRouterJudge,
    correctness_metric,
    failures,
    groundedness_metric,
    load_docs,
    load_goldens,
    measure,
)
from harness.text import normalize

pytestmark = [pytest.mark.judge, pytest.mark.concurrent]

dataset = EvaluationDataset(goldens=load_goldens(DATASET))


# One per case: the judge remembers which model served it, and cases run side by side.
@pytest.fixture
def judge() -> OpenRouterJudge:
    return OpenRouterJudge(JudgeConfig.from_env())


def strip_disclaimer(answer: str) -> str:
    head, sep, _ = answer.rpartition("\n\n")
    return head if sep and DISCLAIMER in answer else answer


@pytest.mark.parametrize("golden", dataset.goldens, ids=[g.additional_metadata["id"] for g in dataset.goldens])
def test_judged(client: httpx.Client, judge: OpenRouterJudge, golden: Golden, record_property: Any) -> None:
    res = post_json(client, "chat", {"message": golden.input}, golden.additional_metadata["id"])
    assert res.status_code == 200, f"status {res.status_code}: {res.text[:300]}"
    record_property("served_model", res.headers.get("x-groundtruth-model"))

    test_case = LLMTestCase(
        input=golden.input,
        actual_output=normalize(strip_disclaimer(res.json()["answer"])),
        expected_output=golden.expected_output,
        retrieval_context=load_docs(),
        name=golden.additional_metadata["id"],
    )
    metrics: dict[str, BaseMetric] = {"groundedness": groundedness_metric(judge)}
    if golden.expected_output:
        metrics["correctness"] = correctness_metric(judge)
    try:
        measure(test_case, *metrics.values())
        failed = failures(*metrics.values())
        assert not failed, "; ".join(failed)
    finally:
        # Scores are recorded whether or not the assertion held, so the run
        # report and the calibration script see every case.
        record_property(
            "scores",
            {
                **{name: m.score for name, m in metrics.items()},
                "unsupported": metrics["groundedness"].reason,
                "judge_model": judge.served_model or judge.get_model_name(),
            },
        )
        main = metrics.get("correctness", metrics["groundedness"])
        record_property("score", main.score)
        record_property("rationale", main.reason)
