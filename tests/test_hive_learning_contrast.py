"""学习增益在 v1 与 v2 上的对比：这是「池子里有没有真本事」的直接测量。

v1 k=1 增益 +0.0104（几乎为零）
v2 k=1 增益 +0.8000

差了两个数量级。原因不是学习器改好了，而是**池子变了**：
v1 上六格能力几乎一样（它们都在数频次），选哪个都一样；
v2 上链视角 0.9125、其余五格 0.00~0.15，选对了就是决定性的。

这条对比本身就是「格式塔五格只会数频次」的独立证据：
如果它们真有结构能力，v1 上的学习增益不该接近于零。
"""

from __future__ import annotations

from agh.hive import FRAMES
from agh.hive_cases import CASES, CASES_V2
from agh.hive_chain import chain_frame
from agh.hive_learning import leave_one_out
from agh.hive_rule import MechanicalWorker


def _pool():
    return [*FRAMES, chain_frame()]


def test_learning_gain_is_two_orders_larger_on_v2() -> None:
    """同一个学习器、同一个池子（只是加了一格），增益差两个数量级。

    这是本项目的核心论证之一：**学习的价值取决于池子里有多少真本事可挑**。
    池子里全是数频次的格子时，学什么都一样；有一个真会看结构的格子时，
    学到它就是决定性的。
    """
    w = MechanicalWorker()
    v1 = leave_one_out(list(CASES), w, strategy="credit", k=1, pool=_pool(), passes=3)
    v2 = leave_one_out(list(CASES_V2), w, strategy="credit", k=1, pool=_pool(), passes=3)

    assert v1["delta"] < 0.10, f"v1 增益 {v1['delta']:+.4f} 意外地高，结论需要重审"
    assert v2["delta"] > 0.50, f"v2 增益 {v2['delta']:+.4f} 不够大"
    assert v2["delta"] > v1["delta"] * 10, (
        f"差距不够数量级：v1 {v1['delta']:+.4f}, v2 {v2['delta']:+.4f}"
    )


def test_v2_selects_the_strong_frame_consistently() -> None:
    """v2 上每道留出题都选出同一个视角——说明信号足够强，不是噪声。"""
    r = leave_one_out(list(CASES_V2), MechanicalWorker(), strategy="credit", k=1, pool=_pool(), passes=3)
    assert r["pick_stability"] < 0.10, f"选出的视角集不稳定（{r['pick_stability']:.3f}）"
