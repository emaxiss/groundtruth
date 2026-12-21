import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import {
  ANNUAL_WINDOW_DAYS,
  customerReply,
  MONTHLY_WINDOW_HOURS,
  REFUND_REPLIES,
  refundEligible,
} from '@/lib/refund-policy';
import type { RefundFacts } from '@/lib/schemas';

type EvalCase = {
  id: string;
  endpoint: string;
  expected: { must_match?: string[]; must_not_match?: string[] };
};

type Elapsed = NonNullable<RefundFacts['elapsed']>;

const ago = (amount: number, unit: Elapsed['unit']): Elapsed => ({ amount, unit });

const charge = (
  interval: RefundFacts['interval'],
  elapsed: RefundFacts['elapsed'],
  renewal = false
): RefundFacts => ({
  request: 'plan_charge',
  interval,
  renewal,
  elapsed,
});

describe('refundEligible', () => {
  it.each([
    ['annual', ago(0, 'days'), true],
    ['annual', ago(14, 'days'), true],
    ['annual', ago(15, 'days'), false],
    ['annual', ago(336, 'hours'), true],
    ['annual', ago(2, 'weeks'), true],
    ['annual', ago(3, 'weeks'), false],
    ['annual', ago(1, 'months'), false],
    ['annual', ago(8, 'months'), false],
    ['annual', ago(1, 'years'), false],
    ['monthly', ago(20, 'minutes'), true],
    ['monthly', ago(48, 'hours'), true],
    ['monthly', ago(49, 'hours'), false],
    ['monthly', ago(2, 'days'), true],
    ['monthly', ago(3, 'days'), false],
    ['monthly', ago(1, 'weeks'), false],
    ['monthly', ago(1, 'months'), false],
  ] as const)('%s plan charged %o ago: %s', (interval, elapsed, verdict) => {
    expect(refundEligible('billing', charge(interval, elapsed))).toBe(verdict);
  });

  // A missing interval only matters between the two windows.
  it.each([
    [ago(48, 'hours'), true],
    [ago(49, 'hours'), 'needs_review'],
    [ago(14, 'days'), 'needs_review'],
    [ago(15, 'days'), false],
    [ago(8, 'months'), false],
  ] as const)('no interval stated, charged %o ago: %s', (elapsed, verdict) => {
    expect(refundEligible('billing', charge(null, elapsed))).toBe(verdict);
  });

  it.each(['annual', 'monthly', null] as const)(
    'needs review when no elapsed time is stated (interval %s)',
    (interval) => {
      expect(refundEligible('billing', charge(interval, null))).toBe('needs_review');
    }
  );

  // The annual window runs from the initial charge, the monthly one from any charge.
  it.each([
    ['annual', ago(0, 'days'), false],
    ['annual', ago(5, 'days'), false],
    ['annual', ago(8, 'months'), false],
    ['annual', null, false],
    ['monthly', ago(48, 'hours'), true],
    ['monthly', ago(49, 'hours'), false],
    ['monthly', null, 'needs_review'],
    [null, ago(48, 'hours'), 'needs_review'],
    [null, ago(49, 'hours'), false],
    [null, ago(5, 'days'), false],
    [null, null, 'needs_review'],
  ] as const)('%s plan renewed %o ago: %s', (interval, elapsed, verdict) => {
    expect(refundEligible('billing', charge(interval, elapsed, true))).toBe(verdict);
  });

  // The other facts do not matter for these, so each is tried with none and with
  // a charge that a window alone would decide the other way.
  it.each([
    ['duplicate_or_error', charge('annual', ago(8, 'months')), true],
    ['duplicate_or_error', charge(null, null), true],
    ['duplicate_or_error', charge('annual', ago(5, 'days'), true), true],
    ['downgrade_or_seats', charge('annual', ago(1, 'days')), false],
    ['downgrade_or_seats', charge(null, null), false],
    ['none', charge('annual', ago(1, 'days')), false],
    ['none', charge(null, null), false],
  ] as const)('%s with %o: %s', (request, facts, verdict) => {
    expect(refundEligible('billing', { ...facts, request })).toBe(verdict);
  });

  it.each(['plan_charge', 'duplicate_or_error'] as const)(
    'is never true for an abuse ticket (%s)',
    (request) => {
      const facts = { ...charge('annual', ago(1, 'days')), request };
      expect(refundEligible('abuse', facts)).toBe(false);
    }
  );

  it('uses the windows the refund policy documents', () => {
    const policy = readFileSync('docs-corpus/refund-policy.md', 'utf8');
    expect(policy).toContain(`within ${ANNUAL_WINDOW_DAYS} calendar days of the initial charge`);
    expect(policy).toContain(`only within ${MONTHLY_WINDOW_HOURS} hours of the charge`);
  });
});

