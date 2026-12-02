"""order 视角的分派必须生效，且不能被静默退回默认分支。

**背景**：`MechanicalWorker.read` 的 mode 分派里，`order` 分支曾经加过又丢了
（`git stash push agh/hive_rule.py` 把它一起带走），于是 `mode="order"`
一路落到 `else` 执行 `_figure_ground`。

后果不是崩溃，而是**悄无声息地算错**：
- order 与 figure-ground 分数完全相同（0.2636）
- order 的独占关键项恒为 0

这类 bug 不会让测试变红，只会让结论变假。所以要有测试专门盯着它。
"""

from __future__ import annotations

import sys
from pathlib import Path

from agh.hive import FRAMES, Frame
from agh.hive_cases import CASES_V2
from agh.hive_rule import MechanicalWorker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gen_v3 import build


def _order_frame() -> Frame:
    return Frame(
        name="order",
        principle="次序",
        figure_hint="必须先发生的项",
        ground_hint="顺序可调的项",
        question="谁必须在谁之前？",
        mode="order",
    )


def _fg_frame() -> Frame:
    return Frame(
        name="fg",
        principle="图形/背景",
        figure_hint="当前景的",
        ground_hint="退为背景的",
        question="哪个是图形？",
        mode="figure-ground",
    )


def test_order_mode_does_not_alias_figure_ground() -> None:
    """order 与 figure-ground 的输出不能完全相同——那说明分派没生效。

    这是最直接的回归检测：两个不同名字的视角给出同一串结果，
    必然是其中一个落到了默认分支。
    """
    w = MechanicalWorker()
    mats = [c.material for c in CASES_V2[:8]]
    mats += [str(c["material"]) for c in build()]
    same = 0
    for mat in mats:
        if w.read(mat, _order_frame()).figure == w.read(mat, _fg_frame()).figure:
            same += 1
    assert same < len(mats), f"order 与 figure-ground 输出在全部 {same} 道题上相同，分派失效"


def test_order_reports_hard_order_items() -> None:
    """order 必须报出带强制先后标记的句子里的项。"""
    w = MechanicalWorker()
    mat = "发布前必须先备份，备份完成才能删除旧数据。配色讨论了很多次。"
    fig = w.read(mat, _order_frame()).figure
    assert "备份" in fig, f"order 没报出约束句里的项：{fig}"


def test_order_has_exclusive_items_on_v3() -> None:
    """v3 上 order 必须有独占关键项（别的视角抓不到的）。

    修复前恒为 0。为 0 说明它要么没分派，要么报的东西完全被别人覆盖。
    """
    w = MechanicalWorker()
    order = _order_frame()
    pool = [*FRAMES, order]
    only = 0
    for c in build():
        keys = set(c["key_items"])  # type: ignore[arg-type]
        got = {f.name: set(w.read(str(c["material"]), f).figure) & keys for f in pool}
        for name, s in got.items():
            if name != "order":
                continue
            other = set().union(*[v for k, v in got.items() if k != "order"])
            only += len(s - other)
    assert only > 0, "order 在 v3 上没有独占关键项，分派或实现有问题"
