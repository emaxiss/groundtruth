import { afterEach, describe, expect, it, vi } from 'vitest';

import { chatSystemPrompt, promptHash, triageSystemPrompt } from '@/lib/prompts';
import { RefundFacts, TriageOutput } from '@/lib/schemas';

describe('system prompts', () => {
  it('ground the chat agent in the documentation', () => {
    expect(chatSystemPrompt()).toContain('Annual plans: full refund within 14 calendar days');
  });

  // Regression: the triage prompt carried the rules and the JSON contract but
  // no documentation, so the classifier judged refunds without ever seeing the
  // refund policy. Code decides the verdict now; the block grounds the reply.
  it('ground the triage classifier in the same documentation', () => {
    const prompt = triageSystemPrompt();
    expect(prompt).toContain('CLASSIFICATION CONTRACT');
    expect(prompt).toContain('Monthly plans: refund only within 48 hours');
    expect(prompt).toContain(
      'Duplicate charges and TaskLoop billing errors are always refund-eligible'
    );
  });
});

// The words in the routing rule that send each category to a team. A live run
// on 2026-11-21 routed a feature request to engineering because no rule named
// feature requests. A category added to the schema fails here until the
// routing rule says where it goes.
const ROUTED_BY: Record<TriageOutput['category'], string> = {
  billing: 'charges/refunds/invoices',
  bug: 'reproducible bugs',
  how_to: 'how-to',
  feature_request: 'feature requests',
  account: 'account/config issues',
  abuse: 'abuse',
};

describe('triage routing rule', () => {
  const rule = triageSystemPrompt()
    .split('\n')
    .find((line) => line.startsWith('- route_to:'));

  it.each(TriageOutput.shape.category.options)('says where a %s ticket goes', (category) => {
    expect(ROUTED_BY[category], `no routing words listed for ${category}`).toBeDefined();
    expect(rule).toContain(ROUTED_BY[category]);
  });

  it.each(TriageOutput.shape.route_to.options)('names the %s team', (team) => {
    expect(rule).toContain(team);
  });
});

describe('triage refund facts', () => {
  const prompt = triageSystemPrompt();
  const elapsed = RefundFacts.shape.elapsed.unwrap();

  it.each([
    ...RefundFacts.shape.request.options,
    ...RefundFacts.shape.interval.unwrap().options,
    ...elapsed.shape.unit.options,
  ])('lists "%s" in the contract', (value) => {
    expect(prompt).toContain(`"${value}"`);
  });

  it.each(Object.keys(RefundFacts.shape))('asks for "%s" and says how to fill it', (field) => {
    expect(prompt).toContain(`"${field}": `);
    expect(prompt.split('\n').find((line) => line.startsWith('- refund_facts:'))).toContain(
      ` ${field}: `
    );
  });

  it('does not ask the model for a verdict', () => {
    expect(prompt).not.toContain('refund_eligible');
  });
});

describe('prompt hash', () => {
  afterEach(() => {
    vi.doUnmock('@/lib/corpus');
    vi.resetModules();
  });

  it('is 12 hex characters and stable across calls', () => {
    expect(promptHash()).toMatch(/^[0-9a-f]{12}$/);
    expect(promptHash()).toBe(promptHash());
  });

  // A fact edit reaches the model through the grounding block, not the rules,
  // so the hash has to cover the block too.
  it('changes when a pinned fact changes', async () => {
    const before = promptHash();
    vi.resetModules();
    vi.doMock('@/lib/corpus', async (original) => ({
      ...(await original<Record<string, unknown>>()),
      buildGroundingBlock: () => 'Annual plans: full refund within 15 calendar days',
    }));
    const prompts = await import('@/lib/prompts');
    expect(prompts.promptHash()).not.toBe(before);
  });
});
