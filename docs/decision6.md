# AGH 6.0 研发中的双路线决策内核

这是从已通过 v5.16.0 CI 的开发候选继续推进的架构实验，不是已发布的 6.0.0，
也不是 AGI/通用智能的证明。现有 API 和审计日志兼容路径不被替换。

## 两条真实独立链路

| 路线 | 认知调度 | 决策者 | 人工介入 |
|---|---|---|---|
| A 单智能体多视角 | 同一个 agent adapter 在有界预算内分别观察目标、反例、缺失、权衡；独立审核候选证据 | 单智能体链路的证据仲裁内核 | 默认不需要；可信 host 可否决、指定覆盖、接管 |
| B 多智能体母巢 | 母巢生成 DAG 子任务，独立的注册 worker 得到各自选项/条件/许可来源；依赖只传递核验过的证据 | 母巢自动核验、汇总并唯一决策，不需要人工汇总 | 默认不需要；可信 host 仍可否决、接管或标记人工覆盖 |

若候选不唯一、支持不足、竞争方案不能被独立排除、存在已经核实的冲突，或使用量未知，
不能伪造自动决策。模型自报选择/置信不是证据，多个同模型调用也不是独立模型家族。
输出是具备证据引用、缺口与状态的**可审计决策摘要**，不是要求模型公开私有推理过程。
不自动执行外部动作、不扩张工具权限；部署者需隔离 worker 并独立配置 verifier。
人工覆盖另标为人工，不冒充自动核验结果。

## 零 Token 演示

从包含本改动的分支安装后：

```bash
python -m agh decision-demo --route single
python -m agh decision-demo --route mother
python -m agh decision-demo --route mother --veto
```

示例基于确定性恢复演练记录，验证的是链路和介入机制，不是真实大模型质量。
低层接口：
- `agh.decision_single.run_single_decision`: 同一 agent 的多视角与独立 evidence verifier；
- `agh.decision_mother.run_mother`: 可注入 planner/独立 workers/独立 verifier，DAG 与来源权限校验，
  `MotherReport.from_dict`、`verify_mother_report` 和可选 hash-only log 支持复核。
- `agh.decision.DecisionProblem`、`run_single_model_decision`、`run_mother_model_decision`:
  共同的选项、硬条件、来源接口，默认母巢确定性拆解选项、零 planner Token；
  使用多个独立 adapter 对各自任务发起调用，权重可相同或不同。
  依赖子任务可获得前序已核验、权限交集内的紧凑关系 ID（最多 768 字符 JSON），
  不传原始模型回复、拒绝的猜测或越权来源；已由真实 Token 预检计量。
  母巢只把新增来源关系计为贡献：重复引用、改变引文、同文不同 ID 都不能充当第二子智能体实质贡献。
  默认无依赖的拆分路径提示和调用数不变；修复后，原先只靠重复引用满足多子级条件的报告不再被当前规则认证。
- `agh.decision_model.DecisionModel`：注入一次调用的 backend，完整 prompt 预计量、输出上限、
  精确 JSON、拒绝未授权来源/选项/条件；支持开放候选 claims 或每个条件的 source slots。
  源正文由 host 按模型选择的 ref 附上，不归功为模型逐字生成。模型输出截断或不合法不计作有效视角。
  每臂真实用量未知、预算异常时停止；前提是部署方的 backend 不暗中重试且计量可信。
- `agh.decision_coverage.audit_source_coverage`：可选独立来源完整性扫描，
  在明确的 probe 预算内区分证据缺失、已证实冲突和未完成核验；扫描的是声明来源，不是全世界。
  若 verifier 不能确定必须返回 None，不能用 False 假装知道不存在；只有完整扫描能确认一项决策。
  可用于有可执行结构验证器的任务；若外部 verifier 本身调用模型，其用量必须另计。
- `agh.decision_guarded.run_guarded_single_decision` / `run_guarded_mother_decision`：
  在真实模型路线结束后，独立、按 probe 预算全面扫描声明来源。只有原路线与完整扫描都确认同一选项、
  已接受的引用也一致时，才返回最终自主选项；未扫描、未知、实际缺失和冲突分别报告。
  原路线报告只作诊断，不可用作严格闭合结果。人工可选中断/接管/覆盖依然保留，覆盖不是自主成功。
  该模式要求主机提供能够完整检查来源的可信 verifier；不会把模型漏检、引用存在或投票一致误作无冲突证明。
  仅增加明确的 host probe，不隐含第二次模型调用，外部核验器成本单独计量。
  最终签发与独立复核共用原路线门禁：即使取消单智能体的 Token 总上限，未知实际用量也不能签发自主闭合；
  母巢报告在闭合前必须通过结构回放。原路线诊断信息保留。
  若传 EventLog，则原路线结果后追加独立 `decision.guarded.closed` 最终哈希收据，绑定原问题和完整最终报告；
  原路线先决定、后守卫拒绝时，最后记录明确为 abstained。日志只含摘要、状态与计数，不含原始引用或人工理由。
  `verify_guarded_log` 验证报告与最终收据是否一致（不是事实真实性证明）；`recheck_guarded_choice`
  以审查者独立核验器和 probe 上限复算当前来源闭合，不重跑模型、不能认证原推理或供应商用量。
  另外保留外部链头/长度才能检测整链替换或删尾；完整报告有引用，仍须遵守主机权限。
