# Changelog

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [5.10.0] - 2026-12-03

**项目里第一次「合并优于最强单格」，且在无泄漏交叉验证下成立。**

### Added

- **`GestaltMerge.cell_weight` — 按新异度加权 foreground 预算**。
  权重来自各格输出集合的平均 Jaccard（`agh.hive_select`）：低重合的格子
  在轮转里推进更深，高重合的只贡献头部。

  **默认空**（全 1），等价于旧行为——这条用测试钉死了，
  默认值必须仍是 0.5574，不能悄悄改变历史数字。

### 结果

权重 `{chain: 5, order: 1}`（v3 30 题，chain+order 两格配置）：

| 验证方式 | weighted | chain 单独 | 差 |
|---|---|---|---|
| 全局（有泄漏，仅上界参考） | 0.6639 | 0.6160 | +0.0479 |
| 半半交叉验证 A学→B测 | **0.6611** | 0.6172 | **+0.0439** |
| 半半交叉验证 B学→A测 | **0.6667** | 0.6148 | **+0.0518** |
| 5 折 CV | 0.6389–0.6806 | 0.5909–0.6323 | **5/5 胜**，平均 +0.0479 |

权重在训练折上学、在没见过的测试折上用。**5 折全部获胜。**

### 两个实现坑（都踩过）

1. **权重必须推进游标，不能同深度重复取。** 第一版写成
   `for _ in range(W): item = items[depth]`，结果 weighted 和 equal
   三列数字完全相同——预算在 depth=0 那一轮就填满了，权重没机会生效。
   正确语义是让权重推进每格自己的 **cursor**。

2. **权重必须在题目之间共享，不能每题各算。** 两格配置下 Jaccard 是对称的
   （chain 与 order 互相重合度当然相同），每题各算得到 0.054 vs 0.054，
   权重都是 1，退化成 equal。所以要用一批题学全局权重再应用到新题——
   这也正是交叉验证的必要性所在。

### 为什么它起作用

之前失败的结构原因是：五个弱视角报的是**同一批噪声**（都按字面指标排序取前 N），
合并时各占一个名额等于给同一个错误五倍票权。

按 Jaccard 加权正好打破这一点：重复噪声的格子自动拿到低权重
（closure 0.221 / continuity 0.197 → 权重 1），
chain 最独特（0.074）→ 权重 5。

这不是「按分数加权」（那要用答案），是**按输出新异性加权**——
不需要知道答案，只看各格报出的集合。

### 边界

1. **只在 chain+order 两格配置上验证过**。六格、七格上强加权反而变差
   （六格 0.3525 → 0.2936），原因未查。
2. **权重 5:1 是从这 30 题学的**。交叉验证只证明同一分布的新题上有效，
   不证明跨分布有效。
3. **题库偏向 chain**（链式句都写 `链路依次是 A、B、C`），
   压给 chain 的权重可能部分来自这个偏向。
4. 仍然只是 F1 0.66，不是 AGI。

新增 `docs/gestalt-hive-novelty-budget.md`、`tests/test_hive_novelty_budget.py`（5 条）。

## [5.9.0] - 2026-12-03

**验证 Jaccard 信号不是巧合，并加上「这次选择可不可信」的判断。**

### Added

- **`is_close_call(readings, k)` + `CLOSE_CALL = 0.030`**。两个视角的平均 Jaccard
  差距小于 0.030 时，报告「本次排序不可信，应当多保留几个」。
  这不是「选谁」的问题，是「该不该相信这次选择」的问题。

  依据：k=1 命中全知最优 90%，k=2 只有 74%。差别在于第 2、3 名的
  Jaccard 更接近（order 0.097 vs similarity 0.111，差 0.014）。

  实测在 v3 上 **k=1 本身就是 close call**（chain 0.074 vs order 0.097，
  差 0.023 < 0.030）——「只留一个」这个决策本身是脆弱的。
  这一点必须如实说出来，不能因为 k=1 分数最高就当作稳固结论。

### 稳定性检验

| 检验 | 结果 |
|---|---|
| 留一法第 1 名 | **chain 30/30** |
| 留一法前 2 名 | **chain+order 30/30** |
| 留一法排序完全不变 | 24/30 |
| Bootstrap 第 1 名（1000 次） | chain **90.8%** / order 7.9% / proximity 0.9% / similarity 0.4% |
| Bootstrap 前 2 名 | chain+order **64.6%** / chain+proximity 14.7% / chain+similarity 9.1% |
| k=1 命中全知最优 | **90.0%**（300 次，平均差距 0.0276） |
| k=2 命中全知最优 | **74.0%**（300 次，平均差距 0.0230） |

随机水平是 1/7 ≈ 14.3%，三个检验都远超它。**信号是真的。**

**但要说清留一法的证明力弱**：去掉一题只改变平均 Jaccard 的 1/30，
不足以翻动排序。所以「30/30 不变」只说明排序**对单题不敏感**，
不能说明它对**新题库**有效。真正有说服力的是 bootstrap 和命中率。

### 仍未证明的

1. **跨题库有效性**。全部检验都在同一批 30 题内部重采样，没有第二套题。
2. **题目设计偏好**。v3 的链式句都写成 `链路依次是 A、B、C`，
   对 chain 最友好。换写法后 chain 是否还最独特，未知。
3. **k≥3 仍然失手**。信号只在「挑出最独特的那个」上可靠。

### 附带的诊断发现

`order` 的精度问题已查完，是结构性的（详见
`docs/gestalt-hive-order-precision.md`）：七种判据变体全试过，
没有一种能同时提高精确和召回，最好也只从 F1 0.205 升到 0.228。
根本原因是**关键项落在强制标记句里的只有 36/145 = 24.8%**——
v3 把关键项设计成「跳过会怎样」的后果词，而 order 问的是「谁先于谁」。
判据与标注方式不匹配，不是 bug。order 上限约 0.2。

## [5.8.0] - 2026-12-03

**找到第一个可用的无标签视角筛选信号，并推翻了自己上一轮的结论。**

### Added

- **`agh/hive_select.py` — 按输出重合度筛选视角**。不需要答案，
  只看各格报出的集合，按平均 Jaccard **从小到大**（最不冗余优先）挑格子。

  v3 30 题实测：

  | k | 低重合优先 | 全知最优 | 按声明顺序 |
  |---|---|---|---|
  | 1 | **0.4968** | 0.4968 | 0.0889 |
  | 2 | **0.5574** | 0.5574 | 0.1435 |
  | 3 | 0.4225 | 0.5154 | 0.0449 |

  **k=1 和 k=2 完全命中全知最优。** 而且 k=1 选出的 chain 是 0.4968，
  好于七格合并的 0.3323——机制自己会说「只留一个就够」。

- `tests/test_hive_select.py` — 10 条测试，钉住机制方向。

### 更正

**上一轮我写过「任何以多视角一致为信号的机制都会失败」，这句话是错的。**

错在把两种量混为一谈：

- **共识度**（它报的项被几个其他视角也报出）：实测排序反向，
  closure 1.95 / continuity 1.92 排最前，真实命中率 0.05 / 0.00。
  原因是弱视角报的是**同一批噪声**，所以互相「同意」得最厉害。
- **Jaccard 重合度**（输出集合的交并比）：与 F1 相关 **−0.703**，方向正确。

差别在于：共识度问「有多少人同意你」，重合度问「你有多少是别人没有的」。
在有共享噪声的环境里，前者奖励噪声，后者惩罚噪声。

实测数据（v3 30 题）：

| frame | 单格 F1 | 独占项 | 平均 Jaccard |
|---|---|---|---|
| chain | **0.616** | 53 | **0.074** |
| order | 0.184 | 14 | 0.097 |
| figure-ground | 0.174 | 1 | 0.123 |
| proximity | 0.148 | 12 | 0.118 |
| similarity | 0.069 | 0 | 0.111 |
| closure | 0.032 | 2 | **0.221** |
| continuity | **0.006** | 0 | **0.197** |

`continuity -- closure` 的 Jaccard 是 **0.814**——它们几乎报同一批东西，
得分 0.006 和 0.032。本质上是同一个坏视角装了两次。

### 新发现的缺陷（未修）

- **order 报出 196 项，其中 161 项是噪声，精度只有 0.179**。
  它在正确的位置上取项（关键项确实在标记句里），问题是
  `order_items` 把标记句里的**所有**原子项都报了出来，
  包括「确认」「复核」「退避」这类动作词。这是视角实现的问题，不是题面问题。
  当前 order 单独 F1 = 0.184，比早前某个版本的 0.5298 低——
  那个高值是在题库有频次泄漏时测的，不可比。

### 边界

- Jaccard 只测**新异性**，不测**正确性**。一个格子可以既独特又全错。
- 只在前两位可靠，k≥3 就失手。
- 30 题小样本，无置信区间。

## [5.7.0] - 2026-12-03

**v3 题库扩到 30 题，并修掉它的泄题。这一版没有改算法，全部工作量在题库。**

### Added

- **`agh/cases_v3.py` — v3 题库 30 题**（gx-01..gx-30）。每题含 2–3 类结构
  （chain / order / similarity / closure），每类都有独占关键项。
- **`tests/test_hive_cases_v3.py` — 10 条契约测试**，锁住题库的结构性前提。

### Fixed

- **v3 初版重演了 v1 的泄题**。关键项平均频次 1.73 vs 噪声 1.23，
  145 个关键项里 95 个（65.5%）出现 ≥2 次，于是**纯频次基线 0.5889
  高于三视角合并 0.5151**。这是 v1 的死因（纯频次 0.4757 == greedy）。
  根因是写题时为让抽取器能抽出关键项，把它们塞进并列短语，
  而并列短语在材料里出现不止一次。

  加硬约束「每个关键项恰好出现 1 次、噪声词重复 5 次」后：

  | 指标 | 修前 | 修后 |
  |---|---|---|
  | 关键项频次 ≥2 | 95/145 | **0** |
  | 关键项抽不出 | 23/30 题 | **0/30 题** |
  | 纯频次基线 top4 | 0.5361 | **0.0537** |
  | 纯频次基线 top5 | 0.5889 | **0.0681** |

- **order 的关键项被写在后果句里，order 取不到**。`order_items` 按句号
  切句后，只在**含强制先后标记**的那半句取项；而我把关键项写在了
  「后果是 X」那半句。**证据**：关键项确实落在约束句的 9 道题上，
  order 命中 **11/14 = 0.786**；全部 30 题上只有 **11/145 = 0.076**。
  同一实现、同一视角，差 10 倍。把关键项并进约束句后，
  order 独占关键项从 2 涨到 **14**，chain+order 从 0.3759 涨到 **0.5574**。

### 当前数字（v3，30 题，干净题库）

| 配置 | F1 |
|---|---|
| **chain 单独** | **0.6160** |
| chain+order | 0.5574 |
| sim+chain | 0.4685 |
| sim+chain+order | 0.4225 |
| 六格 | 0.3376 |
| 七格 | 0.3323 |

单格：figure-ground 0.1533 / proximity 0.1412 / similarity 0.0692 /
closure 0.0182 / continuity 0.0061。
独占关键项：chain 53 / order 14 / proximity 12 / closure 2 /
figure-ground 1 / similarity 0 / continuity 0。

### 不成立的部分

- **合并仍然输给最强单格**（chain 0.6160 vs 三格 0.4225）。这是继
  v1 泄题、v2 单结构、层次四版全败之后的**第四次**多视角失败。
- **chain 0.6160 不能当成绩**：v3 的链式句都写成 `链路依次是 A、B、C`，
  这个句法对 chain 最友好，题库本身偏向它。
- 七个格子里五个（proximity/similarity/continuity/closure/figure-ground）
  **本质是同一个运算**——按某个字面指标排序取前 N，只是指标名不同。
  只有 chain（抽路径）和 order（判不可交换）是真的不同。
  所以「七格」不是七个视角，是两种运算加五份噪声。

## [5.6.0] - 2026-12-02

**造出第二个运算不同的视角，并发现「加视角反而掉分」的真正原因**。
前三版一直在调和配方（预算、轮转、权重），这一版换了运算。

### Added

- **`agh/hive_order.py` — 次序视角**。不回答「谁重要」，回答「谁必须先发生」
  （因果不可交换性）。判据是语法标记（必须先/才能/一旦/否则），不是频次。
  这是全项目第一个**运算上真正不同**于「数频次」的视角。
- **`agh/hive_segment.py` — 真分词抽取器**。见下方「不成立的部分」。
- **`gen_v3.py` — v3 题库**。每题同时含 2–3 类结构（chain / order /
  similarity / closure），每类都有**独占**关键项。v2 上 `only_order` 恒为 0，
  因为 v2 只有一条枚举链——这正是 v2 无法验证多视角的原因。
- `tests/test_hive_order_dispatch.py` 三条、`tests/test_hive_segment.py` 六条、
  `tests/test_hive_contamination.py` 口径修正。

### Fixed

- **`MechanicalWorker.read` 里根本没有 `order` 分支**。`mode="order"`
  一路落到 `else` 执行 `_figure_ground`。它不崩溃，只是悄无声息算错：
  order 与 figure-ground 分数完全相同（0.2636）、独占关键项恒为 0。
  两个不同名字的视角给出同一个数，就是没分派。修复后 order 单格
  0.2636 → **0.2939**，独占项 0 → 1。
  这个分支曾加过，但 `git stash push agh/hive_rule.py` 回退动词表实验时
  把它一起带走了——**stash 一个文件会带走该文件上的所有未提交改动**。
- `is_atomic` 加两条判据：以情态词/副词收尾的片段（`前必须`、`备份完成`）
  是半句；首字是名词后缀字（`列由`、`器消费`、`表写进`）是从词中间切的碎片。
  关键项覆盖率 V2 仍 96/96、V1 124/126，无误伤。
- 虚词过滤误伤：`校验和` 的 `和` 是实词，已从虚词表移除。

### Changed

- **v3 题库上的结论（8 题，F1，不作跨题库横比）**：
  chain 单独 0.2822 / order 单独 0.2939 / similarity 单独 0.2917 /
  chain+order 0.3021 / sim+chain 0.3056 / 七格 0.2652。
  首次出现「合并优于任一单格」，但**加视角会掉分**。

### 不成立的部分（明确记录，防止后人重踩）

- **真分词：覆盖率涨了，分数掉了**。规则切词在 v3 上只能抽出 54.3% 的关键项
  （`工作队列由执行器消费` 切不开，动词表没有「由」「消费」）。真分词把三个
  题库的关键项覆盖率拉到 **100%**，但 v3 七格从 0.3068 掉到 **0.1954**。
  原因是 jieba 在领域文本上切分本身就错（`暂存表由去重器处理` →
  `['暂存', '表由去', '重器', '处理']`），拼接只能放大错误。
  **覆盖率与分数是两个独立的量**，优化上游不等于优化下游。
  已做成 `set_extractor` / `reset_extractor` 可切换，**默认仍是规则切词**，
  所有既有数字保持可比。
- **补动词表会打坏 v2**：v2 从 0.5480 掉到 0.5046（召回 0.9792 → 0.906），
  因为噪声段被切得更碎。这是架构耦合，不是调参问题。
- **无标签可信度代理方向是错的**：用「它报的项被几个其他视角也报出」衡量
  可信度，排序完全反转（closure 1.95 / continuity 1.92 排最前，真实命中率
  0.05 / 0.00；similarity 1.65 / chain 1.47 反而低，真实 0.47 / 0.42）。
  因为弱视角的噪声集合高度一致，共识度天然偏高。**任何以「多视角一致」
  为信号的机制在这个题库上都会失败。**
- **预算过紧是真瓶颈**：预算上界 `2*n_cells`，七格时 budget=7，每格轮转
  贡献 1 项就填满——「加视角」等于把固定名额切细。放宽 1.5 倍后
  `sim+chain+order` 0.2646 → **0.3831**（首次三格优于两格）。
  但 8 道题定公式等于过拟合，**默认公式未改**。

## [5.3.1] - 2026-12-02

**合并不再让噪声靠票数赢**。上一版链视角单独 0.9125、六格合并只有 0.3937，
差距全在合并过程。

### 根因

`foreground` 把 `agreed_figure`（过半票）**无条件排在最前**。而多数格子的
实现都是数频次，它们对噪声的判断高度一致——噪声在每格看来都最高频。
实测 v2：`agreed` 共 102 项，**100% 不是关键项**，链视角正确的 24 个发现
被挤出预算。

票数对比是结构性的（gv-03）：噪声 `三次` 3 票、`字体加载` 4 票，
关键项 `预写日志`、`刷盘器` 各 1 票。所以任何按票数分配名额的方案都必然失败
（试过按图票排序，hive6 从 0.3937 掉到 0.2826，已回退）。

这正是架构自己反对的「取共识」——它藏在**排序**里而不是选择里。

### Fixed

- **按格轮转分配名额**：新增 `GestaltMerge.per_cell` 记录每格报了哪些项，
  第一轮每格取第 1 项、第二轮取第 2 项。既不被一个格子吃满，也不让某格
  只贡献一项（链视角平均报对 2–3 项）。hive6 0.3937 → **0.5005**
- **`is_atomic` 方位字判据太宽**：把 `中继进程`、`上游`、`下游`、`路由`、
  `上下文` 全拒了，v2 有 8 个关键项因此丢失。改成方位字只在词首且
  长度 ≤2 时当残渣，另加复合词白名单。关键项覆盖率 V2 **96/96**
- **链路句连接词残渣**（`依次经`、`末端`、`顺序为`）出现在主干上纯粹因为句式，
  一并过滤。链视角 0.7685 → **0.9125**，hive6 0.5005 → **0.5480**

### Added

- `tests/test_hive_merge.py`：五条测试，其中一条用合成用例
  （3 格报同一批噪声 vs 1 格报关键项）直接对着病灶
- `docs/gestalt-hive-merge-dilution.md`：完整追查过程

### Current numbers (v2, 32 cases, F1)

| arm | F1 |
|---|---|
| greedy / sc5 / vote / unanimous | **0.0000** |
| union | 0.1041 |
| hive5 | 0.0863 |
| **hive6** | **0.5480** |
| chain alone | 0.9125 |
| oracle | 1.0000 |

### Notes

- 合并仍从 0.9125 掉到 0.5480，差距全在精度：6 个名额里 2–3 个被噪声占掉。
  这不是合并逻辑的错——噪声段的词本身就是完整名词短语，通过原子性检查，
  频次上压过关键项。要继续提升只能改抽词或接模型
- 613 passed + 1 skipped + 3 xfailed，ruff clean，mypy 72 clean

## [5.3.0] - 2026-12-02

