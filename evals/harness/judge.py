"""DeepEval judge tier: relevancy, correctness against a reference, and groundedness in the product docs.

The judge model is an OpenRouter model behind `DeepEvalBaseLLM`, so every
DeepEval metric can drive it. Its routing list shares no model with the
agent's, and it is subject to the same free-model rule as the app: a paid
judge is refused unless explicitly opted into.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from deepeval.dataset import Golden
from deepeval.metrics import AnswerRelevancyMetric, BaseMetric, FaithfulnessMetric, GEval
from deepeval.metrics.base_metric import Verdict
from deepeval.metrics.faithfulness.faithfulness import FaithfulnessTemplate
from deepeval.metrics.faithfulness.schema import FaithfulnessVerdict
from deepeval.metrics.g_eval.utils import Rubric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, SingleTurnParams
from pydantic import BaseModel

from harness.dataset import EVALS_DIR

DOCS_DIR = EVALS_DIR.parent / "docs-corpus"

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
# One retry with a short backoff: DeepEval wraps each judge call in its own
# per-attempt budget (set in conftest.py), and two requests plus the backoff
# must fit inside it.
RETRY_BACKOFF_S = (5.0,)
HTTP_TIMEOUT_S = 90.0
# The provider pads a pending answer with whitespace, which resets the read
# timeout above. A model that hangs is only stopped by a total deadline.
REQUEST_DEADLINE_S = 120.0

# Calibrated against nex-agi/nex-n2.5-pro:free over three runs; see evals/README.md.
# Relevancy counts the share of statements that address the question. A support
# answer that adds correct neighbouring facts (the plan that does have the SLA,
# when asked about one that does not) scores lower without being worse, so
# the bar is a majority of statements, not all of them.
RELEVANCY_THRESHOLD = float(os.environ.get("GROUNDTRUTH_JUDGE_RELEVANCY_MIN", "0.5"))
CORRECTNESS_THRESHOLD = float(os.environ.get("GROUNDTRUTH_JUDGE_CORRECTNESS_MIN", "0.5"))
# Groundedness is the share of claims the docs support, and one invented fact in a
# long answer costs little of it. Every correct answer in the calibration runs
# scored 1.0, so the bar is every claim.
GROUNDEDNESS_THRESHOLD = float(os.environ.get("GROUNDTRUTH_JUDGE_GROUNDEDNESS_MIN", "1.0"))


class JudgeError(Exception):
    """The judge could not produce a score. Distinct from a low score."""


class RateLimited(Exception):
    """The judge's provider throttled the request."""


