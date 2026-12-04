"""两个缺口缺陷的修复：判据方向、去重与「只报缺的」。

## 修的什么

### 1. `_gap_hit` 判据方向反了

原实现：

    any(k in blob for k in keywords)

`k` 是人工标注的**整句**（「被 kill 之后请求文件由谁清理」），
`blob` 是报出的缺口拼串。而机械格子报出的是**术语词**（`kill`、`results`）。
整句永远不会出现在短词串里，**结构性不可能命中**。

实测：原判据 V1 上 0/32；改成双向后 13/32（40.6%），
再去重与排除 figure 后 16/32（50.0%）。

**之前所有 `gap_recall` 记的 0 都是判据失效，不是机制失效。**
这和「查 agreed_figure 得出合并零命中」是同一类错误：评测口径错了，
让人把「测不出」当成「没有」。

### 2. 缺口重复 + 报了不该报的项

- 同一句被多个视角各读一遍，句内没去重 -> 同一批词重复出现
  （一题里 `make_context` 出现 5 次）
- `items` 是全量候选，原实现把「缺口句里出现的所有项」都报出来，
  包括已经选为图形主体、根本没缺的那些。缺口只该报「缺的」。
"""

from __future__ import annotations

from agh.hive import FRAMES
from agh.hive_cases import CASES, CASES_V2
from agh.hive_experiment import _gap_hit
from agh.hive_rule import MechanicalWorker

W = MechanicalWorker()


def test_gap_hit_is_bidirectional() -> None:
    """报出的**术语词**出现在人工标注**句子**里，也算看见。

    这是原先测不出来的那个方向：`kill` in 「被 kill 之后请求文件由谁清理」。
    """
    assert _gap_hit(("kill",), ("被 kill 之后请求文件由谁清理",))
    assert _gap_hit(("请求文件",), ("被 kill 之后请求文件由谁清理",))
    # 原方向仍然有效：标注片段出现在报出串里
    assert _gap_hit(("缺参数时提示文本",), ("缺参数时提示文本",))


def test_gap_hit_rejects_unrelated() -> None:
    """不相关的不能误判为命中。"""
    assert not _gap_hit(("完全无关",), ("被 kill 之后请求文件由谁清理",))
    assert not _gap_hit((), ("有标注",))


def test_no_duplicates_within_a_cell() -> None:
    """单个视角内部不能有重复缺口。"""
    for c in CASES[:8]:
        for f in FRAMES:
            gaps = W.read(c.material, f).gaps
            assert len(gaps) == len(set(gaps)), f"{c.case_id}/{f.name} 有重复: {gaps}"


def test_gaps_do_not_repeat_figure() -> None:
    """已经被选为图形主体的项，不该再报成缺口。"""
    violations = []
    for c in CASES[:8]:
        for f in FRAMES:
            r = W.read(c.material, f)
            overlap = set(r.gaps) & set(r.figure)
            if overlap:
                violations.append((c.case_id, f.name, overlap))
    assert not violations, f"缺口与图形重叠：{violations[:3]}"


def test_gap_hit_rate_is_not_zero() -> None:
    """V1 上的缺口命中率必须显著大于 0。

    **这条是防止判据再被写反**：原实现在这里恒为 0，
    看起来像「机制完全不行」，其实是评测代码错。
    """
    hit = 0
    for c in CASES:
        outs: list[str] = []
        for f in FRAMES:
            outs.extend(W.read(c.material, f).gaps)
        if _gap_hit(tuple(outs), c.open_gaps):
            hit += 1
    assert hit >= len(CASES) // 4, f"V1 命中 {hit}/{len(CASES)}，判据可能又反了"


def test_v2_gap_hit_is_known_bad() -> None:
    """V2 上命中率仍是 0——**已知限制，如实钉住**。

    V2 的材料里缺口标记词很少，5 个视角有 13/32 题报出空缺口。
    这是真实的能力缺口，不是判据问题（判据修好后 V1 已到 50%）。
    如果哪天 V2 提升了，说明缺口检测真的进步，应当更新文档。
    """
    hit = 0
    for c in CASES_V2:
        outs = []
        for f in FRAMES:
            outs.extend(W.read(c.material, f).gaps)
        if _gap_hit(tuple(outs), c.open_gaps):
            hit += 1
    assert hit == 0, f"V2 命中 {hit}，超出预期——若真的改进了，请更新本测试与文档"