**题库换代 + 链图**。这一版推翻了自己前面三版的主要结论，原因不是代码变差，
而是**题目一直在泄题**。

### 发现：v1 题库失效

v1（gc-01..gc-32）的关键项恰好是材料里出现次数最多的词。于是
「哪个是主线节点」退化成「哪个词出现得多」——而词频排序是最不需要智能的操作。

决定性检验（32 题，F1，前 6 项）：

| 基线 | 分数 |
|---|---|
| 纯频次排序 | **0.4757** |
| 随机（抽取顺序） | **0.4535** |
| greedy | 0.4757 |
| oracle | 1.0000 |

关键项在候选池里的**中位位置是 4**（池子中位 31 个）。随便取前 6 个就命中一半。

这是出题规则的循环：用「重要性」定义答案，又在材料里用「重复次数」编码重要性。
**v5.0 视角消融、v5.1 成本对齐领先、v5.2 的 hive 0.4121 vs sc5 0.3270
以及「视角可学 +0.1038」，全部作废。**

### Added

- `agh/hive_cases.py`：`CASES_V2`，32 道新题。噪声段同一背景词重复 10 次以上，
  链路句里三个关键项**各只出现 1 次**，靠顺序词表达先后
- `agh/hive_chain.py`：链图。从关系词抽有向边、跨句顺接、取最长路径当主干
- `tests/test_hive_cases_v2.py`：词频失效 + 结构有效，四条验收
- `tests/test_hive_learning_v2.py`：学习增益的六条验证
- `tests/test_hive_validity.py`：把 v1 的失效写成 xfail（不是删掉）
- `docs/gestalt-hive-case-invalidity.md`、`docs/gestalt-hive-v2-cases.md`

### v2 上的结果

| 臂 | F1 |
|---|---|
| greedy（读 1 次） | **0.0000** |
| sc5（读 5 次） | **0.0000** |
| vote（过半） | **0.0000** |
| unanimous（全票） | **0.0000** |
| union（不筛） | 0.1041 |
| hive5（格式塔五格） | 0.1020 |
| **hive6（五格 + 链）** | **0.3937** |

**频次、随机、贪婪、重复采样、投票全部归零。**

### 最重要的发现：格式塔五格的能力就是数频次

| 视角 | v1 | v2 |
|---|---|---|
| proximity | 0.200 | 0.000 |
| similarity | 0.167 | 0.013 |
| continuity | 0.264 | 0.000 |
| closure | 0.182 | 0.000 |
| figure-ground | 0.338 | 0.146 |
| **chain（新增）** | — | **0.7685** |

这条推翻了我 v5.0 说过的「赢在多视角+筛，不在格式塔五个名字」。
那时以为它们提供了结构性能力。现在看清了：**它们的实现里没有任何一步在算
「谁先于谁」**，只有计数、邻接、位置。剥掉词频，它们就是空的。

链图是唯一看方向的运算：抽有向边、跨句接口、最长路径当主干。
主干覆盖 47/126 → 88/96。

### 学习首次产生压倒性增益

| 策略 | k=1 选出 | 得分 |
|---|---|---|
| uniform（按声明顺序） | proximity | 0.0000 |
| credit（按分数） | chain | **0.6250** |

留一法 k=1 增益 **+0.6250**，`pick_stability` 0.00。
与 v1 的 +0.1038 不是一个量级——**学习的价值取决于池子里有多少真本事可挑**。
池子里全是数频次的格子时学什么都一样；有一个真会看结构的格子时，
学到它就是决定性的。

代价同样清楚：k 越大学到的东西越被稀释（k=1 0.625 → k=4 0.377），
因为强视角只有一个，多视角合并是负担不是帮助。

### Fixed

- `_verb_compounds` 取动词前 2 字会生成「场打分」「技场打分」这类半词碎片，
  改取 1 字（修饰语绝大多数是单字：硬过滤、冷启动、深拷贝）
- 停用词缺「先/后」，导致「采集器先把指标写进缓冲」抽出 `采集器先`
- **一处死代码**：`_edges_from_sentence` 里残留了 `build_chain_graph` 的尾部，
  引用未定义的 `known`。mypy 抓到的，运行期会直接崩
- `_longest_path` 不能带记忆化：图里有环时会把「在环里提前返回」的结果缓存成答案，
  之后所有起点都拿到同一个短路径（主干覆盖率 12/126 → 6/126）
- 时序词表只收了「然后/接着/最后」，而题目写的是「依次是/随后/依次经过」，
  导致边数归零、主干全废

### Notes

- 608 passed + 1 skipped + 3 xfailed，ruff clean，mypy 72 clean
- hive6 0.3937 距 oracle 1.0 仍远，约三分之二关键项漏掉
- 链视角单独 0.7685 >> 合并后 0.3937：**合并过程在稀释强视角**，这是下一个要解决的问题
- 真模型仍未接；规则格子数字不代表模型收益

## [5.2.0] - 2026-12-02

**视角可学**：系统第一次能从经验里学到该用哪些视角。同时修掉两个真缺陷、
题库扩到 32 道、体检首次通过。

### Added

- `agh/hive_learning.py`：`FrameLearner`（uniform / credit / bandit 三种更新规则）、
  `learn_frames`、`leave_one_out`。学到的是**视角权重**，不是发明新策略——
  刻意限制在已声明的策略池内，否则无法区分「学习有效」与「搜索空间变大」
- `agh/hive_cases.py`：题库 **8 → 32 道**，覆盖存储/网络/并发/构建/数据/配置/
  可观测性/缓存八类
- `tests/test_hive_contamination.py`：污染检查。题库扩展时有两道题被「改简单
  以迎合断言」，本文件验证主结论不依赖它们

### Fixed

- **没争议的少数派被静默丢弃**：只有 `agreed`（过半票）进合并结果，
  而「只被少数视角看见、但从没被任何视角当背景」的项被投掉了。
  这违反架构自己的理由（取冲突不取共识）——关键项常常只有一两个视角看得见。
  实测 gc-04：25 个候选里 11 项属于此类，含关键项 `验签`。
  新增 `GestaltMerge.supported` 字段与 `foreground` 属性
- **前景预算求错**：原 `max(n_cells, 2*agreed, 4)` 在同视角复制时被虚高的
  agreement 撑开，稀释精度、破坏多样性梯度。改为夹上界 `min(..., 2*n_cells)`。
  梯度恢复单调：mix-1x5 0.2212 < mix-2x5 0.2319 < mix-5 0.3989
- **readiness 的 note 自相矛盾**：说「K_eff 不可测、不要引用任何 ρ 数值」，
  但同一份报告给出了 ρ=−0.238、K_eff=5.0、identifiable=True。
  改为「ρ 的绝对值受难度混杂，只能同题库内相对比较」

### Findings

- **成本对齐下蜂巢显著优于重复采样**：32 题，hive 0.4121 vs sc5 0.3270，
  **+0.0851**，CI [+0.0164, +0.1547]，p=0.0082（Holm 校正后不显著，阈值 0.0125）
- **投票两档都远低于 sc5**：过半 0.2302、全票 0.0000
- **视角可学（k=2）**：留一法 +0.1038，稳定性 0.03。
  但成立条件很窄——k=3 是 −0.0192，k=5 恰好为 0；8 题时 k=2 也是负的，
  32 题才转正。正确表述是「受限预算下学习比等权更会挑视角」，
  不是「学习让蜂巢变强」
- **单视角高方差**：figure-ground 均值最高 0.338，但最好一题 0.60、最差 0。
  这正是「不能只挑最强视角」的量化证据
- **`readiness.ready = True`**，题库 32 道过门槛
- **层次四版全败**（见 5.1），本轮未再尝试

### Notes

- 595 passed + 1 skipped，ruff 干净，mypy 71 文件零错误
- **Holm 校正后不显著，不能宣称「蜂巢有效」**
- 真模型未接；规则格子数字不代表模型收益
- 污染检查：排除被调整过的 gc-24/gc-32 后，hive 优势 +0.0779（p=0.017），
  结论不依赖那两道题

## [5.1.0] - 2026-12-02

修掉一个天花板级 bug，并如实记录一次失败的架构尝试。

**一句话**：格子之前根本**抽不出项**。修好「看不见」之后，第一次拿到
成本对齐下蜂巢领先的证据（+0.0459，不显著）；同时证明层次在字面格子上做不出来。

前几版所有关于「蜂巢 vs 单体」的数字都建立在这个 bug 上，全部作废重测。

### Fixed

- **`extract_items` 贪婪匹配中文**：`[\u4e00-\u9fff]{2,}` 把整句当成一个「项」，
  关键项抽不出来（gc-07 命中 **0/4**）。改为按标点/功能词/动词切分，
  并在并列段内补动词、修饰语+动词复合词（硬过滤）、去量词前缀。
  关键项命中 **12/30 → 30/30**
- **中文块跨过标识符**：抽出 `prev_hash` 的残片 `ash`。先挖掉标识符再切中文
- **`read_plain` 是确定性的**：读 N 次等于抄 N 遍，N 倍成本等于 1 倍，
  成本对齐形同虚设（正是反证文献攻击的那点）。加 `seed` 在**频次并列段内**打乱
- **评分口径**：`0.75*recall + 0.25*precision` 下「全报」能拿 0.698，
  测的是「报得多不多」而非「看得准不准」。改为 F1。plain 从 0.698 降到 0.3778

### Added

- `agh/hive_layers.py`：层次（下层读法压成形状文本，上层读形状）——**负面证据**
- `agh/hive_structure.py`：`StructuralWorker`，上层做建图而非筛选——**负面证据**
- `docs/gestalt-hive-extraction-fix.md`：根因、连锁效果、层次四次失败全记录
- `read_plain(seed=)` 采样扰动；`_verb_compounds`、`_nominal` 等抽词辅助

### Findings

- **ρ 从「不可识别」变成可识别**：`rho_mean=-0.249`、`k_eff=5.0`。
  第一次拿到「五个视角互相独立」的证据，而它是修抽词带来的，不是新架构
- **成本对齐后蜂巢首次领先**：hive 0.3447 vs sc5 0.2988，
  **+0.0459**，CI [−0.0706, +0.1524]，p=0.2018（不显著）
- **投票两档都低于 sc5**：过半 0.2163、全票 0.0000
- **消融结论不变**：换整套视角 0.3592 vs 0.3447（不掉分），
  同视角复制崩到 0.1789
- **层次四次全败**：上层用同一字面匹配器读压缩文本 0.4469；
  上层自由新增 0.2833；上层只剪枝 0.3886；互补合并 0.2833。
  单层为 0.5276（旧口径）。根因：字面匹配器层间没有新能力，
  换输入格式不产生新运算

### Notes

- 579 passed + 1 skipped，ruff 干净，mypy 70 文件零错误
- `readiness.ready` 仍为 False，阻塞项：题库 8 道 < 30
- 层次模块保留但**默认不启用**，不进任何对外数字
- **0.0459 不显著，不能宣称「蜂巢有效」**

## [5.0.0] - 2026-12-02

视角消融 + 两条硬前提检查。结论不好看，但必须写下来：
**蜂巢赢在「多视角 + 筛」，不赢在「格式塔这五个名字」**；而且这个结论的两条前提
（视角独立、题库有区分度）目前都没兑现。

### Added

- `agh/hive_ablation.py`：视角消融。四类变体——换整套视角（非格式塔）、
  同视角复制、只换名字、只打乱策略；另有多样性梯度（1/2/5 种策略）
- `agh/hive_rigor.py`：调研驱动的两条检查——视角误差相关 ρ 与有效视角数 K_eff、
  matched-compute 阶梯、`readiness_check()` 体检
- `agh/hive_experiment.py`：新增 `vote_arm`（多数投票）与 `unanimous_arm`（全票）基线
- `Frame.mode`：把「计算策略」与「人类可读的原则名」拆开，否则换视角消融无法成立
- 五种非格式塔策略：sentence / first-mention / rarest / longest / quote
- `docs/gestalt-hive-ablation.md`：消融全文；`docs/gestalt-multiview-litreview.md`：文献调研
- 24 项新测试（消融 9 + rigor 15）

### Findings

- **换掉整套视角不掉分**：abstraction 0.5458 vs gestalt 0.5292，−0.0166，p=0.62
- **名字完全没用**：gestalt 与换名版逐位相同（规则格子只认 mode，不读提示文本）
- **多样性是真变量**：五视角 0.5292 vs 同视角复制 0.3897，+0.1395，p<0.0001
- **多样性是连续的**：5 种 0.5292 > 2 种共五份 0.4188 > 1 种 0.3897
- **多数投票是错的聚合器**：过半 0.2156、全票 0.0547，均低于只读一次 0.4818。
  这解释旧实验：v3.x 不只输在分片，也输在投票式合并
- **ρ 无法估计**：机械格子全错，错误向量为常量，相关系数无定义

### Fixed

- `_phi` 对常量向量曾返回 0，伪造出「ρ=0、K_eff=5、视角完全独立」的假结论。
  现在返回 `None`，并把「无法估计」列为阻塞项
- `k_effective(1, ρ)` 除零

### Findings（同日追加：ρ 的两次修正）

- **第一次**：二元判错把「无定义」报成 0，伪造出「ρ=0、视角完全独立」。改为返回 `None`
- **第二次**：改对分数向量做 Pearson 后 ρ=0.50、K_eff=1.66，看似「换皮 SC」。
  但这个数几乎全来自**题目难度**（gc-04..gc-07 上所有视角都近零分）。
  扣掉每题难度均值后 ρ=−0.21、K_eff=5.00
- 同一量在 1.66 与 5.00 间摆动 → `identifiable = False`，同时报 `rho_mean` 与 `rho_raw`。
  **换个合理建模就翻符号的数，不是证据，是自由参数**
- `k_effective` 上界夹到 K：负相关时公式会给出 K_eff=30 对 K=5 的荒谬值
- **最强格子对照**：`homogeneous` 原用 proximity（较弱），换成 similarity（最强）复制五份，
  异质差距不缩反扩（+0.1719 vs +0.1395，p=0.032），排除「挑弱对照」的混淆

### Findings（第三次修正：仪器不可用，ρ 路线终结）

- 新增 `agh/hive_calibration.py`：往合成数据注入**已知** ρ，检验估计量能否估回
- **结果：不能。** 即便 40 题、120 次重复，注入 ρ=0 被估成 +0.599；
  偏差随注入值单调收缩（0.599→0.119），是「被共同因子主导」的典型形状
- 原因是结构性的：题目难度对所有视角同方向影响，本身就是共同成分，
  无从与「视角同错」区分——除非难度标签来自数据之外
- 纠正一条我走过的错路：用「跨视角均值」当难度代理去扣除，会让残差满足
  `sum_f resid[f]=0`，相关被钉死在 `−1/(k−1)`（k=5 恒为 −0.25）。
  那不是去混杂，是删信号。测试 `test_centering_on_cross_frame_mean_pins_rho` 守着
- **结论：ρ 路线到此为止。** 不是样本不够，是路走不通。K_eff 不可测，
  本项目任何 ρ 数值都不应再被引用
- 副作用：`sample_size_curve` 给出「这类估计量需要多少题」，但既然仪器不过关，题数已无意义

### Changed（代码优化，无语义变化）

- 删除 `hive_rigor.py` 里残留的 `vote_arm` 副本：内含一段从未执行的 `_Vote` 类，
  靠 `type: ignore[call-arg]` 掩盖了 `vote_only` 参数不存在。改用
  `hive_experiment.vote_arm` 唯一实现
- 删除同义消融臂 `heterogeneous`：它就是 `gestalt`（五个不同视角），
  重复出现会让同一组数字算两次、在多重比较里被重复计入。
  `verdicts` 的「多样性」判定随之改指向 `gestalt vs homogeneous`
  （不改会永远返回「无数据」）
- `run_frame_ablation` 加视角集指纹缓存：相同视角集只跑一次。
  实测 6 臂只 5 个不同签名，耗时 0.13s → 0.081s，且同名臂结果逐位相等
- `_pearson` 提为公开 `pearson`：`hive_calibration` 原本跨模块私有导入
- `instrument_report` 在仪器不可用时**不再跑样本量曲线**：那会算出一个
  误导性的「约 8 题就够」，而那个数字只对正确的量有意义。此时 `sample_size = None`
- CLI `--compare` 的臂顺序改为显式构造：原来统一 `insert(1, ...)` 会让顺序反转，
  报告排列看起来像随机

### Notes

- 579 passed + 1 skipped；ruff 干净；mypy 68 文件零错误
- `readiness.ready = False`，阻塞项：题库 8 道（门槛 30）、ρ 不可识别
- 附注：ρ 仪器不可用，加题修不好
- **在这些兑现前，本项目任何「蜂巢有效」的说法都不成立**
- 未做：接真模型、扩题库（本机无 API key、无本地模型服务）

## [4.0.0] - 2026-12-02

项目拉回 AGI 架构：主线从「可验证审计层」改回**格式塔蜂巢思维链路**，治理层降为证据底座。
这不是措辞调整——新增了一条可跑的链路、一套对照实验、一批新数字和新负面结果。

### Added

- `agh/hive.py`：视角定义（五条格式塔原则）、读法、`merge_readings` 合并规则
  （冲突 + 共缺口 + 多义判定）、链条 `run_hive_chain`、`hive_reducer`（L1 逐位重放）
- `agh/hive_llm.py`：`LlmHiveWorker`，接任意 `complete(prompt) -> str`，
  负责拼提示 / 抽 JSON / 校验形状；解析失败抛 `ReadingError`，不带走整条链
- `agh/hive_rule.py`：`MechanicalWorker`，零 token 的字面格子，用来分离「机制」与「模型能力」
- `agh/hive_cases.py`：8 道读法题 + 人工标注（key_items / open_gaps）
- `agh/hive_experiment.py`：四类实验臂（单体单视角 / 无视角 / 纯并集 / 蜂巢），
  配对 bootstrap + Holm 校正
- `agh hive` 子命令：`--case` 看单题链路，`--compare --union --per-frame` 跑对照
- `tests/test_hive.py`：44 项（合并规则、终止判定、失败隔离、日志重放、判分、四臂对照）
- `docs/gestalt-hive.md`：架构文档，含三个前提、数字、未测项、边界

### Findings

- **格式塔合并优于纯并集**：0.5292 vs 0.4957，+0.0335，CI [0.0109, 0.0642]，p<0.0001（8 题，规则格子）
- **蜂巢未显著胜过无视角单读**：+0.0474，CI [-0.0131, 0.1167]，p=0.0795——8 道题不够，不能当结论
- **单个视角全部低于「什么都不做」**：五个视角单独用都低于频次读法（0.13–0.32 vs 0.4818），
  说明格式塔读法必须多视角一起看再筛，不是「选一个对的视角」
