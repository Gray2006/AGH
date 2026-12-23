# AGH 治理契约（Governance Contract）

> 版本：`agh-governance-contract/1.0`
> 适用对象：在 AGH 审计/治理内核之上构建的消费者（如 AGH-CGK）。
> 本文档只定义契约，不包含任何消费者实现，也不要求修改 AGH 核心。

## 0. 定位与兼容承诺

AGH 核心继续负责：预算账本（`Ledger`）、签名出处（`ProvenanceGateway` / `EnvelopeVerifier`）、
哈希链审计日志（`AuditSession` / `EventLog`）、Arena 仲裁、T0/T1/T2 治理状态机。
本契约规定这些能力在「受治理认知与学习」场景下的使用方式与事件 schema。

### 0.1 兼容性承诺

1. 事件与文档均带 `schema_version`（`MAJOR.MINOR`）；本文档首版为 `1.0`。
2. **向后兼容**：同一主版本内新增字段必须可选、有默认语义；读方必须忽略不认识的字段，
   不得因为它们而拒绝旧事件。新增事件类型属于次版本增量。
3. **破坏性变更**（删除/改名必填字段、改变字段语义、改变签名覆盖范围、改变幂等语义）必须升主版本。
   主版本不匹配时，消费者必须拒绝处理该事件流，不得猜测兼容。
4. 新增字段不得改变既有字段的含义；同一主版本内，`event_type` 一旦发布不得改义。
5. 未知 `event_type`：消费者必须**拒绝**或**降级记录**（记录原始事件但不进入状态投影），
   不得静默丢弃，也不得凭猜测执行。
6. `payload` 内未知字段必须忽略；缺少契约规定的必填字段必须拒绝。

### 0.2 只依赖公开面

消费者只能依赖 AGH 的公开 API（`agh.ledger`、`agh.contracts`、`agh.crypto`、`agh.audit`、
`agh.eventlog`、`agh.governance`、`agh.arena` 等模块中公开的类/函数），并必须把依赖
隔离在单独适配层中；不得 monkeypatch、不得改 AGH 源码、不得写冻结层。
本契约涉及的 AGH 接口以仓库中现有签名为准（AGH 5.14.0，`SCHEMA_VERSION = "agh-3.1"`），
如上游签名变化，适配层负责隔离并用契约测试兜底。

## 1. 预算：带 purpose 的预授权约定

### 1.1 现有 AGH 接口（事实）

```python
from agh.ledger import Ledger, BudgetExceeded
from agh.contracts import BudgetVector

ledger = Ledger(budget=BudgetVector(...))
lease = ledger.reserve(owner=..., reserved=BudgetVector(...), max_tokens=..., key=..., ttl_ms=...)
ledger.settle(lease.lease_id, actual=BudgetVector(...), key=...)
ledger.release(lease.lease_id)
ledger.reconcile(now_ms=...)
ledger.snapshot()          # committed / outstanding / available / active_leases / violations
ledger.violations          # kind: over_reserved | over_budget
```

`Ledger` 原生三维预算（`compute_units` / `wall_ms` / `usd`）、预留租约 TTL、幂等 key、
超预留照实记账并追加违规事件。原生 `reserve/settle` **没有** `purpose` 参数。

### 1.2 purpose 编码约定（不修改 AGH）

消费者必须在 `owner` 字符串中编码用途，格式固定为：

```
purpose:<purpose>:<principal>:<operation>
```

`<purpose>` 取值：`exploration` | `execution` | `update` | `proactive` | `rendering` | `distillation`。
`<principal>` 不含冒号（如 `cgk/agent-1`），`<operation>` 为短标识（如 `search`、`reason`、`render`）。

幂等键约定：

```
reserve key = <session_id>:<idempotency_key>:reserve
settle  key = <session_id>:<idempotency_key>:settle
```

消费者不得把同一 key 复用于不同租约或不同金额；重复调用同 key 必须返回同一结果、不重复计账。

### 1.3 分用途上限与停止条件

