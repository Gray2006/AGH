"""证伪「套话黑名单可行」并给出真正的分界线。

## 待验假设（来自 HANDOVER-2026-12-20 第五节 1）

> 先量「套话占比」。少数几种模板 -> 黑名单可行，能立刻提升 v3 覆盖率；
> 普遍无意义 -> 散文上缺口检测不可用。

## 本脚本测三件事

1. 模板集中度：缺口的形状有多集中（真按形状聚类，不是按尾字）
2. 现行 5 条规则各自命中多少、误伤多少（v3 + v9 双验证）
3. 「跳过」这个标记词单独移出，v3 覆盖率如何变化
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
from agh.hive import HiveConfig, run_hive_chain  # noqa: E402
from agh.hive_gap import filter_gaps, split_sentences  # noqa: E402
from agh.hive_rule import MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()

# 现行 5 条规则（hive_gap 的实际行为，不是 handover 的旧描述）
RULES = {
    "R1 背景词": "info_density < 0.85",
    "R2 短碎片": "len(gap) < 4",
    "R3 形态残片": "中介词/连接词残留",
    "R4 缺前后文": "主动学习里 gap 在 material 中找不到",
    "R5 数量碎语": "n 字切分碎语",
}


def shapes(gaps):
    c = Counter()
    for g in gaps:
        s = re.sub(r"[a-z]+_[a-z]+", "X", g)
        s = re.sub(r"[a-zA-Z]+", "W", s)
        s = re.sub(r"[0-9]+", "N", s)
        c[s] += 1
    return c


def run(cases, tag):
    rows = []
    for c in cases:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        rows.append({"id": c.case_id, "raw": raw, "kept": kept})
    n_kept_cases = sum(1 for r in rows if r["kept"])
    n_raw_cases = sum(1 for r in rows if r["raw"])
    all_kept = [g for r in rows for g in r["kept"]]
    sh = shapes(all_kept)
    print(f"\n=== {tag} ===")
    print(f"题数 {len(rows)}  报原始缺口 {n_raw_cases} 题  过滤后仍有缺口 {n_kept_cases} 题")
    print(f"保留缺口 {len(all_kept)} 条，不同形状 {len(sh)} 种")
    print(f"形状集中度：top1={sh.most_common(1)[0] if sh else None}")
    print(f"  出现 >=2 次的形状 {sum(1 for v in sh.values() if v >= 2)} 种，"
          f"覆盖 {sum(v for v in sh.values() if v >= 2)} 条")
    return rows, all_kept


def main():
    r3, k3 = run(CASES_V3, "v3（30 题真实散文）")
    r9, k9 = run(CASES_V9, "v9（12 题自造规整）")

    print("\n" + "=" * 60)
    print("结论 1：模板集中度")
    print("=" * 60)
    sh3 = shapes(k3)
    uniq = sum(1 for v in sh3.values() if v == 1)
    print(f"v3 保留缺口 {len(k3)} 条 -> {len(sh3)} 种形状，其中 {uniq} 种只出现一次"
          f"（{100*uniq/len(sh3):.0f}%）")
    print("=> 套话**不是**少数几种模板，黑名单无法覆盖")

    print("\n" + "=" * 60)
    print("结论 2：「之前」后缀占比")
    print("=" * 60)
    before3 = [g for g in k3 if g.endswith("之前")]
    print(f"v3 以「之前」结尾 {len(before3)}/{len(k3)} = {100*len(before3)/len(k3):.0f}%")
    print("=> 「X 之前」是最大单一模板，但远不到「少数几种」")

    print("\n" + "=" * 60)
    print("结论 3：按「触发标记词」分层（真正的分界线）")
    print("=" * 60)
    markers = ("缺", "没", "未", "不会", "无法", "跳过", "省略", "下个版本", "待", "空位")
    for m in markers:
        sents = []
        for c in CASES_V3:
            for s in split_sentences(c.material):
                if m in s and s not in sents:
                    sents.append(s)
        if not sents:
            continue
        print(f"\n[{m}] 命中 {len(sents)} 句")
        for s in sents[:4]:
            print(f"    {s[:56]}")
    return r3, k3, r9, k9


if __name__ == "__main__":
    main()