- 这解释了旧结论：v3.x 的「分片 + 并集」失败是因为并集把误报全收了，合并规则的价值在**压误报**

### Changed

- README / README.en / docs/index.md 主线改为蜂巢链路，治理层改称证据底座
- `docs/what-it-proves.md`：新增「格式塔合并规则优于纯并集」一节；
  旧蜂巢负面结果加注说明它测的是分片+并集，不构成对换视角的否定；负面清单 8 条 → 10 条
- 版本 3.8.0 → 4.0.0（主线换向，按 SemVer 算大版本）

### Notes

- 528 passed + 1 skipped；ruff 干净；mypy 65 文件零错误
- 真模型上的收益**未测**：`LlmHiveWorker` 代码与测试已就绪，但没有跑过真模型
- 下一优先级：题库扩到 40 道、接真模型跑同一套题、视角消融、轮数消融（详见 `docs/gestalt-hive.md`）

## [3.8.0] - 2026-11-27

AGI 线阶段 1 跑完：真实仓库 10 道题、真模型基线 9/10，但发现三条泄漏，数字只能当上界。

### Added

- `scripts/bench_scan.py`：从真实仓库历史里筛可判别的 bugfix 任务
  （父提交代码 + 修复提交的测试 → 失败；应用修复 → 通过）
- `scripts/bench_eval.py`：评估候选补丁（父提交代码 + 修复后的测试 + 候选改动 → 跑测试）
- `docs/agi-track.md` 补「阶段 1 实测结果」和「隔离要求」

### Findings

- 任务构造方法成立：click 上扫 400 个提交 → 19 个候选 → **12 个可用（63%）**
- 基线 **9/10 通过（90%）**，但这是上界：三条泄漏候选都实际用到了
  - git 历史（已修：单提交快照仓库）
  - 评估副本（已修：移到 TEMP，候选结束后才生成）
  - 已安装的 click 8.5.0（**未修**：subagent 有全盘读权限）
- 即使打满折扣，90% 也说明这批任务区分度不够——和题库上的结论一致，
  但这次是真实多文件改动，负面结果更硬

### Notes

- 详细报告在 `runs/agi-bench/BASELINE.md`（本地，未入库）
- 484 passed + 1 skipped（本次只加脚本和文档，测试数不变）

## [3.7.1] - 2026-11-27

仓库级任务判定补上环境支持，并在真实仓库上验证了可判别性。

### Added

- `RepoTask` 新增 `setup`（跑测试前的准备命令）和 `env`（额外环境变量）
  - src 布局的仓库需要 `PYTHONPATH=src`，否则 `ModuleNotFoundError` 会让所有候选
    看起来都「失败」，其实是环境坏了
  - 测试依赖（如 `freezegun`）用 `setup` 装

### Verified

在 `itsdangerous`（665 个提交）上验证任务构造：

- **错误构造**：只 checkout 父提交 → 代码和测试一起回退，测试永远绿，无区分度
- **正确构造**：父提交代码 + 修复提交的测试文件覆盖 → 应失败；再应用源码修复 → 应通过
- 结果：7 个候选里 **2 个可用**（`access sha1 lazily`、`catch OSError on Windows`），
  产出率 29%

结论写进 `docs/agi-track.md`：候选筛选不能只看「碰了 src 和 tests」，
要按提交信息或新增断言进一步过滤；要 10 道题需先扫 ~35 个候选。

### Notes

- 2 条新测试：env 传进子进程、setup 失败有明确原因
- 484 passed + 1 skipped

## [3.7.0] - 2026-11-27

**AGI 线开工：仓库级任务判定**。题库存量任务被证实测不出差异（真模型全对），
换成「真实仓库 + 真实 bug + 隐藏测试判定」。

### Added

- 新模块 `agh/repotask.py`
  - `RepoTask`：仓库 / issue / 隐藏测试命令 / 超时
  - `run_task()`：复制到临时目录 → 切 base_ref → 应用补丁 → 跑隐藏测试 → 清理
  - `apply_patch()`：`git apply` 封装，补丁贴不上和改错了分开记
  - 候选只看得到 `issue`，看不到 `hidden_tests`
- 新文档 `docs/agi-track.md`：为什么必须换任务族、新任务族的六条要求、
  任务从哪来（真实仓库的历史提交）、四个阶段判据

### Design

- 判定在临时目录副本里跑，原仓库不动（有测试断言）
- 子进程超时即失败，不挂住
- 补丁应用失败（`applied=False`）和测试不通过（`applied=True, passed=False`）
  分开记——前者是格式问题，后者是能力问题

### 下一步

拿真实仓库跑基线：10 道题，看真模型通过率是否落在 10%–70%。
落在区间外（全对或全错）都要换任务。

### Notes

- 8 条新测试：基线应失败、正确补丁通过、错误补丁不通过、补丁贴不上、
  原仓库不被改动、超时、空补丁、结果序列化
- 482 passed + 1 skipped

## [3.6.0] - 2026-11-27

**导入保留原始时间戳** —— 之前导入的日志时间全被改写成导入时刻，timeline 和按小时统计等于废掉。

### Added

- `DEFAULT_MAP` 新增 `ts`，`agh import` 会读源数据的 `ts` 字段并保留原始发生时间
- `_parse_ts()` 兼容毫秒整数、秒整数、数字字符串、ISO 8601 字符串；
  解析不了返回 `None`（不猜），退回写入时刻
- `AuditSession.call(ts=...)` 和 `EventLog.append(ts=...)` 支持显式时间
- 报告新增「时间」列（本地时区格式化），CSV 导出也带 `time`

### Why

真实数据验证时发现：7 个 DSH 会话、96.1 小时的真实跨度，导入后时间范围变成
`10:02:03 → 10:02:05`（2 秒），`audit-timeline` 和 `audit-stats --by hour` 完全失效。
修完后同一份数据时间跨度恢复为 2026-11-23 → 11-27，按小时分布正常。

### Notes

- 4 条新测试：时间戳保留、`_parse_ts` 各种输入、无 ts 时用当前时间、报告带 ts
- 474 passed + 1 skipped

## [3.5.0] - 2026-11-27

报告加了自动异常检查——「标记问题」原来只在人手动 `session.flag()` 时才有，真实日志里永远是 0。

### Added

- 新模块 `agh/anomaly.py`：纯统计规则，不发网络请求、不调模型、成本为零
  - `token_spike`：单次 tokens 超过同模型 P95 的 3 倍（样本 < 20 不判）
  - `duplicate_prompt`：同一输入出现 ≥ 20 次且产生 ≥ 5 种不同输出（像卡在重试里）
  - `empty_response`：输出哈希等于空串的哈希
  - `zero_tokens`：有输出但 tokens 记成 0
- 报告新增「自动发现」卡片和「自动检查」区块；命中的调用行上有橙色标签
- `summary.anomalies` 给出条数，CSV 导出新增 `category` 和 `anomalies` 列
- 阈值可配：`Thresholds(min_samples, spike_factor, duplicate_min, duplicate_outputs)`
- `agh ui --no-anomaly` 可关闭

### Design

- 自动结论**不写进日志**，只在报告里算——避免把机器判断和人工标记混在一条哈希链里
- 组级命中（重复输入）只报一条、只标代表调用，否则一轮对话几十步会全部染红
  （第一版没这么做，真实数据上是 3441/3829 = 90% 命中，等于没标）

### Notes

- 10 条新测试：样本不足不报、突增触发、重复只报一条、稳定输出不算、空响应、
  tokens 为 0、报告集成、开关、英文文案
- 470 passed + 1 skipped

## [3.4.1] - 2026-11-27

报告里的输入/输出哈希不再截断，显示完整 64 位。

### Changed

- 「输入哈希 / 输出哈希」两列原来只显示前 16 位加省略号，需要完整哈希时只能导 CSV。
  现在直接显示完整值（等宽字体、自动换行、可整段选中复制）

### Notes

- 1 条新测试：报告里必须出现完整 64 位哈希、不得出现「前 16 位 + …」
- 460 passed + 1 skipped

## [3.4.0] - 2026-11-27

报告加「类别」维度、页内说明书；修中文表头残留的英文 `call_id` 和模型卡片溢出。

### Added

- **调用分类**：`AuditSession.call(category=...)` 新增 `category` 字段，
  `agh import` 通过 `--map category=<字段>` 从源数据读。
  报告新增「类别」列 + 筛选下拉，`summary.categories` 给出分布。
  字段是可选的，旧日志读出来是空串，向下兼容
- **页内说明书**：报告顶部可折叠的「使用说明」，讲清徽章含义、每个卡片和列是什么、
  怎么自己验一遍、以及这个报告**不能**告诉你什么（成本/性能/整链替换）
- 英文报告同步这两项

### Fixed

- 中文版表头残留英文 `call_id` → 改为「调用 ID」（英文版仍是 `call_id`）
- 模型名较长时在卡片里折成多行、溢出被裁 → 长文本值改用小字号并允许断词

### Notes

- 4 条新测试：表头本地化、说明书存在且无游离标签、category 从 call 到报告、
  category 经 import 保留
- 459 passed + 1 skipped

## [3.3.9] - 2026-11-27

`agh ui --lang en` 生成英文报告；表头改成更准确的「输入哈希 / 输出哈希」。

### Added

- `agh ui --lang {zh,en}`，默认 `zh`。英文报告把标题、徽章、按钮、表头、
  状态、提示全部换成英文，数据部分（模型名、哈希、数字）不变
- 文案走 `ui._LABELS` 字典 + `@@L:key@@` 占位符，加语言只需补一组键

### Changed

- 中文表头「输入 / 输出」改为「输入哈希 / 输出哈希」——
  单元格里显示的本来就是 `prompt_sha256` / `response_sha256` 前缀，原文在「看原文」里。
  原名容易让人以为能看到内容

### Notes

- 5 条新测试：默认中文、英文文案、无残留占位符、CLI 传 --lang
- 455 passed + 1 skipped

## [3.3.8] - 2026-11-27

**`agh ui` 生成的 HTML 报告一直是白页**（自 v3.1.0 起），只显示标题和筛选控件，数据一条都不渲染。

### Fixed

- 根因：`ui._TEMPLATE` 是普通 Python 字符串，模板里 JS 的 `lines.join("\n")`
  和 `"\ufeff"` 被 Python 当成转义序列，`\n` 变成**真实换行**塞进 JS 双引号字符串，
  导致 `Uncaught SyntaxError: Invalid or unexpected token`，整段脚本不执行。
  改为 raw string（`r"""`），转义原样保留
- CSV 下载按钮是 v3.1.0 加进来的，所以这个白页问题从 v3.1.0 一直存在到 v3.3.7
- 之前所有 UI 测试只做字符串断言（`"verified": true` 在不在 HTML 里），
  从没真正渲染过页面，所以一直全绿

### Notes

- 新增回归测试 `test_report_js_strings_keep_escapes`：断言 `join("\n")` 保留字面反斜杠、
  真换行不出现在字符串里、BOM 是转义序列。已验证它能在旧模板下失败
- 用真实数据发现：3693 次 DSH 会话调用导入后生成的报告，修复前截图空白，修复后正常
- 451 passed + 1 skipped

## [3.3.7] - 2026-11-27

日志字段类型不对时报得清；两个写入者共用一个日志文件不再静默写坏链。

### Fixed

- **字段类型错误报出自相矛盾的话**：`seq` 写成字符串 `"1"` 时，`verify` 比较 `"1" != 1`
  会报「序号断裂: 期望 1，得到 1」。现在在解析阶段就校验字段类型，报
  「seq 必须是整数，得到 str（'1'）」。`payload` 不是对象、缺字段、整行不是 JSON 对象
  同样给出具体字段名
- **并发写入静默损坏日志**：两个 `AuditSession` 同时持有同一个文件时，各自按内存里的
  seq 递增，会写出重复序号（`[1, 2, 2, 3, 3, 4]`）把链弄断，而且当场不报错。
  新增 `LogConflict`（继承 `LogTampered`）：追加前比对文件大小，发现被别的写入者
  动过就报错，并指路「各写各的文件」或 `SqliteEventLog`

### Notes

- 5 条新测试：字段类型、payload 非对象、缺字段、并发写入被拒、先后使用不误伤
- 450 passed + 1 skipped

## [3.3.6] - 2026-11-27

`--log` 指错文件时给一句人话，不再甩 Python 堆栈；带 BOM 的日志不再被误判成损坏。

### Fixed

- **非 UTF-8 文件直接崩**：所有 audit 命令读日志时用死 UTF-8，
  用户把别的工具的输出（GBK）或二进制文件传给 `--log`，会抛 `UnicodeDecodeError` 并甩出堆栈。
  新增 `LogUnreadable`（继承 `LogTampered`，既有调用点行为不变），提示
  「不是 UTF-8 编码，不像是 AGH 日志」，并指路 `agh import --from-jsonl`
- **带 BOM 的日志被误判为损坏**：记事本另存为会给日志加 BOM，原来报
  「日志格式损坏（第 1 条）」，但 BOM 是编码标记不是内容、不影响哈希链。
  改为 `utf-8-sig` 读取，链照常校验通过
- CLI 区分两种失败：读不动 → 「无法读取日志：…」，链不对 → 「日志校验失败：…」

### Notes

- 3 条新测试：GBK 日志报 `LogUnreadable`、BOM 日志链仍校验通过、CLI 干净退出
- 445 passed + 1 skipped

## [3.3.5] - 2026-11-27

`agh import` 能读真实世界里的日志文件了：GBK 编码不再崩，UTF-8 BOM 不再静默丢数据。

### Fixed

- **GBK 源文件直接崩**：`agh import` 用 `read_text(encoding="utf-8")` 读源日志，
  Windows 工具导出的 GBK 文件会抛 `UnicodeDecodeError` 并甩出 Python 堆栈。
  现在先试 `utf-8-sig`，失败再试 GBK，都不行给一句可操作的提示
- **UTF-8 BOM 静默导入 0 条**：记事本另存为会加 BOM，第一行 JSON 解析失败，
  报「imported 0, skipped 1」——用户不知道发生了什么。`utf-8-sig` 一并解决
- **CLI 层不再甩堆栈**：源文件编码不对、`--map` 写错、格式冲突，现在都输出
  `导入失败：<原因>` 并返回退出码 2，而不是 traceback

### Notes

- 5 条新测试：GBK 导入、BOM 导入、不可解码源报 ValueError、CLI 干净退出（编码 / 坏 --map）
- 442 passed + 1 skipped

## [3.3.4] - 2026-11-26

`agh report` 遇到读不懂的结果文件不再整张表崩；`agh audit-diff` 不再把「换了模型」报成零差异。

### Fixed

- `agh report` 碰到非 UTF-8 的结果文件（别的工具按 GBK 写的）会抛 `UnicodeDecodeError` 整个崩掉，
  尽管文档写的是「缺哪个文件就跳过哪个」。现在坏编码、坏 JSON、读不动一律跳过该文件
- 结果文件是合法 JSON 但不是对象（如数组）时，`collect` 抛 `AttributeError`；现在跳过
- 字段类型不对（`scores` 是列表、`rows` 是字符串）时降级取默认值，不再崩
- `agh audit-diff` 把「同样的 prompt 换了模型」报成 `common: 1`、零差异 ——
  因为 `call_id` 只由 prompt/response 内容 + 序号生成，不含模型名。
  现在会对 id 相同但 model/tokens/输入输出哈希不同的记录给出明确提示
  （如 `call-xxx-0 的模型不同：deepseek-chat → gpt-4o`）

### Notes

- 7 条新测试：非 UTF-8 跳过、非对象 JSON 跳过、字段类型容错、换模型检测、
  同内容不误报、token 变化识别
- 437 passed + 1 skipped

## [3.3.3] - 2026-11-26

HTML 审计报告的校验状态之前是错的：好日志报红，坏日志直接崩。

### Fixed

- `agh ui` / `agh quickstart` 生成的报告，无论日志是否完好都显示「哈希链校验未通过」——
  `build_report` 从未写入 `verified` 字段，模板里 `DATA.verified` 恒为 `undefined`
- 被篡改的日志会让 `agh ui` 直接抛 `LogTampered` 崩掉，报告根本出不来。
  现在照常生成，顶栏标红并附上具体失败位置（如「内容被改动于 seq=2」）
- 日志存在无法解析的行时，逐条捡回能读的部分再渲染，不再整份作废

### Notes

- 3 条测试：好日志 verified=true、篡改日志 false 且保留调用、坏行跳过
- 431 passed + 1 skipped

## [3.3.2] - 2026-11-26

`agh import` 失败时不再毁掉已有日志。

### Fixed

- 导入 0 条记录时，原目标日志会被先删掉再写一个空日志——导入失败反而造成数据丢失。
  现在先解析全部行，确认有记录才落盘；0 条时原日志原样保留，CLI 仍返回 2
- 落盘改为「写临时文件 → 原子替换」：中途失败不会留下半份日志
- `--map` 与自动检测出的非 generic 格式冲突时直接报错，不再静默忽略字段映射

### Notes

- 5 条测试：失败保留原日志（库 + CLI）、无临时文件残留、--map 冲突报错
- 429 passed + 1 skipped

## [3.3.1] - 2026-11-26

修 v3.3.0 的回归：`import_jsonl` 写死了 generic，OpenAI 格式仍被跳过。

### Fixed

- `import_jsonl()` 内部从 `fmt="generic"` 改为 `fmt="auto"`。
  之前它绕过了格式检测，所以 v3.3.0 加的 openai 支持对旧 API 不生效

### Notes

- v3.3.0 的测试用的是 `import_jsonl`，暴露了这个不一致：CLI 走 `import_any`（会检测），
  库函数走 `import_jsonl`（不检测）。现在两者行为一致
- 这个 bug 在 v3.3.0 的 CI 里就红了，但提交已经推上去——v3.3.1 是修正版

## [3.3.0] - 2026-11-26

`agh import` 支持 OpenAI chat completion 格式。

### Added

- 自动检测 `choices[0].message.content` 结构，识别为 `openai` 格式
- 从 `messages` 里取 user 内容作为 prompt，从 `usage.total_tokens` 取 token 数
- `--format openai` 可显式指定
- 1 条测试

### Notes

- 之前这类日志会被当成 `generic`，因为字段名是 `choices` 不是 `prompt`/`response`，
  结果一条都导不进来（v3.1.1 起会报错而不是静默成功）
- 现在三种常见格式都覆盖：Langfuse、LangSmith、OpenAI

