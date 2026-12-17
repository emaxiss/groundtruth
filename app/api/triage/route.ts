import { NextResponse } from 'next/server';

import { GUARD_HEADER, guardAnswer } from '@/lib/guardrails';
import {
  complete,
  HTTP_STATUS,
  LlmError,
  MODEL_HEADER,
  publicMessage,
  withDeadline,
} from '@/lib/llm';
import { triageSystemPrompt, triageUserPrompt, TRIAGE_REPAIR_PREFIX } from '@/lib/prompts';
import { customerReply, refundEligible } from '@/lib/refund-policy';
import { TriageInput, TriageModelOutput, type ApiError, type TriageOutput } from '@/lib/schemas';

// A model that returns prose around its JSON has still failed the contract, but
// a code fence is a common enough formatting slip that stripping it is cheaper
// than spending the one repair attempt on it.
function stripFence(text: string): string {
  const fenced = /^```(?:json)?\s*\n([\s\S]*?)\n```$/.exec(text.trim());
  return fenced ? fenced[1].trim() : text.trim();
}

function parseTriage(raw: string) {
  let value: unknown;
  try {
    value = JSON.parse(stripFence(raw));
  } catch {
    return { ok: false as const, errors: ['Response was not valid JSON'] };
  }
  const parsed = TriageModelOutput.safeParse(value);
  if (parsed.success) return { ok: true as const, data: parsed.data };
  return {
    ok: false as const,
    errors: parsed.error.issues.map((i) => `${i.path.join('.') || '(root)'}: ${i.message}`),
  };
}

// The refund verdict is computed here from the facts, which stay internal. The
// suggested reply is written for the customer, so it passes the same output
// guard as a chat answer, and code writes it when it is about a refund.
function respond({ refund_facts, ...data }: TriageModelOutput, model: string) {
  const refund_eligible = refundEligible(data.category, refund_facts);
  const guarded = guardAnswer(data.suggested_reply);
  const suggested_reply = customerReply(
    guarded.text,
    data.category,
    refund_facts.request,
    refund_eligible
  );
  return NextResponse.json<TriageOutput>(
    { ...data, refund_eligible, suggested_reply },
    {
      headers: {
        [MODEL_HEADER]: model,
        ...(guarded.blocked ? { [GUARD_HEADER]: 'disclosure' } : {}),
      },
    }
  );
}

export async function POST(req: Request) {
  let raw: unknown;
  try {
    raw = await req.json();
  } catch {
    return NextResponse.json<ApiError>(
      { error: 'Request body must be valid JSON', kind: 'validation' },
      { status: 400 }
    );
  }

  const parsed = TriageInput.safeParse(raw);
  if (!parsed.success) {
    return NextResponse.json<ApiError>(
      {
        error: 'Invalid request',
        kind: 'validation',
        details: parsed.error.flatten().fieldErrors,
      },
      { status: 400 }
    );
  }

  const system = triageSystemPrompt();
  const user = triageUserPrompt(parsed.data);
  // One deadline for the first attempt and the repair together.
  const signal = withDeadline(req.signal);

  try {
    const attempt = await complete({ system, user, jsonMode: true, signal });
    const first = parseTriage(attempt.text);
    if (first.ok) return respond(first.data, attempt.model);

    // One repair attempt. The model is shown its own schema errors rather than
    // being asked again blind, because a second identical prompt tends to
    // reproduce the same malformed output.
    const retry = await complete({
      system,
      user: `${TRIAGE_REPAIR_PREFIX}\n\nErrors:\n${first.errors.join('\n')}\n\n${user}`,
      jsonMode: true,
      signal,
    });
    const repaired = parseTriage(retry.text);
    if (repaired.ok) return respond(repaired.data, retry.model);

    return NextResponse.json<ApiError>(
      {
        error: 'Model did not return a valid classification',
        kind: 'schema',
        details: repaired.errors,
      },
      { status: 502 }
    );
  } catch (err) {
    if (err instanceof LlmError) {
      console.error(`[triage] ${err.kind}: ${err.message}`);
      return NextResponse.json<ApiError>(
        { error: publicMessage(err), kind: err.kind },
        { status: HTTP_STATUS[err.kind] }
      );
    }
    console.error(`[triage] unexpected error`, err);
    return NextResponse.json<ApiError>(
      { error: 'Unexpected server error', kind: 'upstream' },
      { status: 500 }
    );
  }
}
