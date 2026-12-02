"""合并的冗余诊断：distinct_report_count 与预算公式。

`foreground_budget` 的过程记录散射在注释里，这里用测试把结论钉住。
"""

from __future__ import annotations

from agh.hive import FRAMES, Frame, merge_readings
from agh.hive_cases import CASES_V2
from agh.hive_chain import chain_frame
from agh.hive_rule import MechanicalWorker


def _worker() -> MechanicalWorker:
    return MechanicalWorker()


def test_distinct_report_count_counts_unique_reports() -> None:
    """distinct 数的是**互不相同**的报法，不是格子数。

    v2 实测六格平均只有 3.47 种不同报法——三个弱视角报的是同一批噪声。
    这个数用来诊断「名额发给了重复意见」。
    """
    w = _worker()
    same = Frame(name="a", principle="A", figure_hint="x", ground_hint="y", question="z", mode="figure-ground")
    same2 = Frame(name="b", principle="B", figure_hint="x", ground_hint="y", question="z", mode="figure-ground")
    mat = CASES_V2[0].material
    m = merge_readings([w.read(mat, same), w.read(mat, same2)])
    assert m.n_cells == 2
    assert m.distinct_report_count == 1, "两个同 mode 的格子应算作 1 种报法"


def test_v3_has_less_redundancy_than_v2() -> None:
    """v3 的 distinct/n_cells 应高于 v2。

    v2 是单结构题库，五个格式塔视角报同一批噪声；v3 每题含多类结构，
    不同视角应看到不同东西。如果这条不成立，说明 v3 设计没起作用。
    """
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from gen_v3 import build

    from agh.hive_cases import HiveCase

    w = _worker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    six = [*FRAMES, chain_frame()]

    def ratio(mats: list[str], frames) -> float:
        vals = []
        for mat in mats:
            m = merge_readings([w.read(mat, f) for f in frames])
            vals.append(m.distinct_report_count / m.n_cells)
        return sum(vals) / len(vals)

    v2 = ratio([c.material for c in CASES_V2[:8]], six)
    v3cases = [
        HiveCase(case_id=str(c["case_id"]), material=str(c["material"]), key_items=tuple(c["key_items"]))
        for c in build()
    ]
    v3 = ratio([c.material for c in v3cases], [*six, order])

    assert v3 > v2, f"v3 冗余度没有改善：v3 {v3:.3f} vs v2 {v2:.3f}"


def test_budget_is_clamped_between_n_cells_and_twice() -> None:
    """预算必须夹在 [n_cells, 2*n_cells]。

    下限 n_cells：视角越多该看得越广。
    上限 2*n_cells：防止同视角复制时 agreement 虚高把预算撑开、精度崩掉。
    """
    w = _worker()
    mat = CASES_V2[0].material
    for n in (1, 2, 5):
        frames = [
            Frame(name=f"c{i}", principle="P", figure_hint="x", ground_hint="y", question="z", mode="proximity")
            for i in range(n)
        ]
        m = merge_readings([w.read(mat, f) for f in frames])
        assert m.n_cells <= m.foreground_budget <= 2 * m.n_cells, (
            f"n_cells={n} 时预算 {m.foreground_budget} 越界"
        )


def test_foreground_never_exceeds_budget() -> None:
    """foreground 长度不能超过 budget——预算就是它的定义。"""
    w = _worker()
    for case in CASES_V2[:8]:
        m = merge_readings([w.read(case.material, f) for f in [*FRAMES, chain_frame()]])
        assert len(m.foreground) <= m.foreground_budget