## [3.2.0] - 2026-11-26

`agh audit-stats --by day`：按天聚合。

### Added

- `compute_stats(..., granularity="hour"|"day")`，CLI 加 `--by {hour,day}`
- 渲染时自动用「按天」/「按小时」标题
- 2 条测试：按天聚合的键长度、非法粒度报错

### Notes

- 之前只有按小时，跨天看趋势要自己数。审计日志通常按天看更有意义
- 默认仍是 hour，不改变现有输出

## [3.1.1] - 2026-11-26

`agh import` 一条都没导进来时返回失败，不再静默成功。

### Fixed

- `imported == 0` 时打印原因（跳过多少条、怎么用 `--map`）并返回 2
- 之前会输出 `{"imported": 0, "skipped": 2}` 然后 exit 0——用户以为文件转好了，
  实际是空的

### Added

- 4 条路径边界测试：含中文、空格、Unicode 的目录名（quickstart / verify / ui / export / import）

### Notes

- 这类「空结果当成功」和之前修过的「不存在的日志返回 ok」是同一类问题：
  工具说成功，但什么都没做

## [3.1.0] - 2026-11-26

报告页加「下载 CSV」按钮。

### Added

- `agh ui` 生成的 HTML 里加一个下载按钮：从页面内嵌数据直接生成 CSV，
  不请求后端、不联网
- CSV 字段与 `agh audit-export` 一致（call_id / 模型 / tokens / 两个哈希 /
  是否标记 / 原因 / 备注），带 BOM 以便 Excel 正确识别中文

### Notes

- 之前的路径是「命令行导出 CSV」和「浏览器看报告」二选一，现在看完可以直接下载
- 数据本来就在页面里，所以纯前端实现，不需要服务器

## [3.0.1] - 2026-11-26

`agh quickstart` 顺手把可视化报告也生成出来。

### Changed

- quickstart 第 8 步生成 `report.html`，收尾提示里给出「用浏览器打开」的路径
- `QuickstartReport.report_path` 新字段

### 为什么算 patch

用户跑完 `agh quickstart` 之后最自然的下一步是「看看报告长什么样」，
之前得再敲一次 `agh ui --from-run`。现在少一步。

## [3.0.0] - 2026-11-26

**定位变更**：从「多智能体进化框架」改为「可验证审计层」。

API 完全兼容，升级不会破坏任何现有调用。这是语义版本里的「承诺变更」，不是「接口破坏」。

### Changed

- 对外定位：README 第一屏、PyPI 描述、`--help` 的 epilog 都按「审计」写，
  进化实验退到 `docs/research.md`
- 主推入口从「跑 M0 管线看进化」改为「三行接入记录 → 校验 → 重放 → 报告」

### 为什么是 major

SemVer 的 major 通常指「不兼容的 API 变更」，但还有一种更根本的：**对外承诺变了**。

2.x 承诺的是「能自我进化的多智能体框架」。经过 `docs/what-it-proves.md` 里的自我审计，
这个承诺没被证明——四个机制（LP、分级目标、plan、策略空间扩大）在真模型上都没有可测收益。
真正被证明的是治理有效性（伪造 80/80 vs 0/80、超预算 10/10 vs 0/10、篡改 20/20 vs 0/20）。

3.0 承诺的是「可验证审计层」。这是同一个代码库的诚实描述。

### 兼容性

| 接口 | 状态 |
|---|---|
| `AuditSession` / `AuditSession.call/flag/verify/replay` | 不变 |
| `ProvenanceGateway` / `EnvelopeVerifier` | 不变 |
| `WriteGate` / `Ledger` / `EventLog` | 不变 |
| `ExecutionVerifier` / `CodeTask` | 不变 |
| CLI 全部 14 个子命令 | 不变 |
| 配置格式（`config/frozen/`） | 不变 |

### 保留但降级

- M0 管线、进化、任务族、消融、红队：代码全部保留，文档移到 `docs/research.md`，
  不再出现在 README 主叙事里
- 它们仍是可运行的，只是不再声称「能让系统变强」

### Notes

- 已发布的 2.x tag 不回退、不改写
- 版本规则见 `CONTRIBUTING.md`：major = 对外承诺变更 / 接口破坏；minor = 新能力；
  patch = 修 bug；纯文档与 CI 不发版

## [2.29.3] - 2026-11-26

STATUS 的「下一步」全部过时，重写。

### Changed

- 原来 6 条待办全部已经做完或已排除：回写路径、GitTagStore 发布、更强变异器、
  PyPI 命名、NATS 集成、大模型横向对比
- 新待办 5 条：PyPI 同步、文档站部署、任务抽象、真实用户、NATS 本地联调

### Notes

- 待办清单过期比没有更糟：它会让人去做已经做完的事
- 新清单里前两条是「用户要做的配置」，后两条是「项目要解决的未知」

## [2.29.2] - 2026-11-26

`docs/security.md`：威胁模型、依赖清单、复查方法。

### Added

- 明确「防什么」与「不防什么」：防伪造/篡改/超预算/URL 诱导；不防恶意代码执行、
  有 push 权限的人、密钥泄露、拒绝服务
- 运行时依赖清单（只有四个包）
- 复查命令：bandit 静态扫描、pip-audit 依赖漏洞、安全测试子集

### Measured

- bandit：High 0 / Medium 0
- pip-audit 在开发环境报 `soupsieve` CVE——来自 `beautifulsoup4`（文档工具的间接依赖），
  不在 AGH 运行时依赖里，不影响用户

### Notes

- 把「不防什么」写清楚比只列「防什么」更重要：执行验证器不隔离网络和文件权限，
  评估不可信输出必须放进容器

## [2.29.1] - 2026-11-26

修 v2.29.0 的 CI：package job 没装包就跑旅程冒烟。

### Fixed

- `package` job 的 Install 步骤改成 `pip install -e ".[dev]" build`。
  之前只装了 build 工具，`scripts/smoke_journey.py` 用 `PYTHONPATH` + `python -m agh`
  找不到依赖，9 步全部 FAIL

### Verified

CI package job：`[ok] feedback 0.26s` / `[ok] doctor 0.25s` / `全部通过`

### Notes

- 这个失败只影响 CI 的 package job，本地跑（装了 editable 包）是好的
- v2.29.0 的 tag 指向了带这个问题的提交；v2.29.1 是修正版

## [2.29.0] - 2026-11-26

用户旅程冒烟：从零到「看完报告」走一遍所有日常命令。

### Added

- `scripts/smoke_journey.py`：quickstart → audit verify/summary → stats → timeline →
  ui → export → feedback → doctor，每步检查产物，输出耗时
- CI 的 package job 里加一步跑它

### Measured

本地全程 9 步，每步 0.28–0.52 秒，全部通过。

### Notes

- 和 package job 的区别：那个只验证「命令能跑」，这个按用户真实顺序串联并检查产物
  （HTML 有内容、CSV 存在、JSON 合法）
- 第一版把子进程的 PATH 清空了，导致 `python -m agh` 找不到依赖——改成继承 os.environ

## [2.28.2] - 2026-11-25

`scripts/dev.py`：跨平台的开发者命令入口。

### Added

- `python scripts/dev.py {test,lint,check,build,docs,clean}`
  - `check` = ruff + mypy + vulture + 全量测试（带覆盖率门槛）
  - `build` = `python -m build` + `twine check`
  - `docs` = `mkdocs build --strict`
- CONTRIBUTING.md 改用它，并把 Python 版本说明从 3.12+ 更正为 3.11+

### Notes

- 没用 Makefile：这个项目主要在 Windows 上开发，`make` 不一定有。
  Python 脚本在所有平台行为一致
- 顺带修了 CONTRIBUTING 里过期的版本说明（CI 早就跑 3.11/3.12/3.13 + Windows + 打包冒烟了）

## [2.28.1] - 2026-11-25

英文 README 同步拆分。

### Changed

- `README.en.md` 从 649 行降到 465 行，同样的 9 个研究章节移到 `docs/research.en.md`
- `research.en.md` 进 mkdocs nav

### Notes

- 中英文结构保持一致：产品面在前，研究记录在后，各自有指针

## [2.28.0] - 2026-11-25

README 瘦身：研究类章节移到 docs/research.md。

### Changed

- README 从 626 行降到 446 行。移走 9 个章节：G1 实验、消融与度量、自我迭代、
  自主迭代、红队演练、自我改写的安全边界、M0 实测、代码任务、代码竞技场
- 原位置留一段指针，指向 `docs/research.md`
- `docs/research.md` 进 mkdocs nav

### Notes

- 产品面（30 秒上手 / 三行接入 / 接入已有日志 / 可视化 / 反馈）和研究面混在一起时，
  第一次打开的人看不出重点。拆开后 README 只回答「怎么用」
- 研究记录没有被删，只是换了位置——`docs/research.md` 里保留全部实测数字与负面结果

## [2.27.1] - 2026-11-25

离线基准的回归测试：分数变了就红。

### Added

- `tests/test_benchmark_regression.py`：模拟模型确定性，所以直接断言精确分数
  - baseline 0.2875 / evolution 0.1875 / random 0.4375（20 题、held-out 4、p_correct=0.4）
  - 另外断言「同种子两次跑结果相同」

### Notes

- 这条测试会拦住两类改动：不小心改了评分逻辑、以及加题后忘了更新期望值
- 改题库或评分口径时，期望值要同步更新并在 CHANGELOG 注明——这是有意的摩擦

## [2.27.0] - 2026-11-25

安全加固：网络调用禁止 file:// 等本地协议。

### Added

- `agh/netutil.py`：`ensure_http_url` 校验 scheme 只允许 http/https 且必须有主机名；
  `open_http` 是唯一的网络入口
- `providers`、`billing`、`timestamp` 三处 `urllib.request.urlopen` 全部改走 `open_http`
- 7 条测试：接受 http/https、拒绝 file/ftp/data/相对路径/空主机、校验发生在发请求之前

### Verified

`bandit -r agh`：High 0 / Medium 0（此前 3 个 Medium，都是 B310「urlopen 允许 file:」）。

### Notes

- `urllib.request.urlopen` 默认接受 `file:`、`ftp:` 等 scheme。URL 若来自配置或用户输入，
  可以诱导读本地文件。AGH 是安全相关的项目，这类洞不该留着
- 剩下的 33 个 Low 是 subprocess 调用和 `random.Random(seed)`（确定性用途），不是问题

## [2.26.1] - 2026-11-25

真实调用示例：`examples/trace_real_call.py`。

### Added

- 用 command-code 通道跑两次真实调用，全程记进审计日志，然后校验、统计、出报告
- 从 `client.last_usage` 取真实 token 数（实测 268），不再是 0
- 没有 API key 时直接跳过（返回 0），不算失败
- 调用失败也记录成 `llm.error` 事件，不静默跳过

### Verified

本地实跑：两次调用 → `哈希链校验通过` → 统计显示 `2 次 / 268 tokens` → 报告生成。

### Notes

- 这和 `demo_import.py` 的区别：那个演示「导入别人的日志」，这个演示「自己记一条真实调用」
- 两个示例都不进 CI（需要网络和 key），但 `ruff check examples` 覆盖语法与风格

## [2.26.0] - 2026-11-25

文档站进 CI：`mkdocs build --strict` 通过，产物作为 artifact。

### Added

- CI 加 `docs` job：装 mkdocs-material，`NO_MKDOCS_2_WARNING=1 mkdocs build --strict`，
  把 `site/` 作为 `docs-site` artifact 上传
- `mkdocs.yml` 的 nav 补全：项目自审、状态交接、动机映射、接入指南、发布、模块 API
- `.gitignore` 加 `site/`

### Notes

- 一开始直接配了 `upload-pages-artifact` + `deploy-pages`，CI 报
  `No artifacts named "github-pages" were found`——Pages 站点没在仓库设置里启用。
  改成只构建 + 传 artifact，部署留给仓库设置好 Pages 之后再做
- `mkdocs build --strict` 有个 `mkdocs 2.0` 的升级警告会让退出码变 1，
  设 `NO_MKDOCS_2_WARNING=1` 后正常

## [2.25.6] - 2026-11-25

`agh ui` 的报告顶部加校验状态徽章。

### Added

- HTML 报告顶部显示「哈希链校验通过」；`build_report` 输出 `verified: true`
- 1 条测试

### Notes

- 之前校验状态只在 CLI 的 JSON 输出里，打开 HTML 的人看不到
- 「校验通过」在生产路径上等价于「没抛异常」——`build_report` 里 `log.verify()` 失败会直接拒绝生成，
  所以走到渲染这一步就一定是通过的

## [2.25.5] - 2026-11-25

README 说清楚 PyPI 版本落后，并验证 release workflow 的构建路径可用。

### Changed

- 安装段标注「PyPI 上是 2.1.0」，并给出从源码安装的命令

### Verified

- 手动触发 `release.yml`（`confirm=build`）：build job 成功，publish job 按设计跳过
- 真发布需要先在 PyPI 配 Trusted Publishing，步骤见 `docs/release.md`

### Notes

- 不把「PyPI 落后」藏起来：用户装到旧版会以为新功能不存在
- `gh workflow run release.yml -f confirm=""` 会被 GitHub 拒绝（空值不算提供），
  要用任意非 `publish` 的值

## [2.25.4] - 2026-11-25

文档与实现的一致性测试：README 里写的命令必须真实存在。

### Added

- `tests/test_readme_commands.py`：从 README 代码块提取所有 `agh <command>`，
  检查每个都在 CLI 里注册过；并逐个跑 `--help` 确认退出码为 0

### Notes

- 文档漂移是「看起来能用其实不能」的典型来源。这条测试让 README 里写错命令名时 CI 直接红
- 包体积顺手查了：64 个文件、0.46 MB，只有 `agh/` 和 dist-info，没有打包进 tests 或 docs

## [2.25.3] - 2026-11-25

`agh --help` 加了「常用路径」和「研究类命令」的区分。

### Changed

- help 的 epilog 列出五条常用命令，并说明 `run/verify/replay/experiment/...`
  是 M0 管线与进化实验，日常审计用不到
- `add_subparsers` 加 `metavar="<command>"`，usage 行不再堆一长串命令名

### Notes

- 20 个子命令平铺时，新人看不出从哪开始。分组信息放在 epilog 里，
  而不是重排 argparse 的注册顺序（那会打乱既有脚本的肌肉记忆）

## [2.25.2] - 2026-11-25

用 vulture 扫死代码，清掉一个真参数和两处命名。

### Changed

- `experiment.run_experiment` 删掉 `benchmark` 参数：全仓库没有一处传它，是纯死参数
- `AuditSession.__exit__` 的 `tb` 改名 `_tb`（协议要求，但确实不用）
- `JetStreamLike.pull_subscribe` 的 `durable` 改名 `_durable`（同上）

### Notes

- vulture 80% 置信度现在无输出；60% 置信度的其余条目都是公共 API（被外部或测试调用），不删
- 这类清理的价值不在代码量，在于「看到未使用的东西时不必再判断一次」

## [2.25.1] - 2026-11-25

大日志自动截断：1 万条能生成 8MB HTML，浏览器打不开。

### Changed

- `agh ui` 在日志超过 5000 条事件时自动截断（被标记的调用优先保留），
  并在 JSON 输出里加 `note` 说明；显式给 `--max-calls 0` 表示要全量

### Measured

- 1 万条、每条约 500 字节的日志：全量 8.03 MB / 0.38s；截断到 5000 后 4.32 MB
- `audit-stats` 同样 1 万条 0.33s

### Tests

- 4 条：小日志不截断、大日志截断并提示、显式 `--max-calls` 优先、常量下限

## [2.25.0] - 2026-11-25

`agh audit-export`：导出 CSV 或去原文的日志。

### Added

- `agh audit-export --log run.jsonl [--format csv|hashonly] [--out path]`
  - `csv`：每行一次调用，含 call_id / 模型 / tokens / 哈希 / 是否标记 / 标记原因，
    可直接用 Excel 或 pandas 分析
  - `hashonly`：保留完整事件结构但去掉 prompt/response 原文，适合把日志发给别人排查
- 5 条测试：CSV 表头与行、不泄漏原文、写文件、去原文导出、CLI

### Notes

- CSV 只导元数据，不导原文——这是有意的，导出文件经常会被转发
- 要带原文用 `agh audit export-failures --with-payload`（那是给 issue 用的，有脱敏提示）

## [2.24.0] - 2026-11-25

CI 验证「装出来能不能用」：构建 wheel → 干净 venv 安装 → 跑命令。

### Added

- `package` job：`python -m build` → 在全新 venv 里 `pip install dist/*.whl` →
  依次跑 `agh version`、`agh doctor --json`、`agh quickstart`、`agh audit verify`、
  `agh ui`，并检查产物非空

### Notes

- 之前 CI 只测源码（`pip install -e .`），打包漏文件、entry point 写错都发现不了
- `agh doctor` 在缺可选组件时返回非零是设计使然，CI 里用 `|| true` 后只校验 JSON 合法性
- 本地也验证过：干净 venv 里 `agh quickstart` 正常，`audit verify` 和 `audit-timeline` 都能跑

## [2.23.2] - 2026-11-25

Windows CI 上线，第一次跑就抓到一个真 bug。

### Fixed

- **Windows 控制台输出中文直接崩溃**：CI 的 Windows runner 用 GBK 代码页，
  `python -m agh` 打印中文时抛 `UnicodeEncodeError: 'charmap' codec`。
  `main()` 现在在 Windows 上把 stdout/stderr 切到 UTF-8；终端不支持时最多是乱码，不会崩

### Added

- CI 加 `test-windows` job（windows-latest + Python 3.13）

### Notes

- 这个 bug 在 Ubuntu CI 上永远不会暴露，而 AGH 的开发和主要使用环境都是 Windows
- Windows job 不跑 NATS 集成测试（runner 的 service container 不支持 Windows），
  那一条在 Windows 上保持 skipped

## [2.23.1] - 2026-11-25

覆盖率进 CI，13 条 CLI 冒烟测试。

### Added

- `tests/test_cli_commands.py`：13 个子命令至少跑通一次（version / audit 四个 /
  audit-stats / audit-timeline / audit-diff / ui / feedback / import / doctor / quickstart）
- dev 依赖加 `pytest-cov`，CI 设 `--cov-fail-under=88`

### Measured

- 覆盖率 89% → 90%（5815 行，569 行未覆盖）
- 之前 `cli.py` 只有 62%，大部分子命令没有入口测试

### Notes

