# 代码精简：从「每加一个功能就新开一个文件」到有门槛

> 5.6.0 的一部分。这一轮不是加功能，是收债。

## 一、动手前先量

| 项 | 数字 |
|---|---|
| 源码 | 21,251 行 / 85 模块 |
| 测试 | 10,244 行 / 88 文件 |
| `vulture` 未用定义 | 0 条 |
| 重复代码块（10 行窗口） | 8 组，且都是 `from pathlib import Path` 这类 |

**不是屎山，但是功能堆叠。** 没有死代码洪水，问题在别处。

## 二、真正的问题：六套题库各写一遍自检

`cases_v4` / `v5` / `v6` 各带一个 `if __name__ == "__main__"`，
里面查的东西几乎逐字相同：

```python
for c in CASES:
    m = c.material
    items = set(extract_items(m))
    probs = []
    if not (150 <= len(m) <= 280): probs.append(...)
    for k in c.key_items:
        if m.count(k) != 1: probs.append(...)
        if k not in items: probs.append(...)
    for i, a in enumerate(c.key_items):
        for b in c.key_items[i+1:]:
            if a in b or b in a: probs.append(...)
```

**更糟的是它们不一致**：

| 题库 | 查材料长度 | 查关键项个数 | 查关键项最短长度 | 有 `__main__` |
|---|---|---|---|---|
| v4 | 150~280 | 4~6 个 | 无 | 有 |
| v5 | 150~280 | 无 | 无 | 有 |
| v6 | 150~300 | 无 | ≥5 | 有 |
| v8 | 无 | 无 | 无 | **无** |

同一件事四种做法。v8 连自检都没有。

### 修法

新增 `agh/hive_check.py`：`check_corpus()` 一份实现，参数可选。
各题库保留自己的约束，但代码只有一份。

```python
print(check_corpus(CASES_V8, name="v8", min_len=5,
                   key_count=(5, 5), material_range=(150, 400)).summary())
```

四套题库现在都有统一自检，全部通过。

## 三、第二个问题：不知道哪套题库能用

六套题库散在六个文件里，`CASES` / `CASES_V2` / `CASES_V3` …… 调用方要自己记住：

- 哪套是权威的
- 哪套已作废
- 每套有什么缺陷

**`cli.py` 至今只认 `CASES`（V1，已确认泄题那套）**，这是历史遗留，新写实验的人很容易踩。

### 修法

新增 `agh/corpora.py`：一张表说清七套题库的状态。

| 题库 | 题数 | 关键项均长 | 状态 |
|---|---|---|---|
| v8 | 20 | 5.82 | **authoritative** |
| v6 | 20 | 5.67 | usable（但无噪声） |
| v5 | 40 | 2.20 | superseded |
| v4 | 24 | 2.96 | superseded |
| v3 | 30 | 3.17 | superseded（有长度泄漏） |
| V2 | 32 | 3.08 | superseded |
| V1 | 32 | 6.37 | **invalid（泄题）** |

`authoritative()` 返回当前该用的那套，`by_name()` 可查。

**顺带得到一个有用的观察**：只有 v6 / v8 的关键项均长 >5，
其余五套都 ≤3.2。这正是 `短语`（≤4 字）规则在旧题库上能白拿分的原因，
现在有测试钉住这一点。

## 四、删掉的真死代码

`agh/hive_credibility.py`（102 行）——没有任何地方 import，
docstring 自己写着「这里没有外部标签……不能证明自己有效」，也没有测试。
已删除。

**保留的两个：`hive_layers.py` 与 `hive_structure.py`（670 行）**

它们是层级（Hierarchy）四版尝试的最终形态，有完整的 `HiveLayer` / `abstract` /
`sharpen` / `run_layered_chain` 实现。虽然当前无调用路径，但**读它们是理解
「为什么 Hierarchy 在这个项目里失败」的唯一途径**。删掉等于删证据。

代价是：README 必须说明它们为什么留着，否则它们就是死代码。
已补说明，并加了测试强制这一点。

## 五、修了一个隐蔽的 bug

`agh/hive_compose.py` 开头带 **BOM（U+FEFF）**。

后果：任何 `ast.parse` 直接抛 `SyntaxError: invalid non-printable character U+FEFF`。
我自己的静态扫描工具就是这么崩的。已修，并加测试防止再出现。

## 六、加了 7 条防退化的门槛

`tests/test_code_hygiene.py`：

| 测试 | 含义 |
|---|---|
| `test_no_module_too_large` | 单模块 ≤1200 行 |
| `test_no_dead_modules` | AST 检测，没有 import 的模块要删 |
| `test_negative_evidence_modules_are_documented` | 保留的负面证据必须在 README 说明 |
| `test_no_bom_in_sources` | 不许有 BOM |
| `test_all_modules_parse` | 每个文件都能 ast 解析 |
| `test_corpus_modules_are_consistent` | 题库模块结构一致 |
| `test_public_modules_have_docstrings` | 模块必须有 docstring |

这些是**防止退化的下限，不是追求指标**。超了先问「是不是该合并/该删」，
而不是调高阈值。

## 七、没做什么，为什么

- **没有重构 `hive.py`（892 行）**：它的公开 API 从 v4.0 到现在一字未改，
  这是整个项目最稳的部分。动它风险大于收益。
- **没有拆 `hive_cases.py`（1010 行）**：其中 540 行是写死的题库数据，
  不是逻辑。拆成多个文件只会让「这套题在哪」更难找。
- **没有删 `CASES` / `CASES_V2`**：12 个测试文件在引用，
  删了要改一大片，而它们作为「已知有缺陷的题库」本身有对照价值。

## 八、结果

- 源码 21,251 → 21,361 行（**增加**了 110 行）
- 但：多了 2 个模块（`hive_check` / `corpora`），删了 1 个死模块
- 净效果是**结构变整齐**，不是行数变少

**精简不等于删代码。** 这一轮真实的收益是：
同一件事不再有四种做法，以及「哪套题库能用」从一个需要记忆的事变成一个可查询的事实。
