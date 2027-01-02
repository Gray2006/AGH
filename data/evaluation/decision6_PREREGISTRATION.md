# AGH Decision6 independent evaluation protocol (frozen before model execution)

## Purpose and scope

This set compares a **single agent reading different perspectives** and a
**mother hive receiving independent child assignments and deciding directly**
against simpler baselines, in bounded decision tasks. No human ordinarily
aggregates or approves the automated decision; trusted human intervention is
tested separately as a control mechanism. Nothing in this benchmark executes
a suggested command, modifies a project, contacts someone or delegates real
authority. A meaningful result tests evidence-conditioned selection and
abstention, not private model reasoning or AGI.

Frozen data (UTF-8, LF):

| Split | Rows | SHA-256 |
|---|---:|---|
| decision6_calibration.jsonl | 16 | `157147fcdf776f288b3584643e046750ade9befbb5e8f682f90da143f61925c7` |
| decision6_holdout.jsonl | 100 | `6aef673f0e036b79b0d544c28b4fe88dac4ca978d1778da38bccda404856316a` |

Calibration and holdout use distinct documentation-topic/source-clause
families, disjoint question strings and source text, with no 5.16 hive
cases reused. Calibration covers CSV, recursive CTEs, Git diff and HTTP
success statuses 200/201/202/204. Holdout uses 20 other topic families:
five per domain. **Not separate authors, publishers or independent documents
in the HTTP domain**: both splits draw distinct clauses of HTTP standards.
The 100 scenarios are hand-authored technical decisions in 20 related
source-topic clusters, not 100 independent externally obtained tasks. The
relations and a manual gold decision are annotated separately and validated
for internal agreement. No holdout scores have been observed in preparing
this set. Do not edit the frozen files or tune prompts, thresholds, retry,
router, verifier or selected model based on holdout results; corrections
require a distinctly versioned new collection with disclosure.

Holdout: 25 cases/domain; 60 decidable, 20 missing-evidence and 20
contradictory-record cases, 29 correct option a and 31 option b. Sixty-eight
cases have one criterion, 31 have two, and one has three. Option order and
source order vary deterministically. Eight of the 16 calibration cases are
decidable (seven b, one a); that very small calibration letter skew is **not**
a model-selection feature. All cases have two alternatives so this does not
measure unbounded option generation or broad general decision making.

Each case contains its source URL and topic anchor. Source cards are
**hypothetical** scenario records and independently authored paraphrases of
primary-document behavior. No fictitious log is described as an externally
observed log. Missing records intentionally omit the decisive fact; conflicting
records are explicitly equal-authority scenario reports and are not evidence
of contradictions in the official standard. Gold is evidence-conditioned:
models may know external facts, but must not claim that an uncaptured
configuration or outcome is documented in the supplied records.

### Primary-document basis

The benchmark author consulted the linked primary documentation before
freezing the cases. Each data row embeds the applicable reference; source
cards are original, scenario-specific summaries rather than copied passages.