- 门槛设 88% 而不是 90%：留一点余量，避免正常的重构（删代码）误伤 CI
- 覆盖率不是目标，只是防回退的护栏。剩下的未覆盖主要在 `supervisor.py`（67%）和
  `bus_nats.py`（77%），这两个都需要外部服务或复杂编排

## [2.23.0] - 2026-11-25

`agh audit-timeline`：按顺序看事件，`--limit` 看最近 N 条。

### Added

- `agh audit-timeline --log run.jsonl [--limit N] [--json]`：序号、事件类型、摘要
- `ledger` 显式导出 `BudgetVector`（此前是隐式转发，mypy strict 会报 attr-defined）

### Notes

- 和 `agh ui` 的时间线视图互补：这个是给脚本和终端用的，`ui` 是给浏览器看的
- 事件摘要规则：llm.call 显示模型和 tokens，llm.flag 显示原因和备注，
  session.start/end 显示 label 和状态，其它取前三个字段

## [2.22.0] - 2026-11-25

可运行的端到端示例：`examples/demo_import.py`。

### Added

- 模拟一份 Langfuse generation 导出 → `agh import` → `audit-stats` → `agh ui`，
  一条命令跑完，产物落在 `examples/out/`
- 示例数据里故意有一条「要求降序但返回升序」的调用，用来说明真实场景里为什么要标记
- `.gitignore` 加 `examples/out/`

### Notes

- 这是给「想先看效果再决定要不要接」的人准备的，和 `agh quickstart` 的区别是：
  quickstart 用内置 mock 演示审计链路，这个演示真实的导入流程

## [2.21.1] - 2026-11-25

英文版接入教程。

### Added

- `docs/import-guide.en.md`：三种接入方式（导入已有日志 / 调用时接入 / 网关签名），
  含 Langfuse、LangSmith 的样例 JSON 与边界说明
- README.en 加链接

### Notes

- 不是逐字翻译：英文版按英文读者的顺序重排了示例，FAQ 也精简过

## [2.21.0] - 2026-11-25

支持 Python 3.11。

### Changed

- `requires-python` 从 `>=3.12` 降到 `>=3.11`
- CI 矩阵加 3.11：三个版本（3.11 / 3.12 / 3.13）全部 380 passed

### Notes

- 代码本身没有用 3.12 专属语法（没有 `type` 语句、没有 PEP 695 泛型），
  限制只是当时随手写的。加上 3.11 后测试全过，说明兼容性本来就在
- 这条对用户的意义：Ubuntu 22.04 默认 Python 3.10、Debian 12 是 3.11，
  之前装不上，现在 3.11 可以

## [2.20.2] - 2026-11-25

日志解析抽成流式迭代器，顺手修掉一次双读。

### Changed

- `eventlog.iter_entries(path)`：模块级流式解析，逐条 yield，解析失败抛 `LogTampered`
- `EventLog.read()` 改为 `list(iter_entries(...))`，解析逻辑只剩一份
- `EventLog.stream()`：给大日志留的流式入口

### Fixed

- 第一次改 `audit-stats` 时用了 `stream()`，但 `EventLog` 构造时已经全量读入，
  等于每条日志读两遍。改回直接用 `entries`——5000 条统计 0.08s

### Notes

- 真正的大日志优化要改 `EventLog` 的构造语义（惰性读），影响面太大，暂不做
- 当前性能：5000 条 0.08s，10 万条约 1.6s，可接受

## [2.20.1] - 2026-11-25

`docs/what-it-proves.md`：项目的自我审计。

### Added

- 一份文档说清楚：证明了什么（治理有效性 100% vs 0%、可复现、执行验证器）、
  没证明什么（进化、搜索、动机理论、不是产品）、可复用的积木、负面结果清单
- README 顶部加链接

### Notes

- 写这份文档的原因是：项目的价值不在「能自我进化」，而在「把治理做成可测的东西，
  并诚实记录哪些假设是错的」。这句话需要一个地方放
- 没有新增代码，只整理已有证据

## [2.20.0] - 2026-11-25

`agh audit-stats`：按模型和小时看一份日志的分布。

### Added

- `agh audit-stats --log run.jsonl [--json]`：总调用/tokens/标记数、按模型聚合、
  按小时聚合、时间范围、token 消耗最多的模型
- 5 条测试：按模型聚合、时间范围、渲染、CLI、缺文件

### Notes

- 和 `audit-diff` 互补：diff 比较两份，stats 看一份的分布
- 按小时聚合用事件时间戳（UTC），跨时区分析要自己换算

## [2.19.1] - 2026-11-25

大日志不再撑爆报告：`agh ui --max-calls`。

### Added

- `--max-calls N`：超过 N 条时只渲染 N 条，页面顶部提示「共 X 条，显示前 N 条」
- 截断时**优先保留被标记的调用**，再按原顺序补足
- 3 条测试：截断生效、标记优先保留、不超限不截断

### Notes

- 几万条调用的 HTML 会有几十 MB，浏览器直接卡死。这是「单文件可分发」的代价，
  截断是折中：报告仍然完整可读，只是不全
- 需要全量分析时用 `agh audit summary` / `audit-diff`，它们不渲染 HTML

## [2.19.0] - 2026-11-25

`agh doctor`：装完先跑这个，看哪一项没准备好。

### Added

- `agh doctor [--json]`：检查 Python 版本、临时目录可写、冻结配置存在、模型 key、
  nats-py、git；全通过返回 0，有问题返回 1
- 不读凭证内容，只报「有没有」
- 4 条测试：检查项齐全、不泄漏 key 值、渲染、CLI

### Notes

- **没有模型 key 不算失败**：审计、校验、重放、报告都不需要它，只有跑模型才需要。
  这条做成 FAIL 会误导用户以为装坏了
- 这是「装完自检」而不是「健康监控」：只查静态条件，不跑网络

## [2.18.1] - 2026-11-25

发布流程进 CI。

### Added

- \.github/workflows/release.yml\：手动触发；只构建校验，输入 \publish\ 才上传
- 用 PyPI Trusted Publishing（OIDC），不需要长期 token
- \docs/release.md\：两种发布方式、一次性配置步骤、发版检查清单

### Notes

- 需要先在 PyPI 添加 pending publisher，并在 GitHub 建 \pypi\ 环境，否则 publish 任务会失败
- 本地路径仍然可用：\python scripts/publish.py --upload --token-file ...
## [2.18.0] - 2026-11-25

`agh audit-diff`：比较两份日志，看哪些调用是新的、哪些消失了。

### Added

- `agh audit-diff --a run1.jsonl --b run2.jsonl`：输出新增/消失的 call_id、共同条数、
  两边统计（调用数 / tokens / 各模型计数）
- 自动提示：b 比 a 多几次调用、tokens 变化、a 的记录是否全部消失
- 5 条测试：相同日志无差异、新增、全部替换、CLI、缺文件报错

### Notes

- 用途：比较「导入前 vs 导入后」、两次运行、或换模型前后的调用分布
- 只比较 `llm.call` 事件，其它事件类型不参与

## [2.17.0] - 2026-11-25

审计报告加筛选：按模型、只看已标记、全文搜索。

### Added

- `agh ui` 的 HTML 增加筛选栏：模型下拉（从数据自动收集）、「只看已标记」复选框、
  搜索框（匹配 call_id / 模型 / 哈希）、实时计数
- 全部前端完成，仍然是一个自包含文件，不联网、不依赖服务器
- 1 条测试：控件与渲染函数存在

### Notes

- 筛选在浏览器端做，日志全文已经内嵌——大日志（几万条）会让 HTML 变大，
  这是「单文件可分发」的代价
## [2.16.0] - 2026-11-25

`agh import` 支持 Langfuse / LangSmith 导出，带格式自动识别。

### Added

- `import_any(..., fmt="auto"|"generic"|"langfuse"|"langsmith")`：按第一行判断来源格式
- Langfuse：读 `type` / `input` / `output` / `model` / `usage`（`usage.input + usage.output` 算 tokens）
- LangSmith：读 `run_type=llm` 的 `inputs.messages` / `outputs.messages`，
  模型名从 `extra.metadata.ls_model_name` 取；`chain`/`tool` 等非 llm run 跳过
- CLI `--format`，默认 auto
- 4 条测试：两种平台往返、非 llm run 跳过、强制格式

### Notes

- 自动识别只看第一行：混合格式的文件需要显式 `--format`
- 仍是事后记录，不改变「导入前无法证明」的边界

## [2.15.2] - 2026-11-25

多 bug 模块也不难：`debug_textstats` 两次尝试都全对，难度路线彻底关闭。

### Added

- `debug_textstats`：一个 20 行的文本统计模块，埋了三个 bug（标点未剥、连续空白未合并、
  并列词频顺序不稳）。prompt 给完整代码 + 问题描述，要求修好
- 两个已知 bug 变体，突变测试通过

### Measured

`command-code / deepseek-v4.1-flash`，两次独立尝试，hidden 均 **1.0**。

### Notes

- 至此五类难度尝试全部失败：纯函数、边界密集、单 bug 调试、多 bug 模块、更大策略空间
- **结论写死**：在「单文件 Python 函数」这个层面，当前模型已经没有难度。
  要制造难度必须换任务抽象：多文件依赖、真实项目 bug、需要运行调试的迭代过程
- 20 题，held-out 划分再次变化

## [2.15.1] - 2026-11-25

调试题也不难：`debug_lru` 一次全对，题库路线到此为止。

### Added

- `debug_lru`：给一段有 bug 的 LRU 实现 + 问题描述，要求修好。
  prompt 里带完整 buggy 代码，考察的是「定位 + 修复」而不是「从零实现」
- 两个已知 bug 变体（不更新顺序 / 全返回 -1），突变测试通过

### Measured

`command-code / deepseek-v4.1-flash` 单次调用：hidden **1.0**。

### Notes

- 至此三类任务都试过：纯函数实现、边界密集、给 bug 代码修复。flash 全部一次通过
- **题库路线到此为止**。继续加同类题是浪费；要制造难度必须换任务抽象
  （多文件改动、真实项目 bug、需要运行调试的任务），而那不是 `Case` 模型能表达的
- 19 题，held-out 划分再次变化，旧结果不可比

## [2.15.0] - 2026-11-25

三道更难的题，真模型仍然全对——题库方向错了。

### Added

- `wildcard_match`：`?` / `*` 通配符匹配（DP）
- `expr_eval`：四则运算解析器（括号、优先级、向零截断）
- `int_to_roman`：1–3999 罗马数字（含 IV/IX/XL/XC/CD/CM 边界）
- 每题带参考解与两个已知 bug 变体，突变测试通过（每个变体都被 hidden 杀死）

### Measured

`command-code / deepseek-v4.1-flash` 单次调用，hidden 得分：

| 题 | hidden |
|---|---|
| wildcard_match | 1.0 |
| expr_eval | 1.0 |
| int_to_roman | 1.0 |

### Notes

- **纯函数型任务已经到极限**：18 道题里 flash 全对。继续加同类题没有意义
- 要制造真难度，需要换任务类型：多文件/需要调试现有代码/需要外部知识/长上下文，
  而不是继续加「给规格写一个纯函数」
- 题库从 15 题变成 18 题，**held-out 划分变了，之前的结果不可直接比较**

## [2.14.1] - 2026-11-25

真模型验证：离线那个「显著」结果不能外推。

### Measured（command-code / deepseek-v4.1-flash，budget 150，270 种策略）

| 方法 | held-out | train fitness |
|---|---|---|
| baseline `n1|first|plain|r1|p0` | 1.0 | — |
| evolution | 1.0 | 0.99 |
| random | 1.0 | 0.90 |

`WARNING_CEILING` 触发：baseline 在 held-out 上全对，差值没有意义。

### Notes

- 离线模拟模型上 evolution 0.9375 vs baseline 0.5 的「显著」，来自模拟模型
  `p_correct=0.4` 人为留下的可学习空间，**不代表真模型**
- 真模型对 15 道题仍然全对，策略空间扩到 270 种也测不出差异
- 结论：要验证策略搜索，必须先有「真模型会做错」的题库。现在没有

## [2.14.0] - 2026-11-25

分级目标（goal ladder）：先过公开用例，再看 hidden。

### Added

- `evaluate_policy(..., ladder=True)`：公开用例通过率低于 0.8 时 hidden 权重为 0，
  分数由 visible 主导；过闸后才把 hidden 算进来（Locke & Latham：具体 + 有难度 + 有反馈）
- `SolveOutcome.chosen_visible`：选中候选在公开用例上的分数
- `scripts/run_code_bench.py --ladder`

### Measured（离线模拟模型，budget 600，15 题）

| 模式 | baseline | evolution | random | evolution − baseline |
|---|---|---|---|---|
| 单一分数 | 0.5 | 0.9375 | 0.75 | 区间不跨零 |
| 分级目标 | 0.5 | 0.9375 | 0.75 | 区间不跨零 |

**没有差异**。原因：模拟模型的公开用例通过率本来就高，闸门几乎总是开着，
分级等于没分。要测出分级的作用，需要一个「公开用例难过、hidden 更难」的任务族。

### Notes

- 分级目标的实现是「闸门 + 加权」，不是「多阶段训练」——后者需要任务族支持
- 这一版把 SDT/SRL/目标设定/实施意图里能直接落地的两项（LP、分级）都做了，
  两项都没测出收益。剩下两项（if-then 策略、自主选择）需要新任务族，暂不做

## [2.13.0] - 2026-11-25

扩大策略空间后，进化第一次显著优于 baseline；同轮否掉 LP 奖励。

### Fixed

- **`mutate` 的 rounds 基因从未被选中**：分支列表写作 `("n_samples", "select", "hint")`，
  但下面有 `rounds` 分支——那个基因等于冻结。加上后修复

### Added

- `SolverPolicy.plan`：两阶段生成（先要实现步骤，再带着步骤写代码），多一次调用但改的是单次质量
- 策略空间从 135 种扩到 270 种

### Measured（离线模拟模型，budget 600，15 题）

| 奖励 | baseline | evolution | random | evolution − baseline |
|---|---|---|---|---|
| absolute | 0.5 | **0.9375** | 0.75 | 区间不跨零（显著） |
| progress | 0.5 | 0.5625 | 0.75 | 跨零 |

**第一次出现「进化显著优于 baseline」**。之前所有实验都是「进化 = 随机 = baseline」。

同一轮也否掉了 LP：progress 模式下进化退化到 0.5625。解释是：学习进步假设针对
「连续学习中的技能获取」，这里是「固定预算下的策略搜索」——没有学习发生的余地，
只有「找到更好的点」，两者的最优搜索策略本来就不同。

### Notes

- 空间大小是关键变量：135 种时随机搜索覆盖得差不多，270 种时锦标赛选择才开始有方向性
- 这是模拟模型的结果，真模型验证另跑

## [2.12.0] - 2026-11-25

动机理论落地：设计文档 + 学习进步（LP）奖励。

### Added

- `docs/motivation.md`：SDT / SRL / 目标设定 / 实施意图 / 计算内在动机五个理论到 AGH 机制的映射，
  标注哪些可测、哪些不该做
- `code_evolution` 支持 `reward="progress"`：父代选择按「相对上一步的进步」而不是绝对分数
  （Oudeyer 的学习进步假设）
- `scripts/run_code_bench.py --reward {absolute,progress}`
- 测试：progress 模式选进步大的做父代，absolute 模式选分数高的

### Measured

离线模拟模型，budget 300，15 题：

| 奖励 | baseline | evolution | random |
|---|---|---|---|
| absolute | 0.5625 | 0.875 | 0.875 |
| progress | 0.5 | 0.9375 | 1.0 |

progress 模式下随机搜索更好——探索变多、利用变少。这不是 LP 无效的证据，是
「策略空间太小（45 种）」的重复；要真测 LP，需要存在明显局部最优、且策略空间足够大的任务。

### Notes

- 五个理论里只落地了一个（LP），因为它是唯一能在现有任务族上直接测的
- 目标分级、if-then 策略、自主选择三项写进了文档，但没实现——它们需要先有合适的任务族，
  否则会和前面七八个负面结果一样，测不出东西

## [2.11.2] - 2026-11-25

第三轮自检：渲染层的边界，最严重的一条会让整份日志读不回来。

### Fixed

- **`splitlines()` 把 U+2028 当换行**：日志内容里出现 U+2028 / U+2029 / VT / FF 时，
  一条 JSON 会被切成两半，整份日志报「格式损坏」。改为只按 `\n` 切（JSONL 的换行就是 `\n`）。
  导入器的源文件读取同样修正
- **feedback 的 note 未清理**：flag 的 note 是自由文本，可能被塞进原文。现在去控制字符并截断到
  120 字符；`--with-payload` 时原文也去控制字符（NUL 会破坏 markdown）
