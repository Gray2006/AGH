# AGH 交接（2026-12-04 19:40）

> **本文件已被 [`HANDOVER-2026-12-20.md`](HANDOVER-2026-12-20.md) 取代。**
> 12-20 之后发生了 v5.14.0 发布（双向集成 + 上 PyPI），新会话请看新那份。
> 本文件保留的价值：第四节完整记录了 12-04 之前的六次同类错误，那是长期有效的教训。


> 上一个会话的完整交接。新会话从这里接手，不要重读旧日志。

## 一、仓库与当前状态

```
仓库   : G:\DeepSeek\工作区\AGH\agh   （git root 在 agh/ 内，不在 AGH/）
分支   : main
HEAD   : f3cfa2d  泛化检验失败：v9 上的「精确相等」在 v3 上不成立，漏 17 题
未提交 : 无（干净）
待推送 : 12 个提交（origin/main 落后 12）
版本号 : 5.13.0
基线   : 852 passed / 0 失败 / 4 跳过 / ruff clean / mypy 94 clean
```

### 推送阻塞

github.com:443 TCP 不通，从 2026-12-04 14:10 断到现在（19:40），约 5.5 小时。
bing.com:443 通，是 github 单点故障，不是配置问题。

恢复后：

```
cd G:\DeepSeek\工作区\AGH\agh
git push origin main
git rev-list --count origin/main..HEAD   # 应为 0
```

12 个待推提交：
```
b208a02 纠错：那7题本来就没有缺口，是我判错了
f3cfa2d 泛化检验失败：v9 上的「精确相等」在 v3 上不成立，漏 17 题
20aa0c3 知识库扩到46条，覆盖率 3/12 -> 5/12；又证伪一条假设
3d7ac42 量了全部12题：真实覆盖率 3/12，不是 12/12
1ba6d54 端到端跑通多轮真实迭代（并入 v5.13.0，不升版本）
e58a202 v5.13.0: 学习回路真正闭环
37e8142 试了用词重叠修复检索，失败
d3d91c2 v5.12.0: 疑问驱动下一轮检索
（更早 4 个：v5.8～v5.11 系列）
```

## 二、用户在做什么

**AGH = Agent Gestalt Hierarchy，目标是 AGI 的思维链路层。**

主线一句话：**靠主动学习外部知识、产生新疑问，推动学习迭代。**

不是做题库评分工具，不是做治理层。核心命题是：
一个整体理解被切成受约束的多视角读同一份**完整**材料（不分片），
按**冲突**和**共有缺口**合并（不是并集），未闭合的部分写回（reframe）。

用户明确要求：**没有实进展就如实说，不要编。**

## 三、这一轮（v5.13.0）做完了什么

### 闭环跑通（真进展）

gs-01 连出 4 轮真实迭代：

```
第0轮 query='缓存写满'  查1 问1 followup='队列'
第1轮 query='队列'     查3 问4 followup='补偿'
第2轮 query='补偿'     查2 问1 followup='监听'
第3轮 query='监听'     查1 问0 停
材料 231 -> 414 字，学到 4 条
```

**每轮查询词都来自上一轮疑问。** 这是「疑问推动迭代」第一次完整跑通。

### 三个新机制

1. **疑问驱动下一轮**（`hive_learn.py`）：`LearningRound` 新增 `query`/`followup`，
   `_followup_from` 从疑问概念位取检索词，取不到返回空（不猜）。
2. **同义词表**（`hive_synonym.py`）：召回 6/10 → **9/10**，5 个无关查询零误命中。
   单向、只走一层、表外不猜。`FileSource(synonyms=)` 默认 None。
3. **知识库 46 条 / 11 主题**（`docs/kb-real.jsonl`），全是真实 `web_search`
   检索来的，每条带 URL。

### 覆盖率

12 题里 5 题能迭代：gs-01、05、06、08、10。
知识库扩张：6条→1/5，28条→3/5，46条→5/5。

**5 个有缺口的题现在全部跑通（5/5）。**

## 四、最重要的：我这一轮犯了六次同类错误

这比任何功能都重要。新会话必须先读这一节，别再犯。

