import { describe, expect, it } from 'vitest';

import { loadDocs, PINNED_FACTS } from '@/lib/corpus';

import { FACT_SOURCES } from './fact-sources';

const squash = (text: string) => text.replace(/\s+/g, ' ');

const docs = new Map(loadDocs().map((doc) => [doc.slug, squash(doc.body)]));

// A plain substring search would find "3 boards" in "13 boards" and "$0" in
// "$0.50", so a quote must not start or stop inside a word or a number.
function isQuotedFrom(quote: string, text: string): boolean {
  const literal = squash(quote).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`(?<![\\w.,$])${literal}(?!\\w|[.,]\\d)`).test(text);
}

// A figure is a whole number or decimal with its sign or unit. The unit may
// come before it ("day 15") or after the far end of a range ("99.0-99.9%").
const NUMBER = String.raw`\d+(?:,\d{3})*(?:\.\d+)?`;
const UNIT = String.raw`%|(?:GB|MB|(?:business |calendar )?(?:minute|min|hour|day|year|seat)s?)\b`;
const FIGURE = new RegExp(
  String.raw`(?:\b(day|hour)s? )?(\$?)(${NUMBER})(?=(?:-${NUMBER})?[ -]?(${UNIT})|)`,
  'gi'
);

function figures(text: string): string[] {
  return [...text.matchAll(FIGURE)].map(([, before, dollar, number, after]) => {
    const unit = (before ?? after ?? '')
      .toLowerCase()
      .replace('calendar ', '')
      .replace('minute', 'min')
      .replace(/s$/, '');
    return `${dollar}${Number(number.replaceAll(',', ''))} ${unit}`.trim();
  });
}

// Figures the quotes do not support. Each must be in the quote that matched
// the one before it or in a later quote, so swapped figures do not pass.
function unsupportedFigures(fact: string, quotes: string[]): string[] {
  let from = 0;
  return figures(fact).filter((figure) => {
    const at = quotes.findIndex((quote, i) => i >= from && figures(quote).includes(figure));
    if (at !== -1) from = at;
    return at === -1;
  });
}

const entries = Object.entries(FACT_SOURCES).flatMap(([slug, sources]) =>
  Object.entries(sources).map(([phrase, list]) => ({
    slug,
    phrase,
    facts: (PINNED_FACTS[slug] ?? []).filter((fact) => fact.includes(phrase)),
    quotes: list.map((source) =>
      typeof source === 'string' ? { doc: slug, quote: source } : source
    ),
  }))
);

describe('pinned facts', () => {
  it('each have one entry in the source map', () => {
    const sourced = entries.filter((e) => e.quotes.length > 0).flatMap((e) => e.facts);
    const unsourced = Object.values(PINNED_FACTS)
      .flat()
      .filter((fact) => sourced.filter((f) => f === fact).length !== 1);
    expect(unsourced, 'facts without exactly one entry in fact-sources.ts').toEqual([]);
  });

  it('leave no source entry without its fact', () => {
    const stale = entries.filter((e) => e.facts.length !== 1).map((e) => `${e.slug}: ${e.phrase}`);
    expect(stale, 'entries in fact-sources.ts that do not match exactly one fact').toEqual([]);
  });

  it.each(entries)('$slug, "$phrase": the documents still say it', ({ facts, quotes }) => {
    const missing = quotes.filter(({ doc, quote }) => !isQuotedFrom(quote, docs.get(doc) ?? ''));
    expect(missing, `quotes no longer in the documents, review the fact: ${facts[0]}`).toEqual([]);
  });

  it.each(entries)('$slug, "$phrase": the figures match', ({ facts, quotes }) => {
    const [fact = ''] = facts;
    const texts = quotes.map(({ quote }) => quote);
    expect(
      unsupportedFigures(fact, texts),
      `figures its quotes do not support, in this order, review the fact: ${fact}`
    ).toEqual([]);
    expect(
      texts.flatMap(figures).filter((figure) => !figures(fact).includes(figure)),
      `quoted figures the fact does not state, review the fact: ${fact}`
    ).toEqual([]);
  });
});

describe('figure matching', () => {
  it.each([
    ['Day 15 onward', ['15 day']],
    ['a 14-day trial, 14 calendar days', ['14 day', '14 day']],
    ['5-10 business days', ['5 business day', '10 business day']],
    ['99.0-99.9%, below 95.0%', ['99 %', '99.9 %', '95 %']],
    ['~43 min, approximately 43 minutes', ['43 min', '43 min']],
    ['$120/user/year for 10,000 tasks in 2014', ['$120', '10000', '2014']],
    ['2 GB / 50 GB', ['2 gb', '50 gb']],
  ])('reads "%s"', (text, expected) => {
    expect(figures(text)).toEqual(expected);
  });

  it('rejects swapped figures', () => {
    expect(unsupportedFigures('50 GB / 2 GB', ['2 GB (Free)', '50 GB (Pro)'])).toEqual(['2 gb']);
  });

  it('does not find a quote inside a longer number', () => {
    expect(isQuotedFrom('3 boards', 'up to 13 boards')).toBe(false);
    expect(isQuotedFrom('Free: $0', 'Free: $0.50')).toBe(false);
  });
});
