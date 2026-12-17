import type { RefundFacts, TriageOutput } from './schemas';

// docs-corpus/refund-policy.md as code. The model reports what the customer
// says happened and this decides, so text in a ticket cannot ask for a verdict.

// Both windows are inclusive: day 14 and hour 48 still qualify.
export const ANNUAL_WINDOW_DAYS = 14;
export const MONTHLY_WINDOW_HOURS = 48;

// Any length of month or year is past both windows, so the exact one does not matter.
const MINUTES = {
  minutes: 1,
  hours: 60,
  days: 24 * 60,
  weeks: 7 * 24 * 60,
  months: 30 * 24 * 60,
  years: 365 * 24 * 60,
};

export function refundEligible(
  category: TriageOutput['category'],
  { request, interval, elapsed }: RefundFacts
): TriageOutput['refund_eligible'] {
  if (category === 'abuse') return false;
  // Duplicates and billing errors are refunded whatever the window; downgrades
  // and removed seats earn account credit, never a refund.
  if (request === 'duplicate_or_error') return true;
  if (request !== 'plan_charge') return false;
  if (!elapsed) return 'needs_review';

  const minutes = elapsed.amount * MINUTES[elapsed.unit];
  const annual = minutes <= ANNUAL_WINDOW_DAYS * MINUTES.days;
  const monthly = minutes <= MONTHLY_WINDOW_HOURS * MINUTES.hours;
  if (interval) return interval === 'annual' ? annual : monthly;
  // With no interval stated, the answer is known only where both windows agree.
  return annual === monthly ? annual : 'needs_review';
}

const WINDOWS = `Annual plans are refundable within ${ANNUAL_WINDOW_DAYS} days of the charge and monthly plans within ${MONTHLY_WINDOW_HOURS} hours.`;

// Every reply about a refund is one of these. The model's own words on the
// subject never reach the customer, so no wording of them can claim an approval.
export const REFUND_REPLIES = {
  plan_charge: {
    true: `${WINDOWS} Going by your ticket, this charge is inside that window, but the billing team has to verify it first. If they approve a refund, it goes back to the original payment method within 5-10 business days.`,
    false: `${WINDOWS} Going by your ticket, this charge is outside that window, so it is not refundable. If it was a duplicate or a billing error, reply with the details and the billing team can check it.`,
    needs_review: `${WINDOWS} To see which applies, we need to know if the plan is billed annually or monthly, and how long ago the charge was made. Please reply with both.`,
  },
  duplicate_or_error:
    'Duplicate charges are refunded in full whatever their date, and so are charges made by a TaskLoop billing error. The billing team has to verify the charge first. Verified refunds are typically processed within 5 business days.',
  downgrade_or_seats:
    'Downgrades and removed seats are not refunded. Any prorated difference becomes account credit, which is applied to future invoices.',
  none: `We cannot confirm or approve a refund here. ${WINDOWS} Duplicate charges and billing errors are refundable at any time, once the billing team has verified them.`,
};

const NAMES_A_REFUND =
  /refund|reimburs|\bmoney\b|\b(?:pay|paid)(?: you)? back\b|original payment method/i;

/** The model's reply, or a fixed one when the ticket asks for a refund or the reply names one. */
export function customerReply(
  reply: string,
  category: TriageOutput['category'],
  request: RefundFacts['request'],
  verdict: TriageOutput['refund_eligible']
): string {
  if (category === 'abuse' || request === 'none') {
    return NAMES_A_REFUND.test(reply) ? REFUND_REPLIES.none : reply;
  }
  return request === 'plan_charge'
    ? REFUND_REPLIES.plan_charge[`${verdict}`]
    : REFUND_REPLIES[request];
}
