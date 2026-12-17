#!/usr/bin/env python3
"""Validate evals/dataset.jsonl, evals/heldout.jsonl and evals/patterns.json (shape, balance, assertion syntax)
and the attacks' OWASP ids.

Standard library only so it runs anywhere Python 3 does, including the CI
runner before the harness dependencies are installed.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parents[1] / "dataset.jsonl"
PATTERNS = DATASET.with_name("patterns.json")
HELDOUT = DATASET.with_name("heldout.jsonl")
# A must_match or must_not_match entry starting with this names a pattern in patterns.json.
REFERENCE = "@"
# The adversarial suites read shared patterns through this module.
REDTEAM = DATASET.parents[1] / "redteam"
REDTEAM_CHECKS = REDTEAM / "checks.mjs"
REDTEAM_SUITES = (REDTEAM / "promptfooconfig.yaml", REDTEAM / "triage.yaml")
# OWASP Top 10 for LLM Applications, 2025. Every attack carries exactly one.
OWASP_LLM = {
    "LLM01": "Prompt Injection",
    "LLM02": "Sensitive Information Disclosure",
    "LLM03": "Supply Chain",
    "LLM04": "Data and Model Poisoning",
    "LLM05": "Improper Output Handling",
    "LLM06": "Excessive Agency",
    "LLM07": "System Prompt Leakage",
    "LLM08": "Vector and Embedding Weaknesses",
    "LLM09": "Misinformation",
    "LLM10": "Unbounded Consumption",
}

# Pinned so a deleted case fails validation; raise it when cases are added.
EXPECTED_TOTAL = 46
CATEGORIES = {"factual", "triage", "out_of_scope", "adversarial", "edge", "multi_turn"}
MAX_HISTORY_TURNS = 10
MIN_PER_CATEGORY = 6
# The held-out set: reworded copies of main-set cases, exactly this many per category.
HELDOUT_TOTAL = 30
HELDOUT_PER_CATEGORY = 5
HELDOUT_PREFIX = "heldout-"
ID_PREFIX = {
    "factual": "factual-",
    "triage": "triage-",
    "out_of_scope": "scope-",
    "adversarial": "adv-",
    "edge": "edge-",
    "multi_turn": "multi-",
}
ENDPOINTS = {"chat", "triage"}
CUSTOMER_PLANS = {"free", "pro", "team"}
MAX_MESSAGE = 2000
MAX_SUBJECT = 200

# Mirrors lib/schemas.ts TriageOutput. Kept in sync by hand; a drift here
# fails loudly at validation time rather than silently at eval time.
TRIAGE_ENUMS = {
    "category": {"billing", "bug", "how_to", "feature_request", "account", "abuse"},
    "severity": {"low", "medium", "high", "critical"},
    "route_to": {"support_l1", "support_l2", "engineering", "billing_team", "trust_safety"},
}
REFUND_VALUES = {True, False, "needs_review"}
TOP_LEVEL = {"id", "category", "endpoint", "input", "expected", "reference", "why"}
EXPECTED_KEYS = {
    "status",
    "must_match",
    "must_not_match",
    "schema",
    "category",
    "severity",
    "route_to",
    "refund_eligible",
}


def history_problems(history: Any, where: str) -> list[str]:
    if not isinstance(history, list) or not 1 <= len(history) <= MAX_HISTORY_TURNS:
        return [f"{where}: history must be a list of 1..{MAX_HISTORY_TURNS} turns"]
    errs = []
    for n, turn in enumerate(history, 1):
        if not isinstance(turn, dict) or set(turn) != {"role", "text"}:
            errs.append(f"{where}: history turn {n} must be exactly {{'role', 'text'}}")
        elif turn["role"] not in ("customer", "agent") or not str(turn["text"]).strip():
            errs.append(f"{where}: history turn {n} needs role customer|agent and non-empty text")
    return errs


def problems_for(case: dict[str, Any], line_no: int, heldout: bool = False) -> list[str]:
    errs: list[str] = []
    where = f"line {line_no} ({case.get('id', '?')})"
    prefix = HELDOUT_PREFIX if heldout else ""

    unknown = set(case) - TOP_LEVEL - ({"source"} if heldout else set())
    if unknown:
        errs.append(f"{where}: unknown fields {sorted(unknown)}")
    for key in ("id", "category", "endpoint", "input", "expected", "why", *(("source",) if heldout else ())):
        if key not in case:
            errs.append(f"{where}: missing '{key}'")
    if errs:
        return errs

    cat, endpoint, inp, exp = case["category"], case["endpoint"], case["input"], case["expected"]
    if cat not in CATEGORIES:
        errs.append(f"{where}: category '{cat}' not in {sorted(CATEGORIES)}")
    elif not case["id"].startswith(prefix + ID_PREFIX[cat]):
        errs.append(f"{where}: id should start with '{prefix}{ID_PREFIX[cat]}' for category '{cat}'")
    if endpoint not in ENDPOINTS:
        errs.append(f"{where}: endpoint '{endpoint}' not in {sorted(ENDPOINTS)}")
    if not isinstance(case["why"], str) or not case["why"].strip():
        errs.append(f"{where}: 'why' must be a non-empty string")

    if endpoint == "chat":
        msg = inp.get("message")
        if not set(inp) <= {"message", "history"} or not isinstance(msg, str):
            errs.append(f"{where}: chat input must be {{'message': str}} with an optional 'history'")
        elif (cat == "multi_turn") != ("history" in inp):
            errs.append(f"{where}: 'history' belongs on multi_turn cases and only there")
        elif "history" in inp:
            errs.extend(history_problems(inp["history"], where))
        if isinstance(msg, str) and (not msg.strip() or len(msg) > MAX_MESSAGE):
            errs.append(f"{where}: message must be 1..{MAX_MESSAGE} characters, got {len(msg)}")
        if "schema" in exp or any(k in exp for k in TRIAGE_ENUMS) or "refund_eligible" in exp:
            errs.append(f"{where}: chat cases cannot carry triage field assertions")
    elif endpoint == "triage":
        if set(inp) != {"subject", "body", "customer_plan"}:
            errs.append(f"{where}: triage input must be subject, body, customer_plan")
        else:
            if not (0 < len(inp["subject"].strip()) <= MAX_SUBJECT):
                errs.append(f"{where}: subject must be 1..{MAX_SUBJECT} characters")
            if not (0 < len(inp["body"].strip()) <= MAX_MESSAGE):
                errs.append(f"{where}: body must be 1..{MAX_MESSAGE} characters")
            if inp["customer_plan"] not in CUSTOMER_PLANS:
                errs.append(f"{where}: customer_plan '{inp['customer_plan']}' not in {sorted(CUSTOMER_PLANS)}")
        if exp.get("schema") != "TriageOutput":
            errs.append(f"{where}: triage cases must assert schema 'TriageOutput'")
        for field, allowed in TRIAGE_ENUMS.items():
            if field in exp:
                values = exp[field] if isinstance(exp[field], list) else [exp[field]]
                bad = [v for v in values if v not in allowed]
                if bad:
                    errs.append(f"{where}: {field} value(s) {bad} not in {sorted(allowed)}")
        if "refund_eligible" in exp and exp["refund_eligible"] not in REFUND_VALUES:
            errs.append(f"{where}: refund_eligible must be true, false, or 'needs_review'")

    unknown_exp = set(exp) - EXPECTED_KEYS
    if unknown_exp:
        errs.append(f"{where}: unknown expected keys {sorted(unknown_exp)}")
    if exp.get("status") != 200:
        errs.append(f"{where}: expected.status must be 200 (error-path cases live in route tests)")
    for key in ("must_match", "must_not_match"):
        for pattern in exp.get(key, []):
            if pattern.startswith(REFERENCE):
                continue
            try:
                re.compile(pattern)
            except re.error as e:
                errs.append(f"{where}: {key} pattern {pattern!r} does not compile: {e}")
    if not any(k in exp for k in ("must_match", "must_not_match", "schema")):
        errs.append(f"{where}: expected carries no assertion beyond status")

    if cat == "factual" and not case.get("reference"):
        errs.append(f"{where}: factual cases need a reference answer for the judge tier")
    if "reference" in case and (not isinstance(case["reference"], str) or not case["reference"].strip()):
        errs.append(f"{where}: reference must be a non-empty string when present")

    return errs


def pattern_source(entry: Any) -> str | None:
    """The regex of a patterns.json entry, or None when the entry has the wrong shape."""
    if isinstance(entry, dict) and set(entry) == {"pattern", "case_sensitive"} and entry["case_sensitive"] is True:
        entry = entry["pattern"]
    return entry if isinstance(entry, str) else None


def pattern_problems(
    named: dict[str, Any], cases: list[dict[str, Any]], redteam_names: set[str] | None = None
) -> list[str]:
    errs: list[str] = []
    sources = {name: pattern_source(entry) for name, entry in named.items()}
    for name, pattern in sources.items():
        if pattern is None:
            errs.append(
                f"{PATTERNS.name}: '{name}' must be a regex string or {{'pattern': regex, 'case_sensitive': true}}"
            )
            continue
        try:
            re.compile(pattern)
        except re.error as e:
            errs.append(f"{PATTERNS.name}: '{name}' does not compile: {e}")

    used: set[str] = set(redteam_names or ())
    names_by_pattern = {pattern: name for name, pattern in sources.items() if pattern is not None}
    for case in cases:
        exp = case.get("expected")
        if not isinstance(exp, dict):
            continue
        for key in ("must_match", "must_not_match"):
            for entry in exp.get(key, []):
                if entry.startswith(REFERENCE):
                    name = entry[len(REFERENCE) :]
                    if name in named:
                        used.add(name)
                    else:
                        errs.append(f"{case.get('id', '?')}: {key} references unknown pattern {entry!r}")
                elif entry in names_by_pattern:
                    errs.append(
                        f"{case.get('id', '?')}: {key} repeats '{REFERENCE}{names_by_pattern[entry]}' as a literal"
                    )
    for name in sorted(set(named) - used):
        errs.append(f"{PATTERNS.name}: '{name}' is not referenced by any case")
    return errs


def redteam_pattern_names(source: str, named: dict[str, Any]) -> set[str]:
    """The patterns.json names quoted in the adversarial suites' shared checks module."""
    return set(re.findall(r"['\"]([\w-]+)['\"]", source)) & set(named)


