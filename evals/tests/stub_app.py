"""A stub of the app for running a whole tier in a test: pytest in a subprocess, HTTP to this process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


class StubApp(ThreadingHTTPServer):
    """Answers the calls in `scored` (counted from 1) and reports a daily cap, which is never retried, on the rest.

    With `triage` set, that function answers instead: a ticket in, a classification out, or None for the daily cap.
    """

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.scored: set[int] = set()
        self.triage: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
        self.fake = False
        self.calls = 0


class Handler(BaseHTTPRequestHandler):
    server: StubApp

    def do_GET(self) -> None:
        self.reply(200, {"model": "stub:free", "all_models_free": True, "fake_llm": self.server.fake})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.calls += 1
        if self.server.triage:
            answer = self.server.triage(body)
        else:
            answer = {"answer": "wrong, but an answer"} if self.server.calls in self.server.scored else None
        if answer:
            self.reply(200, answer)
        else:
            self.reply(429, {"message": "daily limit reached"})

    def reply(self, status: int, body: dict[str, Any]) -> None:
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
    newest = max(results.glob("*.json"))
    return out.returncode, out.stdout, json.loads(newest.read_text(encoding="utf-8"))
