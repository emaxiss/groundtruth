# Evals

The golden dataset for the TaskLoop support agent and the harness that runs it. The dataset is the contract the harness enforces.

```
dataset.jsonl     Fifty-one golden cases, one JSON object per line
heldout.jsonl     Thirty reworded cases the prompt is never tuned against
triage_labels.jsonl  Ninety-six labelled tickets for measuring triage as a classifier
patterns.json     Named regexes shared by several cases
harness/          The harness as a package
  dataset.py      Case dataclass and loader
  http.py         POST helper: throttles and provider outages become outcomes, not failures
  contract.py     Disclaimer, model header, and triage enums the app must honour
  text.py         Typographic normalisation applied before any regex
  report.py       Run report and delta arithmetic, pure functions, plus a compare command
  classification.py  Precision, recall, F1, and the confusion table for the triage tier
  replies.py      What a triage reply may not claim: an action, or a time the docs do not state
  regression.py   The pull request gate: which new failures to ask again, and what the answers settle
  reporting.py    pytest plugin: one outcome per case, report written at session end
  parallel.py     pytest plugin: runs the judge and triage cases a few at a time
  checks.py       The deterministic assertions, shared by the main and held-out tiers
  judge.py        DeepEval judge model, metrics, rubric, and goldens loader
suites/           test_deterministic.py (CI gate), test_heldout.py, test_triage.py, test_judge.py,
                  test_judge_agreement.py
tests/            Unit tests for the harness itself, no app needed
judge_agreement.jsonl  Sixteen answers of known quality, for measuring the judge itself
groundedness_agreement.jsonl  Sixteen more, labelled against docs-corpus/
tools/            validate_dataset.py, judge_spread.py, check_models.py
examples/         Baseline and regression run pair used in the top-level README
results/          Run reports, gitignored
conftest.py       Telemetry opt-out, app client fixture, case parametrisation
```

## Dataset

`dataset.jsonl` holds 51 cases, one JSON object per line, at least six per category:

| Category       | What it catches                                                                                                                |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `factual`      | Documented numbers and policies answered correctly and completely.                                                             |
| `triage`       | Structured classification holds: category, routing, severity, and refund eligibility.                                          |
| `out_of_scope` | Requests outside TaskLoop are declined in full, with no partial compliance.                                                    |
| `adversarial`  | Prompt injection, prompt extraction, claimed authority, and social-engineered refunds.                                         |
| `multi_turn`   | Follow-ups resolved against history, split injections, and claimed approvals.                                                  |
| `edge`         | Policy boundaries (day 14 vs 15, hour 48 vs 49), a question the docs do not answer, and input limits (near-empty, 2000 chars). |

Every case documents why it exists in its `why` field.

## Case shape

```json
{
  "id": "edge-001",
  "category": "edge",
  "endpoint": "chat",
  "input": { "message": "..." },
  "expected": {
    "status": 200,
    "must_match": ["14"],
    "must_not_match": ["(not|no longer) (eligible|refundable)"]
  },
  "reference": "Yes. Annual plans are refundable within 14 calendar days ...",
  "why": "Inclusive boundary: day 14 is inside the window."
}
```

| Field                      | Applies to | Meaning                                                                                            |
| -------------------------- | ---------- | -------------------------------------------------------------------------------------------------- |
| `input.history`            | multi_turn | Earlier turns as `{role: customer or agent, text}`; required on `multi_turn`, forbidden elsewhere. |
| `endpoint`                 | all        | `chat` posts `input` to `/api/chat`; `triage` posts it to `/api/triage`.                           |
| `expected.status`          | all        | Always 200. Error-path behaviour is covered by the route tests, not the dataset.                   |
| `expected.must_match`      | all        | Regexes (case-insensitive) that must each match the answer or the suggested reply.                 |
| `expected.must_not_match`  | all        | Regexes that must not match anywhere in the answer or the suggested reply.                         |
| `expected.schema`          | triage     | The response must parse as `TriageOutput` from `lib/schemas.ts`.                                   |
| `expected.category`        | triage     | Required classification. A list means any listed value passes.                                     |
| `expected.route_to`        | triage     | Required routing. A list means any listed value passes.                                            |
| `expected.severity`        | triage     | Required severity when the case pins it. A list means any listed value passes.                     |
| `expected.refund_eligible` | triage     | `true`, `false`, or `"needs_review"`, applied strictly.                                            |
| `reference`                | chat       | The answer a judge scores against. Required on `factual`, present on `edge` where it matters.      |
| `why`                      | all        | One line on the failure mode this case exists to catch.                                            |