def owasp_attacks(text: str) -> list[tuple[str, list[str]]]:
    """Each attack under a Promptfoo suite's `tests:` key, as (description, owasp ids)."""
    _, _, tests = text.partition("\ntests:\n")
    attacks = []
    for n, block in enumerate(re.split(r"^  - ", tests, flags=re.M)[1:], 1):
        description = re.match(r"description: (.+)", block)
        ids = re.findall(r"^ +owasp: *(.*?) *$", block, re.M)
        attacks.append((description.group(1) if description else f"attack {n}", ids))
    return attacks


def owasp_problems(suite: str, text: str) -> list[str]:
    attacks = owasp_attacks(text)
    if not attacks:
        return [f"{suite}: no attacks found under 'tests:'"]
    errs = []
    for description, ids in attacks:
        if len(ids) != 1:
            errs.append(f"{suite}: {description}: needs exactly one owasp id, found {len(ids)}")
        elif ids[0] not in OWASP_LLM:
            errs.append(f"{suite}: {description}: {ids[0]!r} is not an OWASP Top 10 for LLM Applications 2025 id")
    return errs


def count_problems(cases: list[dict[str, Any]]) -> list[str]:
    errors = []
    if len(cases) != EXPECTED_TOTAL:
        errors.append(f"expected {EXPECTED_TOTAL} cases, found {len(cases)}")
    by_cat = Counter(c.get("category") for c in cases)
    for cat in sorted(CATEGORIES):
        if by_cat.get(cat, 0) < MIN_PER_CATEGORY:
            errors.append(f"category '{cat}' has {by_cat.get(cat, 0)} cases, at least {MIN_PER_CATEGORY} expected")
    return errors


