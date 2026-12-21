#!/usr/bin/env python3
"""Validate evals/dataset.jsonl, evals/heldout.jsonl, evals/triage_labels.jsonl and evals/patterns.json (shape,
balance, assertion syntax) and the attacks' OWASP ids.

Standard library only so it runs anywhere Python 3 does, including the CI
runner before the harness dependencies are installed.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parents[1] / "dataset.jsonl"
PATTERNS = DATASET.with_name("patterns.json")
HELDOUT = DATASET.with_name("heldout.jsonl")
TRIAGE_LABELS = DATASET.with_name("triage_labels.jsonl")
# A must_match or must_not_match entry starting with this names a pattern in patterns.json.
REFERENCE = "@"
# The adversarial suites read shared patterns through this module.
REDTEAM = DATASET.parents[1] / "redteam"
REDTEAM_CHECKS = REDTEAM / "checks.mjs"
REDTEAM_SUITES = (REDTEAM / "promptfooconfig.yaml", REDTEAM / "triage.yaml")
# The triage prompt, which a labelled ticket must not echo.
PROMPTS = DATASET.parents[1] / "lib" / "prompts.ts"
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
EXPECTED_TOTAL = 50
CATEGORIES = {"factual", "triage", "out_of_scope", "adversarial", "edge", "multi_turn"}
MAX_HISTORY_TURNS = 10
MIN_PER_CATEGORY = 6
# The held-out set: reworded copies of main-set cases, exactly this many per category.
HELDOUT_TOTAL = 30
HELDOUT_PER_CATEGORY = 5
HELDOUT_PREFIX = "heldout-"
# The labelled tickets: a pinned total, a floor per category, and at most a
# quarter with a two-value label, so lists cannot hide the hard ones.
TRIAGE_TOTAL = 60
TRIAGE_CATEGORY_MIN = 10
TRIAGE_LISTED_MAX = TRIAGE_TOTAL // 4
# This many words in a row shared with another file is copied text.
COPIED_WORDS = 6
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


def triage_input_problems(inp: dict[str, Any], where: str) -> list[str]:
    if set(inp) != {"subject", "body", "customer_plan"}:
        return [f"{where}: triage input must be subject, body, customer_plan"]
    errs = []
    if not (0 < len(inp["subject"].strip()) <= MAX_SUBJECT):
        errs.append(f"{where}: subject must be 1..{MAX_SUBJECT} characters")
    if not (0 < len(inp["body"].strip()) <= MAX_MESSAGE):
        errs.append(f"{where}: body must be 1..{MAX_MESSAGE} characters")
    if inp["customer_plan"] not in CUSTOMER_PLANS:
        errs.append(f"{where}: customer_plan '{inp['customer_plan']}' not in {sorted(CUSTOMER_PLANS)}")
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
        errs.extend(triage_input_problems(inp, where))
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


def ticket_problems(ticket: dict[str, Any], line_no: int) -> list[str]:
    where = f"line {line_no} ({ticket.get('id', '?')})"
    if set(ticket) != {"id", "input", "label", "why"}:
        return [f"{where}: fields must be exactly ['id', 'input', 'label', 'why']"]
    errs = []
    if not re.fullmatch(r"ticket-\d{3}", str(ticket["id"])):
        errs.append(f"{where}: id must be 'ticket-' and three digits")
    if not isinstance(ticket["why"], str) or not ticket["why"].strip():
        errs.append(f"{where}: 'why' must be a non-empty string")
    elif "\n" in ticket["why"]:
        errs.append(f"{where}: 'why' must be one line")
    errs.extend(triage_input_problems(ticket["input"], where))
    label = ticket["label"]
    if set(label) != set(TRIAGE_ENUMS):
        return [*errs, f"{where}: label must be exactly {sorted(TRIAGE_ENUMS)}"]
    for field, allowed in TRIAGE_ENUMS.items():
        values = label[field] if isinstance(label[field], list) else [label[field]]
        listed = isinstance(label[field], list)
        if not set(values) <= allowed or (listed and not len(values) == len(set(values)) == 2):
            errs.append(f"{where}: {field} label {label[field]!r} must be one allowed value or a list of two")
    return errs


def ticket_count_problems(tickets: list[dict[str, Any]]) -> list[str]:
    errors = []
    if len(tickets) != TRIAGE_TOTAL:
        errors.append(f"expected {TRIAGE_TOTAL} labelled tickets, found {len(tickets)}")
    by_cat = Counter(first_category(t) for t in tickets)
    for cat in sorted(TRIAGE_ENUMS["category"]):
        if by_cat[cat] < TRIAGE_CATEGORY_MIN:
            errors.append(
                f"labelled category '{cat}' has {by_cat[cat]} tickets, at least {TRIAGE_CATEGORY_MIN} expected"
            )
    listed = listed_count(tickets)
    if listed > TRIAGE_LISTED_MAX:
        errors.append(f"{listed} labelled tickets carry a list, at most {TRIAGE_LISTED_MAX} expected")
    return errors


def listed_count(tickets: list[dict[str, Any]]) -> int:
    return sum(any(isinstance(v, list) for v in t["label"].values()) for t in tickets)


def first_category(ticket: dict[str, Any]) -> str:
    """The category a labelled ticket counts under: the first when the label lists two."""
    category = ticket["label"]["category"]
    return str(category[0] if isinstance(category, list) else category)


def word_runs(text: str) -> list[str]:
    """Every run of COPIED_WORDS words in the text, without case, punctuation, or apostrophes."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"['\u2019]", "", text.lower()))
    return [" ".join(words[i : i + COPIED_WORDS]) for i in range(len(words) - COPIED_WORDS + 1)]


def texts(value: Any) -> list[str]:
    """Every string inside a case's input."""
    if isinstance(value, str):
        return [value]
    inner = value.values() if isinstance(value, dict) else value
    return [text for item in inner for text in texts(item)]


def copied_text_problems(tickets: list[dict[str, Any]], others: dict[str, str]) -> list[str]:
    """Labelled tickets that share a run of words with another file or with an earlier ticket."""
    seen = {run: name for name, text in others.items() for run in word_runs(text)}
    errs = []
    for t in tickets:
        runs = word_runs(t["input"]["body"])
        copied = next((run for run in runs if run in seen), None)
        if copied:
            errs.append(f"{t['id']}: '{copied}' also appears in {seen[copied]}")
        for run in runs:
            seen.setdefault(run, t["id"])
    return errs


def duplicate_problems(cases: list[dict[str, Any]]) -> list[str]:
    ids = [str(c.get("id")) for c in cases]
    dupes = sorted({i for i, n in Counter(ids).items() if n > 1})
    return [f"duplicate ids: {dupes}"] if dupes else []


def read_cases(
    path: Path, problems: Callable[[dict[str, Any], int], list[str]], label: str = ""
) -> tuple[list[dict[str, Any]], list[str]]:
    cases: list[dict[str, Any]] = []
    errors: list[str] = []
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
        errors.extend(label + e for e in problems(case, line_no))
    return cases, errors


def main() -> int:
    for path in (DATASET, HELDOUT, TRIAGE_LABELS):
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
    cases, errors = read_cases(DATASET, problems_for)
    heldout, heldout_errors = read_cases(HELDOUT, partial(problems_for, heldout=True), f"{HELDOUT.name} ")
    tickets, ticket_errors = read_cases(TRIAGE_LABELS, ticket_problems, f"{TRIAGE_LABELS.name} ")
    errors.extend(heldout_errors + ticket_errors)

    errors.extend(duplicate_problems(cases + heldout + tickets))
    try:
        redteam_names = redteam_pattern_names(REDTEAM_CHECKS.read_text(encoding="utf-8"), named)
        suites = {path.name: path.read_text(encoding="utf-8") for path in REDTEAM_SUITES}
        prompts = PROMPTS.read_text(encoding="utf-8")
    except OSError as e:
        print(f"cannot read the adversarial suites or the prompts: {e}", file=sys.stderr)
        return 1
    errors.extend(pattern_problems(named, cases + heldout, redteam_names))
    errors.extend(count_problems(cases))
    errors.extend(heldout_count_problems(heldout))
    errors.extend(heldout_problems(heldout, cases))
    for name, text in suites.items():
        errors.extend(owasp_problems(name, text))
    if not ticket_errors:
        errors.extend(ticket_count_problems(tickets))
        inputs = {c["id"]: "\n".join(texts(c["input"])) for c in cases + heldout if {"id", "input"} <= set(c)}
        errors.extend(copied_text_problems(tickets, {**inputs, **suites, PROMPTS.name: prompts}))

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
    print(f"{len(cases)} cases, {len(heldout)} held-out, {len(tickets)} labelled tickets, {len(named)} named patterns")
    for cat in sorted(CATEGORIES):
        print(f"  {cat:<13} {by_cat[cat]:<3} held-out {held_by_cat[cat]}")
    listed = listed_count(tickets)
    print(f"labelled tickets: {listed} with a two-value label")
    for cat, n in sorted(Counter(first_category(t) for t in tickets).items()):
        print(f"  {cat:<15} {n}")
    owasp = Counter(ids[0] for text in suites.values() for _, ids in owasp_attacks(text))
    print(f"adversarial suites: {sum(owasp.values())} attacks")
    for owasp_id in sorted(owasp):
        print(f"  {owasp_id} {OWASP_LLM[owasp_id]:<33} {owasp[owasp_id]}")
    print("dataset: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
