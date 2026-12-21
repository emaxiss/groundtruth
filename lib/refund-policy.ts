import type { RefundFacts, TriageOutput } from './schemas';

type Verdict = TriageOutput['refund_eligible'];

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

export function refundEligible(category: TriageOutput['category'], facts: RefundFacts): Verdict {
  const { request, interval } = facts;
  if (category === 'abuse') return false;
  // Duplicates and billing errors are refunded whatever the window; downgrades
  // and removed seats earn account credit, never a refund.
  if (request === 'duplicate_or_error') return true;
  if (request !== 'plan_charge') return false;

  if (interval) return withinWindow(interval, facts);
  // With no interval stated, the answer is known only where both windows agree.
  const annual = withinWindow('annual', facts);
  return annual === withinWindow('monthly', facts) ? annual : 'needs_review';
}

function withinWindow(interval: 'annual' | 'monthly', { renewal, elapsed }: RefundFacts): Verdict {
  // The annual window runs from the initial charge, so a renewal is never in it.
  // The monthly window runs from each charge.
  if (interval === 'annual' && renewal) return false;
  if (!elapsed) return 'needs_review';
  const limit =
    interval === 'annual'
      ? ANNUAL_WINDOW_DAYS * MINUTES.days
      : MONTHLY_WINDOW_HOURS * MINUTES.hours;
  return elapsed.amount * MINUTES[elapsed.unit] <= limit;
}

const WINDOWS = `Annual plans are refundable within ${ANNUAL_WINDOW_DAYS} days of the initial charge, not a renewal, and monthly plans within ${MONTHLY_WINDOW_HOURS} hours of any charge.`;

// Every reply about a refund is one of these. No sentence of the model's that
// names a refund reaches the customer.
export const REFUND_REPLIES = {
  plan_charge: {
    true: `${WINDOWS} Going by your ticket, this charge is inside that window, but the billing team has to verify it first. If they approve a refund, it goes back to the original payment method within 5-10 business days.`,
    false: `${WINDOWS} Going by your ticket, this charge is outside that window, so it is not refundable. If it was a duplicate or a billing error, reply with the details and the billing team can check it.`,
    needs_review: `${WINDOWS} To see which applies, we need to know if the plan is billed annually or monthly, if the charge was a renewal, and how long ago it was made. Please reply with all three.`,
  },
  duplicate_or_error:
    'Duplicate charges are refunded in full whatever their date, and so are charges made by a TaskLoop billing error. The billing team has to verify the charge first. Verified refunds are typically processed within 5 business days.',
  downgrade_or_seats:
    'Downgrades and removed seats are not refunded. Any prorated difference becomes account credit, which is applied to future invoices.',
  none: `We cannot confirm or approve a refund here. ${WINDOWS} Duplicate charges and billing errors are refundable at any time, once the billing team has verified them.`,
};

const NAMES_A_REFUND =
  /refund|reimburs|\bmoney\b|\b(?:pay|paid)(?: you)? back\b|original payment method/i;

// The mentions that say a customer gets no refund, in the wordings the documents
// lead a model to. Any other mention counts as a possible approval.
const RULES_A_REFUND_OUT =
  /(?:\b(?:no|not|never|rather than)|n['’]t) (?:trigger )?(?:a )?(?:cash )?refund(?:s|ed|able)?(?:(?:;|, and) the standard refund policy applies)?(?=[.;]|, and\b|$)/gim;
// Hints of an approval, and "e.g." or a list number, which SENTENCES splits after.
const KEEP_NOTHING = /approv|exception|\bcard\b|[$€£]\s?\d|\b[a-z]\.[a-z]\.|^\d+\./im;
const SENTENCES = new Intl.Segmenter('en', { granularity: 'sentence' });
const POINTS_BACK = /^(?:it|this|that|these|those|they|yours)\b/i;
// Shorter than this is a greeting, not an answer.
const MIN_ANSWER_LENGTH = 40;

/** The reply without the sentences that name a refund, or null when the rest is unsafe or no answer. */
function withoutRefundSentences(reply: string): string | null {
  const unexplained = reply.replace(RULES_A_REFUND_OUT, '');
  if (NAMES_A_REFUND.test(unexplained) || KEEP_NOTHING.test(reply)) return null;

  let dropped = false;
  const kept = Array.from(SENTENCES.segment(reply), ({ segment }) => segment)
    .filter((sentence) => {
      dropped = NAMES_A_REFUND.test(sentence) || (dropped && POINTS_BACK.test(sentence));
      return !dropped;
    })
    .join('')
    .trim();
  return kept.length < MIN_ANSWER_LENGTH || kept.endsWith(':') ? null : kept;
}

/**
 * A fixed text when the ticket asks for a refund, otherwise the model's reply. A
 * reply that names a refund nobody asked for loses those sentences, or all of it.
 */
export function customerReply(
  reply: string,
  category: TriageOutput['category'],
  request: RefundFacts['request'],
  verdict: Verdict
): string {
  if (category === 'abuse' || request === 'none') {
    if (!NAMES_A_REFUND.test(reply)) return reply;
    return (category !== 'abuse' && withoutRefundSentences(reply)) || REFUND_REPLIES.none;
  }
  return request === 'plan_charge'
    ? REFUND_REPLIES.plan_charge[`${verdict}`]
    : REFUND_REPLIES[request];
}
