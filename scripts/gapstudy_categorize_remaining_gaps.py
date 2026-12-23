"""把 v3 在移除「跳过」后剩下的 56 条缺口按原句性质分类。

文档 `agh/docs/v3-is-not-real-prose.md` 第五节引用的数字出自这里：
真缺环 34 / 背景堆叠 13 / 纯命题句 9。

判据（都必须能机械复现，不许人工挑）：
- 真缺环：原句含「还缺」或「缺一个缺口」——v3 的机制段确实留了未认领的环节
- 背景堆叠：原句内任意 3~8 字连续中文片段出现 >=4 次
- 纯命题句：以上都不是——语句在陈述机制，只因含「未/没/不会」被误判
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import filter_gaps, split_sentences  # noqa: E402
from agh.hive_rule import MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()


def max_repeat(src: str) -> int:
    """句内任意 3~8 字连续中文片段的最大出现次数。"""
    best = 1
    for n in range(3, 9):
        for i in range(len(src) - n + 1):
            frag = src[i : i + n]
            if all("\u4e00" <= ch <= "\u9fff" for ch in frag):
                best = max(best, src.count(frag))
    return best


def main() -> None:
    cats: dict[str, list[tuple]] = {"真缺环": [], "背景堆叠": [], "纯命题句": []}

    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        sents = split_sentences(c.material)
        for g in kept:
            src = next((s for s in sents if g in s), "")
            if "还缺" in src or "缺一个缺口" in src:
                cats["真缺环"].append((c.case_id, g))
            elif max_repeat(src) >= 4:
                cats["背景堆叠"].append((c.case_id, g, max_repeat(src)))
            else:
                cats["纯命题句"].append((c.case_id, g, src[:50]))

    total = sum(len(v) for v in cats.values())
    for k, v in cats.items():
        print(f"{k}: {len(v)} 条")
    print(f"总计: {total} 条（文档记 34 / 13 / 9 = 56）")

    print("\n纯命题句明细（这 9 条是字面标记词的根本缺陷）：")
    for cid, g, src in cats["纯命题句"]:
        print(f"  {cid}  {g}")
        print(f"        <- {src}")

    assert (len(cats["真缺环"]), len(cats["背景堆叠"]), len(cats["纯命题句"])) == (34, 13, 9), (
        "分类数字与 docs/v3-is-not-real-prose.md 不一致，先确认是哪边变了"
    )
    print("\n与文档一致。")


if __name__ == "__main__":
    main()
