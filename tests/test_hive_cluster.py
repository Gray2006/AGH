"""变体收束（`hive_cluster`）的测试。

## 解决什么

v5.22.0 定位的缺陷：背景段把同一个词说四遍，切分器从不同句子切出
`目录结构` / `目录结构改` / `目录结构评审` 等变体，各占一个名额；
关键项只说一次，只切出一两个碎片。名额被背景词的变体吃光。

gx-01 实证：6 个名额 4 个被 `目录结构` 的变体占掉，关键项只进 1 个。

更麻烦的是 Jaccard 独特性信号**帮倒忙**——这些变体字面不同、看起来独特，
反而被奖励各占一名额。

## 实测效果（v5.23.0）

| 题库 | 收束前 | 收束后 | 逐题 |
|---|---|---|---|
| v3（30 题） | 0.0759 | 0.1041 | 5 胜 / **0 负** / 25 平 |
| v9（12 题） | 0.0559 | 0.0711 | 1 胜 / **0 负** / 11 平 |
| v8（20 题） | 0.0000 | 0.0400 | 4 胜 / **0 负** / 16 平 |

关键不是均值涨了，是**零负**。而且输出项总数不变（v3 214 -> 214），
说明它没有靠「少报几项」虚抬精度，只是把被变体占掉的名额让给了别的候选。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v9 import CASES_V9
from agh.hive import HiveConfig, run_hive_chain
from agh.hive_cluster import MIN_ROOT, cluster, dedupe_variants
from agh.hive_rule import MechanicalWorker


def test_variants_collapse_to_one() -> None:
    """同一词根的多个碎片收成一个。"""
    got = dedupe_variants(["目录结构改", "链路上依次", "目录结构", "两版", "缓冲池", "目录结构评审"])
    assert got == ["目录结构", "链路上依次", "两版", "缓冲池"]


def test_unrelated_items_are_not_merged() -> None:
    """没有包含关系的不许合并——这是最容易做错的地方。

    `缓冲池` 和 `缓冲器` 共享两个字，但讲的是不同的东西。
    只按字符重叠合并会把它们并掉，那是错的。
    """
    got = dedupe_variants(["缓冲池", "缓冲器"], keep="first")
    assert len(got) == 2, f"不该合并，实际并成了 {got}"
    assert set(got) == {"缓冲池", "缓冲器"}


def test_short_items_do_not_merge() -> None:
    """2 字词不参与变体判定。

    `数据` 在 `数据结构` 和 `数据流` 里都出现，但它们该不该合并
    取决于上下文，本模块无法判断。所以设 MIN_ROOT=3。
    """
    assert MIN_ROOT == 3
    got = dedupe_variants(["数据", "数据结构", "数据流"])
    assert len(got) == 3, f"短词不该触发合并，实际 {got}"


def test_order_is_preserved() -> None:
    """保持相对顺序——调用方靠这个顺序做轮转分配名额。"""
    items = ["甲丙丁", "乙", "丙丁戊", "甲丙丁改"]
    got = dedupe_variants(items)
    # 收束后仍应是原顺序的子序列
    idx = [items.index(x) for x in got]
    assert idx == sorted(idx), f"顺序被打乱：{got}"


def test_cluster_groups_by_root() -> None:
    """同一词根的进同一簇，无关的各自成簇。

    簇的顺序按「簇根长度」升序（短的先成为簇根），
    所以这里不假设 `目录结构` 一定排第一——`缓冲池` 只有 3 字，更短。
    """
    cl = cluster(["目录结构", "目录结构改", "缓冲池"])
    assert len(cl) == 2, f"应当分成 2 簇，实际 {cl}"
    # 找出含「目录结构」的那一簇
    group = next(c for c in cl if "目录结构" in c)
    assert "目录结构改" in group, "变体没被收进同一簇"
    assert group[0] == "目录结构", f"簇根应是最短形态，实际 {group[0]}"


def _f1(fig, keys) -> float:
    fig, keys = set(fig), set(keys)
    if not fig or not keys:
        return 0.0
    tp = len(fig & keys)
    p, r = tp / len(fig), tp / len(keys)
    return 2 * p * r / (p + r) if p + r else 0.0


def _run(cases, dedupe: bool) -> list[float]:
    w = MechanicalWorker()
    cfg = HiveConfig(max_rounds=3, dedupe_variants=dedupe)
    return [_f1(run_hive_chain(c.material, [w], cfg=cfg).final.foreground, c.key_items) for c in cases]


def test_dedupe_never_hurts_on_v3() -> None:
    """v3 上收束不产生任何负例。这比均值提升更有说服力。"""
    a, b = _run(CASES_V3, False), _run(CASES_V3, True)
    worse = [(i, x, y) for i, (x, y) in enumerate(zip(a, b, strict=True)) if y < x - 1e-9]
    assert not worse, f"收束让这些题变差了：{worse}"
    assert sum(b) > sum(a), "收束没有带来任何提升，机制可能没生效"


def test_dedupe_never_hurts_on_v9() -> None:
    a, b = _run(CASES_V9, False), _run(CASES_V9, True)
    worse = [(i, x, y) for i, (x, y) in enumerate(zip(a, b, strict=True)) if y < x - 1e-9]
    assert not worse, f"收束让这些题变差了：{worse}"


def test_dedupe_does_not_shrink_output() -> None:
    """收束不能靠「少报几项」虚抬精度。

    如果它让输出变短，精度会自然上去而召回不动，那是假收益。
    实测 v3 总输出项数 214 -> 214 不变。
    """
    w = MechanicalWorker()
    na = sum(
        len(run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3)).final.foreground) for c in CASES_V3
    )
    nb = sum(
        len(
            run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3, dedupe_variants=True)).final.foreground
        )
        for c in CASES_V3
    )
    assert nb == na, f"输出项数变了：{na} -> {nb}，收益可能来自少报而不是选对"


def test_dedupe_is_off_by_default() -> None:
    """默认必须关闭，否则所有历史数字会静默改变。"""
    assert HiveConfig().dedupe_variants is False