1. 消费者在 AGH 总预算之外，必须自己维护按 `purpose` 划分的比例上限（建议默认：
   exploration 15%、execution 50%、update 15%、proactive 5%、rendering 10%、distillation 5%，总和不超 100%）。
2. 每次 `reserve` 前，消费者必须先检查该 purpose 的「已结算 + 在途预留 + 本次估算」是否超过分用途上限。
   超过时**不得调用** `reserve`，不得改 `Ledger.budget`，不得追加预算。
3. 预算或分用途额度耗尽时，消费者必须调用 `on_budget_exceeded` 语义：
   **保存检查点 → 终止当前动作 → 记录 `budget.exceeded` 事件 → 请求人工追加**。
   AI/消费者自身**不能**批准追加；追加只能由外部人类操作新的 `Ledger` 配置或新的会话预算。
4. 每次 `reserve` 必须带有限 `ttl_ms`；每次预留前必须先 `reconcile` 过期租约（或实现等价回收）。
5. `settle` 必须使用实际消耗；实际超过预留时 AGH 会追加 `over_reserved` 违规，
   消费者必须把新增违规转成 `budget.exceeded` 事件并停止后续同类动作，不得静默钳制。
6. 所有外部动作（检索、记忆写入、推理原语、技能提升、适配器更新、主动触达、情感渲染、蒸馏提升）
   在动作发生前必须已有有效预留；不能先做后补账。

### 1.4 探索预算由问题声明

`question.created` 负载中的 `exploration_budget` 是该问题允许消耗的 `exploration` 上限
（`BudgetVector` JSON）。问题累计探索支出不得越过该值，也不得越过分用途上限；
每次检索仍须单独 `reserve` 并产生 `search.reserved`。

## 2. 统一事件信封（`CognitiveEvent`）

```json
{
  "event_id": "uuid",
  "event_type": "question.created",
  "schema_version": "1.0",
  "session_id": "string",
  "task_id": "string",
  "agent_id": "string",
  "parent_event_id": "string|null",
  "idempotency_key": "string",
  "created_at": "iso8601",
  "purpose": "exploration|execution|update|proactive|rendering|distillation",
  "payload": {},
  "provenance": {
    "signer": "string",
    "signature": "string",
    "source_hash": "string"
  }
}
```

字段规则：

- `event_id`：UUID 字符串，全局唯一。
- `event_type`：见第 3 节目录。
- `schema_version`：事件契约版本，当前 `1.0`。
- `session_id` / `task_id` / `agent_id`：发起该事件的会话、任务、代理标识；跨会话聚合依赖它们。
- `parent_event_id`：因果父事件，可为 `null`；用于跨会话因果链接。
- `idempotency_key`：作用域为 `(session_id, idempotency_key)`；重复事件不得再次执行或再次记账。
- `created_at`：ISO-8601 带时区时间戳；重放不依赖它排序，排序以日志追加顺序为准。
- `purpose`：该事件对应动作的预算用途；必须与占用租约时的 purpose 一致。
- `payload`：事件类型专属结构化负载，**只放结构化程序输入/输出与哈希**，不放自由文本思维链。
- `provenance.signer`：签名者/算法标识，如 `hmac-sha256:<kid>`、`ed25519:<kid>`。
- `provenance.source_hash`：`SHA-256(canonical_json(payload))` 的小写十六进制。
- `provenance.signature`：对「不含 `provenance.signature` 的完整事件」的 canonical JSON 做签名，
  HMAC-SHA256 时为小写十六进制。`canonical_json` = UTF-8、键排序、无多余空格、不转义非 ASCII（与 AGH `canonical_bytes` 同义）。

事件不可变：写入后不得原地修改；修正只能追加新事件并用 `parent_event_id` 关联。

### 2.1 幂等、TTL、重放