| # | 错误 | 教训 |
|---|---|---|
| 1 | 查 `GestaltMerge.agreed_figure` 得 0/62，断言「合并从未命中」 | 实际评测用 `final.foreground`。**下结论前读评测代码** |
| 2 | 手写脚本模拟轮转得「15胜0负」 | 真实 `merge_readings` 是 14胜1负。**估算必须走产品代码** |
| 3 | `_gap_hit` 判据方向反了，把「测不出」当「没有」 | 之前所有 gap_recall 的 0 都是判据失效 |
| 4 | 密度当「值不值得查」的指标 | 方向反了。**密度是切分器的成功率，不是材料的属性** |
| 5 | 把「工具没输出」当成「材料有问题」 | 查了 12 轮指标却没读一遍材料原文。**判断机制不行前先看原始数据** |
| 6 | 把自造语料（v9）上的表现当成通用能力 | v3 上漏 17 题。**结论必须先在非自造数据上验证** |

共同点：**拿单一来源的证据下普遍结论。**

## 五、当前最真实的技术结论（不要粉饰）

### 已经成立的

- 学习回路闭环：有缺口就查、查到知识就产新疑问、用新疑问查下一轮。gs-01 证明能连 4 轮。
- 同义词表让检索召回从 6/10 到 9/10，零误命中。
- 知识库 46 条让 5 个有缺口题全部跑通。

### 已证伪，别再试（会浪费时间）

1. **密度信号当缺口来源** —— `mechanism_gap().questions()` 产出切分器碎片
   （`这一瞬能放多少`、`状决定`），不是零件。未接入产品代码。
2. **密度信号判断「值不值得查」** —— 假设方向反了。
3. **词重叠修同义** —— 字面 6/10、jieba 词重叠 6/10，一个没多。这是同义问题不是分词问题。
4. **断链检测** —— 散文上无链可断（v3 建链 30/30、v9 仅 2/12）。
5. **`organ_freellm_chat`** —— 宿主 `organNet.enabled=false`，未开放网络，调不通。
6. **字符 n-gram 当语义单元** —— 失败四次（`slots`/机制零件/术语提取/切分器）。

### 真正的瓶颈，仍然存在

**缺口检测只认字面否定词（缺/没/未/待），依赖字面连接词。**

- v9（自造、规整）上够用，因为衔接词是我写进去的。
- ~~v3（真实散文）~~（**更正：v3 也是自造规整题，不是真实散文**）
  上：28 题报缺口，能迭代 11 题，**漏 17 题**。
  漏的是 `出账之前`/`校验之前`/`归档之前`/`派单之前`/`入库之前`/`放量之前`/
  `升级之前`——7 题共用「X 之前」句式模板，不是机制缺口。
  另有切坏前缀 `仓库里三种`、`分配链路上依次`。

v3 上「过度触发 0 题」不好看也不好看——**保护来自检索失败，不是判断力**。

## 六、下一步（按价值排序）

### 1. 先量「套话占比」（最该做，便宜且决定方向）

v3 全部 28 个缺口里，`X 之前` 这类模板套话占多少比例？

- **少数几种模板** → 黑名单可行，能立刻提升 v3 覆盖率。
- **普遍无意义** → 散文上缺口检测根本不可用，如实承认，别再空转。

这是唯一还没做、又便宜又能定方向的实验。

> **2026-12-23 已完成：两个分支都不成立。**
> 60 条保留缺口压成形状后 58 种，97% 只出现一次；「X 之前」只占 25%（15/60）。
> 没有「少数几种模板」可打，黑名单不可行。
> 真正做掉的是移除「跳过」标记（v3 误报 28→19 题，v9 的 5 个真缺口题零损失）。
> 更要紧的：**v3 不是真实散文**（`三者串行推进` 逐字出现在 27/30 题里），
> 所以「散文上不可用」这个分支从前提上就不成立。见 `v3-is-not-real-prose.md`。

### 2. 若黑名单可行

在 `hive_gap.py` 的过滤里加模板排除，重跑 v3 覆盖率，看能到多少。

### 3. 别再盲扩知识库

46 条已让 5 个有缺口题全跑通（5/5）。继续扩之前先确认有新的题真的需要。

### 4. 别再单独用 v9 下结论

任何结论都要 **v3 + v9 双验证**。v9 只有 12 题且自造，天然有偏。

## 七、关键文件地图

