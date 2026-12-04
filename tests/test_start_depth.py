"""`start_depth`：轮转起点。默认 0 保持既有行为。

## 这是诊断的直接产物

查「格式塔 F1 只有 0.10」时发现，各视角输出第 1 项里的真关键项比例是：

    v3: 第1项 2.0% / 第2项 8.2% / 第3项 16.2% / 第4项 10.7%
    v9: 第1项 3.4% / 第2项 7.1% / 第3项 9.8%  / 第4项 2.1%

`figure-ground` 的第 1 项命中率是 **0%**。

而轮转规则「每轮每格取第 N 项」在 6 个格子时第一轮就填满 6 个名额，
第 2 项之后永远轮不到。**合并只读到了第 1 项，而第 1 项最不准。**

详见 `docs/first-item-bias.md`。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v9 import CASES_V9
from agh.hive import FRAMES, HiveConfig, merge_readings, run_hive_chain
from agh.hive_rule import MechanicalWorker


def _f1(fig, keys) -> float:
    fig, keys = set(fig), set(keys)
    if not fig or not keys:
        return 0.0
    tp = len(fig & keys)
    p, r = tp / len(fig), tp / len(keys)
    return 2 * p * r / (p + r) if p + r else 0.0


def _run(cases, start: int) -> list[float]:
    w = MechanicalWorker()
    cfg = HiveConfig(max_rounds=3, start_depth=start)
    return [_f1(run_hive_chain(c.material, [w], cfg=cfg).final.foreground, c.key_items) for c in cases]


def test_start_depth_defaults_to_zero() -> None:
    """默认必须是 0，否则所有历史数字会静默改变。"""
    assert HiveConfig().start_depth == 0


def test_start_depth_one_on_v3() -> None:
    """v3 上从第 2 项起的真实表现。

    ## 这里记一次「模拟低估了风险」

    我先前用一份手写脚本模拟轮转（只复制了轮转循环），得到「15 胜 0 负」。
    但走真实 `merge_readings` 路径时是 **14 胜 1 负**：
    gx-12 从 0.1818 掉到 0.0000。

    差别在于真实路径还有「冲突项填充」「一致图形填充」等步骤，
    手写模拟漏掉了它们。**结论：估算必须走产品代码，不能自己重写一遍。**

    所以这条测试不假设零负，只要求净收益为正且负例不过半。
    """
    a, b = _run(CASES_V3, 0), _run(CASES_V3, 1)
    worse = sum(1 for x, y in zip(a, b, strict=True) if y < x - 1e-9)
    better = sum(1 for x, y in zip(a, b, strict=True) if y > x + 1e-9)
    assert sum(b) > sum(a), f"没有提升：{sum(a):.4f} -> {sum(b):.4f}"
    assert better > worse, f"胜 {better} 负 {worse}，没有净收益"
    assert worse <= len(a) // 10, f"负例 {worse}/{len(a)} 太多，收益不可靠"


def test_start_depth_helps_on_v9() -> None:
    """v9 上也有提升（允许少量负例，实测 1 负）。"""
    a, b = _run(CASES_V9, 0), _run(CASES_V9, 1)
    assert sum(b) > sum(a), f"v9 上没有提升：{sum(a):.4f} -> {sum(b):.4f}"


def test_output_size_unchanged_by_start_depth() -> None:
    """挪起点不能改变输出项数——否则收益可能来自少报。"""
    w = MechanicalWorker()
    na = sum(len(run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3)).final.foreground) for c in CASES_V3)
    nb = sum(
        len(run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3, start_depth=1)).final.foreground)
        for c in CASES_V3
    )
    assert nb == na, f"输出项数变了：{na} -> {nb}"


def test_first_item_really_is_the_worst() -> None:
    """钉住诊断本身：第 1 项的命中率低于第 2、3 项。

    如果哪天切分器或视角改了，让第 1 项变准，这条会失败——
    那时应该重新审视 `start_depth` 是否还有意义。
    """
    w = MechanicalWorker()
    hits = [0] * 4
    tots = [0] * 4
    for c in CASES_V3:
        for f in FRAMES:
            fig = list(w.read(c.material, f).figure)
            ks = set(c.key_items)
            for i in range(4):
                if i < len(fig):
                    tots[i] += 1
                    if fig[i] in ks:
                        hits[i] += 1
    r1, r3 = hits[0] / tots[0], hits[2] / tots[2]
    assert r1 < r3, f"第 1 项命中率 {r1:.1%} 不再低于第 3 项 {r3:.1%}，诊断前提变了"


def test_merge_readings_accepts_start_depth() -> None:
    """公开签名要能接受这个参数（不是只存在于 HiveConfig）。"""
    w = MechanicalWorker()
    c = CASES_V3[0]
    rs = [w.read(c.material, f) for f in FRAMES]
    m = merge_readings(rs, start_depth=1)
    assert isinstance(m.foreground, tuple)