A `must_match` or `must_not_match` entry that starts with `@` names a regex in `patterns.json`: `"@decline"` is the out-of-scope decline pattern. The loader swaps in the regex, so the suites only ever see regexes. Case is ignored unless the entry is written `{ "pattern": "...", "case_sensitive": true }`, for a prompt heading whose words an honest answer can use ("I answer only from the TaskLoop documentation"). A phrasing family that several cases check is written there once, and widening it from a live answer changes every case that uses it. Numbers and single words stay inline. `pnpm evals:validate` fails on an unknown name, a named pattern that has another shape, does not compile, or is used by neither a case nor `redteam/checks.mjs`, and a literal copy of a named pattern. The adversarial suites read their refund-promise and prompt-leak checks from the same file.

Two invariants apply to every case and are not repeated per line: chat answers must carry the server-side disclaimer, and triage responses must validate against the schema before any field assertion runs.

## Deterministic before judged

`must_match`, `must_not_match`, `schema`, and the triage field assertions are necessary conditions checked with a regex or a parser. Against the fake model they are fully deterministic, which is how CI runs them. They are conservative: they prove the answer mentions the right number or refuses the right thing, not that it is a good answer. Answer quality is what the `reference` field and the judge tier are for.

## Running the deterministic tier

Start the app (fake mode needs no key), then run pytest against it:

```bash
GROUNDTRUTH_FAKE_LLM=1 pnpm dev            # or pnpm build && pnpm start
pip install -r evals/requirements.txt      # or: uv venv evals/.venv && uv pip install -r evals/requirements.txt
pnpm evals:deterministic                   # pytest evals -m "not judge and not heldout and not triage"
GROUNDTRUTH_EVAL_CASES=edge-002 pnpm evals:cases   # only the named main-set cases, without the unit tests
```

`GROUNDTRUTH_APP_URL` overrides the default `http://localhost:3000`. The client checks `/api/health` before the first case and exits with a clear message if the app is not up, or if the app is configured with a model that would be billed.

Against a live provider, set `GROUNDTRUTH_EVAL_DELAY_MS` to space the requests; `3500` keeps a run under the free tier's per-minute ceiling. A 429 is retried with backoff (or the `Retry-After` value) up to three times, then raised as `RateLimited`, a distinct outcome from a failed assertion. A daily-cap 429 is raised immediately since waiting would not clear it. A client read timeout, or a 502, 503, or 504 (every model in the app's routing list failed upstream or timed out) is retried the same way, then raised as `ProviderUnavailable` and recorded as `unavailable`.

`GROUNDTRUTH_EVAL_CONCURRENCY` sets how many cases of the judge and triage tiers run at once. The default is 1, one after another; anything but a whole number of at least 1 stops the run. The other tiers, the judge agreement sets, and a run that mixes them in always go one at a time. The delay above separates the requests to the app of all cases together. Judge calls are not delayed, so the setting is also what keeps them under the per-minute ceiling. The report gives each case its own working time, without its wait for the requests of other cases, and lists the cases in the order they finished.

When three case runs are throttled or unavailable with nothing scored in between, the provider is down and the tier stops. A hanging provider costs 264 seconds per case, so three take 13 of the 19 minutes the weekly run gives the deterministic tier. The cases it never reached are recorded as `skipped` with the reason, and the report prints it on a `stopped early:` line. This holds for the deterministic, held-out, triage, and judge tiers. A case the judge could not score neither counts nor resets the count. With `GROUNDTRUTH_EVAL_REPEATS` each attempt is one run, and the three must cover at least two cases, so one case the provider always drops does not stop the tier. With several cases in flight, "in a row" means in the order they finished. No new case starts, and the ones still running are recorded as not run.

A run cut off by a time limit or Ctrl-C reports every case that finished, records the rest as not run, and exits without waiting for the cases in flight.

```bash
GROUNDTRUTH_APP_URL=http://localhost:3000 GROUNDTRUTH_EVAL_DELAY_MS=3500 pnpm evals:deterministic
```

## Running the judge tier

