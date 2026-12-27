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
- `agh.decision_model.DecisionModel`：注入一次调用的 backend，完整 prompt 预计量、输出上限、
  精确 JSON、拒绝未授权来源/选项/条件；支持开放候选 claims 或每个条件的 source slots。
  源正文由 host 按模型选择的 ref 附上，不归功为模型逐字生成。模型输出截断或不合法不计作有效视角。
  每臂真实用量未知、预算异常时停止；前提是部署方的 backend 不暗中重试且计量可信。
- `agh.decision_coverage.audit_source_coverage`：可选独立来源完整性扫描，
  在明确的 probe 预算内区分证据缺失、已证实冲突和未完成核验；扫描的是声明来源，不是全世界。
  若 verifier 不能确定必须返回 None，不能用 False 假装知道不存在；只有完整扫描能确认一项决策。
  可用于有可执行结构验证器的任务；若外部 verifier 本身调用模型，其用量必须另计。
- `agh.decision_memory.DecisionMemory`：SQLite 持久化证据收据、隔离冲突、撤回、跨进程复核，
  独立留出 replay 的策略晋升与回滚；不自动改冻结策略、无明文证据保存。
  `remember_coverage` 经独立重新核验保存当前来源版本绑定收据，任何冲突/撤回不默默恢复。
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
完整留出尚在运行，不因中间结果修改测试或降低门槛。
本轮架构已可实操两种链路，但暂不合并、打标签或发布 6.0.0。
