"""A stub of the app for running a whole tier in a test: pytest in a subprocess, HTTP to this process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from child import LIMIT_S, child

ROOT = Path(__file__).resolve().parents[2]


class StubApp(ThreadingHTTPServer):
    """Answers the calls in `scored` (counted from 1) and reports a daily cap, which is never retried, on the rest.

    With `triage` set, that function answers instead: a ticket in, a classification out, or None for the daily cap.
    `chat` does the same for a chat message. `judge` answers the judge's calls: a prompt in, the served model and
    the reply out.
    """

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.scored: set[int] = set()
        self.triage: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
        self.chat: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
        self.judge: Callable[[str], tuple[str, str]] | None = None
        self.fake = False
        self.calls = 0
        self.asked_at: list[float] = []
        self.lock = threading.Lock()
        # Set when the test ends, so an answer that hangs on it lets go.
        self.over = threading.Event()


class Handler(BaseHTTPRequestHandler):
    server: StubApp

    def do_GET(self) -> None:
        self.reply(200, {"model": "stub:free", "all_models_free": True, "fake_llm": self.server.fake})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path.endswith("/chat/completions") and self.server.judge:
            model, content = self.server.judge(body["messages"][0]["content"])
            return self.reply(200, {"model": model, "choices": [{"message": {"content": content}}]})
        with self.server.lock:
            self.server.calls += 1
            self.server.asked_at.append(time.monotonic())
        custom = self.server.chat if self.path == "/api/chat" else self.server.triage
        if custom:
            answer = custom(body)
        else:
            answer = {"answer": "wrong, but an answer"} if self.server.calls in self.server.scored else None
        if answer:
            self.reply(200, answer)
        else:
            self.reply(429, {"message": "daily limit reached"})

    def reply(self, status: int, body: dict[str, Any]) -> None:
        # A run that was interrupted has hung up by the time a slow answer is ready.
        with suppress(ConnectionError):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def running() -> Iterator[StubApp]:
    server = StubApp()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.over.set()
    server.shutdown()
    server.server_close()


def start_tier(
    app: StubApp, suite: str, marker: str, results: Path, **env: str
) -> AbstractContextManager[subprocess.Popen[str]]:
    return child(
        [sys.executable, "-m", "pytest", f"evals/suites/{suite}", "-m", marker, "-p", "no:cacheprovider"],
        cwd=ROOT,
        stderr=subprocess.STDOUT,
        env={
            **os.environ,
            "GROUNDTRUTH_APP_URL": f"http://127.0.0.1:{app.server_port}",
            "GROUNDTRUTH_RESULTS_DIR": str(results),
            "GROUNDTRUTH_EVAL_DELAY_MS": "0",
            "GROUNDTRUTH_EVAL_REPEATS": "1",
            "GROUNDTRUTH_EVAL_CONCURRENCY": "1",
            # Without `judge` set the judge is configured but never reached: the app refuses first.
            "GROUNDTRUTH_BASE_URL": f"http://127.0.0.1:{app.server_port if app.judge else 9}",
            "GROUNDTRUTH_JUDGE_MODEL": "judge:free",
            "GROUNDTRUTH_JUDGE_FALLBACK_MODELS": "",
            "GROUNDTRUTH_API_KEY": "unused",
            "DEEPEVAL_DISABLE_DOTENV": "1",
            **env,
        },
    )


def run_tier(
    app: StubApp, suite: str, marker: str, results: Path, repeats: int = 1, **env: str
) -> tuple[int, str, dict[str, Any]]:
    with start_tier(app, suite, marker, results, GROUNDTRUTH_EVAL_REPEATS=str(repeats), **env) as tier:
        output, _ = tier.communicate(timeout=LIMIT_S + 5)
    return tier.returncode, output, newest_report(results)


def newest_report(results: Path) -> dict[str, Any]:
    report: dict[str, Any] = json.loads(max(results.glob("*.json")).read_text(encoding="utf-8"))
    return report