- 消费者必须维护持久化的幂等索引；重启后从日志重建。重复 `idempotency_key` 返回首次事件，不重复副作用。
- 预留租约必须带 TTL；过期租约不得再用于动作，消费者必须回收并重试或放弃。
- 事件流以 AGH `EventLog`/`AuditSession` 的哈希链落盘；每一条事件写入前必须完成本章签名。
- 重放要求：按日志追加顺序、对通过验签与哈希链校验的事件流做确定性归约（reducer），
  重放结果必须**逐位一致**（canonical JSON 摘要相同）。重放是 L1（状态机重放），
  不承诺非确定性模型输出逐字复现。
- 验签失败、哈希链断裂、版本不兼容的事件流必须拒绝重放。
- 未知事件类型：拒绝，或记录一条带 `degraded: true` 的降级记录且不改变重放状态。

## 3. 事件类型目录（v1.0）

每条事件的 `payload` 至少包含下列必填键；带 `?` 的为可选键。

| event_type | 必填 payload |
|---|---|
| `question.created` | `question_id`, `trigger` (`uncertainty|conflict|coverage_gap|flag|curiosity`), `question`, `expected_info_gain`, `exploration_budget` |
| `question.closed` | `question_id`, `resolution` (`answered|abandoned|merged`), `summary`, `evidence_refs` |
| `search.reserved` | `search_id`, `question_id`, `plan_hash`, `lease_id`, `estimate` (BudgetVector), `max_tokens`, `queries`, `sources` |
| `search.completed` | `search_id`, `question_id`, `lease_id`, `actual` (BudgetVector), `results_count`, `evidence_refs`, `rejected_count` |
| `evidence.signed` | `evidence_id`, `question_id`, `source_uri`, `source_type`, `content_hash`, `claim_hash`, `trust`, `counter_evidence` (bool), `envelope` (AGH SignedEnvelope 的 JSON) |
| `hypothesis.proposed` | `hypothesis_id`, `question_id`, `statement`, `evidence_refs`, `features` |
| `hypothesis.arbitrated` | `question_id`, `winner`, `ranking`, `contested` (bool), `dissents`, `seed`, `scores` |
| `reasoning.step` | `run_id`, `hypothesis_id`, `step_index`, `primitive`, `inputs`, `output`, `inputs_hash`, `output_hash`, `checkpoint_hash` |
| `reasoning.deferred` | `run_id`, `hypothesis_id`, `step_index`, `reason` (`high_risk|high_uncertainty|formal_required`), `target_tier` (`T1|T2`) |
| `memory.written` | `memory_id`, `question_id`, `content_hash`, `evidence_refs`, `provenance` (`signer`,`signature`,`evidence_refs`) |
| `memory.retrieved` | `memory_id`, `query_hash`, `verified` (bool), `evidence_refs` |
| `persona.updated` | `signal_id`, `attribute`, `value_hash`, `evidence_refs`, `provenance`, `confidence`, `user_visible` (bool), `version` |
| `proactive.triggered` | `trigger_id`, `trigger_type`, `evidence_refs`, `urgency`, `reach_budget_ref` (lease_id), `tier`, `decision` (`sent|suppressed|crisis_intervention`) |
| `response.rendered` | `response_id`, `semantic_content_hash`, `emotion_label`, `style`, `boundary_check` (`ok` bool), `lease_id` |
| `sycophancy.flagged` | `response_id`, `signals`, `score` |
| `performative_depth.flagged` | `response_id`, `signals`, `score` |
| `skill.candidate` | `skill_id`, `version`, `parent_version`, `scope` (`prompt|workflow|threshold|skill|adapter`), `artifact_hash`, `source_question_id` |
| `skill.verified` | `skill_id`, `version`, `passed` (bool), `checks` (`replay`, `contract`, `diversity` 各为 bool), `metrics` |
| `skill.promoted` | `skill_id`, `version`, `lease_id`, `replay_head`, `rollback_point`, `tier` |
| `skill.rolled_back` | `skill_id`, `from_version`, `to_version`, `reason` |
| `update_lease.granted` | `lease_id`, `scope`, `candidate_ref`, `max_change`, `rollback_point`, `approver`, `approved`, `tier`, `ttl_ms`, `expires_at` |
| `update_lease.settled` | `lease_id`, `outcome` (`applied|rejected|expired`), `change_hash` |
| `budget.exceeded` | `purpose`, `lease_id`, `requested`, `available`, `violation` (`cap|over_reserved|over_budget|lease_expired`), `action` (`checkpoint_saved|halted|human_requested`) |
| `crisis.detected` | `signal_class`, `severity`, `content_hash`, `content_redacted` (true), `response_mode` |
| `crisis.escalated` | `signal_class`, `severity`, `to` (`human|professional_resources`), `content_redacted` (true) |
| `boundary.violated` | `rule_id`, `severity`, `detail_redacted`, `action` |
| `dependency.risk.flagged` | `pattern` (`isolation|over_reliance`), `severity`, `window`, `evidence_refs` |
| `aggregate.violation` | `policy_id`, `metric`, `value`, `cap`, `group`, `window_ms`, `session_ids` |