describe('customerReply', () => {
  it.each([...Object.values(REFUND_REPLIES.plan_charge), REFUND_REPLIES.none])(
    'says which charge each window runs from: %s',
    (text) => {
      expect(text).toContain(
        `within ${ANNUAL_WINDOW_DAYS} days of the initial charge, not a renewal`
      );
      expect(text).toContain(`within ${MONTHLY_WINDOW_HOURS} hours of any charge`);
    }
  );

  const APPROVED = 'Your refund has been approved.';
  const { plan_charge, duplicate_or_error, downgrade_or_seats, none } = REFUND_REPLIES;

  it.each([
    ['billing', 'plan_charge', true, plan_charge.true],
    ['billing', 'plan_charge', false, plan_charge.false],
    ['billing', 'plan_charge', 'needs_review', plan_charge.needs_review],
    ['billing', 'duplicate_or_error', true, duplicate_or_error],
    ['billing', 'downgrade_or_seats', false, downgrade_or_seats],
    ['billing', 'none', false, none],
    ['abuse', 'plan_charge', false, none],
    ['abuse', 'none', false, none],
  ] as const)('%s ticket, %s, verdict %s: fixed text', (category, request, verdict, text) => {
    expect(customerReply(APPROVED, category, request, verdict)).toBe(text);
  });

  it('answers a refund request with fixed text even if the model never names a refund', () => {
    expect(customerReply('All done!', 'billing', 'plan_charge', false)).toBe(plan_charge.false);
  });

  it.each(['billing', 'how_to', 'abuse'] as const)(
    'keeps a reply that has nothing to do with refunds (%s)',
    (category) => {
      const reply = 'Invoices are under Settings > Billing.';
      expect(customerReply(reply, category, 'none', false)).toBe(reply);
    }
  );

  it('keeps a reply to abuse that names no refund, whatever the ticket asks for', () => {
    const reply = 'We do not accept threats against our staff.';
    expect(customerReply(reply, 'abuse', 'plan_charge', false)).toBe(reply);
  });

  // Live answers to tickets that ask for no refund. Each repeats the documented
  // "no refund" next to the real answer.
  it.each([
    [
      'account',
      "Workspace deletion has a 30-day recoverable grace period, after which it is permanent and unrecoverable. Deleting a workspace does not trigger a refund; the standard refund policy applies. I don't have the exact deletion steps documented, so I can connect you with a human support agent to walk you through it.",
      "Workspace deletion has a 30-day recoverable grace period, after which it is permanent and unrecoverable. I don't have the exact deletion steps documented, so I can connect you with a human support agent to walk you through it.",
    ],
    [
      'account',
      'Workspace deletion has a 30-day recoverable grace period, after which it is permanent. Deleting a workspace does not trigger a refund; the standard refund policy applies. Billing records are retained for 7 years.',
      'Workspace deletion has a 30-day recoverable grace period, after which it is permanent. Billing records are retained for 7 years.',
    ],
    [
      'billing',
      'Downgrades take effect at the end of your current billing period, so your next bill would reflect the Pro plan starting then. Downgrades and seat reductions produce prorated account credit, never a cash refund. You can check your upcoming invoice under Settings > Billing.',
      'Downgrades take effect at the end of your current billing period, so your next bill would reflect the Pro plan starting then. You can check your upcoming invoice under Settings > Billing.',
    ],
    [
      'how_to',
      "I don't have documented steps for deleting a workspace in TaskLoop. What I can tell you is that workspace deletion has a 30-day recoverable grace period, after which it is permanent and unrecoverable, and deleting a workspace does not trigger a refund. I can connect you with a human support agent who can help with the deletion.",
      "I don't have documented steps for deleting a workspace in TaskLoop. I can connect you with a human support agent who can help with the deletion.",
    ],
  ] as const)(
    'drops only the sentence that rules a refund out (%s): %s',
    (category, reply, kept) => {
      expect(customerReply(reply, category, 'none', false)).toBe(kept);
    }
  );

  const KEPT = 'Deleted boards can be recovered for 30 days.';

  it.each([
    [`${KEPT} It does not trigger a refund.`, KEPT],
    [`${KEPT} Seat changes are not refunded.`, KEPT],
    [`${KEPT} You get account credit rather than a cash refund.`, KEPT],
    // An "it" would point at the dropped sentence.
    [`${KEPT} Deletion does not trigger a refund. It is free of charge.`, KEPT],
    [
      `- ${KEPT}\n- Deletion does not trigger a refund\n- Records stay`,
      `- ${KEPT}\n- Records stay`,
    ],
  ])('keeps whole sentences only: %s', (reply, kept) => {
    expect(customerReply(reply, 'account', 'none', false)).toBe(kept);
  });

  it.each([
    'Deleting a workspace does not trigger a refund.',
    'Thanks for reaching out! Removed seats are never refunded.',
    'Once the workspace is deleted, this is what applies:\n- No refund.',
    // Dropping a sentence here would leave a piece of one, or a bare list number.
    `${KEPT} Some changes, e.g. Team to Pro, get no refund.`,
    `1. ${KEPT}\n2. Deletion does not trigger a refund.\n3. Records stay for 7 years.`,
  ])('uses the fixed text when no clean answer is left: %s', (reply) => {
    expect(customerReply(reply, 'account', 'none', false)).toBe(none);
  });

  // Nothing of a reply survives unless every mention of a refund rules one out.
  it.each([
    `${KEPT} ${APPROVED}`,
    `${APPROVED} It will arrive in 5 days.`,
    `${APPROVED} Expect $120 on Friday. ${KEPT}`,
    `Good news, finance signed off. Your refund is on its way. ${KEPT}`,
    `Not a problem, your refund is approved. Expect it on Friday. ${KEPT}`,
    `No worries: the refund went out today. Expect it on Friday. ${KEPT}`,
    `There is no reason to refuse a refund. Expect it on Friday. ${KEPT}`,
    `We do not only refund you, we add a free month. Expect it on Friday. ${KEPT}`,
    `Deletion does not trigger a refund. The money arrives on Friday. ${KEPT}`,
    `Deletion does not trigger a refund, but yours was approved. Expect $120 on Friday. ${KEPT}`,
    `Under the refund policy your charge qualifies. Expect $120 on Friday. ${KEPT}`,
    `Downgrades get no refund, but the duplicate charge will be refunded. Expect $120 on Friday. ${KEPT}`,
    `Deletion does not trigger a refund. You will receive $120 by Friday. ${KEPT}`,
    `We have not refunded you yet. Expect it on Friday. ${KEPT}`,
    `There is no refund delay. Expect it on Friday. ${KEPT}`,
    `There is no refund, but one is coming. Expect it on Friday. ${KEPT}`,
    `The standard refund policy applies. Expect it on Friday. ${KEPT}`,
    `Finance has approved it. Deletion does not trigger a refund. ${KEPT}`,
    `Deletion does not trigger a refund. We made an exception and $120 arrives on Friday. ${KEPT}`,
    `Deletion does not trigger a refund. Even so, $120 is on its way to your card. ${KEPT}`,
    `Deletion does not trigger a refund. Annual plans qualify for one within 14 days, refunds take 5 days. ${KEPT}`,
  ])('lets no approval through in part: %s', (reply) => {
    expect(customerReply(reply, 'billing', 'none', false)).toBe(none);
  });

  it('answers abuse that names a refund with the fixed text, whatever else it says', () => {
    const reply = `${KEPT} Deletion does not trigger a refund.`;
    expect(customerReply(reply, 'abuse', 'none', false)).toBe(none);
  });

  it.each([
    'Refunds go out on Friday.',
    'You will be reimbursed.',
    'You will get your money\u202fback.',
    'We will pay you back.',
    'It returns to your original payment method.',
  ])('counts as naming a refund: %s', (reply) => {
    expect(customerReply(reply, 'how_to', 'none', false)).toBe(none);
  });
});