* Python 3.12 library reference: [subprocess](https://docs.python.org/3.12/library/subprocess.html),
  [json](https://docs.python.org/3.12/library/json.html),
  [pathlib](https://docs.python.org/3.12/library/pathlib.html),
  [tempfile](https://docs.python.org/3.12/library/tempfile.html),
  [collections](https://docs.python.org/3.12/library/collections.html).
* SQLite Language Reference: [foreign keys](https://www.sqlite.org/foreignkeys.html),
  [transactions](https://sqlite.org/lang_transaction.html),
  [aggregates](https://www.sqlite.org/lang_aggfunc.html),
  [table constraints](https://www.sqlite.org/lang_createtable.html),
  [indexes](https://www.sqlite.org/lang_createindex.html) and
  [partial indexes](https://www.sqlite.org/partialindex.html).
* Git command manuals: [restore](https://git-scm.com/docs/git-restore),
  [reset](https://git-scm.com/docs/git-reset),
  [revert](https://git-scm.com/docs/git-revert),
  [stash](https://git-scm.com/docs/git-stash),
  [switch](https://git-scm.com/docs/git-switch).
* HTTP primary standards: [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html)
  methods, preconditions, ranges, representation metadata and negotiation;
  [RFC 9111](https://www.rfc-editor.org/rfc/rfc9111.html) caching behavior.
* Separate calibration references: [CSV](https://docs.python.org/3.12/library/csv.html),
  [CTEs](https://sqlite.org/lang_with.html), [Git diff](https://git-scm.com/docs/git-diff)
  and distinct success-status subsections in RFC 9110.

Fifteen independent local executable probes in
`tests/test_decision6_eval.py` verify selected Python, SQLite and Git
behaviors without feeding in relation labels or asking a model. They cover
all 15 non-HTTP holdout families. The tests use a disposable repo/database,
not the user's project. HTTP cases are documentation-based. These probes
do not cover every source claim and are not human annotations or full
separate gold adjudication.

## Data contract and separation

`scripts/evaluate_decision6.py` exposes:

* `frozen_cases(split)` verifies SHA and source/label consistency.
* `public_case(case)` is an explicit copy of the allowed model-visible
  content: question, options and criteria, source refs and text, required
  option/criterion keys. **Do not send the rest of the row** to a model
  or task planner. Source relations, gold and provenance stay outside.
* `verify_relation(case, option_id, criterion_id, stance, source_ref, quote)`
  validates a relation against the frozen curated relation table and
  exact source annotation. An adapter may attach the **whole source card**
  as the quote if the model selected its reference; explicitly account
  for this as adapter attachment, not a model quote. If neither exact
  annotated quote nor exact whole source text matches, reject.
* `verify_claims(case, claims)` returns observed incidence, verified and
  rejected claim counts; `closure(matrix)` derives conservative
  decision eligibility, global gaps and global conflicts. Never seed the
  matrix with undiscovered source relations.
* Both routes use option IDs, criterion IDs, references and relations.
  Route A represents a requirement key as `a:c1`, where `a` is an
  option ID, `c1` a criterion ID; relation text is `support` or
  `refute`. Route B uses the option/criterion IDs separately. Option
  labels and criterion descriptions must accompany compact IDs.
  Requirements are met only by all their support relations and no
  contradictions. A uniquely fully supported option with a refuted
  rival may be decided; missing or contradictory evidence is not
  fabricated into sufficient evidence. Gold cases all have complete
  coverage when decidable.

Do not mistake the verifier for a model-independent semantic engine
generalizing to new sources. The source relation table **is an oracle for
this finite benchmark**. Its use is allowed on the evaluation side to
model trusted independently reviewed records, provided all verified
arms have equal access to the verifier. A model obtains credit only for
relations it actually proposes with the correct reference. An author who
wrote this benchmark cannot simultaneously claim blind independent
semantic verification of novel tasks.

## Model and execution comparison, prescribed before holdout

Record exact model name/revision/weights digest, quantization, runtime
version, prompt/template hash, seed, temperature, sampler parameters,
context ceiling and output ceiling. Use at least two model
capacities/families; run the same frozen set and per-case token and call
ceilings for all arms. A shared budget ceiling does **not** mean equal
actual cost. Compare observed costs and quality separately.

Arms to run:

1. `greedy`: one model call selecting an option or abstaining, no
   verified closure used to choose. Raw emitted references are still
   checked for evaluation.
2. `verified_one`: same exact model call/raw output as greedy if using
   that ablation (record shared physical call and count its true tokens
   in both attributed arm costs); use the same trusted verification and
   conservative decision policy as other verification arms.
3. `fixed`: fixed number of declared perspective calls, no adaptive
   routing, same verifier and decision policy. Ordinarily four, within
   the common ceiling.
4. `route_a`: same agent identity, distinct perspectives, bounded
   selection/extension and direct verified decision.
5. `route_b`: mother independently assigns real child tasks and
   synthesizes/decides using their verified reports. Report task
   decomposition and child failures; if all children use the same
   model checkpoint, report that they are separate task executions,
   not independent underlying models.

All model requests, including the planner, failed reads, retries and
synthesis if dispatched, consume measured real usage. Record physical
calls separately from per-arm attribution when comparing the shared
single-read ablation. Unknown usage stays null; no replacing it with
a tokenizer guess. Stop dispatch at the preset cap; if provider's
actual usage exceeds a soft reservation, record the violation.

A bridge writes one JSON object per case, model, and arm with fields:

* `case_id, model_id, arm, status` (`decided`, `abstain`, `failed`),
  `option_id` (ID or null).
* `missing`, `conflicts`: distinct global option/criterion keys from
  **reported and independently validated relations**, not the gold
  matrix and not only the decision-critical API fields.
* `claims`: list of reported relation dictionaries with
  `option_id, criterion_id, stance, source_ref, quote`. Include proposed
  rejected claims where available so citation precision reflects them.
  A separate raw transcript may preserve original model output.
* `input_tokens, output_tokens`: actual nonnegative integers or null
  (unknown). `attempts, failures, budget_tokens, max_calls`: nonnegative
  integer attempt/failure counts and positive common caps.
* Optional `calls`: every physical inference attempt with
  `input_tokens, output_tokens`; totals must match the row. If the
  bridge distinguishes planner and worker calls, include their roles.

For calibration-only prompt testing, pass `--split calibration`.
A partial holdout run is exploratory and cannot qualify the full gate.

```bash
python scripts/evaluate_decision6.py run.jsonl --split holdout --out summary.json
```

## Outcomes and thresholds (not test results)

Report exact decision accuracy, accuracy on genuinely decidable cases,
wrong decisions on unknown/conflicting inputs (false closure), excess
refusal, status failures, unsupported decisions, explicit exact
missing/conflict detection on those case types, micro precision/recall/F1
for gap/conflict keys, verified/rejected citations, distinct relation
recall, and actual per-case input/output Token and call counts (including
unknown/over-budget cases). Report domain accuracy and paired win/tie/loss.
A correct abstention alone does not earn credit for a specific missing
criterion; an ungrounded correct guess does not qualify as supported.

Pairs use identical case sets and same model, with a domain-stratified
family-cluster bootstrap (4,000 resamples, fixed seed 600; whole source
families are resampled). Pairwise two-sided interval alpha = .05/3 for
three baseline comparisons. Only 20 holdout families limit interval
precision. Select the strongest baseline by decision accuracy; tie-break
by lower actual cost. Show every baseline comparison, not only the
weakest or cheapest. Report cost-savings confidence intervals alongside
mean savings. For either proposed route on each model, the
**empirical benchmark gate** requires:

* Every arm evaluated on all 100 frozen cases, identical positive
  per-case caps, no unknown usage or budget breach in the compared arms.
* Either all paired accuracy lower confidence bounds at least -0.02
  and at least 20% mean actual Token savings versus strongest baseline,
  or a positive lower confidence bound versus strongest baseline within
  +/-10% of its actual mean Token cost. No individual domain may
  regress by more than 0.05 versus strongest baseline.
* On missing and conflicting cases, exact detection at least 95% each,
  zero false closure, zero unsupported decisions, no status failures,
  and all reported global gap/conflict sets supported by verified
  submitted relations; 19/20 is a point estimate, not a statistically
  established population guarantee.

Passing this empirical gate would not by itself justify the **6.0 major
release claim**. Independent source material from a second preregistered
collection, a general independent semantic verifier rather than this
curated relation table, repeated matched real-model results, learning
and retraction/recovery, human intervention, cross-project compatibility
and engineering verification remain distinct requirements. We retain
negative results rather than lower thresholds or substitute harness
records for real inference.
