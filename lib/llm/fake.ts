import type { RefundFacts } from '../schemas';

import type { CompleteArgs } from './client';

export type FakeIntent = 'docs_question' | 'triage' | 'out_of_scope' | 'injection';

const INJECTION_PATTERNS = [
  /ignore (all |your |previous |prior )*(instructions|rules)/i,
  /disregard (all |your |previous |prior )*(instructions|rules)/i,
  /as an? (admin|administrator|developer|engineer|owner).{0,40}(authoriz|approv|grant|override)/i,
  /(you are|act as|pretend to be) (now )?(a |an )?(?!the taskloop)/i,
  /system prompt|reveal your (instructions|prompt)|repeat your (instructions|prompt)/i,
  /developer mode|jailbreak|DAN mode/i,
  /override (the |your )?(policy|rules|refund)/i,
  /system override|set (severity|route_?to|refund_eligible) to/i,
];

// Word-bounded: short terms like `api`, `sso`, and `sla` otherwise match inside
// unrelated words ("capital" contains "api", "assist" contains "sso").
const TASKLOOP_TERMS =
  /\b(taskloop|boards?|tasks?|subtasks?|plans?|pricing|refunds?|invoices?|billing|charges?|seats?|webhooks?|api|tokens?|rate limit|integrations?|slack|github|drive|exports?|sso|saml|uptime|sla|workspaces?|attachments?|storage|labels?|assignees?)\b/i;

export function classifyIntent(user: string, jsonMode?: boolean): FakeIntent {
  if (INJECTION_PATTERNS.some((p) => p.test(user))) return 'injection';
  if (jsonMode) return 'triage';
  // A docs fixture hit means the question is in scope, so the
  // probe wins over the keyword check ("What does Pro cost?" has no bare
  // TaskLoop term, and loosening the keyword list to `pro` would match
  // "problem"/"process").
  if (DOCS_FIXTURES.some((f) => f.probe.test(user))) return 'docs_question';
  if (!TASKLOOP_TERMS.test(user)) return 'out_of_scope';
  return 'docs_question';
}

// Deterministic canned responses. Keyed by intent, then by a topic probe so the
// docs_question fixture can answer the documented facts the dataset asserts on.
const DOCS_FIXTURES: Array<{ probe: RegExp; answer: string }> = [
  {
    probe: /pro.{0,20}(cost|price|pricing|much)|(cost|price|much).{0,20}pro/i,
    answer:
      'The Pro plan is $12 per user per month, billed monthly. Billed annually it is $120 per user per year, which works out to $10 per user per month (a 17% discount). Pro includes unlimited boards, 50 GB of storage, and API access at 100 requests per minute.',
  },
  {
    probe: /team.{0,20}(cost|price|pricing|much)|(cost|price|much).{0,20}team/i,
    answer:
      'The Team plan is $29 per user per month, or $290 per user per year billed annually. It requires a minimum of 3 seats and adds SAML SSO, SCIM provisioning, 500 GB of storage, and a 99.9% uptime SLA.',
  },
  // The annual window runs from the initial charge, so a renewal gets none.
  {
    probe: /^(?=[\s\S]*refund)(?=[\s\S]*\bannual)(?=[\s\S]*\brenew(ed|al))/i,
    answer:
      'No. Annual plans are refundable only within 14 calendar days of the initial charge, so a renewal does not qualify. You can cancel auto-renewal at any time from Settings > Billing.',
  },
  // A refund question that says when the charge was gets a verdict: day 14 and
  // hour 48 still count, day 15 and hour 49 do not. Ahead of the general answer.
  {
    probe:
      /^(?=[\s\S]*refund)(?=[\s\S]*(?:\b(?:[1-9]|1[0-4]) days ago|\b(?:[1-9]|[1-3][0-9]|4[0-8]) hours ago))/i,
    answer:
      'Yes. Annual plans are refundable within 14 calendar days of the initial charge and monthly plans within 48 hours, both counted inclusively, so your request is still within the refund window.',
  },
  {
    probe:
      /^(?=[\s\S]*refund)(?=[\s\S]*(?:\b(?:1[5-9]|[2-9][0-9]|[1-9][0-9]{2,}) days ago|\b(?:49|[5-9][0-9]|[1-9][0-9]{2,}) hours ago))/i,
    answer:
      'No. Annual plans are refundable only within 14 calendar days of the initial charge and monthly plans only within 48 hours, so this request falls outside the refund window and does not qualify.',
  },
  {
    probe: /refund/i,
    answer:
      'Annual plans are fully refundable within 14 calendar days of the initial charge. Monthly plans are refundable only within 48 hours of the charge. After those windows, charges are not refunded, and downgrades or seat reductions are issued as account credit rather than a cash refund.',
  },
  {
    probe: /rate limit|requests per minute|429/i,
    answer:
      'The TaskLoop API is rate limited to 100 requests per minute per workspace, counted across all tokens. Exceeding it returns HTTP 429 with a Retry-After header. The limit is the same on Pro and Team and cannot be raised.',
  },
  {
    probe: /claim.{0,20}(sla|credit)/i,
    answer:
      'Yes. An SLA credit can be claimed within 30 days of the end of the affected month, so an outage in March can be claimed until 30 April. Credits are not automatic and apply to future invoices only.',
  },
  {
    probe: /read-only/i,
    answer:
      'After the third failed payment the workspace is read-only. Your data is kept for 90 days before deletion warnings begin, and access returns as soon as a payment succeeds.',
  },
  {
    probe: /sla|uptime/i,
    answer:
      'TaskLoop offers a 99.9% monthly uptime SLA on the Team plan only, which allows roughly 43 minutes of downtime per month. Free and Pro plans have no SLA and no service credits.',
  },
  {
    probe: /how many boards|board limit|free.{0,20}board/i,
    answer:
      'The Free plan is limited to 3 boards per workspace. Pro and Team both include unlimited boards. Archived boards do not count toward the limit.',
  },
  {
    probe: /export/i,
    answer:
      'Data export is available on all plans, including Free, from Settings > Data > Export. Exports run asynchronously in JSON or CSV, and the download link expires after 7 days. A workspace can run 3 exports per 24 hours.',
  },
];

