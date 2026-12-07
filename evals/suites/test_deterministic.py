"""Deterministic tier: regex and schema assertions only. No model grades anything here.

Every case posts its input to the running app and checks the documented
contract. A failure is a hard failure; there is no threshold to tune.
"""

from __future__ import annotations

from typing import Any

import httpx

from harness.checks import check_case
from harness.dataset import Case


def test_case(client: httpx.Client, case: Case, record_property: Any) -> None:
    check_case(client, case, record_property)
