"""并联组合（Union）的测试。

核心命题：**并联严格优于任何串联流水线，且留一题检验成立。**

这是项目里第一个「第 1 轮的发现变成第 2 轮工具」的正例。
但它的第一版结论建立在一个无噪声题库上（全收免费满分），
第二版建立在长度可区分上（@去掉最短 靠删噪声拿 0.8989）。
两个泄漏都修掉后，结论反而更强。
"""

from __future__ import annotations

from itertools import combinations

from agh.cases_v8 import CASES_V8, MIN_KEY_LEN, NOISE_COUNT, SPLIT_THREE, SPLIT_TWO
from agh.hive_audit import audit_all, report
from agh.hive_compose import SET_OPS, Pipeline, set_stage, slot_stage
from agh.hive_discover import PREDICATES, slots
from agh.hive_rule import extract_items
from agh.hive_union import Union, f1_of, search_round1, search_round2, union_of


class _TakeAll:
    """暴力全收：把每个顿号槽位都拿上。"""

    def extract(self, m: str) -> list[str]:
        return sorted({s.text for s in slots(m)})


# ---------------------------------------------------------------- 题库契约


def test_v8_has_noise() -> None:
    """必须有噪声，否则「全收」免费满分（v8 初版的错误）。"""
    for c in CASES_V8:
        cand = {s.text for s in slots(c.material)}
        assert len(cand) > len(c.key_items), f"{c.case_id} 没有噪声项"


def test_v8_noise_length_matches_keys() -> None:
    """噪声项长度必须与关键项同分布，否则 `@去掉最短` 白拿分（v8 第二版的错误）。"""
    import statistics

    kl, nl = [], []
    for c in CASES_V8:
        cand = [s.text for s in slots(c.material)]
        keys = set(c.key_items)
        kl += [len(k) for k in keys]
        nl += [len(x) for x in cand if x not in keys]
    diff = abs(statistics.mean(kl) - statistics.mean(nl))
    assert diff < 1.0, f"关键均长 {statistics.mean(kl):.2f} vs 噪声 {statistics.mean(nl):.2f}，差 {diff:.2f} 太大"
    # 长度重叠率：噪声里有多少长度落在关键项长度集合内
    kset = set(kl)
    overlap = sum(1 for x in nl if x in kset) / len(nl)
    assert overlap > 0.7, f"长度重叠率只有 {overlap:.1%}，可以靠长度区分关键项和噪声"


def test_v8_audit_clean() -> None:
    """v8 必须通过泄漏审计——四种审计都不能有 fatal。"""
    fatal = [f for f in audit_all(CASES_V8, "v8") if f.severity == "fatal"]
    assert not fatal, "v8 审计有致命问题：\n" + report(CASES_V8, "v8")


def test_v8_keys_extractable() -> None:
    for c in CASES_V8:
        items = set(extract_items(c.material))
        for k in c.key_items:
            assert k in items, f"{c.case_id}: {k} 抽不出"


def test_v8_phrase_rule_dead() -> None:
    assert f1_of(Pipeline(stages=(slot_stage("短语"),)), CASES_V8) < 0.05


def test_v8_structure() -> None:
    for c in CASES_V8:
        assert len(c.key_items) == SPLIT_THREE + SPLIT_TWO
        for k in c.key_items:
            assert len(k) >= MIN_KEY_LEN
    assert NOISE_COUNT == 6


# ---------------------------------------------------------------- 核心命题


def test_take_all_is_penalized() -> None:
    """全收必须被噪声惩罚——这是组合有意义的前提。"""
    v = f1_of(_TakeAll(), CASES_V8)
    assert v < 0.75, f"全收拿到 {v:.4f}，噪声不够，题库没有区分度"


def test_union_beats_all_single_pipelines() -> None:
    """并联超过穷举出来的任何单条串联流水线。"""
    best = 0.0
    for ns in range(0, 3):
        for sl in combinations(list(PREDICATES), ns):
            for nt in range(0, 3):
                for st in combinations(list(SET_OPS), nt):
                    if ns == 0 and nt == 0:
                        continue
                    p = Pipeline(stages=tuple([slot_stage(n) for n in sl] + [set_stage(n) for n in st]))
                    best = max(best, f1_of(p, CASES_V8))
    u = f1_of(union_of(*[c[2] for c in search_round1(CASES_V8)[:3]]), CASES_V8)
    assert u > best, f"并联 {u:.4f} 没有超过单条最优 {best:.4f}"


