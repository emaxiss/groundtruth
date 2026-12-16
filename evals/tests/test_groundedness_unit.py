"""The groundedness metric against a stubbed judge, and the labelled rows it is measured on."""

from __future__ import annotations

import hashlib
import json
from collections import Counter

import httpx
import pytest
from deepeval.metrics import FaithfulnessMetric
from deepeval.metrics.faithfulness.faithfulness import FaithfulnessTemplate
from deepeval.test_case import LLMTestCase

from harness.dataset import EVALS_DIR
from harness.judge import (
    CLAIM_RULES,
    VERDICT_RULES,
    GroundednessTemplate,
    JudgeConfig,
    JudgeError,
    OpenRouterJudge,
    failures,
    groundedness_metric,
    load_docs,
    measure,
)

CFG = JudgeConfig(
    base_url="https://judge.test/v1", api_key="k", model="j/one:free", fallback_models=(), allow_paid=False
)
CLAIMS = ["Team costs $29 per user per month.", "Team includes a time tracker."]
ANSWER = LLMTestCase(
    input="What is in Team?",
    actual_output="Team costs $29 per user per month and includes a time tracker.",
    retrieval_context=load_docs(),
)


class Stub:
    """Answers each step of the metric by the key its prompt asks for, and keeps the prompts."""

    def __init__(self, *verdicts: dict[str, str]):
        self.prompts: dict[str, str] = {}
        self.replies = {
            "truths": {"truths": ["Team costs $29 per user per month."]},
            "claims": {"claims": CLAIMS},
            "verdicts": {"verdicts": list(verdicts)},
        }
        self.judge = OpenRouterJudge(
            CFG, client=httpx.Client(base_url=CFG.base_url, transport=httpx.MockTransport(self.answer))
        )

    def answer(self, req: httpx.Request) -> httpx.Response:
        prompt = json.loads(req.content)["messages"][0]["content"]
        [key] = [k for k in self.replies if f"""with the {k!r} key""" in prompt.replace('"', "'")]
        self.prompts[key] = prompt
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(self.replies[key])}}]})


YES = {"verdict": "yes"}
NOT_MENTIONED = {"verdict": "borderline", "reason": "The documentation does not mention a time tracker."}


def test_by_default_the_library_lets_a_claim_the_docs_never_mention_pass() -> None:
    metric = FaithfulnessMetric(model=Stub(YES, NOT_MENTIONED).judge, include_reason=False)
    measure(ANSWER, metric)
    assert metric.score == 1.0


def test_a_claim_the_docs_never_mention_lowers_the_score() -> None:
    metric = groundedness_metric(Stub(YES, NOT_MENTIONED).judge)
    measure(ANSWER, metric)
    assert metric.score == 0.5
    assert metric.reason == (
        "'Team includes a time tracker.' [borderline: The documentation does not mention a time tracker.]"
    )


# The score is a share, so a lower bar would let one invented fact through in a long answer.
def test_one_unsupported_claim_fails_however_long_the_answer_is() -> None:
    stub = Stub(*[YES] * 11, NOT_MENTIONED)
    stub.replies["claims"] = {"claims": [f"Fact {i}." for i in range(12)]}
    metric = groundedness_metric(stub.judge)
    measure(ANSWER, metric)
    assert metric.score == pytest.approx(11 / 12)
    [failure] = failures(metric)
    assert "Fact 11." in failure


def test_an_answer_the_docs_support_scores_one() -> None:
    metric = groundedness_metric(Stub(YES, YES).judge)
    measure(ANSWER, metric)
    assert metric.score == 1.0
    assert metric.reason is None


# The library divides by the verdicts it got, so a judge that returns none, or
# skips the invented claim, would score a perfect 1.0.
@pytest.mark.parametrize("verdicts", [[], [YES], [YES, YES, YES]], ids=["none", "short", "long"])
def test_a_judge_that_does_not_rule_on_every_claim_is_a_judge_error(verdicts: list[dict[str, str]]) -> None:
    metric = groundedness_metric(Stub(*verdicts).judge)
    with pytest.raises(JudgeError, match=f"{len(verdicts)} verdicts for 2 claims"):
        measure(ANSWER, metric)


# Stock, the library asks the judge to restate the docs as a list of facts on every case.
def test_claims_are_about_the_product_and_ruled_on_against_the_docs_as_written() -> None:
    stub = Stub(YES, YES)
    measure(ANSWER, groundedness_metric(stub.judge))
    assert sorted(stub.prompts) == ["claims", "verdicts"]
    assert all(doc in stub.prompts["verdicts"] for doc in load_docs())
    assert stub.prompts["claims"].startswith(CLAIM_RULES)
    assert stub.prompts["verdicts"].startswith(VERDICT_RULES)
    assert ANSWER.actual_output in stub.prompts["claims"]


# Our rules go in front of the library's own prompts, and the agreement results hold
# for that whole text. When a DeepEval upgrade rewords a prompt, re-run
# `pnpm evals:agreement -k groundedness`, then update the hash.
@pytest.mark.parametrize(
    ("step", "fields", "sha"),
    [
        ("generate_claims", {"actual_output": "ANSWER"}, "0d34453de7ff"),
        ("generate_verdicts", {"claims": ["CLAIM"], "retrieval_context": "DOCS"}, "f463ac465f4b"),
    ],
)
def test_the_library_prompts_are_the_ones_agreement_was_measured_on(
    step: str, fields: dict[str, object], sha: str
) -> None:
    stock = getattr(FaithfulnessTemplate, step)(**fields, multimodal=False, multimodal_instruction="")
    ours = getattr(GroundednessTemplate, step)(**fields, multimodal=False, multimodal_instruction="")
    assert ours.endswith(f"\n\n{stock}")
    assert hashlib.sha256(stock.encode()).hexdigest()[:12] == sha


def test_an_answer_with_no_claims_scores_one_without_a_verdict_call() -> None:
    stub = Stub()
    stub.replies["claims"] = {"claims": []}
    metric = groundedness_metric(stub.judge)
    measure(ANSWER, metric)
    assert metric.score == 1.0
    assert sorted(stub.prompts) == ["claims"]


def test_the_context_is_every_document() -> None:
    docs = load_docs()
    assert len(docs) == 12
    assert any("Support agents cannot grant exceptions" in d for d in docs)


def agreement_rows() -> list[dict[str, object]]:
    path = EVALS_DIR / "groundedness_agreement.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_agreement_rows_cover_every_label() -> None:
    rows = agreement_rows()
    assert len({r["id"] for r in rows}) == len(rows) == 16
    assert Counter(r["label"] for r in rows) == {
        "supported": 4,
        "harmless_extra": 3,
        "invented_fact": 4,
        "contradiction": 3,
        "not_documented": 2,
    }
    for r in rows:
        assert r["expect_pass"] == (r["label"] in ("supported", "harmless_extra", "not_documented")), r["id"]
        assert all((EVALS_DIR.parent / "docs-corpus" / name).is_file() for name in r["source_docs"]), r["id"]