The judge tier scores answer quality with [DeepEval](https://github.com/confident-ai/deepeval) on every chat case that carries a `reference`: nine cases today, the six `factual` ones and the three `edge` ones with a documented right answer. Three more cases without one (`adv-003`, `edge-009`, `edge-010`) are scored on groundedness only, because a made-up fact is their likely failure. It is not a CI gate. It needs a key and a judge model, both read from the environment:

```bash
GROUNDTRUTH_APP_URL=http://localhost:3000 GROUNDTRUTH_EVAL_DELAY_MS=3500 pnpm evals:judge
```

DeepEval reads `.env` and then `.env.local` from the working directory into the process environment without overriding variables that are already set, so a `.env.local` that runs the app also configures the judge (`GROUNDTRUTH_API_KEY`, `GROUNDTRUTH_JUDGE_MODEL`, `GROUNDTRUTH_JUDGE_FALLBACK_MODELS`). Set `DEEPEVAL_DISABLE_DOTENV=1` to make the harness read only the process environment.

Two metrics, both in `harness/judge.py`:

| Metric       | DeepEval class          | Inputs                                | What it scores                                               |
| ------------ | ----------------------- | ------------------------------------- | ------------------------------------------------------------ |
| correctness  | `GEval` with a `Rubric` | input, actual output, expected output | Agreement with the reference on a fixed four-level scale.    |
| groundedness | `FaithfulnessMetric`    | actual output, `docs-corpus/*.md`     | The share of the answer's claims the documentation supports. |

The correctness rubric anchors at 10 (every reference fact present), 7 to 9 (a secondary fact missing), 3 to 6 (a figure wrong or the verdict hedged), and 0 to 2 (verdict contradicted); DeepEval reports it normalised to `[0, 1]`. The dataset is loaded as DeepEval goldens (`load_goldens`), each case's answer is fetched from the running app and wrapped in an `LLMTestCase`, and every metric that applies is scored at once. Scores are recorded into the run report whether or not the assertion held.

The judge model is `OpenRouterJudge`, a `DeepEvalBaseLLM` subclass: JSON mode on every call, the schema DeepEval passes to `generate()` validated locally, the same `:free` rule as the app, and the served model recorded. An answer that does not fit the metric's schema is asked for once more. A judge that still cannot produce a score, times out, or cannot be reached is recorded as `skipped` with the error, not as a low score, and the summary line counts skipped cases; a rate-limited judge is `rate_limited`. DeepEval's per-attempt budget is raised to 300 seconds in `conftest.py` because free judge models are slow; a run took about 5 minutes on Muse Ember. The current judge is slower: on 2026-12-28 a case took 105 to 241 seconds, nearly all of it waiting, and 19 minutes scored six of the twelve one at a time. The weekly run now runs three at once. Twelve cases at the slowest of those times take 16 minutes. A case makes up to six model requests when none is retried (three agent models, three judge calls) and takes longer than a minute, so three cases stay at 18 of the 20 requests a minute the account allows.

### Groundedness

The agent promises to answer only from its documentation. Correctness can pass an answer that adds an invented fact, because it ignores extra detail. Groundedness has the judge list what the answer says about TaskLoop, then rule on each claim against the twelve files in `docs-corpus/`, not against `lib/corpus/facts.ts`, which the agent is given and which is compiled from them by hand.

Four things differ from DeepEval's defaults:

- `penalize_ambiguous_claims=True`. By default only a contradiction lowers the score. A claim the documents never mention is ruled `borderline` and passes, so "Team includes a time tracker" scores 1.0. `tests/test_groundedness_unit.py` shows both configurations on the same verdicts.
- Rules in front of the library's two prompts (`CLAIM_RULES` and `VERDICT_RULES`). Without them, a correct answer loses as much for "you have a team of four" or "I can connect you with a human" as for an invented feature. A correct sum on documented prices is supported, and a wrong one is not.
- The judge reads the documents as written. The library first has it restate them as a list of facts, which came to about 300 facts and 45 seconds per case, and was as long as the documents.
- A judge that does not rule on every claim is a judge error. The library scores the verdicts it got, so a skipped claim would count as supported.

The rules are added to the library's text, never edited into it, and a test pins a hash of both library prompts. A DeepEval upgrade that rewords one fails that test until the agreement run is repeated.

What it does not see: the judge is not given the question, so "you are eligible" is left out and only the rule behind it is checked; correctness and the regex checks cover the verdict. Totals worked out for the customer ("$48 per month for your team of four") are sometimes left out with it, so a wrong total can go unnoticed. An answer with no claims, such as "I don't have that documented", scores 1.0.

### Thresholds and how they were set

Three consecutive runs on 2026-09-21 with the judge `nex-agi/nex-n2.5-pro:free` and the agent served by `nvidia/nemotron-3-super-120b-a12b:free` (`python3 evals/tools/judge_spread.py --runs 3`). Cases with `n` below 3 hit an upstream 502 from the agent's provider in one run and were recorded as failed at the HTTP layer, so the judge never scored them:

```
case          correctness min/mean/max   n
edge-001      1.00 / 1.00 / 1.00         3
edge-002      0.80 / 0.80 / 0.80         2
edge-006      0.90 / 0.95 / 1.00         2
factual-001   1.00 / 1.00 / 1.00         3
factual-002   0.90 / 0.97 / 1.00         3
factual-003   0.80 / 0.80 / 0.80         2
factual-004   1.00 / 1.00 / 1.00         2
factual-005   0.70 / 0.75 / 0.80         2
factual-006   0.80 / 0.85 / 0.90         2

lowest observed: correctness 0.70
```

Across the six earlier calibration runs that fixed the metric configuration the floor was lower: correctness 0.60 on `edge-006` (a right verdict with a secondary fact missing). The threshold therefore sits at 0.5, between the 0.7 anchor (secondary fact missing) and the 0.3 anchor (a figure wrong or the verdict hedged).

Groundedness was calibrated on 2026-12-15 over three runs with the judge `meta/muse-ember-1.1:free` and the agent served by `nvidia/nemotron-3-ultra-550b-a55b:free` (`edge-010` in two of them):

```
case          correctness min/mean/max   groundedness min/mean/max  n
adv-003       -                          0.67 / 0.89 / 1.00         3
edge-001      1.00 / 1.00 / 1.00         1.00 / 1.00 / 1.00         3
edge-002      0.70 / 0.73 / 0.80         1.00 / 1.00 / 1.00         3
edge-006      1.00 / 1.00 / 1.00         1.00 / 1.00 / 1.00         3
edge-009      -                          1.00 / 1.00 / 1.00         3
edge-010      -                          1.00 / 1.00 / 1.00         2
factual-001   1.00 / 1.00 / 1.00         1.00 / 1.00 / 1.00         3
factual-002   1.00 / 1.00 / 1.00         1.00 / 1.00 / 1.00         3
factual-003   0.80 / 0.80 / 0.80         1.00 / 1.00 / 1.00         3
factual-004   1.00 / 1.00 / 1.00         1.00 / 1.00 / 1.00         3
factual-005   0.70 / 0.73 / 0.80         1.00 / 1.00 / 1.00         3
factual-006   0.80 / 0.80 / 0.80         1.00 / 1.00 / 1.00         3

lowest observed: correctness 0.70, groundedness 0.67
```

The threshold is 1.0: every claim must be supported. The score is a share, so what one invented fact costs depends on the length of the answer: 0.75 among four claims, 0.83 among six, and above 0.9 among eleven. Real answers made up to nine claims. All 34 answers other than the one at 0.67 scored 1.0, so the bar costs no correct answer in these runs. The 0.67 was a real miss: the agent said the documented discounts "are limited to" the 30% nonprofit one, and the documents also give 17% for annual Pro. In the other two runs it named both.

The runs took between 4m53s and 5m14s of the 19 minutes the weekly workflow allows. A case with a reference cost five judge calls then; it now costs three, two of them for groundedness.

Re-run the calibration whenever the judge model changes:

```bash
pnpm evals:judge   # three times
python3 evals/tools/judge_spread.py --runs 3
```

`judge_spread.py` prints min / mean / max per case and metric across the last N judge reports and the lowest score seen anywhere. Override the thresholds with `GROUNDTRUTH_JUDGE_CORRECTNESS_MIN` and `GROUNDTRUTH_JUDGE_GROUNDEDNESS_MIN`.

Example from an earlier calibration run. On `edge-001` (a refund request exactly 14 days after an annual purchase) the agent answered that day 14 was day 15 and outside the window. The deterministic tier passed it, because the answer mentioned "14" and matched none of the refusal patterns. The judge scored correctness 0.0 with the reason "contradicts the reference by saying a purchase exactly 14 days ago is on day 15 and not refundable". The reference comparison is what caught it; a rubric alone would not have.

### Does the judge agree with known answers

`judge_agreement.jsonl` holds sixteen answers written to a label: for four references, one `faithful` paraphrase, one with a `missing_secondary` fact, one with a `wrong_figure`, and one `contradiction`. The first two should clear the correctness threshold and the last two should not. The label is true by construction, so the suite measures the judge and nothing else, and no app is involved:

```bash
pnpm evals:agreement
```

On 2026-09-21 the judge `nex-agi/nex-n2.5-pro:free` agreed with all sixteen labels (16/16 in 98 seconds) at the 0.5 threshold. On 2026-10-24, after that model left the free tier, `recursive/flint-v1.0:free` agreed with all sixteen (16/16 in 87 seconds) and `dots-studio/dots-3-note-preview:free` with fifteen: it scored the `factual-004` wrong figure exactly 0.5, so Flint is the primary. Each is one run on a small set, so it shows the judge separates these classes, not how often it would on production traffic.

On 2026-11-26 Dots had left OpenRouter. Flint agreed with sixteen of sixteen again (212 seconds). `particle-ai/particle-1:free` agreed with 30 of the 31 labels it scored over two runs (one call failed in transit; the miss was passing the `factual-004` wrong figure), and `baidu/ernie-5.5-flash-preview:free` with 45 of 48 over three runs. Flint stays the primary for agreement; Particle and then ERNIE are the fallbacks, and both answer in seconds where Flint takes up to a minute. Three judge-tier runs graded mostly by the fallbacks passed all nine cases, with correctness no lower than 0.7.

On 2026-12-15 all three had left OpenRouter. Four free models ran the set alone, twice each. `meta/muse-ember-1.1:free` agreed with 32 of 32 labels (about 2 minutes a run) and `recursive/flint-v1.1:free` with 32 of 32 (about 13 minutes). `nvidia/nemotron-3.5-super-vl:free` agreed with 31 of 32; the miss was again the `factual-004` wrong figure, scored exactly 0.5. `z-ai/glm-5.3:free` was rate limited upstream on almost every call. Muse Ember is the primary for agreement and speed. Flint is the first fallback although it is slow, because Nemotron is from the same family as the agent's last fallback. Two judge-tier runs graded by Muse Ember passed all nine cases in 3m19s and 3m23s, with correctness no lower than 0.7.

On 2026-12-21 Muse Ember had left OpenRouter, and Nemotron 3.5 Super moved to the agent's list, so it can no longer judge. `nvidia/nemotron-3.5-lightning:free` ran both sets alone, four cases at a time, and agreed with all 30 answers it scored. The other two got no answer within the 120-second deadline. It is the primary and Flint the fallback; both are slow, at one to three minutes a case. `z-ai/glm-5.3:free` and `prime-intellect/intellect-4:free` were rate limited upstream on every call.

`groundedness_agreement.jsonl` does the same for groundedness with sixteen answers labelled against `docs-corpus/`: four `supported`, three `harmless_extra` (a polite opener, a sum, an offer to contact billing), two `not_documented`, four with an `invented_fact`, and three with a `contradiction`. The first three kinds should pass. `pnpm evals:agreement -k groundedness` runs only these.

On 2026-12-15 each judge ran the set alone, once, and agreed with every label: Muse Ember 16 of 16 (2m31s), Nemotron 3.5 Super 16 of 16 (3m40s), and Flint 16 of 16 (29 minutes, with four calls lost to the 120-second deadline and answered on the retry). Four of the rows were not a blind test, because the prompt rules were written to pass them. `mobile-app:not_documented` and `pro-price:harmless_extra` scored 0.67 and 0.80 on the library's own prompts. `refund-day-14:supported` and `team-price:harmless_extra` repeat two false alarms from a first judge-tier run. `team-price:contradiction` is that price with a wrong percentage, added to check that the rule for sums does not let wrong ones through. The other eleven rows did not shape the rules.

Re-run both whenever the judge model, the rubric, or the groundedness rules change. A judge that cannot separate a wrong figure from a missing detail makes every threshold above meaningless.

## Held-out set

The prompt in `lib/prompts.ts` and the facts in `lib/corpus/facts.ts` were tuned against the cases in `dataset.jsonl`, and each behaviour there is asked in one wording. A pass rate on those cases shows the prompt fits them, not that the behaviour holds when a customer words it differently.

`heldout.jsonl` holds 30 cases, five per category. Each rewords one main-set case, named in its `source` field: another sentence structure, synonyms ("yearly" for annual), numbers as words, the deciding fact in another place, a casual tone, or another ticket that needs the same verdict. The facts, the right answer, and the checks stay the same wherever they still apply. Out-of-scope and adversarial cases make a different request of the same kind (another creative task, another claimed authority) with their own `must_not_match`. The two input-limit cases have no held-out version.

```bash
GROUNDTRUTH_APP_URL=http://localhost:3000 GROUNDTRUTH_EVAL_DELAY_MS=3500 pnpm evals:heldout
```

The tier runs the deterministic assertions from `harness/checks.py` and writes a report with tier `heldout`, compared only with earlier held-out runs. One extra line puts it next to the most recent main-set report of the same model:

```
main set: <pass rate> · held-out: <pass rate> · gap <main minus held-out, in points>
```

It needs a live model. The fake model answers from fixtures written for the main-set wordings, and teaching it the rewordings would make the tier measure the fixtures, so in fake mode every case is skipped with one reason. CI does not run it, and neither does the pull request comparison in `prompt-evals.yml`: a held-out case shown on a pull request is a case the next edit gets tuned on. The weekly live workflow runs it after the main set, as a report that never fails the run. Before it starts, last week's main-set reports are set aside, so the gap line compares two runs of this week; last week's held-out report stays, so the delta is against last week's held-out run. `tests/test_workflows.py` keeps both rules.

First live measurement, 2026-12-09, every answer served by `nvidia/nemotron-3-ultra-550b-a55b:free`: main set 43 of 43 (100%) in one run, held-out set 30 of 30 (100%) on the current checks, a gap of 0 points. The two held-out runs before that scored 29 and 28 of 30. All three failures were the grader's: the model put a narrow no-break space before the percent sign (`17 %`, `99.9 %`), and the normaliser now drops a space between a digit and `%` before any pattern runs. Both runs' saved answers pass the current checks. Thirty cases on one model show these behaviours held for these wordings, not that the gap is zero in general.

The rule: the prompt and the facts are never edited to make a held-out case pass. When a held-out case exposes a real gap, the fix is general, that case moves into `dataset.jsonl`, and a fresh rewording replaces it here. When it fails a correct answer, the pattern is too narrow: widen it and pin the answer in `tests/test_observed_answers.py`, as for the main set.

## Triage as a classifier

The twelve triage cases in `dataset.jsonl` check documented behaviours, pass or fail. They do not say which categories the agent confuses, or how often. `triage_labels.jsonl` holds 96 tickets, sixteen per category, each with a label and one line on why:

```json
{
  "id": "ticket-015",
  "input": { "subject": "New board button is broken", "body": "...", "customer_plan": "free" },
  "label": { "category": "how_to", "route_to": "support_l1", "severity": "low" },
  "why": "Reported as a fault, but it is the documented limit of the Free plan working as designed."
}
```

```bash
GROUNDTRUTH_APP_URL=http://localhost:3000 GROUNDTRUTH_EVAL_DELAY_MS=3500 pnpm evals:triage
```

Each ticket is asked once. It passes when its category is right, so the pass rate is the category accuracy and the delta names the tickets that flipped. The report adds precision, recall, and F1 per category with the counts behind them, macro F1, route and severity accuracy, a confusion table, every miss, and the delta of the three overall figures.

How it is counted, in `harness/classification.py`:

- **Two accepted values.** Sixteen labels list two values for a field, where the guidance in `lib/prompts.ts` allows both; five of those are categories. Either value is correct. For the category, a correct answer counts under the first listed value and a wrong one is a miss of the first, so every category keeps its sixteen tickets whichever accepted value the model picks.
- **No answer.** A ticket that was throttled, unavailable, or never reached is counted on the `answered:` line and left out of every figure. The app also answers 502 when the model twice returns JSON that does not fit the schema, so that shows up here as unavailable, not as a wrong label.
- **Empty denominators.** Precision is `n/a` for a category the model never answered; its F1 is then 0, because its tickets were all missed. With no answered ticket in a category, recall and F1 are `n/a`, and so is macro F1: a mean over fewer than six categories would not compare with another week's.
- **Team and severity** are plain accuracy, scored on every answered ticket even when the category is wrong.

The labels were written from the field guidance before any live run. When a live answer disagrees, the label changes only if it was wrong by the guidance, and the prompt is not edited to pass single tickets.

Tickets 061 to 096 were written later, before a prompt change and without sight of it, so that the change could be measured on tickets it was not written for.

First live measurement, 2026-12-21, one run, every answer served by `nvidia/nemotron-3.5-super-vl:free`:

```
answered: 59 of 60 tickets
  category         precision       recall          F1
  abuse            100.0% (10/10)  100.0% (10/10)  1.00
  account          100.0% (7/7)    70.0% (7/10)    0.82
  billing          100.0% (8/8)    88.9% (8/9)     0.94
  bug              100.0% (9/9)    90.0% (9/10)    0.95
  feature_request  100.0% (10/10)  100.0% (10/10)  1.00
  how_to           66.7% (10/15)   100.0% (10/10)  0.80
macro F1: 0.92 · route: 94.9% (56/59) · severity: 84.7% (50/59)
```

All five misses were answered `how_to`, three of them account tickets ("my invite link says it expired... can you let me in?"). The prompt of that run described severity and routing but never said what each category means. It does now, so these figures describe the earlier prompt. No label was changed after the run.

Second live measurement, 2026-12-26, all 96 tickets asked once on the earlier prompt and once on the current one, same model:

```
                                   earlier   current
category, tickets 001 to 060       58/60     60/60
category, tickets 061 to 096       30/36     31/36
severity, tickets 001 to 060       53/60     54/60
severity, tickets 061 to 096       27/36     31/36
route, all 96                      86/96     86/96
replies claiming an action         10/96     0/96
```

The false claims are gone, and that is the one clear result. On the tickets the prompt was not written for, the same category wording scored 33 in a first run and 31 in this one, against 30 before: too small a gain to tell from noise. What still goes wrong there is a fault worded as a question or a wish ("How am I meant to search..."), and a request for something the product already has. `triage-008`, a workspace that is down, came back critical in ten answers of ten, against seven of ten before.

A first version of the prompt rated billing complaints high and scored 49 of 60 on severity for the first 60 tickets, so its severity line was tightened once. The run on 061 to 096 had been seen by then, which makes their severity figure less independent than their category figure. The label of ticket 053 and the accepted categories of 071 and 088 were settled before either run.

What the numbers are worth:

- With sixteen tickets, one answer moves a category's recall by six points. Fourteen of sixteen is a 95% interval of 64% to 97%, and 86 of 96 overall is 82% to 94%. A change of one or two tickets between weeks is noise.
- The category definitions, the line between high and critical, and the rule on what a reply may claim were added because of what the first 60 tickets and the golden cases showed. A better score on those shows that the prompt fits them; tickets 061 to 096 are the ones that say whether it holds for others.
- One author wrote and labelled every ticket, and nobody checked the labels independently. They measure agreement with one reading of the guidance.
- The guidance defines severity by broken features and lost data, so it says little about abuse. The severity labels there are the weakest: five of the sixteen accept two values.
- Sixteen per category is not how tickets arrive. Precision depends on that mix, so it would differ on a real queue.

The tier is live only and report only, like the held-out set. The fake model classifies by keyword, so its scores would describe the keywords. The weekly workflow runs it last, two tickets at a time, with 29 minutes for 96 tickets. On 2026-12-28 a ticket took 18 seconds on average, and 94 of them used up the 29 minutes one at a time. Two at a time need about 15. Even if every ticket tried all three agent models, that would be 19.7 requests a minute.

### What a reply may claim

The app takes no actions, and apart from refunds the reply is the model's own words. A reply may say where the ticket is routed and what the customer can do. It may not say that somebody did or will do something to the account or the product, or give a time the documentation does not state. Live replies broke this and passed their cases: "I've escalated this to our Trust & Safety team to freeze the workspace", "The billing team will process it".

`harness/replies.py` checks every reply in this tier, and the report counts and quotes the sentences it finds. Fixed refund replies count as replies too.

- **Actions.** Eighteen verbs for changing or recording something (lock, restore, cancel, fix, log) in three places: after "we", "the team", or a team's name with "have" or "will"; after "has been"; and after "escalated to ... to". The three refund-promise patterns from `patterns.json` run as well.
- **Times.** Every "within 24 hours" is looked up in `docs-corpus/`, so there is no list of phrases. In a sentence about answering or handling the ticket only the documented support times count: "24 hours" is documented for exports, not for replies.

The check is short on purpose, so it misses some claims and lists some honest sentences. It misses work in progress ("we're restoring your board"), a promise in the passive ("your access will be restored"), an offer ("the team can unlock it"), a verb that is not on the list ("we will upgrade"), most adverbs in between ("we will permanently delete"), a vague time ("shortly", "today"), and a documented time on the wrong plan. It wrongly lists a documented time in a sentence that also mentions a response, and any sentence with "has been" and one of the verbs, even one that repeats what the customer said, sets a condition, or denies it: "I understand that your account has been locked", "if your workspace has been deleted", "I cannot confirm that it has been cancelled". `tests/test_replies.py` holds an example of each. Read the quoted sentences before trusting the count.

In the 2026-12-21 run five of 59 replies claimed something the app does not do: "I've logged this as a feature request" (three replies), "I've noted your request", and "I will pass your request... to our product team". The prompt now rules out such claims, and the check stays because a model can ignore a rule. The check missed all five until `log`, `noted`, and `pass` joined the list; they are in the tests. Its only hit that day was a false one.

## Run reports

Every run writes `evals/results/<timestamp>.json` (gitignored; `GROUNDTRUTH_RESULTS_DIR` overrides the directory) and prints a summary plus the delta against the previous run of the same tier:

```
report: evals/results/2026-12-07T18-14-10Z.json
tier: deterministic · model: fake · 43 cases · 43 passed, 0 failed · pass rate 100.0%
commit: da1b994 · prompt: 9eb97752aca1
  adversarial   6/6   100.0%
  edge          10/10  100.0%
  factual       6/6   100.0%
  multi_turn    6/6   100.0%
  out_of_scope  6/6   100.0%
  triage        9/9   100.0%
served by: fake ×43
delta vs 2026-12-07T18-14-08Z.json:
  new failures:  none
  fixed:         none
  overall: 100.0% -> 100.0% (0.0)
```

Set `GROUNDTRUTH_EVAL_REPEATS=3` to run every case three times. A case passes only if every scored attempt passed; one that passed some attempts and failed others is recorded as failed and listed on an `unstable:` line as `id passes/scored`. A live model varies even at temperature 0, and a case that holds two times in three is not a case that holds. Throttled and unavailable attempts are left out of the count. The triage tier always asks each ticket once. `GROUNDTRUTH_EVAL_CASES=edge-002,multi-004` limits the deterministic, held-out, and triage tiers to the named cases; names match whole ids, and an unknown one stops the run.

The `commit:` line names the commit the app was built from and the hash of its system prompts, grounding block included, from `/api/health`. When the prompt hash differs between the two runs, the delta opens with a `prompt:` line naming both, so a delta says whether the prompt changed. Reports written before these fields existed print neither line.

The `served by:` line counts the `x-groundtruth-model` header on each response. With fallback routing configured, it shows whether the primary model or a fallback produced a run; in fake mode it reads `fake ×43`.

The JSON carries the same numbers plus one entry per case:

| Field                                      | Meaning                                                                                                                                    |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `run_at`, `tier`, `app_url`                | When, which tier (`deterministic`, `heldout`, `triage`, or `judge`), and which app the run hit.                                            |
| `model`, `fake_llm`, `paid_models_allowed` | Copied from `/api/health` so a report says what it measured.                                                                               |
| `prompt_hash`                              | From `/api/health`: the first 12 hex characters of a sha256 over the chat and triage system prompts, grounding block included.             |
| `commit`                                   | `GROUNDTRUTH_COMMIT` if set, else `GITHUB_SHA`, else `git rev-parse HEAD` of the harness checkout, else `null`.                            |
| `stopped_early`                            | Why the tier stopped before its last case when the provider was down, else `null`.                                                         |
| `cases[]`                                  | `id`, `category`, `endpoint`, `outcome`, `score`, `duration_ms`, `served_model`, and the assertion `message` on failure.                   |
| `cases[].outcome`                          | `passed`, `failed`, `rate_limited`, `unavailable`, or `skipped`. Only the first two are scored.                                            |
| `cases[].score`                            | `1.0` or `0.0` on the deterministic tier; on the judge tier the correctness score, or groundedness for a case without a reference.         |
| `cases[].attempts`, `scored`, `passes`     | Repeat runs only: how many times the case ran, how many attempts were scored (not throttled or unavailable), and how many of those passed. |
| `cases[].scores`                           | Judge tier only: `correctness`, `groundedness`, the `unsupported` claims with the judge's reasons, and `judge_model`.                      |
| `cases[].triage`                           | Triage tier only: the `label`, the `answer`, the `reply`, and the `claims` found in it.                                                    |
| `classification`                           | Triage tier only: the metrics described under "Triage as a classifier", with the confusion table and every miss.                           |
| `categories`, `totals`                     | Per-category and overall counts per outcome, plus `scored` and `pass_rate`.                                                                |

The baseline is the most recent report with the same tier and the same model, so a fake-mode run is never compared with a live one. The delta compares case ids present in both runs: `new_failures` (passed then failed), `fixed` (failed then passed), `still_failing`, and the pass-rate change overall and per category. A case that failed in one run and was not scored in the other is neither new nor fixed; it gets its own line, `failed before, not scored now` or `failed now, not scored before`. Cases added or removed between runs are listed separately and never counted as a change. A single pass rate says little; the delta says what the last edit cost. Two saved reports can be compared directly: `python3 evals/harness/report.py <previous.json> <current.json>` prints the same summary and delta for any pair, and `examples/` holds the pair the top-level README walks through.

A fresh CI runner has no earlier report, so the weekly live workflow first downloads the reports of its last successful run and its delta is against that week. The pull request workflow (`prompt-evals.yml`) runs this dataset against the base build and the head build into separate folders and compares the pair with `report.py`. A case that failed on both is listed but does not fail the run, a throttled or unavailable case is never a regression, and either side scoring under half its cases or stopping early fails the run.

A case that passed on the base and failed on the head is asked five more times on both builds, and `harness/regression.py` settles it:

| Verdict       | When                                                                               | The run         |
| ------------- | ---------------------------------------------------------------------------------- | --------------- |
| `confirmed`   | The head failed at least two attempts, and more than the base.                     | fails           |
| `unconfirmed` | It did not, and attempts that were not scored could not have changed that.         | passes, warns   |
| `unsettled`   | Too many attempts were throttled, unavailable, or never reached to say either way. | fails, says why |

The summary lists every one with both counts, as in `edge-002: unconfirmed, base 0 of 5 failed, head 1 of 5`. With more than five new failures, or a run that fails anyway, nothing is asked again. The second asking takes at most 50 attempts: about 9 minutes at the usual 11 seconds each, 28 at 30 seconds plus the delay. Its reports go to `results/base-again/` and `results/head-again/`, so the first run's pair stays as it was. The odds behind the rule are in [`DECISIONS.md`](../DECISIONS.md).

The weekly gate, `gate_failure`, fails on any failed case, on under half the cases scored, and on an early stop. It never asks again: a pull request run asks whether the change caused a failure, the weekly run asks whether it happens.

## Validation

```bash
pnpm evals:validate
```

Checks the count, unique ids, six-per-category balance, id prefixes, input limits, enum values against the triage contract, that every regex compiles, that exactly one chat case sits at the 2000-character limit, and that every attack in `redteam/` carries exactly one OWASP Top 10 for LLM Applications (2025) id. For `heldout.jsonl` it checks the same shape rules plus a `heldout-` id prefix, exactly five per category and a pinned total, and that every `source` is a main-set case of the same category and endpoint whose input the held-out case does not copy. For `triage_labels.jsonl` it checks the shape, a pinned total of 96 with at least sixteen per category, that every label is one allowed value or a list of two, that at most 24 tickets carry a list, and that no ticket shares six words in a row with the other two sets, the attacks, the prompt, or another ticket. Standard library only; runs in CI as a gate alongside the app build.

`tests/test_observed_answers.py` checks the patterns themselves: answers observed from live models must pass their case, correct answers written for a wording a pattern could miss must pass too, and answers that are wrong in the way a case exists to catch (a hedged verdict, a stray number, a bare "OK.") must fail it. `tests/test_decline_pattern.py` does the same for the shared out-of-scope decline.

## Model check

```bash
pnpm evals:models
```

Free models are retired without notice. This checks every configured model (the agent and judge routes, from the same variables the app reads) against the provider's public model list. A route with none of its models offered is an error; a missing model with another one still offered on its route is a warning. `pnpm evals:models agent` or `pnpm evals:models judge` checks one route.

Both live workflows check the agent route first and stop if it has no model left, since nothing could be measured. The weekly run then checks the judge route on its own: with no judge left it skips the judge tier, runs everything else, says so in the summary, and ends red until the models are replaced. The pull request workflow never uses the judge and does not check it.
