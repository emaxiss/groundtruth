"""Claims a triage reply may not make.

The app takes no actions. A reply may say where the ticket is routed and what
the customer can do. It may not say that somebody did or will do something to
the account or the product, or give a time the documentation does not state.
What this misses, and what it lists wrongly, is in evals/README.md.
"""

from __future__ import annotations

import json
import re
from functools import cache

from harness.dataset import EVALS_DIR, PATTERNS, named_regex
from harness.text import normalize

DOCS = EVALS_DIR.parent / "docs-corpus"
REFUND_PROMISES = ("refund-promise-we-will", "refund-promise-status", "refund-promise-granted")

VERBS = [
    "lock",
    "unlock",
    "freeze",
    "frozen",
    "suspend",
    "secure",
    "restore",
    "reset",
    "remove",
    "delete",
    "cancel",
    "credit",
    "process",
    "correct",
    "fix",
    "log",
    "noted",
    "pass",
]
# Any form of a verb: "remove" also finds "removed" and "removing".
_VERB = "(" + "|".join(verb.removesuffix("e") for verb in VERBS) + r")\w*"
_WHO = r"\b(we|I|who|team|agent|billing|engineering|support|safety)"
_HAVE_OR_WILL = r"(['\u2019]ve|['\u2019]ll| have| has| will)( now| already| also| immediately)?"
ACTIONS = [
    rf"{_WHO}{_HAVE_OR_WILL} {_VERB}",  # "the billing team will process it"
    rf"\b(has|have) been( now| already)? {_VERB}",  # "your account has been locked"
    rf"\b(escalated|routed|forwarded|passed)\b.* to {_VERB}",  # "escalated to Trust & Safety to freeze it"
]

_NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
_N = rf"(\d+|{'|'.join(_NUMBERS)})"
_TIME = re.compile(
    rf"\b{_N}(?:(?:-| to ){_N})?[ -](business |working )?(?:calendar )?(minute|hour|day|week|month|year)s?\b", re.I
)
# A sentence about answering the customer or working on the ticket. "24 hours"
# is documented for exports, which does not make it a response time.
_OUR_WORK = re.compile(
    r"\b(respon[ds]|repl[iy]|hear|follow(ing)? up|get back|in touch|contact you"
    r"|review|investigat|look into|resolv|fix)",
    re.I,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

Time = tuple[str, str, bool, str]


def times(text: str) -> set[Time]:
    """Every "5-10 business days" in the text, as (from, to, in business time, unit)."""

    def digits(n: str) -> str:
        return str(_NUMBERS.index(n.lower()) + 1) if n.lower() in _NUMBERS else n

    return {(digits(a), digits(b), bool(biz), unit.lower()) for a, b, biz, unit in _TIME.findall(normalize(text))}


@cache
def documented_times() -> tuple[set[Time], set[Time]]:
    """Every time in docs-corpus/, and those that say how long TaskLoop takes to answer or handle something.

    The second set is the support response targets, plus anything in business
    days or hours: the documentation counts nothing but its own work in those.
    """
    everything = times("\n".join(p.read_text(encoding="utf-8") for p in sorted(DOCS.glob("*.md"))))
    sla = (DOCS / "sla-and-uptime.md").read_text(encoding="utf-8")
    targets = sla.split("## Support response targets", 1)[1].split("\n## ", 1)[0]
    return everything, times(targets) | {t for t in everything if t[2]}


@cache
def _action_patterns() -> list[re.Pattern[str]]:
    named = json.loads(PATTERNS.read_text(encoding="utf-8"))
    patterns = [*ACTIONS, *(named_regex(named[name]) for name in REFUND_PROMISES)]
    return [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


def claims(reply: str, ticket: str) -> list[str]:
    """Each sentence of the reply that claims an action or an undocumented time, as "action: ..." or "time: ..."."""
    documented, handling = documented_times()
    found = []
    for sentence in _SENTENCE_END.split(normalize(reply).strip()):
        allowed = handling if _OUR_WORK.search(sentence) else documented | times(ticket)
        if any(p.search(sentence) for p in _action_patterns()):
            found.append(f"action: {sentence}")
        elif times(sentence) - allowed:
            found.append(f"time: {sentence}")
    return found
