# Decision6 second-round executable observation collection

This round complements, and does not alter, the frozen 100-task natural
language decision benchmark. Its evidence source is **actual local execution**
against controlled harmless fixtures, not a lookup of preannotated semantic
relations or a claimed observation of an external system.

## Frozen before model use

| Collection | Cases | Captures | SHA-256 |
|---|---:|---:|---|
| `decision6_records_holdout.jsonl` | 32 | 72 | `5e72018dfa086f5f5454311ad591d391bbc14d517e2192d3e1aaeb68780c6d53` |

The 32 tasks comprise eight per domain: Python interpreter behavior, SQLite
queries against isolated in-memory databases, Git commands in disposable
repositories without remote operations, and standard-library HTTP message
parsing of in-memory byte fixtures without network access. Each domain has four
decidable tasks, two missing-observation tasks, and two equal-authority
contradictory-observation tasks. The correct decidable option is balanced eight
`a`, eight `b`. This is a small collection of distinct controlled probes, not
32 independently collected examples of real-world human decision making.

Runtime of the frozen capture: **Python 3.12.16, SQLite 3.55.0, Git 2.56.1**,
Python's standard-library HTTPResponse parser with BytesIO inputs.
72 actual isolated Python invocations completed successfully; Git tasks also
execute local nested Git commands whose arguments, exit code and decoded
stdout/stderr are logged, with archive byte count and parsed member names in
the actual probe output. The entire 32-case collection was then executed a
second time from the trusted fixture programs; **exact capture equality and
gold closure equality held**. No model inference was used to obtain these
measurements.

The code intentionally uses `python -I -S -c <trusted fixed probe>` with
DEVNULL stdin, a finite timeout, explicit UTF-8 output, no input-dependent
shell commands, and no execution of program strings read from the JSON
dataset or model responses. Git fixture programs isolate Git configuration
from inherited configuration and use local temp directories and deterministic
commit dates/identity. No user project, network, credentials or private
files are inspected. Capture replay only runs the statically defined probes
in the reviewed script. It must never execute untrusted persisted code.

Each source record has:

* public `source_ref` and `text`, the exact deterministic projection of
  measured JSON fields from raw captured stdout, and explicit option binding;
* private `record`: schema, question/options/predicates binding, option and
  reference, exact local command description and SHA-256, runtime versions,
  decoded stdout and stderr, process return code;
* `record_sha256`: canonical JSON digest binding the complete envelope.
  The corpus SHA pins all records and tasks together; source IDs are
  case-local, and record digests bind the case and option.

These digests are integrity checks against the known frozen bytes, not
signatures, remote attestation, or permission to accept arbitrary records
whose digests an adversary can recompute. The loader checks corpus SHA, case
definition and each exact command against the separately maintained trusted
probe specification. Runtime versions and text decoding are recorded;
cross-platform differences in diagnostics or versions may prevent byte
identity even when facts are unchanged.

## Independent typed record verifier

The **new verifier does not use the manual gold decision to accept a claim**
and no curated `relations` table is present in a saved source record.
It parses the capture's raw stdout only after verifying record integrity,
claim's case/ref/option binding, command hash, and exact public measured-text
projection. It independently matches typed observed fields to the fixed
criterion predicate (equal, <=, >=). No truth is inferred from popularity,
model confidence or neighboring option results. Bool and integer values
are not conflated; absent fields, wrong scalar types and invalid records
are unknown, not refutations. Contradictory real fixture measurements for
the same abstract option remain simultaneously visible and cause abstention
under conservative closure. Conflict examples run two actually different
configuration/fixture inputs; neither record supersedes the other, so these
are not claims that two identical deterministic executions disagree.

Manual expected choices were defined in the task specification before
capture. The independently derived typed-predicate closure is checked
against those choices. This is still a controlled measurement/decision
contract with machine-known predicate semantics, **not a general semantic
verifier for arbitrary prose or reality**. It tests that trustworthy
executed evidence can participate in AGH decisions without an external
per-case relation annotation oracle.

Public model input is `public_case(case)`: question, option IDs and labels,
criterion IDs and descriptions, global required keys, source references and
visible measured JSON. Never send underlying probe code, hidden criterion
predicate objects, source digests, commands, raw trace internals, or gold
labels to a model or planner. Model adapters may attach the whole selected
public source string as a quote, explicitly an adapter attachment rather
than claiming the model generated that quote.

The strict tool route should use `verify_relation_strict`, whose three
outcomes are True (valid frozen source entails submitted relation), False
(valid source does not entail it), and None (unknown source, bad quote,
invalid/corrupted or changed capture). A valid capture with a missing
metric entails neither support nor refutation. The strict verifier pins
each source to its digest in the SHA-checked frozen corpus, so even a
replacement capture with recomputed local hashes under the same reference
cannot be misrepresented as the original. This is frozen corpus integrity,
not external execution attestation. The boolean `verify_relation` adapter
only returns true for strict True and is suitable for the existing model
runner.

Verifier API mirrors the first suite:

