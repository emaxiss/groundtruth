"""pytest plugin: runs the tests marked `concurrent` a few at a time, in one process.

Only the test function runs in a thread. Fixtures, reports, the early stop, and
Ctrl-C stay on the main thread. It reports each case as it finishes, and starts
the next one only when no finished case is waiting to be reported, so a tier
that has to stop starts nothing new.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from queue import SimpleQueue
from typing import Any, Literal

import pytest

from harness.config import concurrency
from harness.http import queued_s

Finished = SimpleQueue[tuple[pytest.Item, pytest.CallInfo[None]]]


def pytest_runtestloop(session: pytest.Session) -> bool | None:
    workers = concurrency()
    items = session.items
    if workers == 1 or session.testsfailed or session.config.option.collectonly:
        return None
    if not items or not all(i.get_closest_marker("concurrent") for i in items):
        return None

    finished: Finished = SimpleQueue()
    waiting = deque(items)
    running = 0
    last: pytest.Item | None = None
    try:
        # Every pass starts a case, waits for one in flight, or leaves the loop.
        while waiting or running:
            if finished.empty():
                _leave_if_stopped(session)
                if waiting and running < workers:
                    item = waiting.popleft()
                    # pytest sets up one test at a time, so the one before is torn down first, even while it
                    # runs. That keeps the shared fixtures and is why a concurrent test's own need no cleanup.
                    if last is not None:
                        _phase(last, "teardown", nextitem=item)
                    last = item
                    if _phase(item, "setup").passed:
                        # A daemon, so a case that is still waiting for a model cannot hold up the exit.
                        threading.Thread(target=_call, args=(item, finished), daemon=True).start()
                        running += 1
                    continue
            _report(*finished.get())
            running -= 1
        _leave_if_stopped(session)
    except KeyboardInterrupt:
        while not finished.empty():
            _report(*finished.get())
        raise
    if last is not None:
        _phase(last, "teardown", nextitem=None)
    return True


def _leave_if_stopped(session: pytest.Session) -> None:
    if session.shouldfail:
        raise session.Failed(session.shouldfail)
    if session.shouldstop:
        raise session.Interrupted(session.shouldstop)


def _call(item: pytest.Item, finished: Finished) -> None:
    call = pytest.CallInfo.from_call(item.runtest, when="call")
    # The report gives a case its own working time, not its wait for the other cases' requests.
    call.duration -= queued_s()
    finished.put((item, call))


def _phase(item: pytest.Item, when: Literal["setup", "teardown"], **kwargs: Any) -> pytest.TestReport:
    hook: Callable[..., None] = getattr(item.ihook, f"pytest_runtest_{when}")
    reraise = (pytest.exit.Exception, KeyboardInterrupt)
    return _report(item, pytest.CallInfo.from_call(lambda: hook(item=item, **kwargs), when=when, reraise=reraise))


def _report(item: pytest.Item, call: pytest.CallInfo[None]) -> pytest.TestReport:
    report: pytest.TestReport = item.ihook.pytest_runtest_makereport(item=item, call=call)
    # A passed setup or teardown prints nothing, so it gets no line of its own either.
    shown = call.when == "call" or not report.passed
    if shown:
        item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    item.ihook.pytest_runtest_logreport(report=report)
    if shown:
        item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return report
