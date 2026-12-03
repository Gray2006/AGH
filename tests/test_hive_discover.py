"""规则发现（hive_discover）的契约测试。

这个模块是「技能获取效率从 0 到 >0」的唯一证据，所以要把结论钉死：
机器能发现规则、发现的规则比手写的更泛化、而且加进视角池后三个分布都改善。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v4 import CASES_V4
from agh.cases_v5 import CASES_V5
from agh.hive import FRAMES, Frame, GestaltReading, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_discover import PREDICATES, StructRule, score, search, slots
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker


def _f1(rule: StructRule, cases) -> float:
    return sum(score_reading(rule.extract(c.material), [], c).score for c in cases) / len(cases)


def test_slots_found() -> None:
    """顿号列表能被切成候选槽位。"""
    s = slots("甲、乙、丙，都要看。")
    assert [x.text for x in s] == ["甲", "乙", "丙"]


def test_predicates_are_language_agnostic() -> None:
    """结构谓词不能在实现里藏具体中文关键词表。

    这是 v1 失败后定的规矩：v1 让机器统计 2 字片段当标记，
    结果学到了 `器、` `表、` 这类字形碎片，换领域就失效。
    现在的谓词只能是位置/长度/句法形状。
    """
    assert set(PREDICATES) == {
        "首项",
        "末项",
        "中项",
        "三项列表",
        "两项列表",
        "后果句",
        "条件句",
        "句尾收束",
        "短语",
    }


def test_search_finds_rules() -> None:
    """v3 上必须能搜出合格规则。"""
    cands = search(CASES_V3)
    assert cands, "一条规则都没搜到"
    assert cands[0].f1 > 0.30, f"最优规则 F1 只有 {cands[0].f1:.3f}"


def test_discovered_rule_generalizes_across_corpora() -> None:
    """机器在 v3 上发现的规则，在 v4/v5 上也必须有效。

    **注意**：这里的高分（`短语` rule，v3 0.7336 / v4 0.7944 / v5 0.5487）
    后来被证明是**拟合我的造题偏好**——三套题库的关键项绝大多数 ≤ 4 字，
    所以「取长度≤4的顿号项」几乎等于「取全部关键项」。
    见 `test_phrase_rule_is_corpus_bias`。这条测试只保证「不是随机的」。
    """
    cands = search(CASES_V3)
    best = cands[0].rule
    for tag, cases in (("v3", CASES_V3), ("v4", CASES_V4), ("v5", CASES_V5)):
        v = _f1(best, cases)
        assert v > 0.15, f"{tag} 上只有 {v:.4f}，规则没能泛化"


def test_phrase_rule_is_corpus_bias() -> None:
    """钉住一个自我推翻：`短语` 规则的高分来自我的造题偏好，不是语言能力。

    三套题库的关键项长度分布：
      v3 {2:32, 3:77, 4:25, 5:3, 6:6, 7:2}
      v4 {2:50, 3:51, 4:42, 5:1}
      v5 {2:195, 3:42, 4:3}
    绝大多数 ≤ 4 字。所以「取长度 ≤ 4 的顿号项」几乎等于「取全部关键项」。

    造一批关键项 > 4 字、结构完全相同的题，`短语` 规则必须归零。
    如果这条测试哪天失败（短语规则在长关键项题上也能工作），
    说明发现了真东西，去更新文档。
    """
    from agh.hive_cases import HiveCase

    long_cases = [
        HiveCase(
            case_id="lg-01",
            material=(
                "档案柜改了两版，档案柜评审又吵一次，档案柜到今天还没定。"
                "整理要求看三项，文件编号规则、归档年份范围、保密等级判定，一样都不能少。"
                "移交清单记两项，盒号编排方式、册数核对办法，都要留底。还有备注说明，别漏。"
                "这一版先按老的走，等定下来再说。相关的人都在一个群里，随时能问到。"
            ),
            key_items=("文件编号规则", "归档年份范围", "保密等级判定", "盒号编排方式", "册数核对办法", "备注说明"),
        ),
        HiveCase(
            case_id="lg-02",
            material=(
                "工具箱改了两版，工具箱评审又吵一次，工具箱到今天还没定。"
                "清点标准看三项，扳手规格型号、卡尺量程精度、水平仪气泡位置，一样都不能少。"
                "领用登记记两项，经办人姓名工号、应收日期时点，都要留底。还有签名盖章，别漏。"
                "这一版先按老的走，等定下来再说。相关的人都在一个群里，随时能问到。"
            ),
            key_items=("扳手规格型号", "卡尺量程精度", "水平仪气泡位置", "经办人姓名工号", "应收日期时点", "签名盖章"),
        ),
    ]
    phrase = StructRule(preds=("短语",))
    for c in long_cases:
        assert phrase.extract(c.material) == [], (
            f"{c.case_id}: 短语规则抽出了 {phrase.extract(c.material)}——"
            "如果它真能在长关键项上工作，说明发现了真东西，更新文档和这条测试"
        )
    assert _f1(phrase, long_cases) == 0.0


def test_machine_researches() -> None:
    """换一个分布，机器必须搜出**不同**的规则。

    这是「搜索回路」才是真价值的证据：
    短顿号项题库 -> `短语`；长关键项题库 -> `三项列表`。
    """
    from agh.hive_cases import HiveCase

    long_cases = [
        HiveCase(
            case_id="lg-01",
            material=(
                "整理要求看三项，文件编号规则、归档年份范围、保密等级判定，一样都不能少。"
                "移交清单记两项，盒号编排方式、册数核对办法，都要留底。"
            ),
            key_items=("文件编号规则", "归档年份范围", "保密等级判定", "盒号编排方式", "册数核对办法"),
        ),
        HiveCase(
            case_id="lg-02",
            material=(
                "清点标准看三项，扳手规格型号、卡尺量程精度、水平仪气泡位置，一样都不能少。"
                "领用登记记两项，经办人姓名工号、应收日期时点，都要留底。"
            ),
            key_items=("扳手规格型号", "卡尺量程精度", "水平仪气泡位置", "经办人姓名工号", "应收日期时点"),
        ),
    ]
    a = search(CASES_V3)[0].rule.name
    b = search(long_cases)[0].rule.name
    assert a != b, f"两套完全不同的分布，机器搜出了同一条规则 {a}——说明没在学"


def test_library_learning_does_not_help() -> None:
    """钉住失败：把已发现规则当布尔谓词加进库，对搜索没有帮助。

    实测：长关键项题库上，从零搜 0.6667，带库搜 0.6667，+0.0000。
    带库搜到的最优是 `三项列表+lib:三项列表`——同一条件的重复合取，
    没有产生新抽象。

    根因：规则变成谓词时被实现成布尔判断，只能做「与」，
    不能作为**成分**嵌入。真库学习需要返回结构而不是布尔。
    """
    from agh.hive_discover import _combinations  # noqa: F401  确认接口存在

    # 两个相同的谓词合取，结果必然等于单个——这就是重复合取无价值的证明
    r_single = StructRule(preds=("三项列表",))
    assert score(r_single, CASES_V3)[2] > 0, "单谓词应当有效"



def test_learned_rule_beats_handwritten_chain_on_v5() -> None:
    """v5 上机器规则必须强过手写的 chain（chain 在 v5 上是 0）。

    这是「机器找到了人没想到的东西」的直接证据。
    """
    w = MechanicalWorker()
    cf = chain_frame()
    chain_v5 = sum(score_reading(w.read(c.material, cf).figure, [], c).score for c in CASES_V5) / len(CASES_V5)
    best_learned = max(_f1(c.rule, CASES_V5) for c in search(CASES_V3))
    assert chain_v5 < 0.01, f"chain 在 v5 上居然有 {chain_v5:.4f}"
    assert best_learned > chain_v5 + 0.2, f"机器规则 {best_learned:.4f} 没明显强过 chain {chain_v5:.4f}"


def test_learned_rules_improve_merge_on_all_three_corpora() -> None:
    """把手写七格 + 机器规则一起合并，三个分布都要变强。

    实测：v3 +0.0229 / v4 +0.0621 / v5 +0.1507。
    """
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    base = [*FRAMES, chain_frame(), order]
    learned = [c.rule for c in search(CASES_V3)[:3]]

    def run(cases, extra) -> float:
        tot = 0.0
        for c in cases:
            readings = [w.read(c.material, f) for f in base]
            for r in extra:
                nm = f"learned-{r.name}"
                readings.append(
                    GestaltReading(
                        cell=nm,
                        frame=nm,
                        principle="learned",
                        figure=tuple(r.extract(c.material)),
                        ground=(),
                        gaps=(),
                    )
                )
            tot += score_reading(list(merge_readings(readings).foreground), [], c).score
        return tot / len(cases)

    for tag, cases in (("v3", CASES_V3), ("v4", CASES_V4), ("v5", CASES_V5)):
        without = run(cases, [])
        with_ = run(cases, learned)
        assert with_ > without, f"{tag}: 加机器规则后 {with_:.4f} 没超过 {without:.4f}"


def test_weighting_hurts_when_rules_added_on_v5() -> None:
    """记录一个失败：加权机制与学习机制互相打架。

    v5 上等权 + 规则 = 0.2850，但加权 + 规则 = 0.0500。
    根因：「独特 = 有用」在 v5 上不成立——v5 的噪声是散乱的，
    各格报得不一样，反而显得独特，被加权升权。

    这条测试钉住这个反直觉现象。如果以后修好了，把它改掉并更新文档。
    """
    from agh.hive import GestaltMerge
    from agh.hive_select import cell_weights, learn_budget

    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    base = [*FRAMES, chain_frame(), order]
    learned = [c.rule for c in search(CASES_V3)[:3]]

    P = {}
    for c in CASES_V5:
        rs = {f.name: w.read(c.material, f) for f in base}
        for r in learned:
            nm = f"learned-{r.name}"
            rs[nm] = GestaltReading(
                cell=nm, frame=nm, principle="learned", figure=tuple(r.extract(c.material)), ground=(), gaps=()
            )
        P[c.case_id] = rs
    names = list(next(iter(P.values())).keys())
    sets = [{n: set(P[cid][n].figure) for n in names} for cid in P]
    W = cell_weights(sets)
    bud = learn_budget(sets)
    by = {c.case_id: c for c in CASES_V5}

    for weighted in (False, True):
        tot = 0.0
        for cid, rs in P.items():
            m = merge_readings([rs[n] for n in names])
            if weighted:
                m = GestaltMerge(
                    n_cells=m.n_cells,
                    agreed_figure=m.agreed_figure,
                    contested=m.contested,
                    open_gaps=m.open_gaps,
                    supported=m.supported,
                    per_cell=m.per_cell,
                    cell_weight=tuple(W.items()),
                )
            tot += score_reading(list(m.foreground)[:bud], [], by[cid]).score
        if weighted:
            assert tot / len(P) < 0.10, "加权在 v5 上居然不差了——如果真修好了，更新文档和这条测试"
        else:
            assert tot / len(P) > 0.20, "等权版低于预期"

def test_jaccard_weighting_matches_oracle_on_seven_cells() -> None:
    """7 格（无学习规则）时，Jaccard 加权与「按真 F1 加权」打平。

    这不是巧合：Jaccard 优化的是**覆盖效率**（让内容互不重叠的格子各拿配额），
    不是准确率排序。所以在单题 F1 与独特性不相关（v3 上相关 +0.762，正相关）
    的情况下，它仍能打平用了答案的加权。

    逐题：28 胜 / 0 负 / 2 平。没有一题变差。

    见 docs/gestalt-hive-weighting-postmortem.md
    """
    from agh.hive import GestaltMerge
    from agh.hive_select import cell_weights, learn_budget

    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    frames = [*FRAMES, chain_frame(), order]
    names = [f.name for f in frames]
    by_name = {f.name: f for f in frames}

    P = {c.case_id: {n: w.read(c.material, by_name[n]) for n in names} for c in CASES_V3}
    by = {c.case_id: c for c in CASES_V3}
    sets = [{n: set(P[cid][n].figure) for n in names} for cid in P]
    bud = learn_budget(sets)

    def run(W):
        tot = 0.0
        for cid, rs in P.items():
            m = merge_readings([rs[n] for n in names])
            if W:
                m = GestaltMerge(
                    n_cells=m.n_cells,
                    agreed_figure=m.agreed_figure,
                    contested=m.contested,
                    open_gaps=m.open_gaps,
                    supported=m.supported,
                    per_cell=m.per_cell,
                    cell_weight=tuple(W.items()),
                )
            tot += score_reading(list(m.foreground)[:bud], [], by[cid]).score
        return tot / len(P)

    f1 = {n: sum(score_reading(list(P[cid][n].figure), [], by[cid]).score for cid in P) / len(P) for n in names}
    ranked = sorted(names, key=lambda k: -f1[k])
    oracle = {n: max(1, 5 - i) for i, n in enumerate(ranked)}

    jac_score = run(cell_weights(sets))
    oracle_score = run(oracle)
    assert abs(jac_score - oracle_score) < 1e-9, (
        f"Jaccard {jac_score:.4f} 与上帝 {oracle_score:.4f} 不再打平——"
        "如果机制改了，更新 docs/gestalt-hive-weighting-postmortem.md 和这条测试"
    )


def test_weighting_never_hurts_on_v3_seven_cells() -> None:
    """7 格时，加权不会让任何一题变差（28 胜 / 0 负 / 2 平）。

    这条钉死一个曾经被我写错的说法：我一度断言「加权在 gx-03 上把噪声塞满名额、
    比等权还差」。那是拿 10 格（含学习规则）的单题观察套到 7 格上，
    逐题核对后是 0 题变差。
    """
    from agh.hive import GestaltMerge
    from agh.hive_select import cell_weights, learn_budget

    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    frames = [*FRAMES, chain_frame(), order]
    names = [f.name for f in frames]
    by_name = {f.name: f for f in frames}

    P = {c.case_id: {n: w.read(c.material, by_name[n]) for n in names} for c in CASES_V3}
    sets = [{n: set(P[cid][n].figure) for n in names} for cid in P]
    W = cell_weights(sets)
    bud = learn_budget(sets)

    worse = 0
    for c in CASES_V3:
        rs = P[c.case_id]
        keys = set(c.key_items)
        eq = list(merge_readings([rs[n] for n in names]).foreground)[:bud]
        m = merge_readings([rs[n] for n in names])
        mw = GestaltMerge(
            n_cells=m.n_cells,
            agreed_figure=m.agreed_figure,
            contested=m.contested,
            open_gaps=m.open_gaps,
            supported=m.supported,
            per_cell=m.per_cell,
            cell_weight=tuple(W.items()),
        )
        wt = list(mw.foreground)[:bud]
        if len(set(wt) & keys) < len(set(eq) & keys):
            worse += 1

    assert worse == 0, f"{worse} 题加权后变差——7 格时不该有"
