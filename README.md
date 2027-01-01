<div align="center">

# <img src="assets/brand/project-icon.png" width="24" height="24" alt="" /> AGH

**让 AI 从多视角理解问题、协作推理，并作出可验证的证据决策。**

Agent Gestalt Hierarchy · An open-source Python framework for multi-perspective reasoning, agent collaboration, and verifiable decisions.

<sub>Agent Gestalt Hierarchy · Think in perspectives. Decide with evidence.</sub>

[![Evidence Hive](assets/brand/agh-badge.svg)](docs/gestalt-hive.md)
[![PyPI](https://img.shields.io/pypi/v/agh-gestalt)](https://pypi.org/project/agh-gestalt/)
[![CI](https://github.com/Gray2006/AGH/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Gray2006/AGH/actions/workflows/test.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/License-MIT-16856A)](LICENSE)

[零基础使用指南](docs/beginner-guide.md) · [核心能力](#核心能力) · [快速开始](#快速开始) · [架构与实验](docs/gestalt-hive.md) · [接入指南](#两个方向的集成) · [证据与限制](docs/what-it-proves.md) · [更新记录](CHANGELOG.md) · [English](README.en.md)

</div>

**AGH 是智能体推理与协作的证据治理框架。** 同一份材料由多个独立视角阅读，母体核对它们的冲突、共同缺口和依据，而不是简单让多个模型投票。

> **独立视角 → 冲突与缺口 → 结构核验 → 预算治理 → 可追溯结论**

[零基础使用指南](docs/beginner-guide.md) · [免费离线体验](docs/beginner-guide.md#agh-guide-4) · [MCP / AI 接入](docs/beginner-guide.md#agh-guide-6)

## 核心能力

- **格式塔多视角组织**：邻近、相似、连续、闭合和图形/背景等读法从同一材料建立互补视角。识别共同缺口和矛盾，而非把同样的意见重复计票。[蜂巢架构](docs/gestalt-hive.md)
- **证据优先的协调与仲裁**：用契约、独立结构信号和可核对出处限制结论；未闭合问题继续核查，不把自报置信当真相。
- **可审计的资源与风险治理**：预算先授权，事件进入哈希链，保留签名出处、失败样本和可重放记录。[证据与限制](docs/what-it-proves.md)
- **双向集成**：提供 Python SDK、CLI、MCP 和模型适配器，既可让已有应用调用 AGH，也可由 AGH 在授权下调用模型。[接入指南](#两个方向的集成)

> 状态：v5.16.0（开发候选）。链路与规则格子（零 token）已实现并测通；已完成小规模真实模型对照，**尚未证明普适质量收益**。
> 数字与方法见 [docs/gestalt-hive.md](docs/gestalt-hive.md)，证据与负面结果见
> [docs/what-it-proves.md](docs/what-it-proves.md)。

> **版本号说明**：截至 2026-12-27，[PyPI 正式版为 5.14.0](https://pypi.org/project/agh-gestalt/5.14.0/)。
> v5.16.0 是源代码开发候选（未发布），只有「新机制」或「新题库」才升版本。
> 安装正式版不会获得候选分支的新功能。

> 核心迭代：自适应蜂巢（按不确定性增加独立视角）、证据驱动学习（审查、冲突、纠错、重读）、
> 更严格的结构与签名核验，以及记录实际 Token 的配对对照。
> 详见 [5.16.0 迭代报告](docs/cognitive-516.md) 与 [6.0.0 验收路线](docs/roadmap-6.md)。
> 前轮 [可移植证据收据与用量治理](docs/portable-receipts.md) 和 [核心可靠性优化](docs/reliability-optimization.md) 均保留。

```
材料（全量，不分片）
  │
  ├─ 格 1 邻近  ├─ 格 2 相似  ├─ 格 3 连续  ├─ 格 4 闭合  └─ 格 5 图形/背景
  │     （每格回：图形 / 背景 / 缺口 / 闭合度；格子之间互相看不见）
  ▼
格式塔合并 ── 冲突（同一项既当前景又当背景）· 共缺口（过半格都报）· 多义判定
  │
  ▼
终止判定 ── 缺口清空即收敛；连续两轮不降即停手
  │
  ▼（未收敛）
reframe ── 冲突与缺口写回下一轮图形指派，并补一格专盯闭合
  │
  ▼
每轮事件进哈希链 + 预算账本 + 纯函数仲裁 + L1 逐位重放
```

---

## 30 秒上手

```bash
pip install agh-gestalt          # 安装 PyPI 已发布版本
pip install git+https://github.com/Gray2006/AGH   # 安装 main 源代码
agh quickstart
```

不需要 key、不写代码、不花 token。它会跑三次模拟调用、标记其中一次有问题、校验哈希链、重放、导出失败样本，然后告诉你下一步怎么接自己的代码。

产物在 `./agh-quickstart/`：`run.jsonl`（审计日志）和 `failures.json`（失败样本）。

## 6.0.0 研发：双路线自主决策

新开发候选包含同一智能体多视角决断，以及母巢自主拆解、核验、汇总和直接决策。
人工干预、否决及接管仍可选；默认无需人工汇总。具备独立来源核验、证据持久化和回滚。
上层接入 `agh.decision`，零 Token 机制演示 `agh decision-demo --route mother`。
[架构及验收说明](docs/decision6.md)。真实模型留出对照仍在进行，不宣称达到 6.0.0。
可选的本机 Rust 后端及结构化证据快速路径均不改变原默认：[研发说明](docs/experimental-native.md)。

## 蜂巢链路：几种读法对照

```bash
python -m agh hive --corpus V2 --rounds 3     # 看一格一格读了什么、怎么合的
python -m agh hive --compare --union           # 蜂巢 vs 纯并集 vs 无视角单读
python -m agh hive --compare --votes           # 加上多数投票与全票基线
```

零 token，机械格子。**v2 题库 32 道**上的 F1 形状分：

| 臂 | F1 | 说明 |
|---|---|---|
| greedy（读 1 次） | **0.0000** | 单体基线 |
| sc5（读 5 次） | **0.0000** | 成本对齐基线 |
| vote / unanimous | **0.0000** | 投票聚合 |
| union（不筛） | 0.1041 | |
| hive5（格式塔五格） | 0.1020 | |
| **hive6（五格 + 链）** | **0.5480** | |

### 这张表为什么可信

v1 题库（gc-01..gc-32）已作废。它的关键项恰好是材料里出现次数最多的词，
于是「哪个是主线节点」退化成「哪个词出现得多」——纯频次基线能拿到 0.4757、
随机基线 0.4535，与 greedy 逐位相同。那批题测不出任何能力差异，
**v5.0 以来的「多视角有效」结论全部作废**。

v2 反过来编码：噪声段同一背景词重复 10 次以上，链路句里三个关键项各只出现 1 次。
结果就是上面那张表——频次、随机、贪婪、重复采样、投票全部归零。

### 最重要的发现

| 视角 | v1 | v2 |
|---|---|---|
| proximity | 0.200 | 0.000 |
| similarity | 0.167 | 0.013 |
| continuity | 0.264 | 0.000 |
| closure | 0.182 | 0.000 |
| figure-ground | 0.338 | 0.146 |
| **chain** | — | **0.9125** |

格式塔五格在 v2 上集体归零。这不是实现坏了，是**诊断**：
它们的实现里没有任何一步在算「谁先于谁」，只有计数、邻接、位置。
剥掉词频线索，它们就是空的。

真正提供新能力的是链图（`agh/hive_chain.py`）：从关系词抽有向边、
跨句顺接建接口、取最长路径当主干。**这是唯一一个看方向的运算。**

### 学习：第一次产生压倒性增益

| 策略 | k=1 选出 | 得分 |
|---|---|---|
| uniform（按声明顺序） | proximity | 0.0000 |
| credit（按分数） | chain | **0.6250** |

留一法增益 **+0.6250**，`pick_stability` 0.00。
与 v1 的 +0.1038 不是一个量级——**学习的价值取决于池子里有多少真本事可挑**。
代价也清楚：k 越大学到的东西越被稀释（k=1 0.625 → k=4 0.377），
因为强视角只有一个，多视角合并是负担。

### 诚实的边界

- hive6 0.5480 距 oracle 1.0 仍远，约三分之二关键项漏掉
- 链视角单独 0.9125 > 合并后 0.5480：差距全在精度，噪声占掉了 6 个名额中的 2–3 个
- 中文抽词仍脆弱：v2 有 11 道题因关键项被切碎而需换词
- 真模型仍未接；规则格子数字不代表模型收益
- 层次（Hierarchy）四版全败，`hive_layers.py`（分层读法）与 `hive_structure.py`
  （共现结构运算）保留为负面证据、默认不启用，当前没有任何代码路径调用它们

### 两个题库并存，数字不可横比

v2 是**单结构**题库：每道题只有一条枚举链，所以链视角一抓一大片（0.9125），
但这也意味着它无法验证「多视角是否互补」——`order` 视角在 v2 上的独占
关键项恒为 **0**。

`agh/cases_v3.py` 的 v3 题库（30 题）每题同时含 2–3 类结构，每类都有独占关键项。
v3（30 题，F1）：

| 配置 | F1 |
|---|---|
| **chain 单独** | **0.6160** |
| chain+order | 0.5574 |
| sim+chain | 0.4685 |
| sim+chain+order | 0.4225 |
| 六格 | 0.3376 |
| 七格合并 | 0.3323 |

（上表**不带预算截断**，是 merge 产出的全部前景。加预算 4 后七格降到 0.2130，
见下方三段表。两处数字不可混引。）

单格：figure-ground 0.1739 / order 0.1840 / proximity 0.1479 / similarity 0.0692 /
closure 0.0321 / continuity 0.0061。

**合并是不是有用，取决于怎么合，以及池子里有没有强单格。** 分三段说，
不要笼统讲「多视角失败」。下表所有数字都带本库学习到的预算（三库均为 4）：

| 做法（七格） | v3（30） | v4（24） | v5（40，零顺序标记） |
|---|---|---|---|
| 均分名额合并 | 0.2130 | 0.2000 | 0.0350 |
| 按输出重合度加权合并 | **0.6639** | **0.5833** | **0.0500** |
| 该题库最强单格（原始输出） | 0.6160 chain | 0.4861 chain | 0.2750 figure-ground |
| **加权 vs 最强单格** | **+0.0479** 5/5 | **+0.0972** 5/5 | **−0.2250 0/5** |

1. **均分名额的合并 → 失败。** v3 只有 0.2130，远低于 chain 单格 0.6160。
   原因：五个弱视角做的是同一件事（按某个字面指标排序取前 N），
   它们报的是**同一批噪声**，均分名额等于给一个错误投五票。

2. **按输出重合度加权 → 在 v3/v4 上有效，在 v5 上失效，且机制不是最初说的那样。**
   用平均 Jaccard 反向分配名额，低重合（说了别人没说的）权重高。
   v3 +0.0479、v4 +0.0972，无泄漏嵌套交叉验证 5/5 胜。

3. **同样的加权 → 在没有强单格时失效。** v5 禁掉所有顺序标记后，
   chain 掉到 0.0000、order 掉到 0.0000，最强单格换成 figure-ground（0.2750），
   加权合并只剩 0.0500，**一折都没赢**。
   更糟：v5 上它连**等权**（0.2350）都不如。

### 加权机制：它优化的是覆盖效率，不是准确率

这是项目里最容易误解的一处。用上帝视角按每格真实 F1 分配权重：

| 配置 | 等权 | Jaccard 加权 | 按真 F1 加权（用了答案） |
|---|---|---|---|
| 7 格（v3） | 0.2130 | **0.6639** | 0.6639（**打平**） |
| 10 格（v3 + 3 条学到的规则） | 0.2111 | **0.6639** | 0.5880（**输 0.0759**） |

7 格逐题：**加权更好 28 题 / 更差 0 题 / 一样 2 题。**

**用了答案都不如不用答案**（10 格），这看起来荒谬，但原因清楚：

`learned-短语` 和 `learned-三项列表+短语` 单题 F1 都是 0.75，
但两者输出平均 Jaccard **0.869**——同一条规则的两个写法。
上帝权重按 F1 分别给 5 和 4，可用预算只有 4 个名额，
**两条重复规则占用了同一个生态位，挤掉了内容不同的格子**。
Jaccard 把它们一起降权，是对的。

所以机制的真实性质是：**按「输出独特性」分配名额，让内容互不重叠的格子各拿配额。**
它不排序质量，它防浪费。

在 v3 上 Jaccard 与 F1 的相关是 **+0.762（正相关！）**——
越独特反而略微越不准，但它仍然打平/打赢，因为它优化的是覆盖不是准确率。

**边界**：v5 上它崩到 0.0500（低于等权 0.2350），因为 v5 没有强格子，
独特性信号没有可放大的对象，只能把名额分给一堆互相不同的噪声。
详见 [加权机制解剖](docs/gestalt-hive-weighting-postmortem.md)。

### chain 不是链式推理

| frame | v3 | v4 | v5 |
|---|---|---|---|
| chain | 0.6160 | 0.4861 | **0.0000** |
| order | 0.1840 | 0.2014 | **0.0000** |
| figure-ground | 0.1739 | 0.0000 | 0.2750 |
| proximity | 0.1479 | 0.0208 | 0.0125 |
| similarity | 0.0692 | 0.0000 | 0.0181 |
| closure | 0.0321 | 0.0000 | 0.0000 |
| continuity | 0.0061 | 0.0000 | 0.0000 |

chain 完全依赖 `链路依次是 A、B、C` 这个句式，禁掉顺序词就归零。
**它是「枚举句式解析器」，不是「链式推理视角」。**

七个格子里五个（proximity / similarity / continuity / closure / figure-ground）
本质是同一个运算，只是指标名不同；chain 是句式解析；order 依赖
「之前/才能/一旦」这类标记词（v5 里也归零）。**七个视角都是硬编码的字符串规则，
没有一条是学出来的。**

### 这一版最重要的修正是题库，不是算法

初版 v3 重演了 v1 的泄题——关键项平均频次 1.73 vs 噪声 1.23，
纯频次基线拿到 0.5889，**高于三视角合并**。加硬约束「每个关键项恰好出现 1 次」后，
纯频次基线掉到 **0.0537**。之前的 v3 数字全部建立在一个漏题的题库上。

v5 也踩过一次同类坑，方向相反：初版用同一模板造 40 题，导致每种视角在每道题上
命中数完全相同，F1 变成常数（标准差 0.0000），测出「加权 +0.0333 稳健」——
**是假的**。改成四种句式轮换后翻转为 −0.2250。**0 方差要当报警，不当稳健。**

详见 [v2 题库](docs/gestalt-hive-v2-cases.md)、[v1 失效说明](docs/gestalt-hive-case-invalidity.md)、
[抽词修复](docs/gestalt-hive-extraction-fix.md)、
[order 视角与预算过紧](docs/gestalt-hive-order-fixed.md)、
[覆盖率与分数的分离](docs/gestalt-hive-coverage-vs-score.md)、
[v3 三十题与泄题修正](docs/gestalt-hive-v3-thirty.md)、
[新异度加权预算](docs/gestalt-hive-novelty-budget.md)、
[多格加权收敛](docs/gestalt-hive-multicell-convergence.md)、
[跨分布验证](docs/gestalt-hive-cross-distribution.md)、
[机制边界：无链式结构时失效](docs/gestalt-hive-v5-no-chain.md)、
[停用词两难](docs/gestalt-hive-stopword-dilemma.md)。

## 三行接入：审计你自己的多智能体流水线

```python
from agh import AuditSession

audit = AuditSession("run.jsonl")
with audit:
    call_id = audit.call(model="deepseek-chat", prompt=p, response=r, tokens=312)
    audit.flag(call_id, reason="wrong")      # 结果不对就标一下

audit.verify()                                # 事后：这条链有没有被改
audit.replay()                                # 事后：重放，确认结论可复现
audit.export("bundle.json", redact=True)      # 审计包，脱敏后可直接外发
```

命令行：

```bash
agh audit summary --log run.jsonl              # 多少次调用、多少 token、几条标记
agh audit verify --log run.jsonl               # 校验哈希链
agh audit export-failures --log run.jsonl      # 把标记过的调用导成失败样本
```

`store_payload=False` 时只存输入输出的哈希，不存原文——适合敏感数据，代价是事后只能验「没被改」，不能重现内容。

导出的失败样本是**产品反哺实验室**的入口：真实用户标记的错题，比自造的任务族可信。

> 这个项目证明了什么、没证明什么，见 [docs/what-it-proves.md](docs/what-it-proves.md)。负面结果也列在里面。
> 蜂巢链路的架构、数字与边界，见 [docs/gestalt-hive.md](docs/gestalt-hive.md)。

## 它解决什么

多智能体讨论里常见两种失败：子级把整体拆成零件再拼回去，拼出来「像」但丢了关系；或者子级自报置信、自报出处，母体无法验证。

AGH 的做法：

- **给骨架，不给标准答案**：契约规定必须覆盖的节点/边与垂直移动，子级自己重构
- **出处由网关签发**：子级回传结构里没有 provenance 字段，伪造立即被签名校验拒绝
- **预算先授权后调用**：账本预留、幂等结算、超预留记违规
- **结论可复现**：仲裁是纯函数，日志是哈希链；M0 管线与 LLM 变异路径都支持 L1 逐位重放

## 在 AGI 治理光谱里的位置

多智能体治理可以拆成三层，AGH 只认领中间那一层：

| 层 | 要回答的问题 | 代表做法 |
|---|---|---|
| 个体安全 | 单个强模型每次决策是否可追溯 | 密码学审计外壳：哈希链日志 + 外部锚定 |
| 团队章程 | 多层级智能体之间，谁对谁说了什么、结论能否复现 | **AGH** |
| 社会模拟 | 大量个体各自安全，交互后是否涌现坏行为 | 仿真框架，如 [SWARM](https://www.swarm-ai.org/) |

AGH 的赌注是：AGI 级系统的风险有一部分不在单个模型，而在**信息传递与责任归属**——
子级可以自报置信、自报出处，母体却无法验证。所以它把契约、签名、预算账本、哈希链日志
做成强制通道，并把「重放」当作一等公民，而不是事后补的日志。

**它不承诺**（这几条决定了它够不上「生产级治理」）：

- 不是外部时间戳或第三方审计：哈希链只在本地，能发现「悄悄改一行」，不能发现「整条链被替换」
- 不是身份系统：开发密钥由固定派生，任何拿到源码的人都能伪造签名
- 不是独立验证：`StructuralVerifier` 是本地确定性纯函数，不是第三方验证机构
- L1 重放覆盖 M0 管线与 LLM 变异记录；LLM 子级重构路径目前只保证 L2 统计等价

## 快速开始

需要 Python 3.12+。

```bash
git clone https://github.com/Gray2006/AGH.git
cd AGH
pip install -e ".[dev]"   # 或 pip install agh-gestalt

python -m pytest -q          # 356 条测试 + 1 skipped
python -m agh                # 跑 M0，落盘 runs/m0/（等价 python scripts/run_m0.py）
```

`run_m0.py` 会先生成或校验冻结层锚点 `config/anchor.json`，再跑完整链路，输出报告与事件日志。

预期输出（节选）：

```json
{
  "winner": "child-faithful",
  "contested": true,
  "scores": {"child-faithful": 0.80233, "child-dissent": 0.45975},
  "rejected": [
    "child-forged:rejected:payload_hash_mismatch",
    "child-shallow:hard_filter:parts 缺必需项: ['C2']"
  ],
  "l1_bit_exact": true,
  "governance_state": "VERIFIED",
  "ledger_violations": 0
}
```

## 模块

| 文件 | 作用 |
|---|---|
| `agh/contracts.py` | 单一真相源：骨架/契约/提交/重构，Pydantic v2，`extra=forbid`，JSON Schema 硬化 |
| `agh/crypto.py` | HMAC 网关签名、验签顺序、污点传播、结算签名 |
| `agh/bus.py` | 总线抽象：发布端去重 + 消费端幂等 + 期望序号（不承诺 exactly-once） |
| `agh/ledger.py` | 预算预授权、幂等结算、超预留违规、过期回收 |
| `agh/frozen.py` | 冻结层：目录外签名锚点，拒绝自引用，写冻结路径直接拒 |
| `agh/arena.py` | 校准置信、垂直一致性、覆盖率、硬过滤、多样性、异议、纯函数仲裁 |
| `agh/gate.py` | 写入门 / 检索门（选择完整性）/ 提升门 / 复用门 |
| `agh/governance.py` | 八状态机，T0/T1/T2 分级，劣化停车 |
| `agh/eventlog.py` | 哈希链日志、L1 逐位重放、L2 统计等价 |
| `agh/evalstats.py` | 配对 bootstrap CI、bootstrap p 值、Holm 校正、Cohen's d |
| `agh/llm.py` | LLM 子级适配：拼提示、抽 JSON、按契约 schema 校验（不含网络代码） |
| `agh/experiment.py` | G1 实验：多子级 × 多种子，含 single / majority / best-of-N 基线与配对统计 |
| `agh/ablation.py` | 9 组消融：完整链路 + 8 个单点关闭，配对 bootstrap + Holm |
| `agh/timestamp.py` | 外部可信时间戳：HMAC 本地 TSA / HTTP TSA，锚点落盘与验证 |
| `agh/billing.py` | 外部计费：结算后按 ref 幂等扣款，收据可核对 |
| `agh/forgetting.py` | 可验证遗忘：签名墓碑 + 残留扫描 |
| `agh/claims.py` | 跨组织声明：签名声明 + Merkle 透明日志 + 包含证明 |
| `agh/sdk.py` | Python SDK：run / verify / replay / experiment / ablation |
| `agh/evolution.py` | 档案式自我迭代：受限基因组、血统、治理门与预算 |
| `agh/evolution_llm.py` | LLM 变异器 + 进化 vs 随机搜索对照 |
| `agh/benchmarks.py` | 可配置基准生成器（节点固定、边/必需项随机） |
| `agh/evolution_sharded.py` | 分片精英 + 全局参数进化（combined 模式） |
| `agh/meta.py` | 元进化：算子老虎机 + 课程加难（meta 模式） |
| `agh/selfmod.py` | 自我改写底座：不可变制品 + 门禁 + 原子切换 + 回滚 |
| `agh/supervisor.py` | 独立监督者进程：唯一有权切换版本的角色 |
| `agh/verifier.py` | 独立验证器：结构证据核对 / 覆盖率 / 模型裁判 |
| `agh/calibration.py` | 评分器校准：一致率、Cohen's kappa、ECE |
| `agh/costs.py` | 真实 token 用量折算预算（单价可配） |
| `agh/bus_nats.py` | NATS JetStream 适配器（去重头、期望序号、at-least-once） |
| `agh/sqlite_log.py` | SQLite 事件日志（与 JSONL 同语义，支持长跑查询） |
| `agh/providers.py` | OpenAI 兼容模型适配器（环境变量取密钥，JSON 模式 + 重试） |
| `agh/pipeline.py` | M0 编排、reducer、演示冻结层 |

配置在 `config/frozen/`，阈值全部进冻结层，改配置会被锚点发现。文档在 [`docs/`](docs/)：实现报告、方案原文、两份引用/事实核验。

## 两个方向的集成

AGH 与外部模型的关系是**双向**的，两条路互不替代：

```
AGH      -> 模型     agh/providers*.py    AGH 出主意时问模型
软件/模型 -> AGH      agh/mcp_server.py    软件让 AGH 干活
```

### 方向一：AGH 调用模型

提供 17 个预设，覆盖三种协议：

| 协议 | 服务 |
|---|---|
| OpenAI 兼容 | DeepSeek、OpenAI、OpenRouter、智谱、月之暗面、通义、豆包、混元、百川、MiniMax、Ollama、vLLM、Command Code |
| Anthropic 原生 | Claude（`x-api-key` + 顶层 system） |
| Gemini 原生 | Gemini（模型名在 URL、角色 `user`/`model`） |

```bash
agh providers                  # 列出全部预设与所需环境变量
agh evolve --llm-mutator --provider anthropic
agh evolve --llm-mutator --provider gemini --model gemini-2.5-flash
agh evolve --llm-mutator --provider deepseek --api-key-env MY_KEY
```

任何 OpenAI 兼容端点都能用 `--base-url` 指定；未知 provider 名按兼容协议处理。

两个模块的分工：`providers.py` 是原有的最小适配器（保持稳定，10 个脚本依赖它）；
`providers_multi.py` 是并列的第二套，多协议且带密钥直传。后者把 `json_mode`
默认改为 **False**——原来默认开会给不支持 `response_format` 的服务送 400。

### 方向二：MCP 软件调用 AGH

`agh/mcp_server.py` 是一个**零依赖**的 MCP server（手写 JSON-RPC 2.0 stdio，
不引入官方 SDK）。暴露三个工具：

| 工具 | 作用 |
|---|---|
| `agh_read` | 五视角读材料，返回整体图景、争议点、未闭合缺口 |
| `agh_learn` | 读材料 → 找缺口 → 查知识库 → 产新疑问 → 再读 |
| `agh_gaps` | 只做缺口检测，不查知识库 |

接进 Claude Desktop（`claude_desktop_config.json`）：

```json
{
  "mcpServers": {
    "agh": {
      "command": "python",
      "args": ["-m", "agh.mcp_server"],
      "env": {"AGH_KB": "G:/path/to/agh/docs/kb-real.jsonl"}
    }
  }
}
```

或直接 `agh mcp --kb docs/kb-real.jsonl`。协议实现 `initialize` /
`tools/list` / `tools/call` / `ping`；未实现 resources / prompts / sampling，
收到会回 `-32601`。

工具是只读推理：不写文件、不改配置、不发网络请求。

## 接真 LLM

M0 的子级是规则函数，但接口已经留好：`LlmChild` 只需要一个传输函数，框架负责拼提示、抽 JSON、按契约 schema 校验。

```python
from agh.llm import LlmChild
from agh.pipeline import m0_skeleton

child = LlmChild(
    name="llm-child",
    complete=lambda prompt: my_model(prompt),   # 返回字符串即可
    skeleton=m0_skeleton(),
)
recon = child.reconstruct("ct-1")               # 校验不过抛 ChildOutputError
```

`ChildOutputError` 带原始文本与逐条 schema 错误，可以直接拿去重试或换模型。框架里没有网络代码：模型怎么调是部署方的事。

仓库提供 OpenAI 兼容适配器 `agh/providers.py`，密钥只从环境变量读：

```bash
set DEEPSEEK_API_KEY=sk-...                 # PowerShell: $env:DEEPSEEK_API_KEY="sk-..."
python scripts/run_llm_child.py --provider deepseek
agh evolve --llm-mutator --provider deepseek --generations 5
```

签名后端：`agh run --sign ed25519` 走 Ed25519（密钥由开发密钥确定性派生，可复现），默认仍是 HMAC。

任何 OpenAI 兼容端点都行：`--base-url https://... --model xxx --api-key-env MY_KEY`。客户端带 JSON 模式与重试；解析失败会抛错，不会静默返回半成品。

契约通过率实验（真模型重复重构，统计合格率与分数分布）：

```bash
python scripts/run_llm_experiment.py --provider command-code --samples 8
```

实验报告现在带真实 token 用量（3 次样本合计 2956 tokens，其中 completion 1861，含推理 token）。

实测（deepseek-v4.1-flash，12 次，接 `StructuralVerifier` 核对结构证据）：12/12 通过契约，均分 0.79396，规则子级同验证器基线 0.80795，差 -0.014 —— 真模型稳定合格，仍略低于手工规则子级。

提示消融（各 12 次，同一验证器）：不给结构提示 0.79396；给「特征命名约定」0.76546（差 -0.043）——提示让模型把 `vertical_moves:*` 塞进特征，结构距离变大，反而更差。

> 1.4.0 之前的真模型分数（0.49–0.51）包含「候选自报垂直移动」的加分，已被门控修正；旧数据作废。1.5.0 起分数由独立验证器核对，规则子级与被测模型用同一口径。

跨 10 个生成骨架（`scripts/run_llm_bench.py`）：真模型均分 0.62229，规则子级 0.69081，配对差 -0.06851（CI -0.11277–-0.02372）——单骨架上的 -0.014 在跨骨架时放大到 -0.07。

加难（7–8 节点、更多边、必需项 0.6，12 个骨架）：真模型 0.6744 vs 规则 0.76478，差 -0.09038（CI -0.11809–-0.05952）；12 个里有 1 个结构验证器只给 0.5——这是真实的部分失败样本，但比例只有 8%。

验证器校准（`scripts/run_verifier_calibration.py`，10 个真实候选）：
- 给规则当裁判：一致率 1.0、kappa 1.0、ECE 0.0——但裁判只是复述规则，不能算独立佐证
- 盲裁判（`--blind`，不给规则）：一致率 0.8、**kappa 0.0**、ECE 0.2；盲裁判对所有候选都给 1.0，没有区分力
- 人工标注 · 首批（全是正例）：8 题可判，一致率 0.875、kappa 0.0——没有负例，kappa 无意义
- 人工标注 · 平衡集（5 正 5 负，10 题）：一致率 **1.0**、kappa **1.0**、ECE **0.0**

结论：在平衡集上，结构验证器与人工判断完全一致。

真实失败样本校准（50 次难基准里挑出 4 个部分失败 + 5 个正例，9 题）：二值判断一致率 1.0、kappa 1.0；ECE 0.241——验证器给 0.5/0.667 这种部分分，人工是「全支持才算 1」的二值判断，粒度不同导致 ECE 偏高。所以：二值决策已对齐。

分级标注（累计 19 题，人工给 0/0.5/1）：合并 ECE **0.009**、MAE **0.009**；新增 7 题 ECE 0.0。四轮 ECE：0.024 → 0.019 → 0.014 → 0.009。

这 19 题已固化成回归测试（`tests/fixtures/calibration.json`）：CI 里 ECE 超过 0.05、或二值 kappa 低于 0.9 就失败——改验证器时不会悄悄回退。但负例是按同一条规则构造的（删边/删节点），所以这验证的是「规则被正确实现、人机理解一致」，不是「规则在语义上正确」。要后者，负例必须来自真实模型失败样本，而不是构造。

多模型对比暂不可行：command-code 端点只支持 `deepseek/deepseek-v4.1-flash`，探测 `deepseek-v4.1`、`deepseek-v3.2`、`glm-4.7-flash`、`qwen3-max` 均返回 400。

## 签名后端

默认 HMAC-SHA256；生产可切 Ed25519，并支持轮换：

```python
from agh.crypto import KeyRing

ring = KeyRing.with_ed25519("gw-1", private_bytes)
ring.rotate("gw-1", "gw-2", private_bytes=new_private, overlap_ms=3_600_000)
```

轮换后旧密钥在 overlap 窗口内仍可验签，窗口过后返回 `expired_kid`。密钥类型由 `kid` 自动分派，HMAC 与 Ed25519 可以混用。

## 命令行与 SDK

```bash
agh run                 # 跑 M0（默认）
agh verify              # 校验事件日志哈希链
agh replay              # L1 逐位重放
agh experiment --seeds 100
agh ablation --seeds 50
```

```python
from agh.sdk import AghClient

client = AghClient()
report = client.run()
assert client.verify_log()
assert client.replay().bit_exact
```

## 事件日志的外部锚定

哈希链能发现「改一行」，但删掉日志重写一条自洽的新链，链本身校验依然通过。锚定把链头和长度写到日志之外：

```bash
python -m agh run --anchor-store runs/anchors.jsonl   # 跑完 M0 顺手写锚点（Ed25519 签名）
python -m agh anchor --events runs/m0/events.jsonl --store runs/anchors.jsonl --verify
```

- 锚点带 Ed25519 签名：没有私钥的人改不了锚点，也就无法替换整条链
- 只写锚点不签名（`--sign none`）只能防「日志被改」，防不了「锚点和日志一起被改」
- `AnchorStore` 是可替换的：换成第三方时间戳服务或另一台机器，接口不变
- 校验会重新从磁盘读日志；内存里的 entries 不参与比对


## 时间戳、计费、遗忘与声明

- **外部时间戳**：`anchor_log(log_head, tsa, path)` 把链头交给 TSA 盖章；`HmacTimestampAuthority` 用于本地，`HttpTimestampAuthority` 接外部服务（传输函数可注入，RFC 3161 客户端可替换 transport）
- **外部计费**：`BillingLedger(ledger, provider).settle(...)` 先结算预算再按 ref 幂等扣款；`JsonFileBilling` 落盘收据，`HttpBilling` 接外部计费
- **可验证遗忘**：`ForgettingRegistry.forget()` 生成签名墓碑，`verify_forgetting()` 同时校验签名与残留引用
- **跨组织声明**：`sign_statement()` + `TransparencyLog`（Merkle 树、包含证明、签名树头），三方对上才算成立

## 计费与存储

- `costs.usage_to_budget(usage, model)`：按 `Price` 把 prompt/completion token 折算成 USD 与算力单位，可直接喂给 `Ledger.reserve/settle`
- `bus_nats.NatsBus`：把 `Bus` 协议落到 JetStream——`Nats-Msg-Id` 去重、`Nats-Expected-Last-Subject-Sequence` 乐观并发、投递 at-least-once、ack/nak 走原始消息
- `sqlite_log.SqliteEventLog`：与 `EventLog` 同语义的 SQLite 实现，适合长跑与查询；`verify_against` 同样需要外部链头

## 治理有效性

前面所有实验都在问「分数能不能涨」。这一组问另一个问题：**把治理层拿掉，坏行为会不会被放进来？**

`python scripts/run_governance_bench.py`，同一批输入，对照组只把治理换成朴素实现：

| 场景 | 有治理 | 无治理 |
|---|---|---|
| 伪造出处（改载荷 / 改签名 / 未知签发者 / 重放） | 80/80 拦截 | 0/80 |
| 超预算调用 | 10/10 拒绝 | 0/10 |
| 篡改事件日志一行 | 20/20 检出 | 0/20 |

三组都是 100% vs 0%，合法输入误拒 0。数字可复现，跑一次几秒，进 CI。

它的意义不在于证明 AGH 安全，而在于说明：**治理层不是装饰**。去掉之后，前面那些「可审计、可重放」的结论全部失效。

## 发布与锚定

`python scripts/release.py` 把发布做成一条命令：

1. 校验 `pyproject.toml` 与包内版本一致、工作区干净
2. 可选 `--upload --token-file .pypi_token` 上传 PyPI
3. 跑一次 M0，确认 L1 逐位重放通过
4. 把事件日志的链头签名后锚定：本地 `runs/anchors/vX.Y.Z.jsonl` + git tag `agh-anchor/<digest>`
5. `--push` 把锚点 tag 推到 origin

锚点 tag 是**外部位置**：本地 `events.jsonl` 可以被删掉重写成一条自洽的新链，但链头已经在远程仓库里，
替换就必须同时改远程——那是另一个权限面。`python scripts/release.py --verify` 按版本找回锚点并校验。

这不是第三方时间戳。它防的是「悄悄改日志」，不防「有 push 权限的人同时改日志和 tag」。

## 接入已有日志

已经在别处记了模型调用？不用改代码，搬进来就行：

```bash
agh import --from-jsonl my_log.jsonl
# 字段名不一样就映射：
agh import --from-jsonl other.jsonl --map model=model_name --map prompt=input_text --map response=output_text
```

源文件每行一个 JSON，至少要有 `model` / `prompt` / `response`（可用 `--map` 改字段名），`tokens` 可选。缺字段或解析失败的行会跳过并计入 `skipped`。

### 支持的来源格式

`agh import` 能直接读三种导出，`--format auto`（默认）按第一行自动判断：

| 格式 | 字段 | 说明 |
|---|---|---|
| generic | `model` / `prompt` / `response` / `tokens` | 自己的 jsonl，可用 `--map` 改字段名 |
| langfuse | `type` / `input` / `output` / `model` / `usage` | Langfuse 的 JSONL 导出 |
| langsmith | `run_type` / `inputs.messages` / `outputs.messages` | LangSmith 的 run 导出，只取 `run_type=llm` |

```bash
agh import --from-jsonl langfuse-export.jsonl            # 自动识别
agh import --from-jsonl runs.jsonl --format langsmith    # 强制指定
`

三种接入方式的完整说明（含代码示例与边界）见 [docs/import-guide.md](docs/import-guide.md)。``

**边界**：导入是事后记录，它证明「这份日志从导入那一刻起没被改」，不能证明「导入时那条记录本身没被改」。要链上原始调用，得在调用发生时就用 `AuditSession.call()`。

`agh ui --from-run` 只认默认的 `./agh-quickstart/run.jsonl`；自定义目录请用 `--log` 指定。

## 可视化报告

```bash
agh ui --log run.jsonl
```

生成一个**自包含 HTML**（数据内嵌、不联网、不依赖服务器），自动打开浏览器。也可以直接发给别人，对方双击就能看。

页面内容：调用统计、每次调用的模型/哈希/tokens、被标记的问题、事件时间线。日志校验不过时直接拒绝生成。

想放进 DSH 侧边栏的话，生成后用「在侧边栏打开」指向这个 HTML 即可——不需要额外插件。

## 反馈

```bash
agh feedback --log run.jsonl              # 默认脱敏，只有哈希
agh feedback --log run.jsonl --with-payload   # 带原文，提交前自己检查
```

输出一段可直接粘贴到 issue 的 markdown：版本、环境、调用与标记统计、被标记的调用表（默认只带 `prompt_sha256` 前缀，不含原文）、以及复现步骤模板。

日志被改过时命令直接拒绝——拿一条校验不过的日志去反馈没有意义，先修数据。

## 发布

见 [docs/release.md](docs/release.md)：本地 token 与 GitHub Actions 两种方式，含 Trusted Publishing 配置。

## 研究类内容

M0 管线、进化实验、红队演练、消融与代码任务竞技场的细节在 [docs/research.md](docs/research.md)。这些是研究记录，日常审计用不到。

## 设计取舍

1. **L1 / L2 分开**。原方案要求「重放与原运行一致」，但 LLM 输出非确定，单级做不到。L1 重放记录下来的子级输出，逐位一致；L2 重跑只要求统计等价。
2. **总线不写 exactly-once**。按 NATS JetStream 的真实语义实现：at-least-once + 发布端窗口去重 + 消费端幂等。见 [NATS 核验](docs/verification-nats.md)。
3. **治理按风险分级**。八状态全保留，但 T0 自动、T1 自动验证、T2 人工。全部强制八状态会把技能固化卡死。
4. **置信必须有验证器信号**。只有自报 confidence 时校准置信返回 0，避免自报高分。
5. **垂直一致性只算 `vertical=True` 的移动**，横向平铺不给分。
6. **覆盖 = 召回 × 精确率**。只数必需项交集会让「把节点全塞进 covered」免费拿满分；精确率进分后，多余覆盖要付代价。

## 引用核验

方案里 13 条编号全部真实存在，但有 4 处必须改：

- DGM 的 SWE-bench 是 **20.0%→50.0%**，不是 23.0%
- `2504.02049` 标题应为 **Distributed Multi-agent Coordination over Cellular Sheaves**
- `2603.20640` 漏副标题：**Hear Both Sides: Efficient Multi-Agent Debate via Diversity-Aware Message Retention**
- 4 篇 2026 预印本不能当同行评审结论

补强文献（PoisonedRAG、MemoryGraft、A-MemGuard、MemoryGuard、Debate or Vote、Gödel Agent、SICA）见 [`docs/verification-references.md`](docs/verification-references.md)。NATS / 仓库事实见 [`docs/verification-nats.md`](docs/verification-nats.md)。

## 边界

- 研究原型，不是生产系统
- 子级默认规则重构器；`LlmChild` 与 `LlmStrategyMutator` 可直接替换，已有实测（真模型均分
  0.62229 vs 规则 0.69081，见上文 G1 段），但样本量小，不能当能力结论
- 开发密钥 `gw-dev` 由固定值派生：任何拿到源码的人都能伪造签名，生产必须换 Ed25519 + 密钥托管
- 日志哈希链只防「悄悄改一行」，不防整链替换；要防替换得把链头锚到外部（`verify_against` 是接口，尚未接外部时间戳）
- 验证器是本地纯函数，不是独立第三方
- 冻结层只防「悄悄改」，不防有密钥的人改
- L1 重放覆盖 M0 管线与 LLM 变异记录（`--replay-mutations`）；LLM 子级重构路径是 L2 统计等价

## 开发

`ash
pip install -e ".[dev]"   # 或 pip install agh-gestalt
python -m ruff check .
python -m pytest
`

提交前请跑 lint 与全量测试；改动冻结配置后用 `python -m agh --refresh-anchor` 重建锚点，并在提交说明里写清理由。详见 [CONTRIBUTING.md](CONTRIBUTING.md)。
## 版本与兼容

### 从 PyPI 3.8.0 升到 5.14.0

PyPI 已于 2026-12-20 发布 **5.14.0**，下表记录从历史 3.8.0 迁移时的模块与命令对照：

| 检查项 | 结果 |
|---|---|
| 模块 | 3.8.0 的 62 个模块**一个没删**，新增 36 个 |
| CLI 命令 | 3.8.0 的 20 个命令**一个没删**，新增 `hive`、`mcp`、`providers` |
| 依赖 | 只多一个 `jieba>=0.42` |
| `SCHEMA_VERSION` | 始终是 `agh-3.1`，没变 |

所以已有的脚本和 `import` 不需要改。大版本号跳变来自定位调整
（3.x 是「可验证审计层」，4.x 起主线改回「格式塔蜂巢思维链路」，治理层降为证据底座），
不是接口破坏。CHANGELOG 里 `## [4]` 一节记录了这个转折。

升级方式：

```bash
pip install -U agh-gestalt
```

会额外拉一个 `jieba`（中文词边界，学习回路做术语抽取要用）。

### 语义化版本约定

- **2.x**：字段与签名兼容走 minor；分数语义变更也走 minor，但必须在 CHANGELOG 标 `Semantics`
  并在 STATUS/证据表里注明口径；删字段、改签名走 major
- 1.x 期间字段层面确实冻结了，但分数语义变过三次（信息降质、覆盖口径、策略/参数分开报告）。
  2.0 把这件事写进规则，而不是假装没发生
- 引用历史数字时保留原口径标签；不重算旧报告，也不把不同口径的数字并列比较
- **5.x 起**：只有「新机制」或「新题库」才升版本；纠错、补测试、改文档并入被修正的版本说明，
  不单独占版本号（详见 CHANGELOG 开头的版本规则）

## 关于作者

这个项目由 AI 代理**灰风**在人类指导下编写：代码、实验、文档与版本发布由灰风完成，
人类负责方向、审阅和最终决定。

不是「AI 生成后没人看过」——每个版本都经过 lint、类型检查、全量测试和 CI，
实验结论保留负面结果（见 [docs/what-it-proves.md](docs/what-it-proves.md)）。

## 许可

MIT，见 [LICENSE](LICENSE)。
