"""真分词抽取器：锁住三处关键设计。

这三处缺一不可，任何一处退化都会让覆盖率掉下来（实测过）：
1. 标识符保护：不做则 `parse_args` 被切成三段，V1 掉到 64%
2. 相邻组合：不做则 `缓冲池` = `缓冲`+`池` 拼不出来
3. 标点硬边界：不设则拼出跨句碎片，词表被挤满，覆盖率反而掉到 44.8%
"""

from __future__ import annotations

import sys
from pathlib import Path

from agh.hive_cases import CASES, CASES_V2
from agh.hive_segment import extract_items_v2, segment_pool, tokenize

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gen_v3 import build


def test_identifiers_are_kept_whole() -> None:
    """标识符不能被切碎。

    jieba 会把 `parse_args` 切成 `parse` / `_` / `args` 三段。
    不保护的话所有 snake_case 的关键项都抽不出。
    """
    toks = tokenize("调用 parse_args 得到 argv")
    assert "parse_args" in toks, f"标识符被切碎：{toks}"
    assert "argv" in toks


def test_adjacent_words_are_joined() -> None:
    """相邻完整词要能拼成复合名词（`缓冲池` = `缓冲` + `池`）。"""
    pool = segment_pool("写入请求先进入缓冲池，缓冲池交给刷盘线程。")
    assert "缓冲池" in pool, f"相邻组合失效：{pool}"
    assert "刷盘线程" in pool


def test_punctuation_is_a_hard_boundary() -> None:
    """标点必须阻断拼接，否则会拼出 `上依次是` 这类跨句碎片。"""
    pool = segment_pool("配色四轮，配色文档互相打架。")
    crossed = [p for p in pool if "四轮配" in p or ("架" in p and p.startswith("四轮"))]
    assert not crossed, f"跨标点拼出了碎片：{crossed}"


def test_no_cross_sentence_fragments() -> None:
    """跨句碎片是上一版覆盖率暴跌的直接原因，必须不存在。

    判据不能写成「禁某几个字符串」——`又吵了一次`、`改了好几轮`
    都是本块内的正常搭配（实测误伤过）。真正的定义是：
    **候选必须是材料里的连续子串**，拼接不能跳过标点。
    """
    for case in CASES_V2:
        for item in segment_pool(case.material):
            assert item in case.material, f"{case.case_id} 的 {item} 在材料里不是连续子串"


def test_coverage_on_all_three_case_sets() -> None:
    """三个题库的关键项覆盖率都必须达到 100%。

    这是端到端的验收：V3 从字面切词的 54.3% 提到 100%，
    V1/V2 不能退步。
    """
    v3 = build()
    sets = [
        ("V1", CASES, lambda c: c.material, lambda c: c.key_items),
        ("V2", CASES_V2, lambda c: c.material, lambda c: c.key_items),
        ("V3", v3, lambda c: str(c["material"]), lambda c: c["key_items"]),
    ]
    for tag, cases, mat_of, keys_of in sets:
        tot = ok = 0
        miss: list[str] = []
        for c in cases:
            pool = set(extract_items_v2(mat_of(c)))
            for k in keys_of(c):
                tot += 1
                if k in pool:
                    ok += 1
                else:
                    miss.append(str(k))
        assert ok == tot, f"{tag} 覆盖 {ok}/{tot}，缺 {miss[:6]}"


def test_union_never_loses_a_literal_item() -> None:
    """并集必须包含规则切词的全部结果——并集的定义就是不能更少。"""
    from agh.hive_rule import extract_items

    for case in CASES_V2[:8]:
        ruled = set(extract_items(case.material))
        merged = set(extract_items_v2(case.material))
        assert ruled <= merged, f"{case.case_id} 并集丢了规则切词的结果"
