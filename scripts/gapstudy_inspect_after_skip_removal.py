"""移除「跳过」后，剩下的 v3 缺口题报的是什么；以及「没」为什么不能动。"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import agh.hive_rule as HR  # noqa: E402
from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.cases_v9 import CASES_V9  # noqa: E402
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import filter_gaps, split_sentences  # noqa: E402
from agh.hive_rule import MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()
ORIG = HR._GAP_MARKERS
NO_SKIP = tuple(m for m in ORIG if m != "跳过")


def scan(cases, markers, title):
    HR._GAP_MARKERS = markers
    try:
        print(f"\n{'=' * 70}\n{title}\n{'=' * 70}")
        survivors = []
        for c in cases:
            final = run_hive_chain(c.material, [W], cfg=CFG).final
            raw = tuple(final.open_gaps)
            kept = filter_gaps(raw, c.material) if raw else ()
            if kept:
                survivors.append((c.case_id, kept))
        print(f"仍有缺口 {len(survivors)} 题\n")
        for cid, kept in survivors:
            mat = next(c.material for c in cases if c.case_id == cid)
            sents = split_sentences(mat)
            print(f"{cid}: {list(kept)}")
            for g in kept:
                src = next((s for s in sents if g in s), None)
                if src:
                    print(f"    <- {src[:64]}")
        return survivors
    finally:
        HR._GAP_MARKERS = ORIG


def main():
    surv = scan(CASES_V3, NO_SKIP, "v3：移除「跳过」后剩下的缺口题")

    print("\n\n" + "#" * 70)
    print("剩下这 19 题里，缺口句属于哪一类？")
    print("#" * 70)

    cats = {"机制完整-描述代价": [], "背景段抱怨": [], "机制段真缺环": [], "切分残片": []}
    for cid, kept in surv:
        mat = next(c.material for c in CASES_V3 if c.case_id == cid)
        sents = split_sentences(mat)
        for g in kept:
            src = next((s for s in sents if g in s), None) or ""
            if "之前" in src or "代价" in src:
                cats["机制完整-描述代价"].append((cid, g))
            elif src.startswith(("这条链路", "还缺", "这条", "还")):
                cats["机制段真缺环"].append((cid, g))
            elif len(g) == 4 and g not in src:
                cats["切分残片"].append((cid, g))
            else:
                cats["背景段抱怨"].append((cid, g))

    for k, v in cats.items():
        print(f"\n[{k}] {len(v)} 条")
        for cid, g in v[:12]:
            print(f"    {cid}  {g}")

    # 「没」为什么不能移除
    print("\n\n" + "#" * 70)
    print("「没」在 v9 上命中了什么（不能移除的原因）")
    print("#" * 70)
    HR._GAP_MARKERS = ORIG
    for c in CASES_V9:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        sents = split_sentences(c.material)
        hits = [s for s in sents if "没" in s and any(g in s for g in kept)]
        if hits and c.case_id in ("gs-05", "gs-06", "gs-08", "gs-10"):
            print(f"\n{c.case_id}  kept={list(kept)}")
            for s in hits:
                print(f"    <- {s}")


if __name__ == "__main__":
    main()