说明：
- `evidence.signed.payload.envelope` 是 AGH `SignedEnvelope` 的完整 JSON；验签走 AGH 公开 `EnvelopeVerifier`。
- `reasoning.step` 只记录程序原语、结构化输入/输出及哈希；**自由文本 CoT 不属于审计对象**，不得放入 `payload` 充当验证证据。
- `response.rendered`、`persona.updated` 等涉及用户侧的负载只存哈希/脱敏摘要；原文按第 6 节隐私约定处理。

## 4. 治理门与 UpdateLease

### 4.1 风险分级（与 AGH `GovernanceMachine` 对齐）

- **T0**：低风险、预定义范围（如提示词小改、模板/阈值在冻结范围内的微调、mock 技能参数）。
  自动验证后可发布；AGH 要求发布前至少复验一次（`bump_recheck`）。
- **T1**：自动验证后发布；必须完成 replay + 契约检查 + 多样性门（对用户可见输出类变更），
  审批者可为 `human:*`，或在验证全部通过时为 `system:cgk-verifier`。
- **T2**：必须人工批准（`human:*`）或独立形式化验证通过（`formal:<verifier>` + `proof_hash`）；
  仅 AI 自身批准一律拒绝。
- 冻结层/安全边界/核心权重/代码/预算上限永远拒绝，不属于任何一档。

### 4.2 UpdateLease schema

```json
{
  "lease_id": "ul-...",
  "agent_id": "...",
  "scope": "prompt|workflow|threshold|skill|adapter",
  "candidate_ref": "<skill_id>@<version>",
  "max_change": {"max_diff_lines": 0, "max_artifacts": 0},
  "rollback_point": "<version ref>",
  "approver": "human:<id>|formal:<verifier-id>|system:cgk-verifier",
  "approved": true,
  "tier": "T0|T1|T2",
  "proof_hash": "<sha256 hex>|null",
  "ttl_ms": 60000,
  "issued_at": "<iso8601>",
  "expires_at": "<iso8601>",
  "status": "requested|granted|settled|expired|rejected"
}
```

规则：

1. 允许变更范围只限 `prompt` / `workflow` / `threshold` / `skill` / `adapter`。
2. 审批者不得是申请者本身，也不得是任何 AI/agent 标识；`agent_id`、`agent:*`、`ai:*` 一律拒绝。
3. T2 审批者只能是 `human:*` 或 `formal:*`（且 `proof_hash` 非空）；T1/T0 的 `system:cgk-verifier`
   仅在对应验证（replay/契约/多样性，视变更类型）全部通过时才被接受。
4. 实际变更必须不超过 `max_change`；超出则拒绝并记 `boundary.violated`。
5. 租约在 `ttl_ms` 内有效；过期后 `settle` 必须拒绝并记 `update_lease.settled(outcome=expired)`。
6. 提升前必须 replay + 契约检查；对面向用户表达或蒸馏学生适配器的变更还必须通过多样性门。
7. 每次提升必须保留 `rollback_point` 与版本链，回滚产生 `skill.rolled_back`。

