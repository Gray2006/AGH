"""按「触发标记词」归类 v3 的缺口句，判断每个标记词实际命中的是什么。

假设待验：交接里说「套话 = 少数模板，黑名单可行」。
上一轮已否掉「少数模板」——形状几乎全唯一。
这一轮查真正的分界线：是哪个标记词在误伤。
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import background_sentences, filter_gaps, information_density, split_sentences  # noqa: E402
from agh.hive_rule import _GAP_MARKERS, MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()


def fired(sent: str) -> list[str]:
    return [m for m in _GAP_MARKERS if m in sent]


def main() -> None:
    by_marker: dict[str, list[tuple[str, str]]] = defaultdict(list)
    sent_marker_total = Counter()

    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        sents = split_sentences(c.material)
        # 只统计「产出了保留缺口」的句子
        used = []
        for g in kept:
            src = next((s for s in sents if g in s), None)
            if src and src not in used:
                used.append(src)
        for s in used:
            ms = fired(s)
            sent_marker_total[tuple(ms)] += 1
            for m in ms:
                by_marker[m].append((c.case_id, s))

    print("=== 触发标记词（按缺口句计，一句可多个）===")
    for m, items in sorted(by_marker.items(), key=lambda kv: -len(kv[1])):
        print(f"\n[{m}] 命中 {len(items)} 句")
        for cid, s in items[:6]:
            print(f"    {cid}  {s[:52]}")
        if len(items) > 6:
            print(f"    ... 另外 {len(items) - 6} 句")

    print("\n=== 每句的标记组合 ===")
    for combo, n in sent_marker_total.most_common():
        print(f"  {n:2d}  {combo}")

    # 单独看「跳过」：这是唯一一个「描述代价」的标记
    skip_sents = by_marker.get("跳过", [])
    print(f"\n=== 「跳过」命中 {len(skip_sents)} 句 ===")
    for cid, s in skip_sents:
        print(f"  {cid}  {s}")

    # 那句子的信息密度是多少（它该不该被判背景）
    print("\n=== 这些句子为什么没被 filter_gaps 判成背景 ===")
    for cid, s in skip_sents[:3]:
        mat = next(c.material for c in CASES_V3 if c.case_id == cid)
        ss = split_sentences(mat)
        d = dict(zip(ss, information_density(ss), strict=True))
        bg = background_sentences(mat)
        print(f"  {cid} 密度={d[s]:.3f}  判为背景={s in bg}")


if __name__ == "__main__":
    main()
