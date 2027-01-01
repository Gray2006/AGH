# AGH v5.16.0 开发候选：自适应认知与证据学习

本轮以 v5.15.0 候选 `65b61a9a85760651865c2d28ff297da0b9d7e2f1` 为基线，针对实际复现的九个缺陷修复，新增可选的自适应读取机制和核验优先的学习接口。默认规则路径不消耗模型 Token，既有固定视角接口仍可用。新签名有明确迁移边界；尚未发布 5.16.0，也不宣称已达到 v6.0.0。

| 已复现问题 | 本轮处理 |
|---|---|
| 签名没有无歧义绑定全部字段 | 新 provenance/settlement 签名是具域标识的 v2 规范 JSON；对歧义历史签名拒绝并要求重新签发 |
| 结算金额精度变动仍通过验签 | 新签名绑定实际已解析的金额、拒绝非有限值；历史六位小数签名仅接受无歧义情形 |
| 结构验证器给予虚构父连接满分 | 仅认可匹配骨架 ID、方向和已知边；保留原结构支持定义及校准边界 |
| 全部格子失败仍判收敛 | 失败、部分读数、空证据、少数缺口或多义不再伪装为完整闭合；记录尝试、成功、失败 |
| 模型虚构词或非字符串被接受 | 严格验证字段、类型、有限 closure、材料字面证据、关系端点；这不是语义事实证明 |
| 筛选的视角在下一轮丢失 | reframe 使用筛选后的基础视角，透明保留闭合视角策略 |
| 旧知识重复计为新知识 | 学习记录分别保存查阅、真实新增、接受、冲突、重复等状态；已存在内容不再算新增 |
| 最后读取没有覆盖最后新增材料 | 显式区分最后读取输入、累积材料、待重读；可选额外一次有限重读 |
| 缓存首次 limit 小导致永久少取 | 按检索范围、最新批次、TTL/显式刷新管理，limit=0 不写入 miss |

## API 示例

### 自适应蜂巢（默认规则路径无模型调用）

```python
from agh.hive_adaptive import AdaptiveHiveConfig, run_adaptive_hive
from agh.hive_rule import MechanicalWorker

result = run_adaptive_hive(
    "先验证材料，再记录校验结果；未提供回滚条件。",
    MechanicalWorker(),
    adaptive=AdaptiveHiveConfig(max_reads=3, max_rounds=3),
)
print(result.closed_reason, result.attempted_reads, result.final.foreground)
```

一格无警报时停止，不冒充独立证据；仅在失败、空图形、报告缺口、冲突、多义或低自报闭合等信号下扩展独立视角。预算计量 worker 尝试，不等于 provider 请求数；实际模型重试需由 provider 计量和约束。自报闭合是路由信号，不是校准过的正确概率。

### 证据驱动学习

`EvidenceCandidate` 中提供文本、证据来源、来源正文及可选 claim_key；显式 caller verifier 返回 `EvidenceVerdict`。
无核验则富证据仅是未决候选；保持旧字符串知识源的上下文兼容，但 `learned` 只表示新应用的上下文，不等于核实事实。使用 `verified`、`evidence` 和 `pending` 区分核验接受项、拒绝、未决、重复和待重读。冲突不猜测正确结论；反馈撤回后从活动材料删除，保留历史。可选 `refresh_final=True` 最多额外读取一次，不新增检索。显式传入 `log=EventLog(...)` 记录学习、核验、冲突、撤回、读取的哈希和状态；默认不写原文，但哈希仍可能关联数据，不能当作匿名化。

### MCP 接入

三个工具名和默认参数保持不变。向 `agh_read` 传入 `{"adaptive":true,"rounds":3,"material":"..."}` 启用自适应本地规则读取；`foreground` 保留旧版共识口径，`all_foreground` 提供完整候选。
`agh_learn` 可传 `refresh_final:true`；结果包含 `verified`、`pending`、`final_is_current`、读取计数与最近读取/扩充材料哈希。MCP 内置本地文本检索没有独立事实 verifier，不把文本标为已核实事实。

## 历史签名迁移

