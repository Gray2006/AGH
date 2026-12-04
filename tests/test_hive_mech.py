"""机制缺口信号：密度可用，疑问不可用。

## 这个模块解决了一半问题

**能用的**：密度信号可以判断「一份材料有没有把机制写清楚」。
实测 v9（散文）密度系统性低于 v3（列举式），符合事实。

**不能用的**：`questions()` 产出的疑问是碎片拼接。
`少决定 和 时走预热爬坡期 之间怎么衔接` —— 这不是疑问，这是两个切碎的动词短语。

v3 上孤立零件 363 个，只有 6% 跟关键项有关（94% 是噪声或碎片）。

## 为什么记录这些测试

如果不把「不能用」钉住，下次会有人（包括我）只看到密度信号成立，
就当成「缺口检测解决了」。这个项目已经踩过五次这种坑：
指标好看，实质没变。

详见 `docs/mechanism-gap-not-solved.md`。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v9 import CASES_V9
from agh.hive_mech import mechanism_gap


def test_density_separates_related_from_unrelated() -> None:
    """字母验证：写了关系的材料密度高，只有零件的密度低。

    这是模块的核心判据，必须成立。
    """
    with_rel = "写入链路上依次是缓冲池、刷盘线程、旧段，三者串行推进。缓冲区满之后才轮转。"
    no_rel = "系统里有缓冲池、刷盘线程、旧段回收器、校验拦截点和配额登记表这五样东西。"
    a, b = mechanism_gap(with_rel), mechanism_gap(no_rel)
    assert a.density > b.density, f"密度没区分开：{a.density:.2f} vs {b.density:.2f}"
    assert b.is_gappy, "只有零件的材料没被判为 gappy"
    assert not a.is_gappy, "写了关系的材料被误判为 gappy"


def test_density_is_lower_on_prose_corpus() -> None:
    """v9（散文）的机制密度应当系统性低于 v3（列举式）。

    这条同时钉住一个事实：v9 写得更散，不是检测器坏了。
    """
    d3 = [mechanism_gap(c.material).density for c in CASES_V3]
    d9 = [mechanism_gap(c.material).density for c in CASES_V9]
    m3, m9 = sum(d3) / len(d3), sum(d9) / len(d9)
    assert m9 < m3, f"v9 密度 {m9:.2f} 未低于 v3 {m3:.2f}"


def test_known_bad_orphan_quality() -> None:
    """**钉住已知缺陷**：孤立零件绝大多数不是真零件。

    以「跟关键项有关」为代理，v3 上只有 6%。如果这条突然变高，
    说明切分或过滤改进了，应当更新 docs/mechanism-gap-not-solved.md。
    """
    tot = key = 0
    for c in CASES_V3:
        for o in mechanism_gap(c.material).orphans:
            tot += 1
            if any(o == k or o in k or (len(k) >= 3 and k in o) for k in c.key_items):
                key += 1
    assert tot > 0, "没有孤立零件，测试前提变了"
    ratio = key / tot
    assert ratio < 0.25, (
        f"孤立零件中真零件比例 {ratio:.0%}，超出预期。"
        "若切分/过滤真的改进了，请更新文档并放宽这条。"
    )


def test_questions_are_produced_but_not_trusted() -> None:
    """疑问能生成，但**不保证可用**。

    这条只验证接口不崩、数量对，**不验证质量**——
    质量问题是已知缺陷，不用测试掩盖它。
    """
    c = CASES_V9[1]
    g = mechanism_gap(c.material)
    assert g.is_gappy, "gs-02 应当被判为 gappy（密度 0.08）"
    qs = g.questions(limit=2)
    assert 0 < len(qs) <= 2, f"疑问数量异常：{len(qs)}"
    for q in qs:
        assert "怎么衔接" in q or "接在哪一环" in q


def test_background_noise_leaks_into_parts() -> None:
    """**钉住第二个已知缺陷**：背景噪声会漏进零件集合。

    `background_sentences` 按句过滤，但 `extract_items` 跨句切分，
    所以背景残片仍会进来。修这个需要词性信息，当前做不到。
    """
    c = CASES_V3[0]  # gx-01，背景围绕「目录结构」
    g = mechanism_gap(c.material)
    leaked = [p for p in g.parts if "目录" in p]
    assert leaked, (
        "背景项没有漏进零件集合——若真的修好了，请更新 "
        "docs/mechanism-gap-not-solved.md 并删掉这条"
    )
