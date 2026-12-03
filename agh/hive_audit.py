"""题库泄漏审计：把这一轮踩的五次坑固化成检查函数。

## 为什么需要

v3、v4、v5、v6、v8 我都造出过「题库本身允许一条不聪明的策略拿高分」的版本。
每次都是同一个形状，每次都要跑一遍实验才发现。**这次先审再测。**

五种已踩过的泄漏：

1. **频次泄漏**：关键项出现次数 ≠ 噪声出现次数。
   纯频次基线就能拿 0.58（v3 初版）。

2. **长度泄漏**：关键项与噪声项长度分布不同。
   `@去掉最短` 靠「噪声都是 4 字、关键项 5~7 字」拿 0.8989（v8 初版）。

3. **无噪声**：所有顿号槽位都是关键项。
   「全收」直接 1.0000，任何组合策略都白拿分（v8 更早一版）。

4. **单一模板**：所有题用同一句式，某视角每题命中数恒定。
   F1 变成常数，方差 0（v5 初版测得假的「+0.0333 稳健」）。

5. **覆盖偏置**：某条规则的定义恰好等于「取全部关键项」。
   `短语`（≤4 字）在关键项全为 2~4 字的题库上就是这种情况（v3/v4/v5）。

本模块提供可复用的审计项，新题库造完先跑一遍。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from .hive_cases import HiveCase
from .hive_discover import slots


@dataclass
class Finding:
    """一条审计发现。"""

    kind: str
    detail: str
    severity: str  # "fatal" / "warn" / "ok"


def audit_frequency(cases: list[HiveCase]) -> list[Finding]:
    """审计 1：关键项频次是否明显高于噪声（频次泄漏）。"""
    out: list[Finding] = []
    key_counts: list[int] = []
    noise_counts: list[int] = []
    for c in cases:
        cand = [s.text for s in slots(c.material)]
        keys = set(c.key_items)
        for k in keys:
            key_counts.append(c.material.count(k))
        for x in cand:
            if x not in keys:
                noise_counts.append(c.material.count(x))
    if not noise_counts:
        return [Finding("frequency", "没有噪声项，无法审计（见审计 3）", "warn")]
    mk = statistics.mean(key_counts)
    mn = statistics.mean(noise_counts)
    if mn > 0 and mk / mn > 1.3:
        out.append(Finding("frequency", f"关键项平均出现 {mk:.2f} 次 vs 噪声 {mn:.2f} 次，纯频次基线会偏高", "fatal"))
    else:
        out.append(Finding("frequency", f"关键 {mk:.2f} 次 / 噪声 {mn:.2f} 次，正常", "ok"))
    return out


def audit_length(cases: list[HiveCase]) -> list[Finding]:
    """审计 2：关键项与噪声项的长度分布是否可区分（长度泄漏）。"""
    out: list[Finding] = []
    kl: list[int] = []
    nl: list[int] = []
    for c in cases:
        cand = [s.text for s in slots(c.material)]
        keys = set(c.key_items)
        kl += [len(k) for k in keys]
        nl += [len(x) for x in cand if x not in keys]
    if not nl:
        return [Finding("length", "没有噪声项，无法审计", "warn")]
    dk, dn = statistics.mean(kl), statistics.mean(nl)
    diff = abs(dk - dn)
    # 长度分布重叠度：关键项长度范围内有多少噪声也在里面
    kset = set(kl)
    overlap = sum(1 for x in nl if x in kset) / len(nl)
    out.append(
        Finding(
            "length",
            f"关键均长 {dk:.2f} / 噪声均长 {dn:.2f}，差 {diff:.2f}",
            "ok" if diff < 1.0 else "fatal",
        )
    )
    out.append(
        Finding(
            "length_overlap",
            f"噪声项中长度落在关键项长度集合内的比例 {overlap:.1%}（越高越难靠长度区分）",
            "ok" if overlap > 0.7 else "fatal",
        )
    )
    return out


def audit_noise(cases: list[HiveCase]) -> list[Finding]:
    """审计 3：是否存在噪声项。没有噪声 = 全收免费满分。"""
    tot_cand = tot_keys = 0
    for c in cases:
        tot_cand += len({s.text for s in slots(c.material)})
        tot_keys += len(c.key_items)
    ratio = tot_keys / tot_cand if tot_cand else 1.0
    if ratio > 0.95:
        return [Finding("noise", f"关键项占候选槽位 {ratio:.0%}，没有噪声——「全收」会直接满分", "fatal")]
    return [Finding("noise", f"关键项占候选 {ratio:.0%}，有区分空间", "ok")]


def audit_template(cases: list[HiveCase]) -> list[Finding]:
    """审计 4：句式是否单一（单一模板会让 F1 变成常数）。"""
    # 用「每题的候选槽位数」的方差作为句式多样性的粗代理
    cands = [len({s.text for s in slots(c.material)}) for c in cases]
    if len(set(cands)) == 1:
        return [Finding("template", f"所有题的候选槽位数都是 {cands[0]}，句式可能过于单一", "warn")]
    return [Finding("template", f"候选槽位数 {min(cands)}~{max(cands)}，有变化", "ok")]


def audit_all(cases: list[HiveCase], name: str = "") -> list[Finding]:
    """跑全部审计。"""
    out: list[Finding] = []
    out += audit_frequency(cases)
    out += audit_length(cases)
    out += audit_noise(cases)
    out += audit_template(cases)
    if name:
        out = [Finding(f.kind, f"[{name}] {f.detail}", f.severity) for f in out]
    return out


def report(cases: list[HiveCase], name: str = "") -> str:
    """人读的审计报告。"""
    lines = [f"=== 泄漏审计：{name or '未命名'}（{len(cases)} 题）==="]
    fatal = 0
    for f in audit_all(cases, name):
        mark = {"fatal": "FAIL", "warn": "WARN", "ok": "ok  "}[f.severity]
        if f.severity == "fatal":
            fatal += 1
        lines.append(f"  [{mark}] {f.kind}: {f.detail}")
    lines.append(f"  -> 致命问题 {fatal} 条")
    return "\n".join(lines)


if __name__ == "__main__":
    from .cases_v3 import CASES_V3
    from .cases_v6 import CASES_V6
    from .cases_v8 import CASES_V8

    for nm, cs in (("v3", CASES_V3), ("v6", CASES_V6), ("v8", CASES_V8)):
        print(report(list(cs), nm))
        print()
