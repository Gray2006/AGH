"""量 v3 缺口的套话占比：这些缺口是「少数几种模板」还是「普遍无意义」。

只做测量，不改代码。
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
from agh.hive_gap import background_sentences, filter_gaps, split_sentences  # noqa: E402
from agh.hive_rule import MechanicalWorker  # noqa: E402

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()

# 候选模板：按缺口尾/头判
SUFFIXES = ("之前", "之后", "以前", "以后", "的时候", "时", "前", "后")
PREFIXES = ("还缺", "缺一个", "没人", "没有", "仓库里", "链路上", "这一", "这一瞬", "三")


def shape(g: str) -> str:
    """把缺口压成形状：中文数字/英文标识符换成占位符。"""
    s = re.sub(r"[a-z]+_[a-z]+", "X_Y", g)
    s = re.sub(r"[a-zA-Z]+", "W", s)
    s = re.sub(r"[0-9]+", "N", s)
    return s


def main() -> None:
    rows = []
    all_raw = []
    all_kept = []
    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        raw = tuple(final.open_gaps)
        kept = filter_gaps(raw, c.material) if raw else ()
        bg = background_sentences(c.material)
        sents = split_sentences(c.material)
        rows.append(
            {
                "id": c.case_id,
                "raw": list(raw),
                "kept": list(kept),
                "bg": sorted(bg),
                "n_sent": len(sents),
                "material_len": len(c.material),
            }
        )
        all_raw.extend(raw)
        all_kept.extend(kept)

    print(f"题目 {len(rows)}")
    print(f"原始缺口 {len(all_raw)} 条，去重 {len(set(all_raw))} 条")
    print(f"过滤后保留 {len(all_kept)} 条，去重 {len(set(all_kept))} 条")

    # 每题第一个保留缺口
    first_kept = [r["kept"][0] for r in rows if r["kept"]]
    print(f"\n有保留缺口的题 {len(first_kept)} 题")
    print("每题首个保留缺口：")
    for r in rows:
        if r["kept"]:
            print(f"  {r['id']}  {r['kept']}")

    # 模板分类：后缀
    print("\n=== 保留缺口按形状归类 ===")
    shapes = Counter(shape(g) for g in all_kept)
    for s, n in shapes.most_common(30):
        print(f"  {n:2d}  {s}")

    print("\n=== 保留缺口按后缀归类 ===")
    suf = Counter()
    for g in all_kept:
        hit = next((s for s in SUFFIXES if g.endswith(s)), "(无后缀)")
        suf[hit] += 1
    for s, n in suf.most_common():
        print(f"  {n:2d}  {s}")

    print("\n=== 每题首缺口按后缀 ===")
    suf1 = Counter()
    for g in first_kept:
        hit = next((s for s in SUFFIXES if g.endswith(s)), "(无后缀)")
        suf1[hit] += 1
    for s, n in suf1.most_common():
        print(f"  {n:2d}  {s}")

    print("\n=== 长度分布（保留缺口）===")
    lens = Counter(len(g) for g in all_kept)
    print("  " + "  ".join(f"{k}:{v}" for k, v in sorted(lens.items())))

    out_path = REPO / "runs" / "gap_templates_v3.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print(f"\n明细写入 {out_path}")


if __name__ == "__main__":
    main()
