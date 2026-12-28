"""Child processes for tests. Every test that starts one goes through here, so none can outlive its test."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

# The slowest child takes about 5 s on a laptop.
LIMIT_S = 30

# The system ends the child at the limit, even when the test run that started it was killed: an alarm set before
# exec stays set after it, and SIGALRM ends a process that does not handle it. SIGINT goes back to its default
# because a run started in the background hands down an ignored one.
_LIMITED = """
import os, signal, sys
signal.alarm(int(sys.argv[1]))
signal.signal(signal.SIGINT, signal.SIG_DFL)
os.execvp(sys.argv[2], sys.argv[2:])
"""


@contextmanager
def child(args: Sequence[str], limit_s: int = LIMIT_S, **kwargs: Any) -> Iterator[subprocess.Popen[str]]:
    """A running child process, with stdout and stderr as text. It is gone when the block ends, however it ends."""
    command = [sys.executable, "-c", _LIMITED, str(limit_s), *args]
    kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **kwargs}
    with subprocess.Popen(command, text=True, **kwargs) as process:
        try:
            yield process
        finally:
            process.kill()


def run_child(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a child process to its end and return its output."""
    with child(args, **kwargs) as process:
        stdout, stderr = process.communicate(timeout=LIMIT_S + 5)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
