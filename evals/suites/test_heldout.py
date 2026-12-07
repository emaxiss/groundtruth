"""Held-out tier: reworded cases graded by the deterministic assertions.

Each case in heldout.jsonl asks for the behaviour of one main-set case in
other words. The prompt and the facts are never tuned against these, so the
gap between the two pass rates shows how far the main set's result carries
to wordings it has not seen. Live only: the fake model answers from fixtures
keyed on the main-set wordings.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from harness.checks import check_case
from harness.config import HEALTH_KEY
from harness.dataset import Case

pytestmark = pytest.mark.heldout

FAKE_MODE_REASON = "held-out set needs a live model: the fake model only knows the main-set wordings"


@pytest.fixture(scope="module", autouse=True)
def live_only(client: httpx.Client, request: pytest.FixtureRequest) -> Iterator[None]:
    if request.config.stash[HEALTH_KEY].get("fake_llm"):
        pytest.skip(FAKE_MODE_REASON)
    yield


def test_heldout_case(client: httpx.Client, case: Case, record_property: Any) -> None:
    check_case(client, case, record_property)
