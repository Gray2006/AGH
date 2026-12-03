"""题库自检：把六套题库里各写一遍的那段重复逻辑收成一处。

## 为什么

`cases_v4/v5/v6` 各自带一个 `if __name__ == "__main__"`，
里面的检查逻辑几乎逐字相同：材料长度、关键项出现次数、能否被抽取、
关键项互相包含、禁用词。加一套题库就抄一遍，改一处忘三处。

**更糟的是它们不一致**：v4 检查「关键项 4~6 个」，v5 不检查个数，
v6 检查「关键项长度 ≥5」，v8 连 `__main__` 都没有。
同一件事有四种做法，这就是不整齐。

## 用法

    from .hive_check import check_corpus, print_report
    print_report(check_corpus(CASES_V8, name="v8", min_len=5))

新题库只要提供 `case_id` / `material` / `key_items` 三个字段即可。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .hive_rule import extract_items


@dataclass
class Problem:
    """一条自检问题。"""

    case_id: str
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.case_id}: [{self.kind}] {self.detail}"


@dataclass
class CorpusReport:
    """一套题库的自检结果。"""

    name: str
    n_cases: int
    key_lens: list[int] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def mean_key_len(self) -> float:
        return sum(self.key_lens) / len(self.key_lens) if self.key_lens else 0.0

    def summary(self) -> str:
        lens = f"{min(self.key_lens)}~{max(self.key_lens)}" if self.key_lens else "-"
        head = f"{self.name}: {self.n_cases} 题，关键项 {lens} 字（平均 {self.mean_key_len:.2f}）"
        if self.ok:
            return f"{head}，全部通过"
        lines = [head, f"  不合格 {len(self.problems)} 条："]
        lines += [f"    {p}" for p in self.problems[:20]]
        if len(self.problems) > 20:
            lines.append(f"    ...还有 {len(self.problems) - 20} 条")
        return "\n".join(lines)


def check_corpus(
    cases: Sequence,
    *,
    name: str = "corpus",
    min_len: int | None = None,
    max_len: int | None = None,
    key_count: tuple[int, int] | None = None,
    material_range: tuple[int, int] = (150, 400),
    forbidden: Sequence[str] = (),
) -> CorpusReport:
    """跑一套题库的全部自检。

    参数都可以不传，传了就多查一项。这样各题库能保持自己的约束，
    但检查代码只有一份。
    """
    rep = CorpusReport(name=name, n_cases=len(cases))
    for c in cases:
        m = c.material
        cid = c.case_id
        items = set(extract_items(m))

        lo, hi = material_range
        if not (lo <= len(m) <= hi):
            rep.problems.append(Problem(cid, "长度", f"材料 {len(m)} 字，应在 {lo}~{hi}"))

        if key_count and not (key_count[0] <= len(c.key_items) <= key_count[1]):
            rep.problems.append(
                Problem(cid, "个数", f"关键项 {len(c.key_items)} 个，应在 {key_count[0]}~{key_count[1]}")
            )

        for k in c.key_items:
            rep.key_lens.append(len(k))
            if min_len is not None and len(k) < min_len:
                rep.problems.append(Problem(cid, "太短", f"{k} 只有 {len(k)} 字，要求 ≥{min_len}"))
            if max_len is not None and len(k) > max_len:
                rep.problems.append(Problem(cid, "太长", f"{k} 有 {len(k)} 字，要求 ≤{max_len}"))
            n = m.count(k)
            if n != 1:
                rep.problems.append(Problem(cid, "频次", f"{k} 出现 {n} 次，应恰好 1 次"))
            if k not in items:
                rep.problems.append(Problem(cid, "抽不出", f"{k} 不在 extract_items 的结果里"))

        # 关键项互相包含会让「命中」判分产生歧义
        ks = list(c.key_items)
        for i, a in enumerate(ks):
            for b in ks[i + 1 :]:
                if a in b or b in a:
                    rep.problems.append(Problem(cid, "包含", f"{a} / {b} 互相包含"))

        for f in forbidden:
            if f in m:
                rep.problems.append(Problem(cid, "禁用词", f"出现 {f!r}"))
    return rep


def corpus_stats(cases: Sequence, name: str = "corpus") -> dict[str, object]:
    """不检查合法性，只统计分布——用来横向比较各套题库是否同构。"""
    import statistics

    from .hive_discover import slots

    lens = [len(k) for c in cases for k in c.key_items]
    cand = [len({s.text for s in slots(c.material)}) for c in cases]
    key_n = [len(c.key_items) for c in cases]
    return {
        "name": name,
        "n": len(cases),
        "key_len": {
            "min": min(lens),
            "max": max(lens),
            "mean": round(statistics.mean(lens), 2),
            "median": statistics.median(lens),
        },
        "key_per_case": {"min": min(key_n), "max": max(key_n), "mean": round(statistics.mean(key_n), 2)},
        "candidates": {"min": min(cand), "max": max(cand), "mean": round(statistics.mean(cand), 2)},
    }