```python
from scripts.evaluate_decision6_records import load_record_cases, public_case, verify_relation

case = load_record_cases()[0]
public = public_case(case)
# Only a submitted option/criterion/stance/ref and the exact selected source's
# visible text are accepted; result is independent of case["gold"].
accepted = verify_relation(case, "a", "c1", "support", "s1", public["sources"][0]["text"])
```

`scoring_projection(case)` translates verified measured evidence into
the first evaluator's relation schema **only on evaluator side**. It derives
all relations on demand; the projection is not persisted or exposed to the
model. `evaluate_records` reuses common scoring metrics/paired bootstrap
over the second suite, with actual usage and unknown/conflicting source
evidence retained distinctly. It cannot automatically mark a major release
gate complete.

## Reproduction and model runner

Audit on any checkout:

```bash
python -m scripts.evaluate_decision6_records --replay
```

This reruns the separate trusted static programs and compares the entire
frozen capture, including runtime versions and raw output. Only exact
equality exits 0. Capture semantic/gold equality also printed separately.
To reproduce into a **new** file without modifying the frozen set:

```bash
python -m scripts.evaluate_decision6_records --capture /tmp/decision6-fresh.jsonl
```

The command refuses an existing output path. Do not replace the frozen
collection with one produced after examining model results.

The independent model runner reuses the first driver's common
`run_case` execution policy and prompt adapters, with an **explicit**
injected new verifier. This small backwards-compatible change to shared
`scripts/run_decision6_models.py` must be made only after the original
running snapshot is preserved. Do not monkeypatch the original verifier,
rewrite its artifact, or alter prior manifest hashes:

```python
# additive last keyword; existing callers behave identically
def run_case(case, backend, model_id, *, budget=2400, output_cap=192,
             seed=17, mode="slots", relation_verifier=None):
    from scripts.evaluate_decision6 import verify_relation
    verify_relation = relation_verifier or verify_relation
    # existing remaining function body unchanged
```

Then execute with the locally available model server (loopback only):
```bash
python -m scripts.run_decision6_record_models \
  --output /tmp/decision6-record-result --model-id exact-model-revision
python -m scripts.evaluate_decision6_records \
  --records /tmp/decision6-record-result/records.jsonl \
  --out /tmp/decision6-record-result/summary.json
```

Manifest binds frozen collection SHA, model ID, shared implementation hashes,
seed, mode, actual per-case ceilings and output cap. Raw trace and physical
inference reuse accounting remain separate from arm costs. Resume requires
the exact same manifest. Unknown usage remains unknown. The same baseline
and proposed-route comparison contract as the first round applies. Preserve
model revision, runtime and model artifact digest outside the manifest
as required by the original protocol.

The preregistered first-round thresholds remain unchanged. In this second,
smaller round the eight missing and eight conflicting cases permit 12.5%
granularity, so the 95% exact target corresponds to all eight of each class.
Report per-domain and paired bootstrap intervals as exploratory; no tuning
on these held-out records. A negative result is diagnostic evidence, not
permission to weaken thresholds or use the known predicate facts as model
answers. It does not alone establish multi-agent superiority, independent
general semantics, AGI, or 6.0.0 release qualification.

Tests `tests/test_decision6_records.py` cover corpus/command/record integrity,
gold isolation, misattribution, missing/conflicting measurements, typed
unknowns, true record-derived scoring and locally rerun probes from each
domain. Synthetic perfect-record metrics tested there are harness checks,
not model results.

## 事先登记的守卫反事实复算（2026-12-27）

第二批真实模型记录尚未启动时，登记额外的离线诊断，不改变原五臂和主要验收标准。
使用 `scripts/replay_decision6_guarded_records.py` 在两个完整32题原始模型轨迹达到完结后执行：
- 只接受原 d21c350 固定实现 SHA、完整 case IDs、冻结来源集 SHA、固定 model identity、
  2400预算/192输出上限、slots 格式、温度和 seed 规则；每项原模型请求核对 prompt SHA、cap、seed，
  重放预检/提供方错误与原始响应，并核对记录和原路线完整报告一致，任何差异拒绝整轮复算而非排除失败样本。
- 原轨迹未提供 schema digest；当前 decoder 根据相同公开选项/条件/来源与模式重建 schema。
- 使用实际执行记录的严格 verifier 完整扫描声明来源，以同一原始模型输出对 A/B 各32题产生守卫后的结果。
  报告原/新正确数、误闭合、精确缺失/冲突、额外 host probe、原模型完整可计量的 Token 与未知使用量。
  原始失败和未知使用量仍保留，不把失败改为通过。物理新模型调用为0；不声称真实模型新推理速度。
- 此诊断是**同一批原模型输出的反事实后处理，不是新模型实测或第三组留出**。它证明的范围仅为
  已有实际结构化测量的明确谓词与完整检验，不证明通用自然语言事实验证，不能单独完成6.0重大门禁。
  完整原五臂仍按原协议独立报告，包括原模型失败与缺口识别。