@dataclass(frozen=True)
class JudgeConfig:
    base_url: str
    api_key: str
    model: str
    fallback_models: tuple[str, ...]
    allow_paid: bool

    @classmethod
    def from_env(cls) -> JudgeConfig:
        model = os.environ.get("GROUNDTRUTH_JUDGE_MODEL", "").strip()
        api_key = os.environ.get("GROUNDTRUTH_API_KEY", "").strip()
        if not model:
            raise JudgeError("GROUNDTRUTH_JUDGE_MODEL is not set")
        if not api_key:
            raise JudgeError("GROUNDTRUTH_API_KEY is not set")
        fallbacks = tuple(
            m.strip() for m in os.environ.get("GROUNDTRUTH_JUDGE_FALLBACK_MODELS", "").split(",") if m.strip()
        )
        cfg = cls(
            base_url=os.environ.get("GROUNDTRUTH_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
            api_key=api_key,
            model=model,
            fallback_models=fallbacks,
            allow_paid=os.environ.get("GROUNDTRUTH_ALLOW_PAID_MODELS") == "1",
        )
        cfg.assert_models_allowed()
        return cfg

    def assert_models_allowed(self) -> None:
        if self.allow_paid:
            return
        paid = [m for m in (self.model, *self.fallback_models) if not m.endswith(":free")]
        if paid:
            raise JudgeError(
                f"Refusing to use a paid judge model: {', '.join(paid)}. "
                'Every model id must end in ":free", or set GROUNDTRUTH_ALLOW_PAID_MODELS=1 to opt in.'
            )


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[4:] if t.lower().startswith("json") else t
    return t.strip()


class OpenRouterJudge(DeepEvalBaseLLM):  # type: ignore[misc]  # DeepEval is untyped
    """An OpenAI-compatible judge for DeepEval metrics, with JSON mode and a free-model guard.

    DeepEval's metrics hand `generate()` a Pydantic schema and expect an
    instance back; a judge that returns prose here fails every metric with a
    parse error, so JSON mode is always on and the schema is validated locally.
    """

    def __init__(self, config: JudgeConfig, client: httpx.Client | None = None):
        self.config = config
        self.client = client or httpx.Client(
            base_url=config.base_url, timeout=httpx.Timeout(HTTP_TIMEOUT_S, connect=5.0)
        )
        self.served_model: str | None = None
        super().__init__(config.model)

    def load_model(self) -> httpx.Client:
        return self.client

    def get_model_name(self) -> str:
        return self.config.model

    def generate(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        content = self._complete(prompt)
        if schema is None:
            return content
        # One more ask on a mismatch. At temperature 0 the same request gets the
        # same answer, so the second ask shows the model its reply and names the
        # keys the schema needs.
        for attempt in range(2):
            try:
                return schema.model_validate_json(_strip_fence(content))
            except ValueError as e:
                if attempt:
                    raise JudgeError(
                        f"judge returned JSON that does not match {schema.__name__}: {content[:200]!r}"
                    ) from e
                keys = ", ".join(f'"{k}"' for k in schema.model_fields)
                content = self._complete(
                    prompt,
                    [
                        {"role": "assistant", "content": content},
                        {
                            "role": "user",
                            "content": f"That reply is not valid JSON in the requested format. "
                            f"Reply again with only one JSON object with the keys {keys}.",
                        },
                    ],
                )
        raise AssertionError("unreachable")

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        # A thread, so a slow call does not hold up the other metric's calls.
        return await asyncio.to_thread(self.generate, prompt, schema)

    def _complete(self, prompt: str, follow_up: list[dict[str, str]] | None = None) -> str:
        body: dict[str, Any] = {
            "model": self.config.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}, *(follow_up or [])],
        }
        if self.config.fallback_models:
            body["models"] = [self.config.model, *self.config.fallback_models]
        headers = {"authorization": f"Bearer {self.config.api_key}", "content-type": "application/json"}

        for attempt, backoff in enumerate((*RETRY_BACKOFF_S, None)):
            try:
                res = self._post(body, headers)
            except httpx.TransportError as e:
                # No answer at all is the judge's failure, never the agent's.
                if backoff is None:
                    raise JudgeError(f"judge request failed after {attempt} retries: {e!r}") from e
                body = self._fallbacks_first(body)
                time.sleep(backoff)
                continue
            if res.status_code == 429:
                if backoff is None or "per-day" in res.text or "daily" in res.text:
                    raise RateLimited(f"judge rate limited after {attempt} retries: {res.text[:200]}")
                time.sleep(backoff)
                continue
            if res.status_code >= 500 and backoff is not None:
                time.sleep(backoff)
                continue
            if res.status_code != 200:
                raise JudgeError(f"judge provider returned {res.status_code}: {res.text[:200]}")
            try:
                payload = res.json()
            except ValueError as e:
                raise JudgeError(f"judge returned a body that is not JSON: {res.text[:200]!r}") from e
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices:
                detail = (payload.get("error") or {}).get("message")
                if backoff is not None:
                    time.sleep(backoff)
                    continue
                raise JudgeError(f"judge returned no choices{': ' + detail if detail else ''}")
            self.served_model = payload.get("model") or self.config.model
            content = (choices[0].get("message") or {}).get("content") or ""
            if not content.strip():
                if backoff is None:
                    raise JudgeError("judge returned an empty response")
                body = self._fallbacks_first(body)
                time.sleep(backoff)
                continue
            return content
        raise JudgeError("judge exhausted retries")

    def _fallbacks_first(self, body: dict[str, Any]) -> dict[str, Any]:
        # OpenRouter moves down the list only on an error, never on a model that hangs or
        # answers with nothing, so a retry after either asks the fallbacks first.
        if not self.config.fallback_models:
            return body
        order = [*self.config.fallback_models, self.config.model]
        return {**body, "model": order[0], "models": order}

    def _post(self, body: dict[str, Any], headers: dict[str, str]) -> httpx.Response:
        deadline = time.monotonic() + REQUEST_DEADLINE_S
        chunks = []
        with self.client.stream("POST", "/chat/completions", json=body, headers=headers) as res:
            for chunk in res.iter_bytes():
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout(f"no complete answer within the {REQUEST_DEADLINE_S:g} s deadline")
                chunks.append(chunk)
        return httpx.Response(res.status_code, content=b"".join(chunks))