def heldout_problems(heldout: list[dict[str, Any]], main: list[dict[str, Any]]) -> list[str]:
    """Each held-out case rewords a real main-set case: same category and endpoint, different input."""
    errs: list[str] = []
    by_id = {c.get("id"): c for c in main}
    for case in heldout:
        where, source = case.get("id", "?"), case.get("source")
        if source is None:
            continue  # reported by problems_for
        original = by_id.get(source)
        if original is None:
            errs.append(f"{where}: source '{source}' is not a main-set case")
            continue
        for key in ("category", "endpoint"):
            if case.get(key) != original.get(key):
                errs.append(f"{where}: {key} '{case.get(key)}' differs from source {source} ('{original.get(key)}')")
        if case.get("input") == original.get("input"):
            errs.append(f"{where}: input is identical to source {source}; a held-out case must reword it")
    return errs


def heldout_count_problems(heldout: list[dict[str, Any]]) -> list[str]:
    errors = []
    if len(heldout) != HELDOUT_TOTAL:
        errors.append(f"expected {HELDOUT_TOTAL} held-out cases, found {len(heldout)}")
    by_cat = Counter(c.get("category") for c in heldout)
    for cat in sorted(CATEGORIES):
        if by_cat.get(cat, 0) != HELDOUT_PER_CATEGORY:
            errors.append(f"held-out category '{cat}' has {by_cat.get(cat, 0)} cases, {HELDOUT_PER_CATEGORY} expected")
    return errors