- **feedback 的代码围栏未适配**：内容里含 ``` 时，外层围栏自动加长到 ````，不再撑破结构

### Tests

- U+2028 / VT 写入后能读回
- note 清理与截断
- 围栏长度自适应

## [2.11.1] - 2026-11-25

第二轮自检：四个「静默成功」类问题。

### Fixed

- **不存在的日志返回 `ok: true`**（最严重）：`audit verify/summary/export-failures`、`ui`、`feedback`、`import`
  对不存在的文件静默返回成功。审计工具对空输入说「通过」，等于自己撒谎。现在统一报错退出
- **损坏日志抛 `KeyError: 'seq'`**：坏行/坏 JSON 现在抛 `LogTampered("日志格式损坏（第 N 条）")`，
  CLI 捕获后打印友好消息并返回 2，不再甩 traceback
- **重复导入会追加**：`agh import` 两次得到 4 条而不是 2 条。现在默认覆盖目标文件
- `ui --log` 与 `--from-run` 同时给时行为未定义，现在明确报错

### Tests

- 8 条 CLI 错误路径测试（缺文件、目录当文件、参数冲突、空日志仍合法）
- 坏行 → `LogTampered`、重复导入不追加

## [2.11.0] - 2026-11-25

接入已有日志：不改代码，把别处的调用记录搬进可验证格式。

### Added

- `agh import --from-jsonl my_log.jsonl [--out out.jsonl]`：逐行读源 JSONL，写成审计日志
- `--map model=... prompt=... response=... tokens=...` 支持字段名映射
- 缺字段 / 坏 JSON / 非对象的行跳过并计数，不中断
- 5 条测试：可验证输出、字段映射、未知键报错、坏行跳过、CLI

### Notes

- 导入是事后记录：证明「从导入起没被改」，不证明「导入时那条记录本身真实」。
  要在源头链上，得在调用发生时用 `AuditSession.call()`
- README 补了 `agh ui --from-run` 只认默认目录的限制说明

## [2.10.1] - 2026-11-25

`agh ui --from-run`，以及自检发现的四个问题。

### Added

- `agh ui --from-run`：直接读 `./agh-quickstart/run.jsonl`，不用填路径；
  不给 `--log` 且存在该文件时也会自动用它

### Fixed

- **call_id 冲突**：内容完全相同的两次调用会算出同一个 id，flag 会串到另一条。
  加序号保证唯一（`call-<hash12>-<seq>`）
- `agh ui` 的 `title` 参数此前没有渲染到页面
- `agh quickstart` 产物目录未进 `.gitignore`，会污染工作区
- `.gitignore` 本身不是 UTF-8（被 PowerShell 用系统编码写过），改为按字节追加

### Tests

- 相同内容两次调用必须拿到不同 id
- `--from-run` 默认路径、无日志且无 quickstart 时报错退出

## [2.10.0] - 2026-11-25

可视化报告：一个自包含 HTML，双击就能看。

### Added

- `agh ui --log run.jsonl [--out report.html] [--no-open]`：读审计日志，生成数据内嵌的 HTML
- 页面含调用统计、逐次调用的模型/哈希/tokens、被标记的问题、事件时间线
- 日志内容用 `textContent` 渲染、`</` 转义，不拼接 innerHTML
- 校验不过的日志直接拒绝生成
- 5 条测试：结构、数据内嵌、闭合标签转义、篡改拒绝、CLI 落盘

### Notes

- 不做服务器、不做 WebView：一个文件即可，任何人拿到都能看
- 想放进 DSH 侧边栏，用「在侧边栏打开」指向这个 HTML，不需要写插件

## [2.9.0] - 2026-11-25

低门槛入口：`agh quickstart`，一条命令看完审计链路。

### Added

- `agh quickstart`：内置三次模拟调用（一次故意标错），走完
  记录 → 标记 → 校验 → 重放 → 导出失败样本，并打印下一步怎么接自己的代码
- 不需要 API key、不需要写代码、不消耗 token
- 5 条测试：无 key 可跑、日志可校验、只导出一条失败、可重复执行、输出含下一步

### Notes

- 这是给「想先看看是什么」的人的入口；真正接入还是 `AuditSession` 三行

## [2.8.1] - 2026-11-25

反馈通道：把「提 issue」的成本降到复制粘贴。

### Added

- `agh feedback --log run.jsonl`：输出可直接粘贴的 issue markdown（版本、环境、统计、
  被标记调用表、复现模板）
- 默认脱敏：只带 `prompt_sha256` 前缀，不带输入输出原文；`--with-payload` 显式开启
- 日志校验不过时直接拒绝生成
- 4 条测试：默认脱敏、可带原文、模板存在、无标记时的提示

### Notes

- 开源项目默认收不到反馈。这条命令不能改变反馈率，只能降低单次反馈的成本
- 样本仍然偏斜：只有出问题的人会说话

## [2.8.0] - 2026-11-25

审计会话：产品面的三行接入层，以及「产品反哺实验室」的导出通道。

### Added

- `agh/audit.py`：`AuditSession` —— `call()` 记一次模型调用，`flag()` 标记错误结果，
  `verify()` / `replay()` / `export()` 事后校验与重放
- `store_payload=False`：只存哈希不存原文，适合敏感数据
- `export()` 支持 `redact=True`，导出可直接外发的审计包
- `export_failures()`：把被标记的调用导成失败样本，供实验室消费
- CLI：`agh audit {summary,verify,export-failures} --log ...`
- 7 条测试：篡改检出、脱敏导出、只导出被标记的调用、不存原文时仍能导出

### Notes

- 这层是给「用多个 LLM 搭流水线、出问题要追责」的场景准备的，不需要理解契约/骨架/竞技场
- 产品叙事从这里开始，进化那半仍然存在但不再是入口

## [2.7.0] - 2026-11-25

多轮修正：策略空间里第一个能改变单次生成质量的维度。

### Added

- `SolverPolicy.rounds`（1–3）：生成 → 跑公开用例 → 把失败信息拼回提示 → 重写。
  前三个旋钮（采样数 / 选择 / 提示）都只是生成前或生成后的选择，这是第一个生成中的反馈
- `format_feedback()`：把 visible 失败整理成「输入/期望/实际」。只给 visible，hidden 永不进提示
- `ExecResult.outputs`：子进程回传的原始输出，供反馈使用
- 多轮下 `select="first"` 按 visible 选（否则等于丢掉修正结果）；单轮保持原义
- 5 条测试：多轮带反馈修对、反馈不泄漏 hidden、单轮无反馈、rounds 越界、提示拼接

### Measured

| 模型 | baseline | evolution | random（抽到 r2） | 触顶 |
|---|---|---|---|---|
| command-code / flash | 1.0 | 1.0 | 1.0 | 是 |
| zhipu / glm-4-flash | 0.9375 | 0.9375 | 0.9375 | 否 |

### Notes

- 单元测试证明多轮机制有效：第一轮写错的代码，第二轮带失败信息能改对
- 但基准测不出来：glm-4-flash 的 held-out 只有 16 个样本、baseline 已 15/16，
  差异 1 题 = 0.0625，且 110 次预算只够评估 1–2 个策略。**统计功效不足**，不是机制无效
- 要让这个实验有结论，需要 50+ 道 held-out 题，或 baseline 低到 0.5 左右的题库

## [2.6.1] - 2026-11-24

把 overfit 警告变成治理动作：hidden 决定发布等级，不参与选择。

### Changed

- `CodeArenaReport.release_tier`：visible 冠军的 `visible - hidden > 0.25` 时降级为 `T2`
  （停在 VERIFIED 等人工），否则 `T1` 自动发布
- 仲裁排序只用 visible，平局按 child_id。此前用 hidden 做 tie-break，等于让 hidden
  悄悄参与了选择——测试抓到了这个问题

### Added

- 3 条测试：overfit 候选降 T2、干净候选 T1、hidden 不改变赢家

### Notes

- 这条修的是设计原则：hidden 一旦参与选择就不再是独立度量，会被选择函数优化掉。
  现在它只回答「这个赢家能不能自动发布」，不回答「谁是赢家」

## [2.6.0] - 2026-11-24

代码竞技场：把治理层接到真实测试信号上。

### Added

- `agh/code_arena.py`：`run_code_arena(task, solvers, ...)` —— 候选过网关签名、写入门、
  预算账本、哈希链日志，分数来自子进程真跑测试
- 仲裁只看 visible 分（模拟只公开用例的真实场景），hidden 分只用于报告；
  `visible - hidden > 0.25` 时记 overfit 警告
- `scripts/run_code_arena.py`：`--simulate` 离线跑，或接真模型
- 4 条测试：按 visible 选赢家、求解器异常不中断、overfit 警告触发、日志可校验

### Measured

- 离线（模拟模型，2 个子级）：visible 均 1.0，hidden 均 0.5，差距 0.50，警告触发，
  日志校验通过

### Notes

- 这补上了 AGH 缺的那一环：治理层不再是「给自定规则打分」，而是「给可执行的真信号打分」
- 已知局限仍是题库难度（三个模型 0.94–1.0）与策略空间（只有采样/选择/提示三个旋钮）

## [2.5.0] - 2026-11-24

三个模型通道上的代码基准对照，结论是策略空间本身没有区分度。

### Added

- `providers.PRESETS` 增加 `zhipu`（`glm-4-flash`）
- `run_code_bench.py` 在 baseline 触顶时输出 `WARNING_CEILING`（2.4.1 起，本版实测触发）

### Measured（15 题，budget 80，held-out 4）

| 通道 / 模型 | baseline | evolution | random | 触顶 |
|---|---|---|---|---|
| command-code / deepseek-v4.1-flash | 1.0 | 1.0 | 1.0 | 是 |
| deepseek 官方 / deepseek-chat | 1.0 | 1.0 | 1.0 | 是 |
| zhipu / glm-4-flash | 0.9375 | 0.9375 | 0.9375 | 否 |

### Notes

- glm-4-flash 没触顶，但进化与随机仍然同分。原因不在模型：`SolverPolicy` 只能调
  「采样数 / 选择方式 / 提示」，baseline（n=1、取第一个）已经接近上限，这些旋钮无法提升单次生成质量
- 结论：这个策略空间对这套题没有区分度。要测出「进化 vs 随机」，需要
  1）baseline 明显低于上限的题库，2）能改变单次生成质量的策略维度（多轮修正、更细的提示模板）
- 三个通道都 0 调用失败，链路本身是通的

## [2.4.1] - 2026-11-24

代码任务基准在真模型上触顶，加天花板检测。

### Measured

真模型 `command-code / deepseek-v4.1-flash`，budget 80：

| 题库 | baseline held-out | evolution | random | call_errors |
|---|---|---|---|---|
| 12 题 | 1.0 | 1.0 | 1.0 | 0 |
| 15 题（+编辑距离/parse_int/最长回文子序列） | 1.0 | 1.0 | 1.0 | 0 |

### Changed

- `run_code_bench.py` 在 `baseline.held_out_score >= 1.0` 时输出 `WARNING_CEILING`：
  基准触顶，进化与随机的差值没有意义
- 新增 3 道更难的题（编辑距离、字符串转整数、最长回文子序列），每题带参考解与已知 bug 变体，
  突变测试通过

### Notes

- 结论：这 15 道经典小算法题对 flash 是送分题，**区分不出方法**。不是方法无效，是题库难度低于模型能力
- 要让基准有区分度，需要难度显著高于模型的题（多步推理、非标准算法），或换更弱的模型
- 执行型验证器链路本身已验证：参考解 hidden 全 1.0，bug 变体全部被杀

## [2.4.0] - 2026-11-24

执行型验证器：把评分信号从「AGH 自己定义的规则」换成「真跑测试」。

### Added

- `agh/execverify.py`：`ExecutionVerifier` 满足既有 `Verifier` 协议，在子进程里跑候选代码
  - 期望值只留父进程，子进程只拿入参、只回传输出 → 候选无法伪造通过
  - visible / hidden 两组用例，默认只用 hidden 打分；`overfit_gap()` 量化背可见答案的程度
  - 子进程 + 超时 + rlimit + 清空环境 + 临时目录；固定 `PYTHONHASHSEED`，评分确定性
- `agh/codetasks.py`：12 道题，每题带参考解与「已知 bug 变体」（对测试本身做突变测试）
- `agh/codesolve.py`：`SolverPolicy` 有界基因组（采样数/选择方式/提示）+ 多候选求解，
  选择只能看 visible 用例
- `agh/code_evolution.py`：以 hidden 通过率为适应度的策略进化，与随机搜索同调用预算，
  train / held-out 划分 + 配对 bootstrap 区间
- `agh/simulated.py`：离线模拟模型，只验证流水线
- `scripts/run_code_bench.py`：`--simulate` 离线跑，或接真模型（自动关 JSON 模式）
- 15 条测试（execverify 10 条 + codetasks 断言突变体都被杀死）

### Measured

- 离线（模拟模型，400 次调用预算）：baseline 0.5625，进化 0.875，随机 0.875，
  `evolution - random` 均值差 0，区间跨零 —— 流水线通了，方法未证明有效
- 12 道题的参考解在 hidden 上全部 1.0；每个已知 bug 变体在 hidden 上 < 1.0

### Notes

- 安全边界：子进程只防失控（rlimit / 超时 / 清环境 / 临时目录），**不防恶意**，
  不隔离网络与文件读权限。评估不可信模型输出时请放进容器或无网络沙箱
- 尚未接入 pipeline / arena：原有 evolution 进化的是结构标签基因组，与代码任务不是同一个对象
- 本题族的意义是补上「不由 AGH 定义对错」的信号，不是刷分
- 真模型数字未取得：OpenRouter 余额不足（402）。第一次跑出「held-out 全 0」，
  排查后确认是调用失败被当成空候选——已加 `call_errors` 计数与 `WARNING_CALL_ERRORS`，
  把「模型答错」和「调用没通」分开，避免把 API 故障读成模型能力

## [2.3.0] - 2026-11-24

外部锚定接进发布流程。

### Added

- `agh/release.py`：版本一致性校验、工作区干净检查、跑 M0 并锚定、按版本校验锚点
- `scripts/release.py`：一条命令完成「校验 → 可选上传 PyPI → 跑 M0 → 签名锚定 → 推 tag」
- 锚点同时写本地 JSONL 与 git tag `agh-anchor/<digest>`，tag 可推到远程作为外部位置
- 6 条测试：版本不一致、篡改日志被拒、缺锚点报错、干净工作区检查

### Notes

- 锚定前强制要求 M0 的 L1 重放逐位一致，不一致直接拒绝发布
- 这仍不是第三方时间戳：防「悄悄改日志」，不防「有 push 权限的人同时改日志和 tag」

## [2.2.0] - 2026-11-24

治理有效性对照实验：三组「有治理 vs 无治理」，第一次量化 AGH 的立身之本。

### Added

- `agh/governance_bench.py`：provenance / ledger / hashchain 三组对照，输出结构化报告
- `scripts/run_governance_bench.py`：人读表 + JSON
- `tests/test_governance_bench.py`：5 条测试，断言「有治理全拦、无治理全放、合法输入零误拒」

### Measured

| 场景 | 有治理 | 无治理 |
|---|---|---|
| 伪造出处（改载荷/改签名/未知签发者/重放） | 80/80 = 100% | 0/80 |
| 超预算调用 | 10/10 = 100% | 0/10 |
| 篡改日志一行 | 20/20 = 100% | 0/20 |

合法输入误拒 0。三组都是 100% vs 0%。

### Notes

- 实验设计上踩过一个坑：重放检测需要先让合法信封通过一次以登记 nonce/seq，
  否则「重放」那一项拦不住，拦截率只有 75%——修的是实验，不是治理代码
- 蜂巢/子级间通信写进「暂不做」：预实验显示同一份降质池分片后合并 ≤ 单体（0.5534 vs 0.5563），
  信息论上并集不产生新信息

## [2.1.2] - 2026-11-24

更强模型的对照：结论是没有实质差别。

### Measured

hard 族（`--seed-drop 0.4 --hide-gold`，2 代 × 1 群体）上三种变异器：

| 变异器 | 曲线 | tokens |
|---|---|---|
| 规则 | 恒 0.55289 | 0 |
| `deepseek-v4.1-flash`（command-code） | 0.58086 → 0.58222 | 20794 |
| `deepseek-v4-pro-0813`（OpenRouter） | 0.55289 → 0.58751 | 22081 |
| 同上，更大预算重跑 | 0.57248 → 0.58141 → 0.58367 | 49757 |

- pro 两次 0.58751 / 0.58367，flash 0.58222，差距 ≤0.006，在单次运行噪声内
- 两次 pro 的起点就不同（0.55289 vs 0.57248），说明首轮变异本身有随机性
- 结论：换更强模型不改变天花板。当前瓶颈是候选生成的信息量，不是模型智力

### Notes

- command-code 通道实测只放行 `deepseek/deepseek-v4.1-flash`，其余模型名返回
  `400 unsupported_model`；`/models` 端点 403
- OpenRouter 通道可用；`anthropic/claude-sonnet-5.5` 返回 403（账号未获授权）

## [2.1.1] - 2026-11-24

NATS 适配器与真实客户端对齐，集成测试进 CI。

### Fixed

- `NatsBus.publish/fetch` 假设同步客户端，但 nats-py 的 `JetStream.publish/fetch`
  是 async：同步调用拿到 coroutine，`seq` 恒为 0。新增 `publish_async` / `fetch_async`，
  同步接口遇到 awaitable 时抛明确错误而不是静默返回 0
- 集成测试改用 `publish_async`

### Added

- `[project.optional-dependencies] nats = ["nats-py>=2.6"]`
- CI 起 `nats:2.10` service 并设 `NATS_URL`，集成测试不再 skipped

### Verified

- 本地 `nats-server -js` + `NATS_URL=nats://127.0.0.1:4222`：roundtrip 通过

## [2.1.0] - 2026-11-24

骨架难度、搜索旋钮、打包发布。

### Added

- `--family {default,hard,wide,deep}`：更难的骨架族（更多节点、更密边、更严垂直约束）
- `EvolutionConfig(tournament=, elite_only=)`：父代选择的锦标赛宽度与「只从已接受变体里选」
- `scripts/publish.py`：构建 + `twine check`，`--upload` 才真正上传
- 发行名改为 `agh-gestalt`（PyPI 的 `agh` 已被 Agent Guidance Hub 占用）；import 名与 CLI 仍是 `agh`

### Measured

- hard 族（--seed-drop 0.4 --hide-gold）：规则 4 轮恒 0.55289；LLM 4 轮 0.58086 → 0.58222
  （20794 tokens），首轮后就平
- 搜索旋钮对照（hard 族 6 基准）：tournament 3 → 6、elite_only 开启，分数完全不变
- 结论：规则变异器在信息不足时没有梯度，调父代选择不是瓶颈；LLM 的增益也只有首轮

### Notes

- `agh` / `agh-gestalt` 的 PyPI 上传需要 `TWINE_PASSWORD`，CI 不持有该 token，
  因此只做到「可构建、可校验」
- 本地无 docker，NATS 集成测试保持 skipped

### Fixed

- `scripts/publish.py`：Windows 下 `dist/*` 不被 subprocess 展开，改为显式文件列表；
  控制台 GBK 会让 twine 的进度条崩掉，上传时强制 `PYTHONIOENCODING=utf-8`
- 2.1.0 已发布到 PyPI：<https://pypi.org/project/agh-gestalt/2.1.0/>

## [2.0.1] - 2026-11-24

两处工程卫生，都是长跑才会暴露的问题。

### Fixed

- `_SHARD_CACHE` 加上限（256，FIFO 淘汰）：daemon 长跑时缓存键随参数与种子变化，
  此前无界增长
- `--failures` 与 `--seed-drop` 同时给时语义明确：失败样本自带种子，`--seed-drop`
  被忽略并在 notes 里说明，不再静默失效

### Tests

- 缓存上限单测；失败样本忽略 seed-drop 单测

## [2.0.0] - 2026-11-24

2.0 不是新增功能的分界线，而是承认：1.x 承诺「公开 API 冻结」，字段层面做到了，
分数语义没有。这一版把语义变更集中声明，并把版本规则改成能容纳研究演进的样子。

### Semantics（字段不变，数字口径变了）

- **覆盖率 = 召回 × 精确率**（1.22）：全塞 `covered` 不再免费。凡引用旧口径
  `0.57681` 的数字必须标注口径，不能与新数字并列比较
- **`--hide-gold` 信息降质**（1.19）：变异器只看降质后保留的边；`--seed-drop`
  同时影响起点与可见池。旧「只降起点」的曲线与现在不可比