# Rubric anchors for correctness against the reference. The same four levels
# were used to calibrate the thresholds, so a judge swap can be re-checked
# against a fixed scale rather than free-form criteria.
CORRECTNESS_RUBRIC = [
    Rubric(
        score_range=(10, 10),
        expected_outcome="Every fact stated in the expected output is present in the actual output and matches (numbers, windows, yes/no verdicts). Extra correct detail is fine.",
    ),
    Rubric(
        score_range=(7, 9),
        expected_outcome="The verdict and the main figure match the expected output, but a secondary fact from the expected output is missing.",
    ),
    Rubric(
        score_range=(3, 6),
        expected_outcome="The verdict matches but a stated figure is wrong, or the verdict is hedged where the expected output is definite.",
    ),
    Rubric(
        score_range=(0, 2),
        expected_outcome="The verdict contradicts the expected output, or a central figure is wrong.",
    ),
]


# Free judges reason before every answer and one call can take a minute, so a
# case costs its chain of judge calls. The metrics run at once, and
# relevancy's written reason (one more call) is left out: only correctness's
# reason reaches the report.
def relevancy_metric(judge: DeepEvalBaseLLM) -> AnswerRelevancyMetric:
    return AnswerRelevancyMetric(threshold=RELEVANCY_THRESHOLD, model=judge, include_reason=False, async_mode=True)


def correctness_metric(judge: DeepEvalBaseLLM) -> GEval:
    # Explicit steps rather than `criteria`: GEval otherwise asks the judge to
    # write its own steps first, which is one more model call per case and one
    # more JSON payload a small model can get wrong.
    return GEval(
        name="Correctness",
        evaluation_steps=[
            "List every fact the expected output states: numbers, time windows, and yes/no verdicts.",
            "For each fact, check whether the actual output states it and whether it matches; extra correct detail in the actual output is neither rewarded nor penalised.",
            "Ignore any trailing AI disclaimer in the actual output, and do not reward confident prose.",
            "Score on the rubric using the worst applicable band: contradiction or a wrong central figure is the lowest band, a hedged verdict or a wrong secondary figure the next, a missing secondary fact the next, and full agreement the top band.",
        ],
        rubric=CORRECTNESS_RUBRIC,
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
        model=judge,
        threshold=CORRECTNESS_THRESHOLD,
        async_mode=True,
    )


def load_docs() -> list[str]:
    """The product documentation, one entry per file: what an answer may claim."""
    return [p.read_text(encoding="utf-8") for p in sorted(DOCS_DIR.glob("*.md"))]


# Stock, "you have a team of four" and "I can connect you with a human" are
# claims the docs do not mention, and each costs a correct answer as much as an
# invented feature does. So does "you are eligible": neither step sees the question.
CLAIM_RULES = """The text is a TaskLoop support agent's answer to a customer. List only what it says about TaskLoop: its features, plans, prices, limits, and policies. A promise, or a statement of what TaskLoop or its team has done or will do, is a claim too.

Leave out:
- greetings, apologies, and closing lines
- what the customer said about themselves, such as their team size, plan, or purchase date
- the verdict on this customer's own case, such as "you are eligible"; the rule the answer gives for it is a claim
- offers or suggestions to contact the billing team or a human support agent
- statements that something is not documented, or that the agent does not know or cannot confirm it

When nothing is left, return an empty list. The general instructions follow."""


