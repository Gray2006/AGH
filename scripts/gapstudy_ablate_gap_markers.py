"""消融：逐个移除 _GAP_MARKERS 里的标记词，看 v3 / v9 双题库的反应。

## 为什么要双题库

交接里写着「任何结论都要 v3 + v9 双验证，v9 只有 12 题且自造，天然有偏」。
但反过来也成立：v3 上变好，可能只是把 v9 唯一的机制善用了一起砍掉。

## 判据

- v3 有个致命前提：v3 的关键项是「链路零件」（缓冲池/刷盘线程/旧段），
  缺口应该指向机制链缺的那一环。报出来的 60 条缺口里，绝大多数是
  机制**完整讲完**的句子被误判（`合并之前必须先做校验`）。
- v9 的 5 题有真缺口（gs-01/05/06/08/10），移除标记不能把这 5 题打死。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import agh.hive_rule as HR  # noqa: E402
from agh.cases_v3 import CASES_V3  # noqa: E402
from agh.cases_v9 import CASES_V9  # noqa: E402
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import filter_gaps  # noqa: E402
from agh.hive_rule import MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()
ORIG = HR._GAP_MARKERS


def measure(label: str, markers: tuple[str, ...]) -> dict:
    HR._GAP_MARKERS = markers
    try:
        v3_rows = []
        for c in CASES_V3:
            final = run_hive_chain(c.material, [W], cfg=CFG).final
            raw = tuple(final.open_gaps)
            kept = filter_gaps(raw, c.material) if raw else ()
            if kept:
                v3_rows.append((c.case_id, kept))

        v9_gapcases = []
        for _i, c in enumerate(CASES_V9):
            final = run_hive_chain(c.material, [W], cfg=CFG).final
            raw = tuple(final.open_gaps)
            kept = filter_gaps(raw, c.material) if raw else ()
            if kept:
                v9_gapcases.append(c.case_id)

        total_kept_v3 = sum(len(k) for _, k in v3_rows)
        total_kept_v9 = len(v9_gapcases)
        return {
            "label": label,
            "markers": markers,
            "v3_cases_with_gap": len(v3_rows),
            "v3_total_gaps": total_kept_v3,
            "v3_ids": [i for i, _ in v3_rows],
            "v9_cases_with_gap": v9_gapcases,
            "v9_n": total_kept_v9,
        }
    finally:
        HR._GAP_MARKERS = ORIG


def main():
    base = measure("baseline（现行）", ORIG)
    results = [base]

    for m in ORIG:
        rest = tuple(x for x in ORIG if x != m)
        results.append(measure(f"移除「{m}」", rest))

    # 只保留语义明确「没做/缺」的：缺 / 没 / 未 / 待 / 空位
    results.append(measure("只留 缺/没/未/待/空位", ("缺", "没", "未", "待", "空位")))
    # 极简：只留 缺/未
    results.append(measure("只留 缺/未", ("缺", "未")))

    print(f"{'配置':<26}{'v3题':>6}{'v3缺口':>7}{'v9题':>7}  v9 有缺口的题")
    print("-" * 100)
    for r in results:
        print(f"{r['label']:<26}{r['v3_cases_with_gap']:>6}{r['v3_total_gaps']:>7}"
              f"{r['v9_n']:>7}  {r['v9_cases_with_gap']}")

    print("\n基线 v3 缺口题：", base["v3_ids"])
    print("基线 v9 缺口题：", base["v9_cases_with_gap"])


if __name__ == "__main__":
    main()
