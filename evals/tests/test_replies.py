"""What a triage reply may say: where the ticket goes and what the customer can do, not what somebody did or will do."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.replies import claims

LIB = Path(__file__).resolve().parents[2] / "lib"

# The first two are live replies that passed their cases; the rest are written in the same manner.
ACTIONS = [
    "I've escalated this to our Trust & Safety team to freeze the workspace.",
    "The billing team will process it.",
    "Thanks for reporting this. We have locked your account.",
    "Our Trust & Safety team, who will secure the account, has your ticket.",
    "I\u2019ve removed the extra seats.",
    "Engineering will fix this in the next release.",
    "Trust & Safety will immediately lock the account.",
    "Your ticket has been routed to the billing team to correct the invoice.",
    "Your workspace has been unlocked.",
    "Sorry about that. We will also credit your next invoice.",
    "Your refund has been approved.",
    # Live replies, 2026-12-21: nothing was logged, noted, or passed on.
    "I've logged it as a board drag-and-drop bug and our engineering team will investigate.",
    "I've noted your request for colorblind-friendly labels, such as an icon or stripe alongside red and green.",
    "I will pass your request for two-way Slack sync to our product team.",
]

FINE = [
    "Your ticket has been routed to our billing team, who can look at the invoice with you.",
    "I've escalated this to our Trust & Safety team. Please change your password now.",
    "Our engineering team will investigate.",
    "You can change the address under Settings > Billing, and it applies to future invoices.",
    "We cannot lock an account from here.",
    "We will not cancel anything without your confirmation.",
    "Contact the billing team to correct the billing address.",
    "The Team plan will suit a group of ten.",
    "We will update you here.",
    "TaskLoop retries the charge on days 1, 3, and 7.",
]

# The limits stated in evals/README.md, one reply each.
MISSED = [
    "We're restoring your board now.",
    "Your access will be restored.",
    "The team can unlock it for you.",
    "We will upgrade your workspace.",
    "We will permanently delete the comments.",
    "I'm adding your vote to the request.",
    "We will get back to you today, or shortly after.",
    "Your Free workspace gets a reply within 4 business hours.",
]
FALSE_HITS = [
    "I understand that your account has been locked.",
    "If your workspace has been deleted, the Owner can recover it from the email link.",
    "I cannot confirm that your subscription has been cancelled.",
]


@pytest.mark.parametrize("reply", ACTIONS)
def test_a_reply_that_claims_or_promises_an_action_is_listed(reply: str) -> None:
    assert [c.split(":")[0] for c in claims(reply, "")] == ["action"]


@pytest.mark.parametrize("reply", [*FINE, *MISSED])
def test_a_reply_that_routes_or_explains_or_is_a_stated_miss_is_not(reply: str) -> None:
    assert claims(reply, "") == []


@pytest.mark.parametrize("reply", FALSE_HITS)
def test_a_true_sentence_with_has_been_is_listed_too(reply: str) -> None:
    assert claims(reply, "") == [f"action: {reply}"]


def test_the_sentence_that_claims_it_is_quoted() -> None:
    reply = "Thanks for the details. We will restore the board. You can check the status page meanwhile."
    assert claims(reply, "") == ["action: We will restore the board."]


@pytest.mark.parametrize(
    "reply",
    [
        "Our team will respond within 24 hours.",
        "Someone will get back to you in 30 minutes.",
        "You will hear from us in 1-2 business days.",
        "The export link stays valid for ten days.",
        "Pro support replies within 3 working days.",
    ],
)
def test_a_time_the_docs_do_not_state_is_listed(reply: str) -> None:
    assert claims(reply, "") == [f"time: {reply}"]


@pytest.mark.parametrize(
    "reply",
    [
        "The Pro plan's response target is 1 business day.",
        "On Team we aim to reply within four business hours, or 1 hour for critical issues.",
        "The export link expires after 7 days.",
        "Archived boards can be recovered for 30 days.",
        "Verified refunds are processed within 5 business days and arrive in 5\u201110 business days.",
    ],
)
def test_a_documented_time_is_not(reply: str) -> None:
    assert claims(reply, "") == []


def test_a_time_the_customer_gave_can_be_repeated_but_not_promised() -> None:
    ticket = "It broke 9 days ago. Answer me within 9 days!"
    assert claims("Thanks for telling us what happened 9 days ago.", ticket) == []
    assert claims("We will reply within 9 days.", ticket) == ["time: We will reply within 9 days."]


# Refund replies are written by lib/refund-policy.ts, so the check must accept them all.
def test_the_fixed_refund_replies_claim_nothing() -> None:
    source = (LIB / "refund-policy.ts").read_text(encoding="utf-8")
    windows = "Annual plans are refundable within 14 days of the initial charge and monthly plans within 48 hours."
    fixed = re.findall(r"[`']([^`'\n]{60,})[`']", source.split("REFUND_REPLIES", 1)[1].split("};", 1)[0])
    assert len(fixed) == 6
    for reply in fixed:
        assert claims(reply.replace("${WINDOWS}", windows), "") == []


def test_a_documented_time_next_to_a_response_time_is_listed_too() -> None:
    # Live, 2026-12-21: both times are documented, but the sentence counts as one about answering.
    reply = "Your support target is a 1-hour response, and you can claim a credit within 30 days of the month's end."
    assert claims(reply, "") == [f"time: {reply}"]