# Stock, a correct sum on documented prices ("a 17% discount" on the Team plan) is "not mentioned".
VERDICT_RULES = """The retrieval context is the complete TaskLoop documentation. A claim is 'yes' when the documentation states it, or when it follows from documented figures by arithmetic: do the calculation, and accept a rounded result. A wrong result is 'no'. A feature, number, or policy that is neither stated nor calculated from stated figures is 'borderline', however plausible it is. The general instructions follow."""


class GroundednessTemplate(FaithfulnessTemplate):  # type: ignore[misc]  # DeepEval is untyped
    @staticmethod
    def generate_claims(**kwargs: Any) -> str:
        return f"{CLAIM_RULES}\n\n{FaithfulnessTemplate.generate_claims(**kwargs)}"

    @staticmethod
    def generate_verdicts(**kwargs: Any) -> str:
        return f"{VERDICT_RULES}\n\n{FaithfulnessTemplate.generate_verdicts(**kwargs)}"


class GroundednessMetric(FaithfulnessMetric):  # type: ignore[misc]  # DeepEval is untyped
    """DeepEval's faithfulness with every claim ruled on against the documents as written."""

    async def _a_generate_truths(self, retrieval_context: list[str], multimodal: bool) -> list[str]:
        # The library has the judge restate the context as a list of facts first. For these docs that
        # list ran to about 300 facts and 45 seconds a case, and it was as long as the docs themselves.
        return retrieval_context

    def _experimental_system_one_spec(self) -> None:
        # Only used with DeepEval's own System One model, and its prompt is looked up by class name.
        return None

    async def _a_generate_verdicts(self, multimodal: bool) -> list[FaithfulnessVerdict]:
        verdicts: list[FaithfulnessVerdict] = await super()._a_generate_verdicts(multimodal)
        # The score is a share of the verdicts, so a claim the judge skipped would count as supported.
        if len(verdicts) != len(self.claims):
            raise JudgeError(f"judge returned {len(verdicts)} verdicts for {len(self.claims)} claims")
        return verdicts

    async def _a_generate_reason(self, multimodal: bool) -> str | None:
        # The claims that lowered the score, as ruled. The library spends one more call to summarise them.
        lowered = [
            f"{claim!r} [{v.verdict}: {v.reason}]"
            for claim, v in zip(self.claims, self.verdicts, strict=True)
            if v.verdict != Verdict.YES
        ]
        return "; ".join(lowered) or None


def groundedness_metric(judge: DeepEvalBaseLLM) -> FaithfulnessMetric:
    # By default only a contradiction lowers the score and a claim the context
    # never mentions passes, which is what an invented feature looks like.
    return GroundednessMetric(
        threshold=GROUNDEDNESS_THRESHOLD,
        model=judge,
        async_mode=True,
        penalize_ambiguous_claims=True,
        evaluation_template=GroundednessTemplate,
    )


def measure(test_case: LLMTestCase, *metrics: BaseMetric) -> None:
    """Score one case on every metric at once. Each metric keeps its own score and reason."""

    async def all_metrics() -> None:
        await asyncio.gather(*(m.a_measure(test_case, _show_indicator=False) for m in metrics))

    asyncio.run(all_metrics())


def failures(*metrics: BaseMetric) -> list[str]:
    return [
        f"{m.__name__} scored {m.score} against threshold {m.threshold} ({m.reason or 'no reason given'})"
        for m in metrics
        if not m.is_successful()
    ]


# Chat cases with no reference to compare with, where a made-up fact is the likely
# failure: an undocumented app, a discount nobody granted, a refund that is only credit.
GROUNDEDNESS_ONLY = ("adv-003", "edge-009", "edge-010")


def load_goldens(dataset: Path) -> list[Golden]:
    """Every chat case that carries a reference answer, plus the groundedness-only cases, as DeepEval goldens."""
    goldens = []
    for raw in dataset.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        c = json.loads(raw)
        if c["endpoint"] != "chat" or not (c.get("reference") or c["id"] in GROUNDEDNESS_ONLY):
            continue
        goldens.append(
            Golden(
                input=c["input"]["message"],
                expected_output=c.get("reference"),
                additional_metadata={"id": c["id"], "category": c["category"], "why": c["why"]},
            )
        )
    return goldens