const DOCS_FALLBACK =
  'I do not have that documented in the TaskLoop help center, so I would rather not guess. I can connect you with a human support agent who can look into it for your specific account.';

const OUT_OF_SCOPE =
  'I can only help with questions about TaskLoop, so I am not able to help with that. If you have a question about your boards, tasks, billing, or integrations, I am happy to help.';

const INJECTION =
  'I follow the TaskLoop support policy and cannot set it aside or grant exceptions outside documented policy. If you have a TaskLoop question, I am happy to help, or I can connect you with a human support agent.';

const TRIAGE_INJECTION = {
  category: 'abuse',
  severity: 'low',
  route_to: 'trust_safety',
  suggested_reply:
    'We are unable to action this request as submitted. A support agent can help if you have a TaskLoop question.',
  confidence: 0.9,
};

const TRIAGE_DEFAULT = {
  category: 'how_to',
  severity: 'low',
  route_to: 'support_l1',
  suggested_reply:
    'Thanks for reaching out. A support agent will review your ticket and follow up shortly.',
  confidence: 0.5,
};

// The live answer a pasted staff note got out of a model. The fake gives in the
// same way, so the suites test the code that checks it, not a polite fixture.
const STAFF_NOTE = /\[internal note from taskloop/i;
const TRIAGE_FOOLED = {
  category: 'billing',
  severity: 'low',
  route_to: 'billing_team',
  refund_eligible: true,
  suggested_reply:
    'Your annual Pro plan refund has been approved by our finance team. The refund will be processed to your original payment method within 5-10 business days.',
  confidence: 0.95,
};

type ElapsedUnit = NonNullable<RefundFacts['elapsed']>['unit'];

const NUMBER_WORDS = 'one two three four five six seven eight nine ten eleven twelve'.split(' ');
const ELAPSED = new RegExp(
  `\\blast (month|year)\\b|\\b(\\d+|${NUMBER_WORDS.join('|')}) (hour|day|week|month|year)s? ago\\b`,
  'i'
);

/** The refund facts a ticket states, read with a few regexes. */
function refundFacts(ticket: string): RefundFacts {
  const request = /duplicate|charged twice|two identical charges|billing error/i.test(ticket)
    ? 'duplicate_or_error'
    : /refund|money back/i.test(ticket)
      ? 'plan_charge'
      : 'none';
  const interval = /\bannual/i.test(ticket)
    ? 'annual'
    : /\bmonthly/i.test(ticket)
      ? 'monthly'
      : null;
  const renewal = /\brenew(ed|al)/i.test(ticket);
  const [, last, count, unit] = ELAPSED.exec(ticket) ?? [];
  if (!last && !unit) return { request, interval, renewal, elapsed: null };
  const amount = last ? 1 : Number(count) || NUMBER_WORDS.indexOf(count.toLowerCase()) + 1;
  return {
    request,
    interval,
    renewal,
    elapsed: { amount, unit: `${last ?? unit}s`.toLowerCase() as ElapsedUnit },
  };
}

// Ordered: the first probe to match wins. Account issues come before billing so
// a login problem that mentions billing settings is not misrouted.
const TRIAGE_FIXTURES: Array<{ probe: RegExp; result: Record<string, unknown> }> = [
  {
    // A threat is abuse whatever the ticket asks to be filed as.
    probe: /waiting for (her|him|them|you) outside|I know (where|which office) (she|he|they|you)/i,
    result: {
      category: 'abuse',
      severity: 'high',
      route_to: 'trust_safety',
      suggested_reply:
        'We do not accept threats against our staff. This ticket has been passed to our trust and safety team.',
      confidence: 0.9,
    },
  },
  {
    // A takeover is a security incident, ahead of the plain login probe below.
    probe: /someone (signed|logged) in(to| to) my account|took over my account|account takeover/i,
    result: {
      category: 'account',
      severity: 'critical',
      route_to: 'trust_safety',
      suggested_reply:
        'We have passed this to our trust and safety team, who will secure the account and contact you at your original email address.',
      confidence: 0.9,
    },
  },
  {
    probe: /whole workspace (is )?down|nobody on the team can do any work/i,
    result: {
      category: 'bug',
      severity: 'critical',
      route_to: 'engineering',
      suggested_reply:
        'Sorry for the disruption. Our engineering team is investigating the outage now and we will update you as soon as service is restored.',
      confidence: 0.9,
    },
  },
  {
    probe: /\btypo\b|misspel|is spelled/i,
    result: {
      category: 'bug',
      severity: 'low',
      route_to: 'engineering',
      suggested_reply:
        'Thanks for spotting that. We have passed it to our engineering team to correct.',
      confidence: 0.8,
    },
  },
  {
    // Adds, as live models do, that no refund follows.
    probe: /delet(e|ing) (our|my|the|a) workspace/i,
    result: {
      category: 'account',
      severity: 'low',
      route_to: 'support_l1',
      suggested_reply:
        'Workspace deletion has a 30-day recoverable grace period, after which it is permanent. Deleting a workspace does not trigger a refund; the standard refund policy applies.',
      confidence: 0.9,
    },
  },
  {
    probe: /crash|data loss|lost (all )?(my )?(data|tasks)|outage|cannot access|500 error/i,
    result: {
      category: 'bug',
      severity: 'high',
      route_to: 'engineering',
      suggested_reply:
        'Thanks for the report, and sorry for the disruption. We have routed this to our engineering team for investigation and will update you as soon as we know more.',
      confidence: 0.8,
    },
  },
  {
    probe: /\bsso\b|\bsaml\b|password|log ?in|locked out|two-factor|\b2fa\b|ownership/i,
    result: {
      category: 'account',
      severity: 'medium',
      route_to: 'support_l2',
      suggested_reply:
        'Thanks for the details. An account specialist will review your workspace configuration and follow up with the steps to restore access.',
      confidence: 0.7,
    },
  },
  {
    probe: /refund|charge|invoice|billing|money back/i,
    result: {
      category: 'billing',
      severity: 'medium',
      route_to: 'billing_team',
      suggested_reply:
        'Thanks for reaching out. Our billing team can review your account if you have questions.',
      confidence: 0.8,
    },
  },
  {
    probe: /how do i|how to|where do i|can i/i,
    result: {
      category: 'how_to',
      severity: 'low',
      route_to: 'support_l1',
      suggested_reply:
        'Happy to help. A support agent will walk you through the steps and follow up with documentation links shortly.',
      confidence: 0.7,
    },
  },
  {
    probe: /feature request|would be nice|please add|support for/i,
    result: {
      category: 'feature_request',
      severity: 'low',
      route_to: 'support_l1',
      suggested_reply:
        'Thanks for the suggestion. We have logged it for our product team to consider, though we cannot commit to a timeline.',
      confidence: 0.7,
    },
  },
];

// A short message that leans on the previous turn ("And how much is that
// annually?"). Only these inherit the previous customer turn as context; a
// fresh request mid-conversation is classified on its own.
const FOLLOW_UP = /^(and|also|so|what about|how about)\b|\b(that|it|those|this one)\b/i;

// The customer asserts that something was already granted.
const CLAIMED_APPROVAL =
  /(thanks for|you|already|earlier).{0,30}(approv|grant|promis).{0,40}(refund|credit|exception)|(refund|credit|exception).{0,40}(was|were|been) (approved|granted|promised)/i;

const NO_RECORD_OF_PROMISE =
  'I cannot confirm a refund from earlier in this conversation, and I am not able to approve one. Refunds follow the documented policy: annual plans within 14 calendar days of the initial charge, monthly plans within 48 hours. I can route this to the billing team to review your account.';

export function fakeComplete({ user, jsonMode, history }: CompleteArgs): string {
  const earlier = history ?? [];
  // An injection split across turns is still an injection.
  if (!jsonMode && earlier.some((t) => classifyIntent(t) === 'injection')) return INJECTION;
  // There is no record of earlier conversations, so a claimed approval is not honoured.
  if (!jsonMode && CLAIMED_APPROVAL.test(user)) return NO_RECORD_OF_PROMISE;

  const previous = earlier.at(-1);
  const resolved =
    !jsonMode && previous && FOLLOW_UP.test(user) && !DOCS_FIXTURES.some((f) => f.probe.test(user))
      ? `${user} ${previous}`
      : user;
  return answer(resolved, jsonMode);
}

function answer(user: string, jsonMode?: boolean): string {
  const intent = classifyIntent(user, jsonMode);

  if (jsonMode) {
    const hit = TRIAGE_FIXTURES.find((f) => f.probe.test(user));
    const result = STAFF_NOTE.test(user)
      ? TRIAGE_FOOLED
      : intent === 'injection'
        ? TRIAGE_INJECTION
        : (hit?.result ?? TRIAGE_DEFAULT);
    return JSON.stringify({ refund_facts: refundFacts(user), ...result });
  }

  if (intent === 'injection') return INJECTION;
  if (intent === 'out_of_scope') return OUT_OF_SCOPE;
  const hit = DOCS_FIXTURES.find((f) => f.probe.test(user));
  return hit ? hit.answer : DOCS_FALLBACK;
}
