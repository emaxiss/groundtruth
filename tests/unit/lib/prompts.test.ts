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

// One field's line of the guidance, and its "name = meaning" entries.
function guidance(field: string): string {
  const line = triageSystemPrompt()
    .split('\n')
    .find((text) => text.startsWith(`- ${field}: `));
  return line ?? '';
}

function definitions(field: string): Record<string, string> {
  const entries = guidance(field).matchAll(/(\w+) = (.+?)(?=\. \w+ = |\.?$)/g);
  return Object.fromEntries([...entries].map(([, name, meaning]) => [name, meaning]));
}

// The first labelled run answered how_to on all five of its category misses.
// The prompt listed the categories and never said what they mean.
describe('triage category definitions', () => {
  it('defines every category in the schema and no other', () => {
    expect(Object.keys(definitions('category')).sort()).toEqual(
      [...TriageOutput.shape.category.options].sort()
    );
  });

  it('gives each category its own meaning', () => {
    const meanings = Object.values(definitions('category'));
    expect(meanings.length).toBeGreaterThan(0);
    expect(new Set(meanings).size).toBe(meanings.length);
    for (const meaning of meanings) expect(meaning.split(' ').length).toBeGreaterThan(4);
  });
});

// A workspace that was down came back "high" in some live answers: a blocked
// paying workspace was listed there, and an outage blocks one too.
describe('triage severity levels', () => {
  const levels = definitions('severity');
  const blockedReason = (level: string) =>
    level.split(', or ').find((part) => part.includes('blocked')) ?? '';

  it('defines every level in the schema and no other', () => {
    expect(Object.keys(levels).sort()).toEqual([...TriageOutput.shape.severity.options].sort());
  });

  it('names an outage under critical only', () => {
    const named = Object.keys(levels).filter((level) => /outage|nobody/.test(levels[level]));
    expect(named).toEqual(['critical']);
  });

  it('keeps TaskLoop failures out of the blocked customers under high', () => {
    expect(blockedReason(levels.high)).toMatch(/other than a TaskLoop failure/);
  });

  // "blocked (access, payment)" made live answers rate a complaint about a bill as high.
  it('rates a billing complaint low, not high', () => {
    expect(blockedReason(levels.high)).toMatch(/blocked from signing in or working/);
    expect(levels.low).toMatch(/billing complaint/);
  });
});

describe('triage reply rule', () => {
  const rule = guidance('suggested_reply');

  // Live replies said a request had been logged, noted, or would be passed on.
  it.each(['logged', 'noted', 'passed on', 'escalated', 'fixed'])(
    'rules out saying something was %s',
    (claim) => {
      const banned = rule.split('. ').filter((sentence) => /\bnever says\b/.test(sentence));
      expect(banned.join(' ')).toContain(claim);
    }
  );

  it('still lets a reply name the team and the next step', () => {
    const allowed = rule.split('. ').find((sentence) => /\bmay\b/.test(sentence));
    expect(allowed).toMatch(/team/);
    expect(allowed).toMatch(/customer can do/);
  });

  it('still keeps refunds out of the reply', () => {
    expect(rule).toContain('do not write about refunds');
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