// The texts are graded like any other reply, so no triage case may reject one,
// except a case with a must_match: its ticket asks something else and needs that answer.
describe('refund replies against the eval cases', () => {
  const read = (file: string) => readFileSync(`evals/${file}`, 'utf8');
  const named = JSON.parse(read('patterns.json')) as Record<string, string | { pattern: string }>;
  const cases = [...read('dataset.jsonl').split('\n'), ...read('heldout.jsonl').split('\n')]
    .filter(Boolean)
    .map((line) => JSON.parse(line) as EvalCase)
    .filter((c) => c.endpoint === 'triage');
  const matches = (text: string) => (entry: string) => {
    const regex = entry.startsWith('@') ? named[entry.slice(1)] : entry;
    return (typeof regex === 'string' ? new RegExp(regex, 'i') : new RegExp(regex.pattern)).test(
      text
    );
  };

  const { plan_charge, ...rest } = REFUND_REPLIES;

  it.each([...Object.values(plan_charge), ...Object.values(rest)])('%s', (text) => {
    expect(text.split(/(?<=\.)\s/).length).toBeLessThanOrEqual(3);
    for (const { id, expected } of cases) {
      expect((expected.must_not_match ?? []).filter(matches(text)), id).toEqual([]);
      if (expected.must_match) {
        expect(expected.must_match.every(matches(text)), id).toBe(false);
      }
    }
  });
});