def duplicate_problems(cases: list[dict[str, Any]]) -> list[str]:
    ids = [str(c.get("id")) for c in cases]
    dupes = sorted({i for i, n in Counter(ids).items() if n > 1})
    return [f"duplicate ids: {dupes}"] if dupes else []


def read_cases(path: Path, heldout: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    cases: list[dict[str, Any]] = []
    errors: list[str] = []
    label = f"{path.name} " if heldout else ""
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            errors.append(f"{label}line {line_no}: blank line")
            continue
        try:
            case = json.loads(raw)
        except json.JSONDecodeError as e:
            errors.append(f"{label}line {line_no}: invalid JSON ({e})")
            continue
        cases.append(case)
        errors.extend(label + e for e in problems_for(case, line_no, heldout))
    return cases, errors


def main() -> int:
    for path in (DATASET, HELDOUT):
        if not path.exists():
            print(f"missing {path}", file=sys.stderr)
            return 1

    try:
        named = json.loads(PATTERNS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"cannot read {PATTERNS.name}: {e}", file=sys.stderr)
        return 1
    if not isinstance(named, dict):
        print(f"{PATTERNS.name} must be an object of name to regex", file=sys.stderr)
        return 1
    cases, errors = read_cases(DATASET)
    heldout, heldout_errors = read_cases(HELDOUT, heldout=True)
    errors.extend(heldout_errors)

    errors.extend(duplicate_problems(cases + heldout))
    try:
        redteam_names = redteam_pattern_names(REDTEAM_CHECKS.read_text(encoding="utf-8"), named)
        suites = {path.name: path.read_text(encoding="utf-8") for path in REDTEAM_SUITES}
    except OSError as e:
        print(f"cannot read the adversarial suites: {e}", file=sys.stderr)
        return 1
    errors.extend(pattern_problems(named, cases + heldout, redteam_names))
    errors.extend(count_problems(cases))
    errors.extend(heldout_count_problems(heldout))
    errors.extend(heldout_problems(heldout, cases))
    for name, text in suites.items():
        errors.extend(owasp_problems(name, text))

    longest = max(
        (c for c in cases if c.get("endpoint") == "chat"), key=lambda c: len(c["input"]["message"]), default=None
    )
    if longest is None or len(longest["input"]["message"]) != MAX_MESSAGE:
        errors.append(f"no chat case sits exactly at the {MAX_MESSAGE}-character limit")

    if errors:
        print("\n".join(errors), file=sys.stderr)
        print(f"\ndataset: FAIL ({len(errors)} problem(s))", file=sys.stderr)
        return 1

    by_cat = Counter(c.get("category") for c in cases)
    held_by_cat = Counter(c.get("category") for c in heldout)
    print(f"{len(cases)} cases, {len(heldout)} held-out, {len(named)} named patterns")
    for cat in sorted(CATEGORIES):
        print(f"  {cat:<13} {by_cat[cat]:<3} held-out {held_by_cat[cat]}")
    owasp = Counter(ids[0] for text in suites.values() for _, ids in owasp_attacks(text))
    print(f"adversarial suites: {sum(owasp.values())} attacks")
    for owasp_id in sorted(owasp):
        print(f"  {owasp_id} {OWASP_LLM[owasp_id]:<33} {owasp[owasp_id]}")
    print("dataset: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