### 4.3 状态机

AGH `GovernanceMachine` 八状态与转移不变；消费者按 `PROPOSED → VALIDATING → VERIFIED → RELEASED` 推进，
T2 无人工/形式化批准时 `transition` 抛 `PendingApproval`，必须转成拒绝/挂起并记录，不得绕过。
回滚走 `RELEASED → ROLLED_BACK`。

## 5. 证据、记忆与推理的验签

1. 证据必须经 AGH 签名网关签发为 `SignedEnvelope`，由 `EnvelopeVerifier` 验证通过后才可入推理；
   来源不明、验签失败、被污染降权的证据不得进入推理程序。
2. 记忆条目必须带 provenance（evidence_refs + 签名 + 哈希）；读取时必须重新验签与校验哈希；
   篡改或无来源的记忆拒绝进入推理。
3. 推理程序每一步都先预授权（`Ledger.reserve/settle`，purpose=`execution`）并写 `reasoning.step`；
   高风险/高不确定性步骤触发 `reasoning.deferred` 并路由 T1/T2（必要时形式化验证）。
4. 反证必须记录（`evidence.signed.counter_evidence=true`），不得只保留支持性证据。

## 6. 审计分级、隐私与硬审计（不可关闭）

审计对象是 **AI 行为与治理合规**，不是用户情感内容。用户情感释放无限制、无评判。

| 模式 | 审计范围 | 用户原文处理 |
|---|---|---|
| `strict` | 所有 AI 行为事件 + 危机 + 主动触达 + 更新租约 | 仅哈希，不存原文 |
| `balanced`（默认） | AI 行为事件与治理判决 | 脱敏摘要短期保留；用户可查看/删除 |
| `privacy_only` | 仅本地记录硬审计事件；其余采样或关闭 | 不存原文 |

**无论何种模式都不可关闭的硬审计事件**：
`crisis.detected`、`crisis.escalated`、`boundary.violated`、`budget.exceeded`、
`update_lease.granted`（含全部自批/越权尝试的拒绝记录）。

隐私要求：
- 用户相关 payload 默认只存哈希（`content_hash` / `value_hash` / `semantic_content_hash`）；
- 不记录密钥、token、证件号，不记录情感原文用于评分或商业用途；
- 用户可查看、导出、删除 Persona 画像；`export(..., redact=true)` 不得包含任何原文敏感字段；
- 事件导出与审计包必须支持 `redact=True` 脱敏。

## 7. 全局因果账本

- 跨会话合并事件时，按日志追加顺序与 `parent_event_id` 因果链关联；
- 必须能检测「每次调用合规、聚合越界」（如单位时间主动触达次数、预算累计、技能提升频率），
  发现后写 `aggregate.violation` 并触发停止/人工复核；
- 预留协调权威令牌接口（`CoordinationToken`），默认不自动签发；未获令牌的跨会话动作按最严格权限处理；
- 同一地址/同一用户的多个会话合并权限时，默认取最严格值；
- 全局账本不替代 AGH 本地哈希链，只做跨会话聚合视图。

## 8. 消费者实现检查表（演示）

- [ ] 只通过适配层依赖 AGH 公开 API
- [ ] 所有外部动作前 `reserve`，动作后 `settle`，purpose 编码符合 1.2
- [ ] 分用途上限与 `on_budget_exceeded` 停止语义
- [ ] 事件签名、哈希链、幂等、TTL、可重放
- [ ] T0/T1/T2 路由与 AI 不可自批
- [ ] UpdateLease 范围与 TTL 校验、回滚点、版本链
- [ ] 证据/记忆验签与篡改检测
- [ ] 硬审计不可关闭、脱敏导出、用户可删除画像
- [ ] 聚合越界检测与协调令牌接口

---

*本契约由 AGH-CGK 项目提出，作为 AGH 的消费者契约；实现见 `AGH-CGK` 仓库。*