- `agh.decision_memory.DecisionMemory`：SQLite 持久化证据收据、隔离冲突、撤回、跨进程复核，
  独立留出 replay 的策略晋升与回滚；不自动改冻结策略、无明文证据保存。
  `remember_coverage` 持久化前按主机 `max_probes` 预算独立复扫完整当前来源集合，要求与原覆盖报告完全一致；拒绝遗漏新冲突、伪造完整报告或任何未核验来源。随后逐条重新核验所存关系并绑定当前来源版本；若任一已确认关系变为未知/否定，整批不写入。通过重核验的收据、冲突隔离和审计事件在同一个 SQLite 事务提交，存储异常全部回滚；既有撤回状态不会恢复。复扫及收据重核验各自消耗主机探针，不隐含模型调用，主机仍负责提供稳定来源快照，旧收据不能凭历史状态直接当作当前事实。
  指纹不是匿名化，数据库仍需要 host 访问限制。旧收据不是当前事实。

## 真实模型校准与正式评估

[预注册留出评估](https://github.com/Gray2006/AGH/blob/fix/core-reliability-performance/data/evaluation/decision6_PREREGISTRATION.md)：16 校准、100 冻结留出，
四个技术领域、20 个来源主题；60 可决策、20 证据缺失、20 来源冲突。
独立标注 relation lookup 是**本题库限定的核验器**，不是通用语义验证，也不能把它的知识归功给模型。
实测对照包括直接单视角、同一读数加外部证据门禁、固定四视角、A 自适应、B 母巢。
共享请求仅在 prompt/schema/seed/输出预算完全一致时复用实际原始响应，分别报告物理调用和各臂反事实用量。

在留出集运行之前，真实本地 Qwen2.5-1.5B 对四个校准样例比较了两种输出格式，
分别使用同一预算的真实调用（每个格式 24 次物理推理）。这是选格式的小样本，不能当留出评估结论。

| 配置 | 固定视角准确率 | 单智能体 | 母巢 | 母巢平均 Token | 精确缺口检出（1例） |
|---|---:|---:|---:|---:|---:|
| claims | 75% | 75% | 50% | 544.5 | 0/1 |
| slots | 100% | 100% | 100% | 415.0 | 0/1 |

slots 在这四个校准样例的冲突检出为 1/1，claims 为 0/1。由此选择 slots；
另在校准后优化 A：独立拒绝的猜测和模型投票分歧不应在必要事实已核实后无止境增加调用，
仍保留已核验冲突、未核验和最少两有效视角门禁。本次冻结留出正式评测使用该配置，
不是表中校准时期的代码。原始校准数据见 [slots](evaluation/decision6-cal15-slots-summary.json)、
[claims](evaluation/decision6-cal15-claims-summary.json) 及同目录的 manifest/压缩 trace。

正式留出实测使用已固定 SHA256 的本地 1.5B、3B 量化权重，温度 0、各臂预算 2400，
每次最大输出 192 Token，初始 seed 17 加固定题序乘1009。只使用校准调整输出格式；
首个模型完整留出已完成，第二个模型仍在运行原冻结实现，不因中间结果修改测试或降低门槛。

### 第一批完整真实模型结果：Qwen2.5-1.5B（原冻结实现）

结果绑定实现提交 `42b06e8dc14609d0bf5040eef5311c03127f8b75`、100 题冻结集、
权重及运行参数（见 [manifest](evaluation/decision6-holdout-qwen15b-manifest.json)）。
599 次实际物理推理，1 次调用的最终用量未知；未删掉失败样本。
以下 5 臂每臂 100 题，Token 为各臂的配对反事实真实已知用量，不能把复用说成实际重复调用。

| 臂 | 决策准确率 | 精确缺失识别 | 精确冲突识别 | 误闭合 | 未核验决策 | 平均 Token |
|---|---:|---:|---:|---:|---:|---:|
| 直接单读 | 40% | 2/20 | 3/20 | 20 | 35 | 272.12 |
| 单读 + 核验 | 58% | 2/20 | 3/20 | 1 | 0 | 272.12 |
| 固定四视角 | 71% | 10/20 | 7/20 | 1 | 0 | 未知（1 次） |
| A 自适应单智能体 | 72% | 10/20 | 7/20 | 1 | 0 | 942.37 |
| B 母巢 | 64% | 5/20 | 14/20 | 0 | 0 | 451.90 |

相对最强基线固定四视角，A 的配对准确率差 +1 percentage point（校正区间 0 至 +3），
B 为 -7（-18 至 +3）；基线存在未知用量，无法给出完整配对 Token 节省区间。
A/B 的误闭合和缺口、冲突准确检测未满足预注册条件，B 还存在领域退化（Git -20 percentage points）。
**两臂均未通过预注册主版本门禁。** 这是小模型自然语言题库的观测，不代表任意任务质量。
原始 [压缩轨迹](evaluation/decision6-holdout-qwen15b-trace.jsonl.gz)、
[统计报告](evaluation/decision6-holdout-qwen15b-summary.json) 供离线复算。

该结果揭示“接受的局部证据”不证明没有未检出的反例。
新加入的 strict guarded 模式将完整 coverage 作为最终自主决策的必要条件，在新的合成回归场景上
验证隐藏的反例、遗漏、矛盾核验器和人工中止；不把原留出结果重算作新机制成绩。
它不是通用自然语言独立 verifier，也未证明提升自然语言决策准确率；后续必须独立验收。
本轮架构已可实操两种链路，但暂不合并、打标签或发布 6.0.0。

## 第二组真实执行来源：结构化验证器路线

第二组独立来源固定 32 项，四领域各 8 项。通过实际运行 72 次 Python 解释器、
SQLite 临时库、Git 临时仓库和标准库 HTTP 解析探针捕获原始 stdout、命令、
案卷绑定与摘要。完整重新执行的记录逐字节一致（固定本机运行时）；
跨平台重跑核对实际测量语义，不假设原始诊断字节恒定。

新增 `agh.decision_tools.run_verified_tool_decision`：单智能体分别请求支持、反驳证据；
母巢把选项分给独立工具子智能体，检查结构化来源后直接决定。
查询和独立复核分别计量。对明确的完整结构化来源，失效、不可用或被篡改的记录返回未知，
不能用 False 冒充已知没有证据。可信确定性 verifier 在此场景不调用模型。
当工具验证器并不具备完整语义能力时仍需使用前述模型路线或拒绝自动决策。

| 路线 | 决策正确 | 精确缺失集合 | 精确冲突集合 | 模型 Token | 独立查询/复核 |
|---|---:|---:|---:|---:|---:|
| 单智能体 | 32/32 | 32/32 | 32/32 | 0 | 344 / 78 |
| 母巢 | 32/32 | 32/32 | 32/32 | 0 | 344 / 78 |

母巢 32 份报告全部离线复核通过。完整[执行来源协议](https://github.com/Gray2006/AGH/blob/fix/core-reliability-performance/data/evaluation/decision6_records_PROTOCOL.md)
和[复现结果](evaluation/decision6-tool-records-result.json)。
这里的正确率适用于固定的实际局部工程记录和可执行谓词；不等同于通用模型知识或自然语言理解。
第二组另有真实模型运行入口，用同一实际记录验证器与原五臂对照。
**无模型路径 0 Token，不意味着一般语义 verifier 也无成本。**

### 可复用类型化记录 verifier（非题库专用）

`agh.decision_records.TypedRecordVerifier` 可直接接入 `run_verified_tool_decision` 或严格模型闭合路线。
主机可信采集器提供每项 JSON 记录的选项 ID、准确 UTF-8 SHA-256（`RecordBinding`），并用
`RecordPredicate` 定义每个硬条件：最多 8 层对象字段、有限数值比较或严格类型相等/不等。
JSON 重复字段、非有限值、摘要不符、类型错误、非完整引用返回未知；合法记录未测该字段表示缺失，
数值以 Decimal 比较，不混淆布尔、字符串和数值。模型无法通过提供 JSON 或自行计算哈希获得可信采集授权。
独立来源的相反实测保留冲突，不靠投票抹掉。全程无内建模型调用，不执行记录中的任何内容。
新回归运行 ZIP、CSV 解析、时区换算、LZMA 四种真实标准库操作；每种三类情景（可判、缺失、冲突），
两个路线共 24 个实际操作驱动的集成断言（缺失/冲突为测试中对测量记录的合成注入，并非现场故障）。
另覆盖错误类型、摘要、精确数值、错误谓词及无效 Unicode 等。
这些是独立的新机制回归，而非重新评估自然语言留出或宣称通用模型准确率。初始 LZMA 回归阈值不符
本机实测，测试修正为同一输入压缩和原样存储的明确性能条件；未把该回归当作冻结留出结果。

接入示意：下列字节来自可信主机采集，而不是生成模型。

```python
import hashlib
from agh.decision import DecisionProblem
from agh.decision_records import RecordBinding, RecordPredicate, TypedRecordVerifier
from agh.decision_tools import run_verified_tool_decision

sources = (("capture1", '{"passed":true}'), ("capture2", '{"passed":false}'))
problem = DecisionProblem("选择通过检查的方案", (("a", "方案 A"), ("b", "方案 B")),
                          (("check", "检查通过"),), sources)
# 示例在主机刚采集时绑定；实际部署也要验证采集者与运行来源。
bindings = {ref: RecordBinding(option, hashlib.sha256(text.encode("utf-8")).hexdigest())
            for (ref, text), option in zip(sources, ("a", "b"), strict=True)}
verifier = TypedRecordVerifier(problem, bindings, {"check": RecordPredicate(("passed",), "eq", True)})
result = run_verified_tool_decision(problem, verifier, route="mother")
print(result.option_id)  # a。无人工汇总，无模型调用
```


新增两个可选低层适配器：
- `agh.decision_planner.ModelMotherPlanner`：真实模型可提议 DAG 规划，受来源许可/任务 ID/独立
  scope/依赖/Token 门禁约束；可选确定性回退并保留已消耗的规划 Token。默认仍采用零 Token 自动拆解。
  初始 3B 校准 4 个样例中，3 个模型计划因重复 scope 被安全拒绝，另 1 个证据未闭合；
  四份均可离线复核。不能把失败的模型规划宣传为能力提升。依据校准约束改进提示与可选回退，
  后续需新样例验证。
- `agh.decision_batch.run_batched_single_model_decision`：单次物理推理含两个逻辑视角包，
  已花费的输入/输出只计一次，重复证据不增加独立可信度；不足时按预算补读。
  机制回归已通过，真实模型效果待独立测试。两视角包不等同于两个独立模型。

母巢模型规划的初始校准原始记录为 `evaluation/decision6-planner-qwen3b-calibration.jsonl.gz`。

### Interrupted evaluation checkpoints

Use `python -m scripts.checkpoint_decision6 --manifest RUN/manifest.json
--trace RUN/trace.jsonl --archive BACKUP.zip` to audit and preserve the exact
trace bytes independently of either frozen inference driver. The emitted receipt
records the manifest digest, complete ordered case-prefix digest, byte length,
physical calls, known tokens and unknown calls. Pass a previously trusted
receipt with `--previous-receipt` to reject manifest changes, truncation or
rewritten completed rows. A torn final line is retained verbatim but returns
exit code 2 and is **not** safe to resume; do not silently delete it. The ZIP is
published atomically without replacing an existing backup. Keep a copy with
independent durable storage. The receipt is an integrity aid, not attestation
of model execution, proof of correct answers or recovery of unavailable bytes.
This does not modify either frozen corpus or execution driver, and it makes
zero model calls.

### Multi-option, multi-criterion executable calibration

`tests/test_decision_multicriteria_tools.py` executes four isolated SQLite
transaction profiles (foreign keys on/off × explicit transaction/autocommit).
Three independently measured requirements are orphan rejection, valid
insertion, and rollback restoration. With all four actual observations, each
route chooses only the strict explicit-transaction profile (96 host probes,
zero model tokens). A controlled missing field and a second real measurement
assigned to the same option test missing/conflicting evidence; a one-probe
shortfall tests refusal on incomplete coverage. Both routes decline to choose
in all three cases. These are eight mechanism regressions on controlled local
fixtures, not new independent human decisions, general semantic understanding,
or a real-model quality benchmark.

## 逐来源冲突检查（可选）

当多份材料可能互相矛盾时，可用 `agh.decision_conflicts.scan_source_conflicts` 逐份读取材料，每次只向模型提供一份来源以及共同的问题、选项、条件。问题和选项中也不能包含其他保密材料。模型只提出引用，宿主核验器逐条复核。示例中的 `backend` 需实现 `DecisionBackend`，`verify` 是独立的宿主关系核验函数。

```python
from agh.decision_conflicts import scan_source_conflicts
from agh.decision_model import DecisionModel

scan = scan_source_conflicts(
    problem, DecisionModel(backend, mode="slots"), verify,
    max_tokens=remaining_tokens, max_calls=remaining_calls,
)
```

`conflicts` 列出已核实存在正反证据的条件。检查 `unread`、`unresolved`、`rejected` 及 `stop_reason` 了解遗漏和失败。即使读完所有材料，模型也可能漏掉引用，空冲突列表不能证明一致。扫描不产生授权或自主选择。只从原任务余额分配预算，按 `calls` 和 `tokens` 扣减。用量未知时停止后续调用。宿主核验成本另外计量。

对于有可信完整谓词的结构化记录，可独立使用 `run_verified_tool_decision`。它与模型路线的结果应分开记录，不用工具结果回填模型的弃权。普通自然语言仍需独立语义核验。退出逐来源检查时直接使用原接口，无数据迁移。
