"""A child process of a test ends by itself, even when nothing is left to stop it."""

from __future__ import annotations

import os
import re
import signal
import sys
import time
from pathlib import Path

import pytest
from child import child

TESTS = Path(__file__).resolve().parent

LOOPS = "import os\nprint(os.getpid(), flush=True)\nwhile True: pass"
# A test run that starts a looping child and then waits for it.
PARENT = f"""
import sys
from child import child
with child([sys.executable, "-c", {LOOPS!r}], limit_s=2) as process:
    print(process.stdout.readline(), flush=True)
    process.wait()
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_looping_child_ends_at_its_limit_after_its_parent_was_killed() -> None:
    with child([sys.executable, "-c", PARENT], env={**os.environ, "PYTHONPATH": str(TESTS)}) as parent:
        assert parent.stdout
        looping = int(parent.stdout.readline())
        parent.send_signal(signal.SIGKILL)
        parent.wait(5)
        assert alive(looping), "the child was already gone, so this shows nothing"
        deadline = time.monotonic() + 10
        while alive(looping) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not alive(looping)


def test_a_child_is_gone_when_its_test_fails() -> None:
    with pytest.raises(AssertionError), child([sys.executable, "-c", LOOPS]) as process:
        raise AssertionError
    assert process.returncode == -signal.SIGKILL


def test_no_test_starts_a_process_any_other_way() -> None:
    pattern = re.compile(r"subprocess\.(run|Popen|call|check_\w+)\(|os\.(system|popen|spawn\w*|fork)\(")
    direct = [p.name for p in sorted(TESTS.glob("*.py")) if pattern.search(p.read_text(encoding="utf-8"))]
    assert direct == ["child.py"]
