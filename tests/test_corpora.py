"""题库注册表与统一自检的测试。

这两件事是为了收掉「每加一套题库就抄一遍」造成的不整齐：
- 六套题库的自检逻辑原本各写一份，且互相不一致
- 调用方要自己记住哪套能用于新结论、哪套已作废
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v4 import CASES_V4
from agh.cases_v5 import CASES_V5
from agh.cases_v6 import CASES_V6
from agh.cases_v8 import CASES_V8
from agh.corpora import CORPORA, authoritative, by_name
from agh.hive_check import check_corpus, corpus_stats


def test_every_corpus_has_one_authoritative() -> None:
    auth = [c for c in CORPORA if c.status == "authoritative"]
    assert len(auth) == 1, f"权威题库应当恰好一个，实际 {len(auth)}"
    assert auth[0].name == "v8"


def test_authoritative_corpus_passes_audit() -> None:
    """权威题库必须过统一自检。这条防止「权威」名不副实。"""
    a = authoritative()
    rep = check_corpus(a.cases, name=a.name, material_range=(100, 500))
    assert rep.ok, rep.summary()


def test_invalid_corpus_is_labeled() -> None:
    """V1 有已确认的泄题，必须标 invalid，不能悄悄被当可用题库。"""
    v1 = by_name("V1")
    assert v1.status == "invalid"
    assert "泄题" in v1.note


def test_by_name_raises_on_unknown() -> None:
    try:
        by_name("v99")
    except KeyError as e:
        assert "v99" in str(e)
    else:
        raise AssertionError("未知题库应当抛 KeyError")


def test_all_corpora_registered() -> None:
    """六套题库都得在表里，不能有游离的。"""
    names = {c.name for c in CORPORA}
    assert {"V1", "V2", "v3", "v4", "v5", "v6", "v8"} <= names


def test_check_corpus_catches_known_problems() -> None:
    """自检要真的能发现问题，不是永远返回 ok。"""
    from agh.hive_cases import HiveCase

    bad = [
        HiveCase(
            case_id="bad-01",
            material="甲单上有三项，短词、另一个短词、测试词汇甲。",
            key_items=("短", "不存在的词汇"),  # 太短 + 抽不出 + 频次不对
        )
    ]
    rep = check_corpus(bad, name="bad", min_len=3, material_range=(10, 500))
    assert not rep.ok
    kinds = {p.kind for p in rep.problems}
    assert "抽不出" in kinds or "太短" in kinds


def test_check_corpus_passes_good_corpus() -> None:
    rep = check_corpus(CASES_V8, name="v8", min_len=5, material_range=(150, 400))
    assert rep.ok, rep.summary()


def test_corpus_stats_shape() -> None:
    st = corpus_stats(CASES_V3, "v3")
    assert st["n"] == len(CASES_V3)
    assert "key_len" in st and "candidates" in st
    assert st["key_len"]["min"] <= st["key_len"]["mean"] <= st["key_len"]["max"]


def test_key_lengths_differ_across_corpora() -> None:
    """六套题库的关键项长度分布差异巨大——这是它们不可横比的根本原因。

    v6 / v8 均长 >5，其余五套 ≤3.2。
    这也解释了为什么 `短语`（≤4 字）规则在旧题库上能白拿分。
    """
    means = {n: corpus_stats(c, n)["key_len"]["mean"] for n, c in (
        ("v3", CASES_V3), ("v4", CASES_V4), ("v5", CASES_V5),
        ("v6", CASES_V6), ("v8", CASES_V8),
    )}
    long_keys = [n for n, m in means.items() if m > 5]
    assert set(long_keys) == {"v6", "v8"}, f"关键项均长 >5 的应当是 v6/v8，实际 {long_keys}"


def test_self_check_blocks_unified() -> None:
    """各题库不该再各自维护一份自检逻辑。

    检查方式：这些文件的 __main__ 段必须调用 hive_check，而不是自己写循环。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "agh"
    for stem in ("cases_v4", "cases_v5", "cases_v6", "cases_v8"):
        src = (root / f"{stem}.py").read_text(encoding="utf-8")
        if "__main__" not in src:
            continue
        tail = src[src.index('if __name__ == "__main__":') :]
        assert "hive_check" in tail, f"{stem} 的 __main__ 还在自己写自检逻辑"
