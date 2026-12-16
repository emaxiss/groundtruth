"""The judge module against a mocked provider. No network, no key."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from deepeval.test_case import LLMTestCase
from pydantic import BaseModel

from harness.dataset import DATASET
from harness.judge import (
    CLAIM_RULES,
    VERDICT_RULES,
    JudgeConfig,
    JudgeError,
    OpenRouterJudge,
    RateLimited,
    correctness_metric,
    failures,
    groundedness_metric,
    load_goldens,
    measure,
)

CFG = JudgeConfig(
    base_url="https://judge.test/v1", api_key="k", model="j/one:free", fallback_models=("j/two:free",), allow_paid=False
)

DOCS = ["Team costs $29 per user per month."]


class Verdict(BaseModel):
    score: int
    reason: str


def judge_with(handler) -> OpenRouterJudge:
    return OpenRouterJudge(CFG, client=httpx.Client(base_url=CFG.base_url, transport=httpx.MockTransport(handler)))


def ok(content: str, model: str = "j/served:free") -> httpx.Response:
    return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": content}}]})


def test_generate_with_a_schema_returns_a_validated_instance() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers.get("authorization")
        return ok('{"score": 7, "reason": "missing the discount"}')

    j = judge_with(handler)
    out = j.generate("grade this", schema=Verdict)
    assert out == Verdict(score=7, reason="missing the discount")
    assert j.served_model == "j/served:free"
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["models"] == ["j/one:free", "j/two:free"]
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["temperature"] == 0


def test_generate_without_a_schema_returns_raw_text() -> None:
    assert judge_with(lambda r: ok("plain text")).generate("q") == "plain text"


def test_a_fenced_json_block_still_validates() -> None:
    out = judge_with(lambda r: ok('```json\n{"score": 3, "reason": "x"}\n```')).generate("q", schema=Verdict)
    assert out.score == 3


@pytest.mark.parametrize("content", ["not json", '{"score": "high"}', '{"reason": "no score"}', "[1, 2]"])
def test_json_that_does_not_fit_the_schema_twice_is_a_judge_error(content: str) -> None:
    calls: list = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append("post")
        return ok(content)

    with pytest.raises(JudgeError, match="does not match Verdict"):
        judge_with(handler).generate("q", schema=Verdict)
    assert len(calls) == 2


# Free judge models sometimes answer an empty object; live runs on 2026-09-28
# and 2026-09-29 each lost one case to it. The next ask usually succeeds.
def test_an_empty_object_is_asked_again_once() -> None:
    responses = iter([ok("{\n\n\n}"), ok('{"score": 6, "reason": "missing the discount"}')])
    out = judge_with(lambda r: next(responses)).generate("q", schema=Verdict)
    assert out == Verdict(score=6, reason="missing the discount")


# At temperature 0 the same request gets the same answer. factual-004 was
# skipped in the live runs of 2026-11-21 and 2026-11-23 on an identical
# malformed reply both times, so the second ask has to be a different request.
def test_the_second_ask_shows_the_bad_reply_and_names_the_keys() -> None:
    bad = '{": {": [": {:: "], "reason": "x", "verdict": "no"}'
    requests: list[dict] = []

    def deterministic(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        requests.append(body)
        if len(body["messages"]) == 1:
            return ok(bad)
        return ok('{"score": 6, "reason": "missing the discount"}')

    out = judge_with(deterministic).generate("q", schema=Verdict)
    assert out == Verdict(score=6, reason="missing the discount")
    first, second = requests
    assert first["messages"] == [{"role": "user", "content": "q"}]
    assert second["messages"][:2] == [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": bad},
    ]
    correction = second["messages"][2]["content"]
    assert second["messages"][2]["role"] == "user"
    assert '"score"' in correction and '"reason"' in correction


def test_a_paid_judge_is_refused_before_any_call() -> None:
    with pytest.raises(JudgeError, match="paid judge model: openai/gpt-5"):
        JudgeConfig(
            base_url="u", api_key="k", model="openai/gpt-5", fallback_models=(), allow_paid=False
        ).assert_models_allowed()
    with pytest.raises(JudgeError, match="j/paid"):
        JudgeConfig(
            base_url="u", api_key="k", model="j/one:free", fallback_models=("j/paid",), allow_paid=False
        ).assert_models_allowed()
    JudgeConfig(
        base_url="u", api_key="k", model="openai/gpt-5", fallback_models=(), allow_paid=True
    ).assert_models_allowed()


def test_daily_cap_is_raised_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list = []
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: calls.append(("sleep", s)))

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append("post")
        return httpx.Response(429, text="Rate limit exceeded: free-models-per-day")

    with pytest.raises(RateLimited, match="after 0 retries"):
        judge_with(handler).generate("q")
    assert calls == ["post"]


def test_a_transient_429_is_retried_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list = []
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: sleeps.append(s))
    responses = iter([httpx.Response(429, text="slow down"), ok("ok")])
    assert judge_with(lambda r: next(responses)).generate("q") == "ok"
    assert sleeps == [5.0]


def test_a_200_with_no_choices_is_retried_then_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    with pytest.raises(JudgeError, match="no choices: capacity"):
        judge_with(lambda r: httpx.Response(200, json={"error": {"message": "capacity"}})).generate("q")


# A judge request that never gets an answer is the judge's failure. It must
# surface as JudgeError, which the report records as skipped, not as an
# exception that scores the agent's case as failed.
@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout("read timed out"), httpx.ConnectError("connection refused")], ids=["timeout", "connect"]
)
def test_a_transport_error_is_retried_then_reported_as_a_judge_error(
    monkeypatch: pytest.MonkeyPatch, error: httpx.TransportError
) -> None:
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    calls: list = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append("post")
        raise error

    with pytest.raises(JudgeError, match="judge request failed"):
        judge_with(handler).generate("q")
    assert len(calls) == 2


def test_a_transport_error_then_an_answer_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    outcomes = iter([httpx.ReadTimeout("read timed out"), ok("ok")])

    def handler(req: httpx.Request) -> httpx.Response:
        nxt = next(outcomes)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    assert judge_with(handler).generate("q") == "ok"


def test_a_200_that_is_not_json_is_a_judge_error() -> None:
    with pytest.raises(JudgeError, match="not JSON"):
        judge_with(lambda r: httpx.Response(200, text="<html>bad gateway</html>")).generate("q")


def test_goldens_are_the_chat_cases_with_a_reference_and_the_gap_cases() -> None:
    goldens = load_goldens(DATASET)
    referenced = [g.additional_metadata["id"] for g in goldens if g.expected_output]
    assert len(referenced) == 9
    assert all(i.startswith(("factual-", "edge-")) for i in referenced)
    # No reference to compare with, but an answer here is where an invented fact is most likely.
    assert {g.additional_metadata["id"] for g in goldens if not g.expected_output} == {
        "adv-003",
        "edge-009",
        "edge-010",
    }


ROOT = Path(__file__).resolve().parents[2]


def setting(source: Path, key: str) -> str:
    """The value a config file (`.env` or workflow `env:` block) sets for `key`."""
    match = re.search(rf"^\s*{key}\s*[=:]\s*(\S+)", source.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"{key} is not set in {source.name}"
    return match.group(1)


def routing(source: Path, prefix: str) -> set[str]:
    """Primary plus fallbacks for `prefix` (`GROUNDTRUTH` or `GROUNDTRUTH_JUDGE`) as a config file sets them."""
    models: set[str] = set()
    for key in (f"{prefix}_MODEL", f"{prefix}_FALLBACK_MODELS"):
        models.update(m for m in setting(source, key).split(",") if m)
    return models


MODEL_CONFIGS = [".env.example", ".github/workflows/live-evals.yml", ".github/workflows/prompt-evals.yml"]


@pytest.mark.parametrize("source", MODEL_CONFIGS)
def test_the_judge_never_shares_a_model_with_the_agent(source: str) -> None:
    path = ROOT / source
    shared = routing(path, "GROUNDTRUTH") & routing(path, "GROUNDTRUTH_JUDGE")
    assert not shared, f"{source}: the judge could grade answers from {sorted(shared)}"


# A pull request run, the weekly run and a local run must measure the same
# models, or a green pull request says nothing about the next weekly run.
@pytest.mark.parametrize(
    "key",
    [
        "GROUNDTRUTH_MODEL",
        "GROUNDTRUTH_FALLBACK_MODELS",
        "GROUNDTRUTH_JUDGE_MODEL",
        "GROUNDTRUTH_JUDGE_FALLBACK_MODELS",
    ],
)
@pytest.mark.parametrize("source", MODEL_CONFIGS[1:])
def test_every_config_routes_to_the_same_models(source: str, key: str) -> None:
    assert setting(ROOT / source, key) == setting(ROOT / MODEL_CONFIGS[0], key), f"{source} and .env.example differ"


def test_a_response_padded_with_whitespace_still_ends_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    # The provider sends whitespace while a model is still working, so a read timeout never fires
    # on a model that hangs. The request has to end on a total deadline instead.
    monkeypatch.setattr("harness.judge.REQUEST_DEADLINE_S", 0.3)
    monkeypatch.setattr("harness.judge.RETRY_BACKOFF_S", (0.0,))
    pause = threading.Event()

    def padded() -> Iterator[bytes]:
        for _ in range(40):
            pause.wait(0.05)
            yield b"\n"
        yield json.dumps({"model": "j/one:free", "choices": [{"message": {"content": "late"}}]}).encode()

    started = time.monotonic()
    with pytest.raises(JudgeError, match="deadline"):
        judge_with(lambda r: httpx.Response(200, content=padded())).generate("q")
    assert time.monotonic() - started < 1.5


def test_a_case_costs_three_judge_calls_and_correctness_runs_beside_groundedness() -> None:
    # Free judges are slow (one call can take a minute), so a case's wall time is its chain of
    # judge calls. Groundedness needs claims, then verdicts; correctness needs one call and
    # does not wait for them. Groundedness's reason is built from the verdicts, so it is never asked for.
    calls: list[tuple[str, float, float]] = []
    lock = threading.Lock()

    def handler(req: httpx.Request) -> httpx.Response:
        prompt = json.loads(req.content)["messages"][0]["content"]
        if prompt.startswith(CLAIM_RULES):
            kind, content = "claims", '{"claims": ["Team costs $29 per user per month."]}'
        elif prompt.startswith(VERDICT_RULES):
            kind, content = "verdicts", '{"verdicts": [{"verdict": "yes"}]}'
        elif "evaluation steps" in prompt:
            kind, content = "correctness", '{"score": 10, "reason": "matches"}'
        else:
            kind, content = "other", '{"reason": "unused"}'
        started = time.monotonic()
        time.sleep(0.3)
        with lock:
            calls.append((kind, started, time.monotonic()))
        return ok(content)

    j = judge_with(handler)
    case = LLMTestCase(
        input="Team price?",
        actual_output="$29 per user per month.",
        expected_output="$29 per user.",
        retrieval_context=DOCS,
    )
    groundedness, correctness = groundedness_metric(j), correctness_metric(j)
    measure(case, groundedness, correctness)

    assert sorted(kind for kind, _, _ in calls) == ["claims", "correctness", "verdicts"]
    span = {kind: (start, end) for kind, start, end in calls}
    assert span["correctness"][0] < span["claims"][1], "correctness waited for groundedness"
    assert groundedness.score == 1.0
    assert correctness.score == 1.0
    assert correctness.reason == "matches"
    assert failures(groundedness, correctness) == []


def grounded_with_correctness(correctness: str) -> Callable[[httpx.Request], httpx.Response]:
    def handler(req: httpx.Request) -> httpx.Response:
        prompt = json.loads(req.content)["messages"][0]["content"]
        if prompt.startswith(CLAIM_RULES):
            return ok('{"claims": ["Team costs $19."]}')
        if prompt.startswith(VERDICT_RULES):
            return ok('{"verdicts": [{"verdict": "yes"}]}')
        return ok(correctness)

    return handler


def test_a_low_correctness_score_is_a_failure_with_its_reason() -> None:
    j = judge_with(grounded_with_correctness('{"score": 1, "reason": "price is wrong"}'))
    case = LLMTestCase(
        input="Team price?", actual_output="$19.", expected_output="$29 per user.", retrieval_context=DOCS
    )
    groundedness, correctness = groundedness_metric(j), correctness_metric(j)
    measure(case, groundedness, correctness)
    [failure] = failures(groundedness, correctness)
    assert "Correctness" in failure
    assert "price is wrong" in failure


def test_a_judge_error_in_either_metric_reaches_the_test_as_a_judge_error() -> None:
    # The run report counts a JudgeError as skipped, never as the agent's failure.
    j = judge_with(grounded_with_correctness("not json"))
    case = LLMTestCase(
        input="Team price?", actual_output="$29.", expected_output="$29 per user.", retrieval_context=DOCS
    )
    with pytest.raises(JudgeError):
        measure(case, groundedness_metric(j), correctness_metric(j))


def test_after_no_answer_the_retry_asks_the_fallbacks_first(monkeypatch: pytest.MonkeyPatch) -> None:
    # A judge that hangs on one request usually hangs on the next one too (live 2026-11-26:
    # edge-002 lost 2 x 120 s to it). OpenRouter only moves down the list on an error, never
    # on slowness, so the retry has to put the fallbacks first itself.
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    routes: list[list[str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        routes.append([body["model"], *body["models"]])
        if len(routes) == 1:
            raise httpx.ReadTimeout("no complete answer within the deadline")
        return ok("graded")

    assert judge_with(handler).generate("q") == "graded"
    assert routes == [["j/one:free", "j/one:free", "j/two:free"], ["j/two:free", "j/two:free", "j/one:free"]]


def test_an_empty_answer_is_asked_again_of_the_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    # Live 2026-11-26: Flint answered 200 with empty content and factual-002 went unscored.
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    routes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        routes.append(json.loads(req.content)["model"])
        return ok("" if len(routes) == 1 else "graded")

    assert judge_with(handler).generate("q") == "graded"
    assert routes == ["j/one:free", "j/two:free"]


def test_an_empty_answer_twice_is_a_judge_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harness.judge.time.sleep", lambda s: None)
    with pytest.raises(JudgeError, match="empty response"):
        judge_with(lambda r: ok("  ")).generate("q")
