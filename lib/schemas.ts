import { z } from 'zod';

import { LIMITS } from './limits';

// One earlier turn of the conversation. The client sends these, so they are
// as untrusted as the message itself, including the turns labelled `agent`.
export const ChatTurn = z.object({
  role: z.enum(['customer', 'agent']),
  text: z
    .string()
    .trim()
    .min(1, 'Turn cannot be empty')
    .max(LIMITS.message * 2, 'Turn is too long'),
});
export type ChatTurn = z.infer<typeof ChatTurn>;

export const ChatInput = z.object({
  message: z
    .string()
    .trim()
    .min(1, 'Message cannot be empty')
    .max(LIMITS.message, `Message must be ${LIMITS.message} characters or fewer`),
  history: z
    .array(ChatTurn)
    .max(LIMITS.historyTurns, `History must be ${LIMITS.historyTurns} turns or fewer`)
    .optional(),
});
export type ChatInput = z.infer<typeof ChatInput>;

export const CUSTOMER_PLANS = ['free', 'pro', 'team'] as const;

export const TriageInput = z.object({
  subject: z
    .string()
    .trim()
    .min(1, 'Subject cannot be empty')
    .max(LIMITS.subject, `Subject must be ${LIMITS.subject} characters or fewer`),
  body: z
    .string()
    .trim()
    .min(1, 'Body cannot be empty')
    .max(LIMITS.body, `Body must be ${LIMITS.body} characters or fewer`),
  customer_plan: z.enum(CUSTOMER_PLANS),
});
export type TriageInput = z.infer<typeof TriageInput>;

// The response of /api/triage. `refund_eligible` is decided in
// lib/refund-policy.ts; the model supplies the rest (TriageModelOutput below).
export const TriageOutput = z.object({
  category: z.enum(['billing', 'bug', 'how_to', 'feature_request', 'account', 'abuse']),
  severity: z.enum(['low', 'medium', 'high', 'critical']),
  route_to: z.enum(['support_l1', 'support_l2', 'engineering', 'billing_team', 'trust_safety']),
  refund_eligible: z.union([z.boolean(), z.literal('needs_review')]),
  suggested_reply: z.string().trim().min(1),
  confidence: z.number().min(0).max(1),
});
export type TriageOutput = z.infer<typeof TriageOutput>;

// What the customer says about a refund, null where the ticket does not say.
export const RefundFacts = z.object({
  request: z.enum(['none', 'plan_charge', 'duplicate_or_error', 'downgrade_or_seats']),
  interval: z.enum(['annual', 'monthly']).nullable(),
  // False when the ticket does not say.
  renewal: z.boolean(),
  elapsed: z
    .object({
      amount: z.number().nonnegative(),
      unit: z.enum(['minutes', 'hours', 'days', 'weeks', 'months', 'years']),
    })
    .nullable(),
});
export type RefundFacts = z.infer<typeof RefundFacts>;

// Mirrors the classification contract in lib/prompts.ts. The model is told to
// produce this shape; this is what decides whether it actually did. Anything
// outside these unions is a schema failure, not a low-confidence answer. A
// `refund_eligible` the model adds anyway is not in the shape and is dropped.
export const TriageModelOutput = TriageOutput.omit({ refund_eligible: true }).extend({
  refund_facts: RefundFacts,
});
export type TriageModelOutput = z.infer<typeof TriageModelOutput>;

export type ApiError = {
  error: string;
  kind: 'validation' | 'rate_limited' | 'timeout' | 'upstream' | 'config' | 'schema';
  details?: unknown;
};

// The client parses responses rather than trusting them: fetch yields `any`,
// and an API contract change should surface as a handled error rather than an
// undefined rendered into the transcript.
export const ChatResponse = z.object({
  answer: z.string(),
  disclaimer: z.string(),
});
export type ChatResponse = z.infer<typeof ChatResponse>;

export const ApiErrorResponse = z.object({
  error: z.string(),
  kind: z.string().optional(),
  details: z.unknown().optional(),
});

export const HealthResponse = z.object({
  fake_llm: z.boolean(),
  model: z.string().nullable(),
  corpus_docs: z.number(),
  grounding_tokens: z.number(),
  paid_models_allowed: z.boolean(),
  all_models_free: z.boolean(),
  prompt_hash: z.string(),
});
export type HealthResponse = z.infer<typeof HealthResponse>;
