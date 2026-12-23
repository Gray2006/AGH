"""用「跨题固定短语」量 v3 的自造程度。

## 判据

真实散文里，不同的题不会共用同一套功能短语。
造题模板会让同一句法骨架在几十道题里逐字复现，只换槽位词。

## 做法

统计在一道以上题里逐字出现的 5~12 字中文短语，看它们的跨题覆盖。
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.cases_v9 import CASES_V9  # noqa: E402
from agh.hive_gap import split_sentences  # noqa: E402


def cross_case_phrases(cases, n: int = 5, min_cases: int = 2):
    """在一道以上题里逐字出现的 n 字中文短语。"""
    where: dict[str, set[str]] = defaultdict(set)
    for c in cases:
        text = re.sub(r"[^\u4e00-\u9fff]", "|", c.material)
        for chunk in text.split("|"):
            for i in range(len(chunk) - n + 1):
                where[chunk[i : i + n]].add(c.case_id)
    return {p: ids for p, ids in where.items() if len(ids) >= min_cases}


def report(cases, tag: str) -> None:
    print(f"\n{'=' * 66}\n{tag}：{len(cases)} 题\n{'=' * 66}")
    sents = [s for c in cases for s in split_sentences(c.material)]
    print(f"句子总数 {len(sents)}")

    for n in (5, 8, 12):
        shared = cross_case_phrases(cases, n=n, min_cases=2)
        # 覆盖率：多少句含至少一个跨题短语
        covered = sum(
            1 for s in sents if any(p in s for p in shared)
        )
        print(f"{n:2d} 字短语：跨题共现 {len(shared)} 个，"
              f"覆盖 {covered}/{len(sents)} 句（{100 * covered / len(sents):.1f}%）")

    shared8 = cross_case_phrases(cases, n=8, min_cases=2)
    top = sorted(shared8.items(), key=lambda kv: -len(kv[1]))[:12]
    print("\n跨题最多的 8 字短语：")
    for p, ids in top:
        print(f"  {len(ids):2d} 题  {p}")

    # 一句里包含几个跨题短语 = 模板浓度
    conc = Counter()
    for s in sents:
        k = sum(1 for p in shared8 if p in s)
        conc[min(k, 5)] += 1
    print(f"\n每句含跨题 8 字短语的个数分布：{dict(sorted(conc.items()))}")


def main() -> None:
    report(CASES_V3, "v3")
    report(CASES_V9, "v9")


if __name__ == "__main__":
    main()
