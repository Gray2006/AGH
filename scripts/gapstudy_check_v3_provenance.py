"""核 v3 到底是什么语料：自造规整题，还是真实散文。

## 为什么查这个

`docs/precision-on-v9-does-not-generalize.md` 和两份 HANDOVER 都把 v3 叫
「30 题真实散文」，并据此下了这个结论：

    AGH 的缺口检测在自造语料上能工作，在真实散文上不可用。

但 `agh/cases_v3.py` 自己的 docstring 写着：

    **实测出来的稳定写法**（穷举过，写题时照抄）
    噪声段规则：同一主题词重复 5 次，占满频次榜

两者不能同时为真。如果 v3 也是自造的，那上面那条结论就是错的，
而且它已经影响了好几轮的判断（包括「散文上不可用」这个总判断）。

## 查什么

1. 关键项频次：是否真的人为控制成 1 次
2. 噪声词频次：是否真的恰好 5 次
3. 句法模板的重复度：多少句子落在少数几个模板上
4. 与 v9 的结构相似度：两套题是不是同一种造法
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.cases_v9 import CASES_V9  # noqa: E402
from agh.hive_gap import split_sentences  # noqa: E402
from agh.hive_rule import extract_items  # noqa: E402


# 句子骨架：把中文内容抽掉，只留标点与结构
def skeleton(s: str) -> str:
    s = re.sub(r"[a-zA-Z_][a-zA-Z0-9_]*", "W", s)
    s = re.sub(r"[\u4e00-\u9fff]+", "中", s)
    s = re.sub(r"[0-9]+", "N", s)
    s = re.sub(r"中中+", "中", s)
    return s


def analyze(cases, tag: str) -> None:
    print(f"\n{'=' * 66}\n{tag}：{len(cases)} 题\n{'=' * 66}")

    Counter()
    noise_freq = Counter()
    skels = Counter()
    n_sent = 0

    for c in cases:
        set(extract_items(c.material))
        sents = split_sentences(c.material)
        n_sent += len(sents)
        for s in sents:
            skels[skeleton(s)] += 1

        # 名词频次：用 2~6 字中文片段粗估高频主题词
        for _tok, n in Counter(re.findall(r"[\u4e00-\u9fff]{2,6}", c.material)).items():
            if n >= 3:
                noise_freq[n] += 1

    print(f"句子总数 {n_sent}")
    print(f"句子骨架种类 {len(skels)}，其中出现 >=3 次的骨架 "
          f"{sum(1 for v in skels.values() if v >= 3)} 种，覆盖 "
          f"{sum(v for v in skels.values() if v >= 3)} 句 "
          f"（{100 * sum(v for v in skels.values() if v >= 3) / n_sent:.1f}%）")
    print("\n最高频的 6 种骨架：")
    for s, n in skels.most_common(6):
        print(f"  {n:3d}×  {s}")

    print(f"\n重复次数 >=3 的片段，其重复次数的分布：{dict(sorted(noise_freq.items()))}")


def main() -> None:
    analyze(CASES_V3, "v3")
    analyze(CASES_V9, "v9")

    print("\n" + "=" * 66)
    print("「之前必须先」句式出现次数（造题模板的直接指纹）")
    print("=" * 66)
    for cases, tag in ((CASES_V3, "v3"), (CASES_V9, "v9")):
        n = 0
        tot = 0
        for c in cases:
            for s in split_sentences(c.material):
                tot += 1
                if "之前必须先" in s or ("之前" in s and "必须" in s):
                    n += 1
        print(f"{tag}: {n}/{tot} 句含「之前…必须」= {100 * n / tot:.1f}%")


if __name__ == "__main__":
    main()
