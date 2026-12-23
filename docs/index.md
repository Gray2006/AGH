# AGH

**格式塔蜂巢思维链路**：一次整体理解拆成多次受限视角的读法，按「冲突」与「未闭合」合并，
没闭合的部分写回下一轮。治理层是这条链路的证据底座。

进化实验保留在[研究记录](research.md)里，不是主推。链路本身见[格式塔蜂巢](gestalt-hive.md)。

## 快速开始

```bash
pip install agh-gestalt
agh quickstart          # 30 秒看完整审计链路，不需要 key

# 或者接你自己的日志
agh import --from-jsonl my_log.jsonl
agh audit verify --log my_log.jsonl
agh ui --log my_log.jsonl

# 看蜂巢链路怎么读、怎么合
python -m agh hive --case gc-02 --rounds 3
python -m agh hive --compare --union
```

## 能做什么

| 命令 | 用途 |
|---|---|
| `agh hive` | 格式塔蜂巢思维链路（读法 / 对照实验） |
| `agh run` | M0 垂直切片 |
| `agh experiment` | 竞技场实验（含基线） |
| `agh ablation` | 9 组消融 |
| `agh evolve --mode meta` | 档案式进化 + 课程 |
| `agh verify` / `replay` | 校验日志 / 逐位重放 |
| `agh report` | 汇总所有运行结果 |

## 设计边界

- 读法这一层不判断语义对不对，只判断「有没有格子看见」和「格子之间有没有打架」
- 视角事先声明，不针对题目设计；改视角要重跑题库
- 规则格子的数字不能冒充模型收益
- 自报指标必须有验证器门控
- 进化只动受限参数，不做代码级自改（底座见 `selfmod` + `supervisor`）

完整限制见[状态交接](STATUS.md)与[证明了什么](what-it-proves.md)。

## 语料：哪些是真的，哪些是自造的

| 语料 | 性质 | 能用来做什么 |
|---|---|---|
| `data/cases_real.jsonl` | **真实网页正文**（17 篇，2026-12-23 抓取） | 只能测缺口检测，**无人工标注关键项，不能算 F1** |
| `cases_v3.py` (30 题) | 自造规整题（「写题时照抄」）| 分数评测；**别叫它「真实散文」** |
| `cases_v9.py` (12 题) | 自造规整题（省掉连接词）| 分数评测，样本小、有偏 |

已有实测结论：**真实散文上缺口检测报出 82%，过滤后剩 22 条，人眼判真缺口 0 条**。
见[真实散文上的缺口检测](gap-detection-on-real-prose.md)与
[v3 不是真实散文](v3-is-not-real-prose.md)。