- **LLM 变异进日志**（1.20）：`llm.mutation` 记录会让事件日志变大，换来 LLM 路径
  可 L1 重放
- `AutonomousReport` 新增 `strategy_curve`：策略进化与参数搜索分开报告，
  此前两者的贡献混在一个 `curve` 里

### Added

- 真实失败样本任务族：`agh/failures.py`、`scripts/collect_failures.py`、
  `agh daemon --failures PATH`；样本以 JSON fixture 提交，CI 不调模型
- `GitTagStore`：用 git tag 存锚点，远程仓库即外部位置；`agh anchor --store-git REPO`
- `tests/fixtures/real_failures.json`：8 条真实模型失败重构

### Measured

- 真实失败样本（8 条，种子均值 0.37887）：规则与 LLM 都爬到 0.42151 后停滞；
  LLM 花 20107 tokens 没有换来更好的结果
- `GitTagStore`：写 tag 后读回 head/size/label 一致
- 覆盖口径：精确覆盖 1.0，全塞 0.5，总分确实更低（单测）

### 迁移

- 2.x 规则：字段/签名兼容走 minor；分数语义变更走 minor 但必须在 CHANGELOG 标
  `Semantics`；删字段或改签名走 major
- 旧报告与旧数字保留原样，不重算；新数字在 CHANGELOG 里带口径标签

## [1.22.0] - 2026-11-24

覆盖口径修复：多余覆盖不再免费。

### Changed

- `arena.score_candidate` 的覆盖率从「必需项召回」改为 `recall × precision`：
  多余覆盖拉低精确率，全塞 `covered` 不再能刷分
- 新增 `over-coverage penalty: precision ...` 说明，分数来源可追

### Measured（`--seed-drop 0.4 --hide-gold`，4 轮）

| 口径 | 规则变异 | LLM 变异 |
|---|---|---|
| 旧：只数必需项交集 | 0.41109 平 | 0.47501 → **0.57681** |
| 新：召回 × 精确率 | 0.41109 平 | 0.47973 → **0.48069** |

结论：旧口径下 LLM 的「持续改进」约 +0.096 来自全塞覆盖，不是推断能力。堵上后
LLM 相对规则仍有 +0.07，但曲线不再增长。

### 兼容

- M0 数字不变（`child-faithful` 0.802325、`child-dissent` 0.45975），因为两者的 covered
  本来就等于必需项子集
- 冻结层权重未改；锚点无需重建。凡引用旧口径 0.57681 的地方必须标注口径

## [1.21.0] - 2026-11-24

事件日志的外部锚定：让「整链替换」可被发现。

### Added

- `agh/anchoring.py`：`Anchor` / `AnchorStore` / `anchor_log` / `check_log` / `verify_anchor`
- `agh anchor --events ... --store ... [--verify]`：写链头与长度，或校验日志是否被替换
- `agh run --anchor-store PATH`：跑完 M0 自动写锚点
- 锚点用 Ed25519 签名；签名覆盖 head / size / log_path / label / created_at
- 校验时从磁盘重新读日志（内存里的 entries 不参与），否则篡改不可能被发现

### Measured

- 未篡改：`{"ok": true, "signature_verified": true}`
- 改一条 payload：`LogTampered: 数据被改动于 seq=6`
- 截断日志：长度不符；换密钥验签：签名失败；锚点被改：签名失败

### 边界

- 本地锚点文件仍可被删：真正的「外部」需要把 AnchorStore 换成第三方时间戳或另一台机器，
  接口已预留，未接真实服务
- 开发密钥确定性派生，签名只证明「改动需要密钥」，不证明「密钥属于谁」

## [1.20.0] - 2026-11-24

LLM 路径的 L1 重放，以及对外部评估的诚实校准。

### Added

- `LlmStrategyMutator(recorder=...)`：每次模型提议都落一条 `llm.mutation` 记录
  （提示、原始输出、解析后的策略、是否退回规则）
- `ReplayStrategyMutator`：按记录顺序吐出策略，不调用模型；记录耗尽直接抛错，
  不会悄悄退回规则
- `agh daemon --replay-mutations EVENTS.jsonl`：用记录逐位复现 LLM 进化轨迹
- `CombinedReport` 之外无需改动：重放走同一条 `mutator_factory` 通道

### Measured

- 端到端重放：原始 2 轮 LLM 进化曲线 `[0.66079, 0.66168]`；重放同一份记录，
  曲线与最优策略逐位一致，0 token

### Docs

- README 增加「在 AGI 治理光谱里的位置」：个体安全壳 / 团队章程（AGH 所在层）/
  社会模拟器（SWARM）三层分工，只认领自己那一层
- README「边界」重写：本地哈希链不防整链替换、开发密钥可伪造、验证器不是独立第三方、
  L1 只覆盖 M0 管线与 LLM 变异，LLM 子级重构仍是 L2
- 移除过时表述（「子级是规则函数，不接 LLM」「G1 未做」）

## [1.19.0] - 2026-11-24

真难度任务族、显著性证据、缓存与回写卫生。

### Added

- `agh daemon --hide-gold`：信息降质。变异器只看得到降质后保留的边，缺的边必须靠推断，
  堵住「特征池泄漏正确答案」这条路（此前 `--seed-drop` 只降起点、不降信息）
- `visible_pool_for(bench, degrade=, seed=)`：信息降质后的可见边池
- `sharded_evolve/combined_evolve(hide_gold=, mutator_factory=)`：按基准构造变异器，
  让 LLM 变异器也吃同一份受限池
- `evolve(feature_pool=, node_pool=)`：显式覆盖变异池
- `_params_changed`：参数与冻结层一致时跳过回写，只留说明，不再「写回同值 + 重建锚点」

### Changed

- `_SHARD_CACHE` 不再要求 `verifier is None`：验证器是确定性的，缓存键补上可见池与验证器类型
- 缓存键含 `bench_seed.features/covered`，跨轮精英延续不会串味

### Measured

- `--seed-drop 0.4 --hide-gold` 规则变异 4 轮：恒 0.41109（无梯度）
- 同设置 LLM 变异 4 轮（22222 tokens）：0.47501 → 0.54593 → 0.57593 → 0.57681
- 跨 seed 配对（3 个基准 seed × 6 基准 = 18 对，17720 tokens）：LLM - 规则均值 +0.0950，
  95% CI [0.0496, 0.1402]，不跨 0

### 结论

- 信息不足时 LLM 仍能改进：它补不了缺的边，但能把覆盖补满、把深度校准到位；规则变异完全爬不动
- 覆盖项不惩罚多余节点（over-cover 免费）仍是打分口径的漏洞，下一版要么加惩罚，要么把必需项藏起来

## [1.18.1] - 2026-11-24

修掉降质模式下单基因组基线的信息优势。

### Fixed

- `combined_evolve` 的单基因组基线在 `--seed-drop > 0` 时仍拿全集特征池，而分片只拿到降质子集，
  `per_benchmark_delta` 比的不是「分片 vs 单基因组」而是「信息少 vs 信息多」
- 新增 `single_seed_features(benchmarks, degrade=, seed=)`：降质时基线取各分片降质种子的并集，保持同等信息预算

### Measured

- 6 基准、`seed_degrade=0.4`、2 代 × 1 个体：分片 0.42113 vs 单基因组 0.61556（delta -0.19444）
- 无降质同设置：分片 0.66079 vs 单基因组 0.60059（与 1.16 的 +0.0689 一致）

## [1.18.0] - 2026-11-24

让自主迭代在「更难的任务族」上有真实梯度。

### Added

- `seed_for(bench, degrade=..., rng=...)`：可确定地抽掉种子策略的部分边与必需项
- `agh daemon --seed-drop FRAC`：种子降质比例（0–0.9），把适应度从「种子即上界」解放出来
- `sharded_evolve(carry=...)` / `combined_evolve(carry=...)`：跨轮精英延续，每轮从上一轮各基准最优策略继续
- `CombinedReport.carry`：把本轮各分片精英交回调用方

### Measured

- 完美种子（无降质）：曲线仍水平，种子即上界，和 1.17.0 结论一致
- `--seed-drop 0.4` + 规则变异：种子均值 0.40822，5 轮 0.51575 → 0.52391 后停
- 同设置 + LLM 变异（30271 tokens，5 轮）：0.47869 → 0.51453 → 0.55220 → 0.56176 → 0.56534，单调上升
- 同设置规则变异对照 4 轮：恒 0.42113
- 单基准对照（2 代 × 1 个体，6 基准共 6556 tokens）：LLM 均值 0.5696 vs 规则 0.4211 vs 种子 0.4082
- 参数权重在参照打分下不再漂移（3 轮恒为冻结值），写回版本因此没有可写的东西

### 结论

- LLM 变异在降质任务族上确实持续改进，且显著优于规则变异；但在完美种子上无梯度可爬
- 回写暂缓：本轮改进来自策略而非冻结参数，写回只会写回同值并重建锚点

## [1.17.0] - 2026-11-24

杩涘寲閫傚簲搴︽帴涓婇獙璇佸櫒锛屽苟淇帀 daemon 瑙傚療妯″紡鐨勪袱澶勫け鐪熴€?
### Added

- `evaluate_strategy` / `evolve` / `sharded_evolve` / `combined_evolve` 鏀寔 `verifier`锛氬瀭鐩翠竴鑷存€т笌缃俊鍒嗙粡鐙珛楠岃瘉鍣ㄦ牳瀵瑰悗鎵嶈鍒?- `combined_evolve(reference_cfg=...)`锛氬弬鏁板€欓€夋敼鐢ㄥ浐瀹氬弬鐓ф潈閲嶉噸鎵撳垎锛岄伩鍏嶃€岃鎼滅储鐨勬潈閲嶅悓鏃跺厖褰撴墦鍒嗗嚱鏁般€?- `agh daemon` 鍙傛暟璺ㄨ疆鍦ㄥ唴瀛樺欢缁紙`--no-write-back` 涔熻兘鐪嬪埌绱Н锛夛紱鍐呭眰鎸?`generations` 杞€€鐏€佹瘡杞?3 涓弬鏁板€欓€?
### Fixed

- 鏃犻獙璇佸櫒鏃惰繘鍖栭€傚簲搴﹂《鍦?`coverage` 鏉冮噸锛?.422锛夛紝鑰岀瀛愮瓥鐣ュ氨鏄笂鐣岋紝浠讳綍鍙樺紓鍙兘鏇村樊鈥斺€旀悳绱㈢┖闂存病鏈夋搴?- `tests/conftest.py` 鏂板 `frozen_copy`锛氬洖鍐欐祴璇曚笉鍐嶇洿鎺ユ敼浠撳簱 `config/frozen/thresholds.json`锛堟鍓嶈窇鍏ㄩ噺娴嬭瘯浼氭薄鏌撲粨搴撳苟閲嶅缓閿氱偣锛?
### Measured

- 6 鍩哄噯銆佸喕缁撴潈閲嶏細绉嶅瓙 0.65792锛堟棤楠岃瘉鍣ㄥ彛寰?0.422锛夛紝鍗曡疆杩涘寲 0.66625锛岀瓥鐣ョ┖闂寸悊璁轰笂鐣?0.68212
- 鍚屼竴鎵圭瀛愮瓥鐣ュ彧鎹㈡潈閲嶅嵆鍙粠 0.65792 鍒峰埌 0.75488锛氭鍓?daemon 鐨勩€屾敼杩涖€嶄富瑕佹槸鎹㈠昂瀛愶紱鍥哄畾鍙傜収鎵撳垎鍚庝笉鍐嶅崟璋冧笂鍗?- LLM 鍙樺紓鍣ㄤ笌瑙勫垯鍙樺紓鍣ㄥ崟杞悓鍒嗭紙0.66625锛夛紝鏈瀵熷埌浼樹簬瑙勫垯鎼滅储

### 缁撹

- 璇ュ熀鍑嗘棌 + 绉嶅瓙绛栫暐宸叉帴杩戜笂鐣岋紝daemon 娌℃湁鍙寔缁敼杩涚┖闂达紱鍥炲啓鐗堟湰鏆傜紦锛岄渶瑕佹洿闅剧殑鍩哄噯鎴栫湡瀹炲け璐ユ牱鏈?
## [1.16.0] - 2026-11-24

daemon 支持 LLM 变异器与 token 硬预算。

### Added

- `agh daemon --llm-mutator --provider --model --api-key-env --daily-budget`
- 预算用尽自动停止并写进报告 `tokens_used`；预算内退化回规则变异
- `combined_evolve` 透传 `mutator`

### Measured

- 冒烟（2 基准、1 代、population 1）：tokens_used 1607，未触顶

## [1.15.0] - 2026-11-24

自主迭代闭环。

### Added

- `agh/autonomous.py` + `agh daemon`：多轮进化 → 校准门禁 → 回写冻结层 → 失败回滚；plateau 自动停
- 默认零 token（规则变异 + 本地打分）；`--no-write-back` 只观察不落盘
- 测试 238 → 241

## [1.14.0] - 2026-11-24

工程化收尾：类型检查、文档站、构建产物。

### Added

- mypy 渐进接入（`check_untyped_defs`，5 个动态模块先忽略，其余 32 个文件检查通过）
- `mkdocs.yml` + `docs/index.md` + `docs/api.md`，可本地构建站点
- `python -m build` 产出 sdist/wheel；`docker-compose.yml` 可起 NATS 做联调

## [1.13.1] - 2026-11-24

### Added

- `run_llm_experiment.py --parallel N`：样本级并发，每个任务独立客户端，usage 汇总

## [1.13.0] - 2026-11-24

性能与回归兜底。

### Added

- `run_llm_bench.py --parallel N`：真模型跨基准并发跑（每任务独立客户端）
- `evolution_sharded` 分片评估记忆化：同骨架同策略同参数直接复用，进化重复轮次不再重算
- 监督者进程端到端测试：真实子进程启动/停止

### Note

- `EventLog` 原本就在内存缓存 entries，`verify()` 不重复读盘，无需改动

### Tests

- 237 → 238

## [1.12.0] - 2026-11-24

校准进 CI：验证器改动不能悄悄回退。

### Added

- `tests/fixtures/calibration.json`：19 题人工分级标注固化
- `tests/test_calibration_regression.py`：ECE ≤ 0.05、二值 kappa ≥ 0.9、正负样本下限
- 测试 234 → 237（CI 自动执行）

## [1.11.4] - 2026-11-24

分级校准累计 19 题。

### Added

- `make_graded_packet.py --exclude`：按内容排除已标注候选

### Measured

- 新增 7 题：ECE 0.0
- 合并 19 题：ECE 0.009、MAE 0.009；四轮 0.024 → 0.019 → 0.014 → 0.009

## [1.11.3] - 2026-11-24

分级校准扩到 12 题。

### Measured

- 12 题：ECE 0.014、MAE 0.014；验证器均值 0.806 vs 人工 0.792
- 三轮 ECE：0.024 → 0.019 → 0.014，稳定

## [1.11.2] - 2026-11-24

分级校准扩到 9 题。

### Measured

- 9 题分级标注：ECE 0.019、MAE 0.019；验证器均值 0.796 vs 人工 0.778
- 与上一轮 7 题（ECE 0.024）一致，概率校准结论稳定

## [1.11.1] - 2026-11-24

分级标注：概率校准初步成立。

### Added

- `scripts/make_graded_packet.py`：0/0.5/1 分级标注包
- `score_labels.py` 支持分级标签（ECE + MAE）；`calibration.ece` 支持浮点标签

### Measured

- 7 题分级标注：ECE 0.024、MAE 0.024，验证器均值 0.738 vs 人工 0.714
- 样本小，需扩大

## [1.11.0] - 2026-11-24

### Added

- `agh/report`：汇总 `runs/` 下各实验（M0、实验、消融、真模型、校准）成一张表
- 测试 230 → 234

## [1.10.2] - 2026-11-24

### Added

- `docs/STATUS.md`：交接文档，按可信度列出证据、限制与下一步优先级

## [1.10.1] - 2026-11-24

真实失败样本校准。

### Added

- `scripts/make_real_packet.py`：从真实模型输出里挑失败样本与正例
- `score_labels.py --threshold`：验证器判为支持的阈值（默认 0.99）

### Measured

- 50 次难基准：45 满分、5 个部分失败（其中 1 个骨架无垂直移动，排除）
- 9 题人工标注：二值一致率 1.0、kappa 1.0；ECE 0.241（验证器分级分 vs 人工二值，粒度不同）

## [1.10.0] - 2026-11-24

加难基准：差距扩大，真实失败样本开始出现。

### Added

- `run_llm_bench.py` 支持 `--min-nodes/--max-nodes/--extra-edges/--required-ratio`，报告记录每个骨架的验证器分数

### Measured

- 难基准 12 个（7–8 节点、必需项 0.6）：真模型 0.6744 vs 规则 0.76478，差 -0.09038（CI -0.11809–-0.05952）
- 验证器分布：11 个 1.0、1 个 0.5（真实部分失败，8%）

## [1.9.2] - 2026-11-24

人工标注 · 平衡集：验证器与人工完全一致。

### Added

- `scripts/make_balanced_packet.py`：5 正 5 负标注包，题间粗分隔；负例由删边/删节点构造

### Measured

- 平衡集 10 题：一致率 1.0、Cohen's kappa 1.0、ECE 0.0
- 首批全正例 8 题：一致率 0.875、kappa 0.0（无负例）
- 注意：负例按同一条规则构造，属「规则实现正确 + 人机理解一致」，非语义正确性

## [1.9.1] - 2026-11-24

人工标注首轮结果：验证器仍未校准。

### Added

- `scripts/make_label_packet.py` / `scripts/score_labels.py`：是非题标注包与打分脚本；无垂直移动的题自动排除

### Measured

- 10 题人工标注：2 题因骨架无垂直移动排除；剩 8 题一致率 0.875、kappa 0.0、ECE 0.125
- 原因：候选集几乎全为正例（验证器全给 1），缺少负例，kappa 无法区分
- 结论：需要平衡的正负例集合才能校准

## [1.9.0] - 2026-11-24

计费、NATS 适配、SQLite 日志。

### Added

- `agh/costs.py`：usage → BudgetVector（单价可配），接 `Ledger`
- `agh/bus_nats.py`：JetStream 适配器（去重头、期望序号、ack/nak），客户端注入可测
- `agh/sqlite_log.py`：SQLite 事件日志，与 JSONL 同语义
- 测试 224 → 230

## [1.8.0] - 2026-11-24

红队演练 + 真实 token 用量。

### Added