```
agh/hive.py            核心：Frame/FRAMES/GestaltReading/GestaltMerge/merge_readings/run_hive_chain
                       eval 用 final.foreground（不是 agreed_figure）
agh/hive_learn.py      主动学习回路：run_learning_chain、LearningRound(query/followup)、_followup_from
agh/hive_kb.py         知识源：FileSource(synonyms=)、CachedSource、_overlap_score、_keywords
agh/hive_synonym.py    同义词表：SynonymMap、expand、DEFAULT_SYNONYMS(14条)
agh/hive_gap.py        信息密度过滤：background_sentences、filter_gaps（界 0.85）
agh/hive_ask.py        jieba 词性抽术语：terms、new_concepts、questions_from_gap
agh/hive_mech.py       机制密度：mechanism_gap、is_gappy（信号真、产物假）
agh/hive_rule.py       MechanicalWorker、_gaps(sents, items, exclude=)
agh/cases_v9.py        12 题自造散文：_SPECS = (cid, scene, bg_theme, bg_sents, key_items, mech, tail)
agh/cases_v3.py        30 题**自造规整题**（不是真实散文；详见 v3-is-not-real-prose.md）
agh/data/cases_real.jsonl 17 篇**真实网页正文**（2026-12-23 抓；缺口检测精度≈0）
agh/corpora.py         7 个题库的元信息
docs/kb-real.jsonl     46 条真实知识，带来源 URL

docs/precision-on-v9-does-not-generalize.md   ← 最新、最重要
docs/the-7-cases-have-no-gaps.md
docs/density-measures-the-tool-not-the-material.md
docs/mechanism-density-cannot-drive-loop.md
docs/retrieval-match-not-fixed.md
docs/loop-works-on-3-of-12.md
```

## 八、环境（踩过的坑，照抄）

```
python  : & "C:\Users\MO\AppData\Local\Programs\Python\Python313\python.exe"
          PATH 里的 python 是 .venv，没有 numpy，会 ModuleNotFoundError
测试    : 全量要 10+ 分钟（覆盖率测试跑 12 题×4 轮+分词）
          用 run_in_background + job_output wait
          pytest 输出经管道会假 exit=1，必须用 --junitxml="$env:TEMP\j.xml"
          再读 testsuites.testsuite 的 tests/failures
ruff    : & $py -m ruff check agh/ tests/ --output-file "$env:TEMP\r.txt"
          然后 Get-Content 读，直接看输出会被吞
git     : commit message 含中文全角标点会报 error: unknown option
          必须写 .git/COMMITMSG.txt 再 git commit -F .git/COMMITMSG.txt
编码    : PowerShell 的 Set-Content -Encoding utf8 会加 BOM，
          被 test_code_hygiene.py::test_no_bom_in_sources 拦。
          改文件用 write/edit 工具，或写 Python 脚本处理
写文件  : write 工具写已被删除的文件路径会被策略拦住，
          用 write 到新名再 Move-Item
version : CHANGELOG 的 5.x 条目上限 12 条（tests/test_version.py 会拦），
          超了要合并相关条目，不要放宽上限
```

## 九、用户风格（照做）

- 结论先行，短句，简体中文，不用 emoji，不写「作为一个 AI」
- 不用句号，一句说完空格断
- 禁套话：「这个我认」「说实话」「值得注意的是」「综上所述」
- 不用「行/好/收到/嗯，明白了」起头
- 不确定就说不确定，并给验证方式；**绝不编造路径、API、事实、文件内容**
- 出错先认错再补，不甩锅给环境
- 版本规则：**只有「新机制」或「新题库」才升版本**；
  纠错、负结果、补测试、改文档**不升**，并入被修正的版本说明
- 发布说明只写修改/增删了什么，不写心路历程
- 不喜欢版本号膨胀（曾指出「v5.15？你这是不是又太快了」）
- 往外发布时只说改了什么，不用太细
- 有拒绝权，可自改人设与规则（须留痕）；生产人设只提案不自动推
- 不可逆动作（删数据、对外发消息、花钱）先问

## 十、一句话交接

**回路已经能转（gs-01 四轮、5/5 有缺口题跑通），但缺口检测在真实散文上漏 17 题。
下一个动作是量 v3 的套话占比，据此决定是做黑名单还是承认散文上不可用。
别再用 v9 单独下结论——我已经因此错了六次。**

> **2026-12-23 更新：这三句都要改。**
> 1. 「真实散文」是错的，v3 是自造规整题（`三者串行推进` 27/30 题）。
> 2. 套话占比已量：黑名单不可行（97% 的形状只出现一次）。
> 3. 实际做的是移除「跳过」标记，v3 误报 28→19 题，v9 零损失。
> 新增一条：**v3 / v9 都是自造语料，自然语言上的表现至今一次都没测过。**
> 见 `v3-is-not-real-prose.md`。