v2 由新版网关签发；旧验证软件应升级。旧 provenance 签名存在分隔符和空/无父合约语义歧义，安全验证仅接受明确无歧义字段。旧 settlement 的六位小数可能覆盖多个不同金额，该历史凭证需重新签发；不要修改已写入的日志或发布标签。已有日志的哈希链完整性与已记录状态重放不同于重新验证历史签名，不能用哈希完整性弥补签名歧义。新签名核验要求可信密钥；签名不是世界事实验证。

## 真实模型对照

运行 `scripts/run_hive_matched.py` 需要独立启动 loopback llama.cpp server（示例适用 Qwen2.5-Instruct ChatML 模板）。在冻结的 12 条新合成留出样例（两种来源/结构族、独立于原有题库）中，采用同一模型、生成参数和每臂共享 Token 上限，保留原始回复、失败、提示与生成 Token 以及配对结果。固定并集与蜂巢合并重用完全相同的固定视角输出；自适应单独运行；重复同视角取多数。实际消耗不同，报告成本与质量，不宣称成本绝对相等。

### Qwen2.5-0.5B-Instruct Q4_K_M（12/12 条）

官方 [GGUF 模型](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) 以及 [llama.cpp b13729](https://github.com/ggml-org/llama.cpp/releases/tag/b13729) CPU 推理。模型和运行时下载哈希、冻结题库 SHA-256 均在 [summary](evaluation/hive-516-qwen05b-summary.json)；不是云端调用。每臂上限 2400 Token、单调用最多生成 192 Token、最多三次读取，全部使用模型实际 tokenized prompt 长度预检，所有模型回复均有完整用量。

| 臂 | 平均形状 F1 | 每题平均实际 Token | 精确关键项集合 | 至少一次有效读取 |
|---|---:|---:|---:|---:|
| 单视角 | 0.2520 | 532.1 | 0/12 | 8/12 |
| 重复同视角多数 | 0.3091 | 1587.4 | 1/12 | 10/12 |
| 固定视角并集 | 0.3960 | 1601.6 | 0/12 | 10/12 |
| 固定视角蜂巢 | 0.4086 | 1601.6 | 0/12 | 10/12 |
| 自适应蜂巢 | 0.3948 | 876.0 | 1/12 | 10/12 |

- 固定蜂巢与并集完全相同的读数及成本，F1 差 +0.0126，2 胜/9 平/1 负；配对探索性 95% 区间 [−0.0159, +0.0522]，不能确认合并具有一般优势。
- 自适应相对固定蜂巢，实际 Token 减少 **45.3%**，F1 −0.0138；3 胜/4 平/5 负，配对 95% 区间 [−0.1381, +0.1099]，**不能确认质量非劣于固定对照**。12 题仅 4 题触发扩展。
- 先后约束族自适应 0.3952 > 固定蜂巢 0.2897；需求映射族自适应 0.3944 < 固定蜂巢 0.5275。分族差异不能被总体均值隐藏。
- 所有方法在 4 个证据不足样例上都没有精确标记要求缺口（0/4，严格的字面缺口指标，不等于全部误判为闭合）；模型输出因不符合结构契约被拒绝的情况也纳入分母。形状 F1 不等于语义任务正确率。该缺口是迈向 6.0.0 的真实阻塞。
- 物理运行 80 次、42,395 Token（共享初次读取与并集合并的重复统计不再重复调用），未知用量 0。无失败后隐藏重试。
- [真实回复与用量原始记录（gzip）](evaluation/hive-516-qwen05b-trace.jsonl.gz)；[配对 bootstrap 区间](evaluation/hive-516-qwen05b-intervals.json)。已从记录离线重算 12/12 题，0 次模型调用。它证明计算可重放，不独立证明服务端用量或声明事实。样本小且自行构造，不能宣称广泛统计显著或独立人类评价。

### 默认路径本地开销

未请求事件日志的固定蜂巢不再做无用的每格重放状态深复制和哈希。用 `scripts/benchmark_hive_lightweight.py` 连续运行 1000 次、每次五格一次规则读取，旧候选 0.4283 秒，新候选 0.0558 秒，前景/读取计数输出 SHA-256 完全相同（`55c83d0f419f3bb3945c7f04cfc035a06fa4055570e394404dce122ce6b6b91d`）。这是同机一次采样，不是跨环境性能保证；启用日志仍保留哈希重放。

### Qwen2.5-1.5B-Instruct Q4_K_M（6 条子集）

官方 [GGUF 模型](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9)，同 CPU 引擎、同样上限与每题种子规则。第二次测试取每族第 1、4、6 条，子集在第二模型运行前固定；它与第一组共享数据，不是第二套独立盲测。

| 臂 | 平均形状 F1 | 每题平均实际 Token | 精确关键项集合 |
|---|---:|---:|---:|
| 单视角 | 0.5595 | 510.2 | 2/6 |
| 重复同视角多数 | 0.5595 | 1558.2 | 2/6 |
| 固定视角并集 | 0.5722 | 1571.7 | 1/6 |
| 固定视角蜂巢 | 0.5833 | 1571.7 | 1/6 |
| 自适应蜂巢 | 0.5452 | 684.7 | 1/6 |

固定蜂巢相对同读数并集 +0.0111（1 胜/5 平/0 负），质量区间 [0, 0.0333]，样本有限。
自适应相对固定蜂巢省 **56.4%** Token，形状分 −0.0381，2 胜/1 平/3 负，配对区间 [−0.3667, +0.2921]；相对更便宜的单视角也未见质量优势。仅 1/6 题扩展读取。关键缺失证据仍为 0/2 精确命中。每臂每题均至少一次有效读数。
物理运行 38 次、19,826 Token，未知用量 0。
[摘要](evaluation/hive-516-qwen15b-summary.json) · [原始回复与用量（gzip）](evaluation/hive-516-qwen15b-trace.jsonl.gz) · [配对区间](evaluation/hive-516-qwen15b-intervals.json)。

两次实测总计 **118 次本地真实推理、62,221 个已计量 Token**，未使用收费云 API；18 条模型-案例轨迹均完成离线重放复核。这是两个容量、同一模型家族的探索性效果筛查，不能作为泛化认知收益的充分证据。
下阶段优先在不同来源的校准与留出集上验证**与模型自报闭合无关的缺失证据检测/拒答门禁**；本轮的留出例不得反过来用作调参成绩。自适应降低成本的信号值得继续验证，但质量非劣效和复杂任务理解尚未确证，不升级主版本。

### 复核命令（无需模型）

```bash
PYTHONPATH=. python scripts/verify_hive_matched.py --summary docs/evaluation/hive-516-qwen05b-summary.json --trace docs/evaluation/hive-516-qwen05b-trace.jsonl.gz
PYTHONPATH=. python scripts/verify_hive_matched.py --summary docs/evaluation/hive-516-qwen15b-summary.json --trace docs/evaluation/hive-516-qwen15b-trace.jsonl.gz
PYTHONPATH=. python scripts/analyze_hive_matched.py --trace docs/evaluation/hive-516-qwen05b-trace.jsonl.gz
```

离线复核重算模型文本解析、视角路由、合并、评分和 Token 账目。第一组早期日志保留原始预检 Token/种子，第二组还保存了每个完整提示的哈希和 provider 停止状态。离线复核不替代真实服务器独立签发的用量证明。

## 工程测试

九项复现问题经回归验证修复。新增 112 个测试案例，包括 34 个签名/结构校验、34 个蜂巢/适配、31 个学习/缓存/审计、7 个配对仪器、4 个 MCP 接入、2 个真实模型记录离线重放。Python 3.12 本地全量核心 1107 通过、1 跳过（本地无 NATS 实例）、3 既有预期失败；最终追加的 2 个轨迹回归亦通过。Ruff / Vulture 检查、wheel 源码包构建、干净环境安装、quickstart 与 audit verify、M0 demo 和用户旅程已验证。下游 AGH-CGK 草稿 #12（7631fee）1001 项及 BoardPhase main v1.4.0（35818ea）452 项用本候选源码通过；没有改动依赖锁定。已发布 PyPI 5.14.0 及历史标签不变。跨平台 CI 结果见对应候选 PR。