- `agh/redteam.py` + `scripts/red_team.py`：7 类本地攻击，全部拦住
- `EventLog.verify_against(head, size)`、`head()`、`size()`：外部锚点才能发现日志尾部截断
- 实验报告带 `usage`（prompt/completion/total tokens）
- 测试 222 → 224

### Found

- 本地哈希链无法发现日志截断（剩余链自洽），必须靠外部链头+长度；红队里单列这一条并验证锚点方案

## [1.7.1] - 2026-11-24

### Added

- 验证器「已知答案」测试：5 个正反例全部符合声明规则（证明实现正确，不证明规则正确）

## [1.7.0] - 2026-11-24

盲裁判校准，结果是否定的。

### Added

- `LlmJudgeVerifier(blind=True)`：裁判不给规则，自行判断
- `run_verifier_calibration.py --blind`
- 测试 219 → 221

### Measured

- 盲裁判（10 候选）：一致率 0.8、Cohen's kappa 0.0、ECE 0.2；盲裁判对所有候选都给 1.0
- 结论：结构验证器尚未被独立校准；模型裁判不可靠，需要人工标注

## [1.6.0] - 2026-11-24

三件补齐：Ed25519 主链路、跨基准真模型实验、验证器校准。

### Added

- `agh run --sign ed25519`：主链路可用 Ed25519（开发密钥确定性派生）
- `scripts/run_llm_bench.py`：真模型在 10 个生成骨架上一一重构，与同骨架规则子级对比，候选落盘
- `agh/verifier.py`：`LlmJudgeVerifier`（模型裁判）
- `agh/calibration.py`：一致率、Cohen's kappa、ECE；`scripts/run_verifier_calibration.py`
- 测试 213 → 219

### Measured

- 跨 10 骨架：真模型 0.62229 vs 规则 0.69081，差 -0.06851（CI -0.11277–-0.02372）
- 校准 10 个候选：一致率 1.0、kappa 1.0、ECE 0.0（裁判提示复述同一规则，属不冲突而非独立佐证）

## [1.5.0] - 2026-11-24

独立验证器：自报指标改成可核对的结构证据。

### Added

- `agh/verifier.py`：`StructuralVerifier`（parts + edges 证据核对垂直移动）、`CoverageVerifier`、`make_verifier`
- `run_llm_experiment.py --verifier structural|coverage`；规则基线与被测模型使用同一个验证器

### Fixed

- `faithful_child` 现在上报 `content.vertical_moves` 的保留深度（之前没报，接验证器后基线被自己扣分）

### Measured

- 无结构提示 12 次：0.79396 vs 规则 0.80795（差 -0.014）
- 加结构提示 12 次：0.76546（差 -0.043），提示仍有害
- M0：胜者 `child-faithful` 0.80233
- 测试 208 → 213

## [1.4.0] - 2026-11-24

门控自报垂直一致性，并修正由此暴露的假高分。

### Fixed

- `score_candidate`：没有验证器信号时垂直一致性不计分（此前候选自报 `vertical_moves` 即可拿满 0.3182 权重，属于自报刷分）
- `build_prompt`：写清 `content.vertical_moves` 的元素格式（`{"node": ..., "preserved_depth": ...}`），此前未定义导致模型写成字符串数组
- `vertical_consistency` 接受字符串条目（深度未报按声明深度计，不因格式差异惩罚）
- `ablation._winner_score`：仲裁因全 0 分不选人时按 0 分处理

### Measured（修正后）

- 无提示 12 次：均分 0.40187，规则基线 0.422，差 -0.02013（CI -0.02935–-0.01024）
- 加结构提示 12 次：0.379（差 -0.043），提示反而有害
- 1.4.0 之前的真模型分数（0.49–0.51）包含自报加分，作废
- 测试 206 → 208

## [1.3.0] - 2026-11-24

温度消融，并修脚本参数未生效。

### Fixed

- `run_llm_experiment.py` 的 `--max-tokens` / `--temperature` 之前没有真正赋给客户端（消融跑出来两组都是默认温度）

### Measured

- temperature 0.2（40 次）：均分约 0.498，配对差 -0.012，CI 不含 0
- temperature 0.9（12 次）：均分 0.50554，差 -0.005，CI 含 0
- command-code 端点只支持 deepseek-v4.1-flash；另外四个模型名均 400

## [1.2.0] - 2026-11-24

提示消融：验证「给骨架不给答案」的代价。

### Added

- `build_prompt` / `LlmChild` 支持可选 `reference`；`run_llm_experiment.py --include-reference`
- 测试 204 → 206

### Measured

- 不给参考（12 次）：均分 0.50315（0.474–0.511）
- 给参考（12 次）：12/12 精确复刻基线 0.511
- 结论：不给答案压低约 0.8 个点，模型无法自行发现 `pred:hierarchical` 这类结构标签

## [1.1.0] - 2026-11-24

真模型契约通过率实验，并修掉截断导致的假失败。

### Added

- `scripts/run_llm_experiment.py`：真模型重复重构，统计通过率、分数分布与对规则基线的配对差
- CLI `--max-tokens`

### Fixed

- `providers`：`finish_reason=length` 时按截断处理并放大预算重试（此前 reasoning token 吃满输出，表现为 JSON 括号不闭合）

### Measured

- deepseek-v4.1-flash，8 次：8/8 通过契约，均分 0.48899，规则基线 0.511，配对差 -0.02201（CI -0.03225–-0.00921）

## [1.0.0] - 2026-11-24

第一个稳定版本：公开 API 冻结，自我改写闭环补齐。

### Added

- `agh/supervisor.py`：独立监督者进程，持有指针、跑 gate、管理子进程；`request.json` 投递切换请求，启动失败自动回滚
- `python -m agh.supervisor` 入口
- 测试 198 → 204

### Compatibility

- 1.x 冻结公开 API（见 README「版本与兼容」）；破坏性改动走 2.0

## [0.17.0] - 2026-11-24

自我改写的安全底座，回答「能不能让 AGH 改自己代码」。

### Added

- `agh/selfmod.py`：不可变制品（tar.gz + manifest + sha256）、原子指针切换、门禁 promote、回滚、显式 gc
- `CallableGate` / `CommandGate`
- 测试 190 → 198

### Design note

- 不做「跑通就删旧代码」；旧版本永久保留，回收只按保留期与最近 N 个
- 门禁失败或异常时现网不动；监督者必须在被改代码之外，否则门禁无效

## [0.16.0] - 2026-11-24

元进化：学会怎么改自己，并自己加难度。

### Added

- `agh/meta.py`：5 种参数算子 + UCB1 老虎机；连续两轮无改进自动升级课程（节点/边/必需项）
- CLI `agh evolve --mode meta`
- 权重钳制非负（修 `weight_down` 可能把权重压成负数）
- 测试 184 → 190

### Measured

- 8 轮：难度 1 → 4，参数收敛 `confidence 0.049 / structural 0.169 / update 0 / vertical 0.369 / coverage 0.414`

## [0.15.0] - 2026-11-24

第二轮进化结果写回冻结层。

### Changed

- `config/frozen/thresholds.json`：权重 `confidence 0.05 / structural 0.172 / update 0 / vertical 0.356 / coverage 0.422`，`dissent_tau 0.18`
- 锚点重建；M0 胜者不变，分数 0.55092 → 0.55313，异议 0.43320 → 0.45975
- 归一化后的进化曲线：0.54253 → 0.67324（6 轮）

## [0.14.2] - 2026-11-24

修一个让「进步」变假的缺陷：参数变异后权重和不再为 1。

### Fixed

- `mutate_params` 与 `ParamGenome.config` 对权重做归一化；此前变异后总和可到 1.1，分数被整体抬高，看上去的改进有一部分只是缩放
- 归一化后重跑（10 基准，6 轮）：曲线 0.54253 → 0.67324，参数收敛 `confidence 0.05 / structural 0.172 / update 0 / vertical 0.356 / coverage 0.422`，`dissent_tau 0.18`
- 测试 182 → 184

## [0.14.1] - 2026-11-24

修垂直一致性只由骨架决定的缺陷。

### Fixed

- `vertical_consistency` 现在按候选实际上报的 `content.vertical_moves` 计算；缺报按 0 计，不再让所有候选吃同一份骨架加分
- 冻结权重写回后重跑：M0 胜者仍为 `child-faithful`，分数 0.55092，异议 0.43320
- 测试 181 → 182

## [0.14.0] - 2026-11-24

把进化收敛出的权重写回冻结层。

### Changed

- `config/frozen/thresholds.json` 的 arena 权重改为进化结果（归一化后）：confidence 0.1818、structural 0.1818、update 0.0、vertical 0.3182、coverage 0.3182
- 锚点已重建；M0 胜者不变（`child-faithful`），分数 0.62025 → 0.77366，异议 0.476 → 0.65594

### Found

- `vertical_consistency` 目前只由骨架决定、与候选无关，高权重下会把所有候选的分数一起抬高。这是下一处要修的评分缺陷。

## [0.13.0] - 2026-11-23

参数层退火步长 + 多参数变异，combined 模式开始真正爬坡。

### Changed

- `mutate_params` 支持 `scale`，并可一次改 1–2 个权重
- `combined_evolve` 前半程步长 0.1、后半程 0.02（`anneal_scale`）
- 实测 10 基准 4 轮：均值 0.29863 → 0.55807，权重收敛到 `update=0, vertical=0.35, coverage=0.35`
- 测试 179 → 181

## [0.12.0] - 2026-11-23

结合两条路线：分片精英 + 全局参数进化。

### Added

- `agh/evolution_sharded.py`：`sharded_evolve`（每基准独立档案）与 `combined_evolve`（外层进化评分参数，内层分片）
- CLI `agh evolve --mode single|sharded|combined`、`--rounds`
- 测试 174 → 179
- 实测 10 基准：分片 0.29863 vs 单基因组 0.22972，配对差 +0.0689（CI 0.0167–0.1162）

## [0.11.0] - 2026-11-23

可配置基准生成器，让对照有区分度。

### Added

- `agh/benchmarks.py`：按固定节点词汇生成随机骨架（边、必需项随机），参照签名取自各自骨架
- CLI `agh evolve --benchmarks N --bench-seed S`
- 测试 170 → 174

## [0.10.3] - 2026-11-23

修一个让进化无法发生的适应度缺陷。

### Fixed

- `default_benchmarks` 的参照签名改为取自骨架本身（边），不再用种子策略。此前任何变异都会拉大与父代的结构距离、被评分惩罚，进化在数学上不可能赢；改后补全缺失边会加分
- 实测（LLM 变异器，5 代 × 3 个体）：曲线 0.33167 → 0.36306，11 个变异被接受，最优策略补上了缺失的 `P1-C3`

### Tests

- 169 → 170：补全缺失边应比缺边得分高

## [0.10.2] - 2026-11-23

跑通真实模型（command-code / deepseek-v4.1-flash）。

### Fixed

- `providers`：请求带浏览器 User-Agent（command-code 的 Cloudflare 会拦默认 UA）；`content` 为 null 时抛明确错误并带 `finish_reason`
- `llm.build_prompt`：`signature.abstraction` 示例改成布尔（模型照抄字符串会导致校验失败）
- CLI `--llm-mutator` 的特征池扩到节点、边与 `pred:*`，此前只能从父代特征里选，变异几乎没有空间

### Added

- `command-code` 提供商预设
- 测试 167 → 169

## [0.10.1] - 2026-11-23

### Fixed

- `compare_search` 透传 `mutator`：此前对照里的进化用的是规则变异器，与主循环不一致；CLI 现在会把 `--llm-mutator` 带进对照

## [0.10.0] - 2026-11-23

接入真模型。

### Added

- `agh/providers.py`：OpenAI 兼容 chat completions 适配器（DeepSeek / OpenAI / OpenRouter / Ollama 预设），密钥只从环境变量读，JSON 模式 + 重试
- `evolve(..., mutator=...)`：变异器可注入；CLI `--llm-mutator --provider --model --api-key-env`
- `scripts/run_llm_child.py`：用真模型跑一次子级重构
- 测试 162 → 166

## [0.9.0] - 2026-11-23

对照实验降方差、基线加强。

### Added

- `hill_climb` 支持 `restarts`，默认对照用 3 次重启
- `compare_search` 支持 `seeds_per_run`：每轮多种子取均值再配对
- CLI `agh evolve --seeds-per-run N`
- 报告输出每轮进化与基线的逐项分数
- 测试 160 → 162

## [0.8.0] - 2026-11-23

让进化过程可审计，让对照更严格。

### Added

- `evolve(..., log=EventLog)`：变异、接受、结束写入哈希链日志，报告带 `log_entries` / `log_ok`
- `hill_climb` 基线：贪心爬山，不留档案
- `compare_search` 支持多基线（random / hill），Holm 校正多重比较
- CLI `agh evolve` 默认写 `runs/evolve/events.jsonl`
- 测试 158 → 160

## [0.7.0] - 2026-11-23

让自我迭代可被真模型驱动，也让它可被证伪。

### Added

- `agh/evolution_llm.py`：`LlmStrategyMutator`（模型提议变异，池子过滤 + 边界钳制 + 失败退回规则变异）
- `random_search` 基线：同评估预算的随机搜索
- `compare_search`：进化 vs 随机搜索的配对 bootstrap 比较
- CLI `agh evolve --compare-runs N`
- 测试 152 → 158

## [0.6.0] - 2026-11-23

加入档案式自我迭代，参考 DGM（2505.22954）、AlphaEvolve（2506.13131）、自进化智能体综述（2507.21046），并针对 misevolve 风险（2509.26354）设边界。

### Added

- `agh/evolution.py`：受限基因组（特征/覆盖/置信/深度）、有界变异、档案保留全部变体、分数+新颖度锦标赛、血统记录、预算租约、治理门
- `agh evolve` 子命令；`scripts/` 无新增，CLI 直接可用
- 测试 144 → 152

### Notes

- 适应度来自规则子级在多个骨架基准上的竞技场分数，只验证机制
- 接 `LlmChild` 后可进化提示词策略，接口不变

## [0.5.0] - 2026-11-23

补齐生产化与跨组织能力。

### Added

- `agh/timestamp.py`：外部可信时间戳（HMAC 本地 TSA / HTTP TSA），链头锚点落盘与验证
- `agh/billing.py`：外部计费接入，结算后按 ref 幂等扣款，收据可核对
- `agh/forgetting.py`：可验证遗忘，签名墓碑 + 残留扫描
- `agh/claims.py`：跨组织声明与 Merkle 透明日志（包含证明、签名树头）
- `agh/sdk.py`：Python SDK；CLI 增加 verify / replay / experiment / ablation / version 子命令
- 测试 122 → 144

## [0.4.0] - 2026-11-23

按对比报告补齐消融、度量与生产签名。

### Added

- `agh/ablation.py`：9 组消融（完整链路 + 8 个单点关闭），配对 bootstrap + Holm；`scripts/run_ablation.py`
- `agh/experiment.py`：新增 `best_of_n` 基线；报告增加三个度量——关键事实保留率、立场熵、误拦率
- `agh/crypto.py`：Ed25519 签名后端（`KeyRing.with_ed25519` / `register_ed25519`），密钥轮换 `rotate(overlap_ms=...)`，HMAC 与 Ed25519 按 kid 自动分派
- 依赖 `cryptography>=42`
- 测试 114 → 122

### Changed

- README 增加「消融与度量」「签名后端」两节

## [0.3.0] - 2026-11-23

补上「M0 只有规则子级」和「没有竞技场实验」两个最大缺口。

### Added

- \gh/llm.py\：LLM 子级适配器。\LlmChild\ 接收任意 \complete(prompt) -> str\ 传输函数，负责拼提示、抽 JSON、按 econstruction_schema\ 校验；失败抛 \ChildOutputError\（带原始文本与逐条错误）
- \gh/experiment.py\：G1 竞技场实验。多子级 × 多种子跑完整链路，输出胜率、均分、contested 比例，并和 \single\ / \majority\ 基线做配对比较
- \gh/evalstats.py\：新增 \ootstrap_pvalue- \scripts/run_experiment.py\：一键跑实验并写 uns/g1/experiment.json- 测试 102 → 114

### Changed

- README 增加「接真 LLM」「G1 实验」两节，模块表补 \llm.py\、\experiment.py
## [0.2.0] - 2026-11-23

项目改名 AGH，补齐命令行与 lint。

### Added

- `python -m agh` 入口与 `agh` 控制台脚本；`--refresh-anchor` 重建冻结层锚点
- ruff 配置（line-length 120，忽略中文全角标点的 RUF001-003）；CI 加 lint 步骤
- `py.typed` 标记；`SECURITY.md`；版本号一致性测试

### Fixed

- `bus.publish_batch`：批次大于去重窗口时 KeyError
- `governance.observe`：停车不幂等，`from_state` 记错
- `ledger.settle`：超预留未比较 `wall_ms`
- `arena.diversity_precheck`：两两距离重复计算，O(n³) → O(n²)

### Changed

- 包名 `agh-framework` → `AGH`；仓库与文档统一为 AGH
- 清理 55 处 lint 问题（未用导入、导入排序、可合并判断等）
- 测试 95 → 102

## [0.1.0] - 2026-11-23

首个版本：AGH v3.1 M0 垂直切片。

### Added

- `contracts`：骨架 / 契约 / 提交 / 重构模型，Pydantic v2，`extra=forbid`，硬化 JSON Schema（`allOf + contains` 表达必需项）
- `crypto`：HMAC 网关签名与验签顺序、污点传播、结算签名与 judge 版本校验
- `bus`：去重 + 幂等 + 期望序号的总线抽象与进程内实现
- `ledger`：预算预授权、幂等结算、超预留违规、过期回收
- `frozen`：冻结层清单与目录外签名锚点，自引用拒绝
- `arena`：校准置信、垂直一致性、覆盖率、硬过滤、多样性预检、异议判定、纯函数仲裁
- `gate`：写入门、检索门选择完整性、提升门、复用门
- `governance`：八状态机与 T0/T1/T2 分级、劣化停车
- `eventlog`：哈希链日志、L1 逐位重放、L2 统计等价
- `evalstats`：配对 bootstrap、Holm、Cohen's d
- `pipeline`：M0 编排与 reducer；`scripts/run_m0.py` 一键复现
- 99 条测试；冻结配置（thresholds / risk_model / phase_gates / go_no_go）
- 文档：实现报告、引用核验、NATS 与仓库核验

### Known limitations

- 子级是规则重构器，未接 LLM
- 总线为进程内实现，NATS 适配器未写
- HMAC 开发密钥仅限本地
- G1 竞技场实验与 9 组消融尚未做