def test_union_does_not_become_take_all() -> None:
    """并联不能退化成全收——输出项数要明显少于候选槽位总数。"""
    lib = [c[2] for c in search_round1(CASES_V8)[:3]]
    best = search_round2(CASES_V8, lib, allow_union=True)[0][2]
    avg_out = sum(len(best.extract(c.material)) for c in CASES_V8) / len(CASES_V8)
    avg_cand = sum(len({s.text for s in slots(c.material)}) for c in CASES_V8) / len(CASES_V8)
    assert avg_out < avg_cand * 0.75, f"并联平均输出 {avg_out:.2f} 项，候选 {avg_cand:.2f} 项，退化成全收了"


def test_union_beats_serial_under_leave_one_out() -> None:
    """留一题检验：并联在未见过的题上也优于串联，且**从不更差**。

    v8 只有 8 题时测出 8/8 全胜、平均 +0.3185——**那是小样本高估**。
    扩到 20 题后真实数字：

        20 折：胜 11 / 负 0 / 平 9，平均 +0.1232
        5 折：5/5 全胜，平均 +0.0754

    关键不变量是**负 0 折**：并联从不比串联差（允许持平），
    所以它是个安全的改进，只是增益没有 8 题时看起来那么大。
    """
    wins = 0
    worse = 0
    gains = []
    for i in range(len(CASES_V8)):
        train = [c for j, c in enumerate(CASES_V8) if j != i]
        test = [CASES_V8[i]]
        lib = [c[2] for c in search_round1(train)[:3]]
        a = search_round2(train, lib, allow_union=False)[0][2]
        b = search_round2(train, lib, allow_union=True)[0][2]
        fa, fb = f1_of(a, test), f1_of(b, test)
        gains.append(fb - fa)
        if fb > fa + 1e-9:
            wins += 1
        elif fb < fa - 1e-9:
            worse += 1
    assert worse == 0, f"并联在 {worse} 折上比串联差——不再是安全改进"
    assert wins >= 8, f"并联只胜 {wins}/{len(CASES_V8)}，增益不稳"
    assert sum(gains) / len(gains) > 0.08, f"平均增益只有 {sum(gains) / len(gains):+.4f}"


def test_union_api() -> None:
    """Union 的基本语义：并、去重、可嵌套。"""
    a = Pipeline(stages=(slot_stage("三项列表"),))
    b = Pipeline(stages=(slot_stage("两项列表"),))
    u = union_of(a, b)
    assert isinstance(u, Union)
    for c in CASES_V8[:3]:
        got = u.extract(c.material)
        assert len(got) == len(set(got)), "Union 输出有重复"
        manual = set(a.extract(c.material)) | set(b.extract(c.material))
        assert set(got) == manual
    # 嵌套
    u2 = union_of(u, Pipeline(stages=(set_stage("最长项"),)))
    assert f1_of(u2, CASES_V8) >= f1_of(u, CASES_V8) - 1e-9


def test_serial_cannot_reach_union() -> None:
    """串联有结构性天花板：串联只会缩小集合。

    以 `三项列表` 为前缀，任意串联后缀都拿不到 `两项列表` 那 2 个关键项。
    """
    from agh.hive_compose import SET_OPS as SO

    prefix = Pipeline(stages=(slot_stage("三项列表"),))
    base = f1_of(prefix, CASES_V8)
    best = base
    for nt in range(0, 3):
        for st in combinations(list(SO), nt):
            p = Pipeline(stages=prefix.stages + tuple(set_stage(n) for n in st))
            best = max(best, f1_of(p, CASES_V8))
    union_val = f1_of(
        union_of(prefix, Pipeline(stages=(slot_stage("两项列表"),))),
        CASES_V8,
    )
    assert union_val > best, f"串联扩展 {best:.4f} 追上了并联 {union_val:.4f}"
