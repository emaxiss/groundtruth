"""A tier stops asking a provider that is down, end to end: pytest against a stub of the app."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


class StubApp(ThreadingHTTPServer):
    """Answers the calls in `scored` (counted from 1) and reports a daily cap, which is never retried, on the rest."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.scored: set[int] = set()
        self.calls = 0


class Handler(BaseHTTPRequestHandler):
    server: StubApp

    def do_GET(self) -> None:
        self.reply(200, {"model": "stub:free", "all_models_free": True, "fake_llm": False})

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["content-length"]))
        self.server.calls += 1
        if self.server.calls in self.server.scored:
            self.reply(200, {"answer": "wrong, but an answer"})
        else:
            self.reply(429, {"message": "daily limit reached"})

    def reply(self, status: int, body: dict[str, Any]) -> None:
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def app() -> Iterator[StubApp]:
    server = StubApp()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def run_tier(app: StubApp, suite: str, marker: str, results: Path, repeats: int = 1) -> tuple[int, str, dict[str, Any]]:
    out = subprocess.run(
        [sys.executable, "-m", "pytest", f"evals/suites/{suite}", "-m", marker, "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **os.environ,
            "GROUNDTRUTH_APP_URL": f"http://127.0.0.1:{app.server_port}",
            "GROUNDTRUTH_RESULTS_DIR": str(results),
            "GROUNDTRUTH_EVAL_DELAY_MS": "0",
            "GROUNDTRUTH_EVAL_REPEATS": str(repeats),
            # The judge is configured but never reached: the app refuses first.
            "GROUNDTRUTH_BASE_URL": "http://127.0.0.1:9",
            "GROUNDTRUTH_JUDGE_MODEL": "judge:free",
            "GROUNDTRUTH_JUDGE_FALLBACK_MODELS": "",
            "GROUNDTRUTH_API_KEY": "unused",
            "DEEPEVAL_DISABLE_DOTENV": "1",
        },
    )
    [path] = results.glob("*.json")
    return out.returncode, out.stdout, json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("suite", "marker", "tier"),
    [
        ("test_deterministic.py", "not judge and not heldout", "deterministic"),
        ("test_heldout.py", "heldout", "heldout"),
        ("test_judge.py", "judge and not agreement", "judge"),
    ],
)
def test_every_tier_stops_after_three_unanswered_cases(
    app: StubApp, suite: str, marker: str, tier: str, tmp_path: Path
) -> None:
    code, output, report = run_tier(app, suite, marker, tmp_path)
    assert code != 0
    assert app.calls == 3
    assert report["tier"] == tier
    assert report["totals"]["rate_limited"] == 3
    assert report["totals"]["skipped"] == report["totals"]["total"] - 3 > 0
    reason = "3 case runs were rate limited or unavailable with nothing scored in between"
    assert report["stopped_early"] == reason
    assert report["cases"][-1]["message"] == f"not run: {reason}"
    assert f"stopped early: {reason}" in output


def test_a_scored_case_keeps_the_tier_going(app: StubApp, tmp_path: Path) -> None:
    app.scored = {3}
    _, _, report = run_tier(app, "test_deterministic.py", "not judge and not heldout", tmp_path)
    assert app.calls == 6
    assert report["totals"]["scored"] == 1


# Repeats run back to back, so the fourth run is the first of another case.
def test_repeats_count_as_runs_but_one_case_is_not_enough(app: StubApp, tmp_path: Path) -> None:
    _, _, report = run_tier(app, "test_deterministic.py", "not judge and not heldout", tmp_path, repeats=3)
    assert app.calls == 4
    assert report["totals"]["rate_limited"] == 2


def test_a_provider_down_only_for_the_last_cases_cuts_nothing(app: StubApp, tmp_path: Path) -> None:
    app.scored = set(range(1, 28))
    _, _, report = run_tier(app, "test_heldout.py", "heldout", tmp_path)
    assert app.calls == report["totals"]["total"] == 30
    assert report["totals"]["skipped"] == 0
    assert report["stopped_early"] is None
