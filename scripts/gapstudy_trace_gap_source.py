"""追根：v3 的每个保留缺口，来自哪一句，是不是原句的截断。

问题：交接里假设「套话 = 少数几种模板，黑名单可行」。
上一轮测出形状几乎全唯一（1~2 次），所以要看清它到底是什么东西。
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import filter_gaps, split_sentences  # noqa: E402
from agh.hive_rule import _GAP_MARKERS, MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()


def marker_sentences(material: str) -> list[str]:
    return [s for s in split_sentences(material) if any(m in s for m in _GAP_MARKERS)]


def main() -> None:
    rows = []
    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        sents = marker_sentences(c.material)
        for g in kept:
            src = next((s for s in sents if g in s), None)
            rows.append(
                {
                    "case": c.case_id,
                    "gap": g,
                    "len": len(g),
                    "src": src,
                    "is_prefix_of_sent": bool(src and src.startswith(g)),
                    "at_sent_start": bool(src and src.find(g) == 0),
                    "at_sent_end": bool(src and src.endswith(g)),
                    "is_sentence": bool(src and g == src),
                    "has_verb_marker": bool(re.search(r"必须|要先|才能|之后|然后|就|才", src or "")),
                }
            )

    print(f"保留缺口 {len(rows)} 条\n")
    for r in rows:
        tag = []
        if r["is_sentence"]:
            tag.append("整句")
        if r["at_sent_start"]:
            tag.append("句首")
        if r["at_sent_end"]:
            tag.append("句尾")
        print(f"{r['case']} [{r['len']}] {r['gap']}")
        print(f"        源句: {r['src']}")
        print(f"        位置: {'/'.join(tag) or '句中'}")

    print("\n=== 汇总 ===")
    n = len(rows)
    print(f"总 {n}")
    print(f"整句缺口 {sum(1 for r in rows if r['is_sentence'])}")
    print(f"句首 {sum(1 for r in rows if r['at_sent_start'])}")
    print(f"句尾 {sum(1 for r in rows if r['at_sent_end'])}")
    print(f"长度分布 {Counter(r['len'] for r in rows).most_common()}")
    print(f"源句含顺序连接词 {sum(1 for r in rows if r['has_verb_marker'])}")

    # 缺口是不是「机制段的先决条件短语」
    cond = [r for r in rows if re.search(r"之前|以前|前$", r["gap"])]
    print(f"\n含「之前/以前/前」 {len(cond)} 条")
    print(f"长度 ==4 的 {sum(1 for r in rows if r['len'] == 4)} 条")

    out = REPO / "runs" / "gap_source_v3.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细 {out}")


if __name__ == "__main__":
    main()
