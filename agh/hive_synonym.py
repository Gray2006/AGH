"""同义词表：让检索能跨过「缓存/缓冲区」这类换名的坎。

## 为什么需要

上一轮实测证伪了「换词重叠就能解决同义」的假设：

    字面 in 命中 6/10
    jieba 词重叠命中 6/10   <- 一个没多

    缺口「写满」 vs 知识「已满」   -> 两个不同的词，零重叠
    缺口「缓存」 vs 知识「缓冲区」 -> 也是不同词

这是**同义问题**，词边界解决不了。真正的解法是词向量或 LLM，
但两者当前都不可用（无预训练模型文件、无 API key）。

所以先做最笨但立刻可用的一条：手写同义词表。

## 为什么这条路可以接受

1. **完全可审计**：映射写在 JSON 里，人能读懂、能改、能查错。
   这个项目已经因为「无法复核」踩过五次泄漏坑。
2. **接口留好以后换**：`expand()` 是唯一的扩展点。
   以后接词向量，只需换掉 `expand` 的实现，调用方一行不用改。
3. **不会假装理解**：表里有的才扩，没写的就不扩。
   它不会「猜」两个词同义——猜错比不扩更糟。

## 边界

- 只做**已知**同义，覆盖不到表外的词。
- 一个词可能有多个同义方向，全部展开会让查询变宽、误中变多。
  所以默认单向：只从「口语/简称」扩到「标准术语」，反向不扩。
- 词表要人工维护，这是真实成本，不掩饰。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

DEFAULT_SYNONYMS: dict[str, tuple[str, ...]] = {
    # 存储 / 缓冲区
    "缓存": ("缓冲区", "buffer", "cache"),
    "缓存写满": ("缓冲区已满", "已满", "写满"),
    "写满": ("已满", "满了"),
    "满了": ("已满", "写满"),
    "轮转": ("按段轮转", "轮换"),
    # 回收 / 释放
    "回收": ("释放", "reclaim", "reclamation"),
    "释放": ("回收",),
    "代际": ("epoch", "generation"),
    # 队列 / 失败处理
    "重放": ("重试", "retry", "重处理"),
    "重试": ("重放", "retry"),
    "死信": ("DLQ", "dead letter"),
    "补偿": ("补救", "compensate"),
    # 通用
    "指针": ("pointer",),
    "覆盖": ("覆写", "overwrite"),
}
"""默认同义词表。键是「可能要查的说法」，值是「知识里可能用的说法」。

刻意保守：只写项目里实际遇到过的同义，不铺全量。
"""


class SynonymMap:
    """把查询词展开成一组等价的说法。

    ## 用法

        m = SynonymMap()
        m.expand("缓存写满")   -> ("缓存写满", "缓冲区已满", "已满", "写满", ...)

    检索时用展开后的每个说法都试一遍，任一命中即算命中。

    ## 设计要点

    - **单向**：只从表里的键扩到值，不反过来。反向会让「标准术语」
      也去匹配「口语简称」，污染结果。
    - **递归只走一层**：键的值如果本身又是键，再扩一次就停。
      避免 A→B→A 的死循环，也避免展开爆炸。
    - **可加载外部文件**：表可以放在 JSON 里，便于人工维护而不用改代码。
    """

    def __init__(
        self,
        mapping: dict[str, Iterable[str]] | None = None,
        *,
        path: str | Path | None = None,
    ) -> None:
        raw: dict[str, tuple[str, ...]] = {}
        if path is not None:
            raw.update(self._load(path))
        if mapping is not None:
            for k, vs in mapping.items():
                raw[k] = tuple(vs)
        if not raw:
            raw = dict(DEFAULT_SYNONYMS)
        self._map = raw

    @staticmethod
    def _load(path: str | Path) -> dict[str, tuple[str, ...]]:
        p = Path(path)
        if not p.exists():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"同义词表必须是 JSON 对象：{path}")
        return {str(k): tuple(str(x) for x in v) for k, v in data.items()}

    @property
    def size(self) -> int:
        return len(self._map)

    def expand(self, term: str, *, one_hop: bool = True) -> tuple[str, ...]:
        """把 term 展开成等价的说法，原词排第一。

        没在表里就原样返回——**不猜**。
        """
        t = (term or "").strip()
        if not t:
            return ()
        out: list[str] = [t]
        direct = self._map.get(t, ())
        for v in direct:
            if v and v not in out:
                out.append(v)
        if not one_hop:
            for v in list(direct):
                for v2 in self._map.get(v, ()):
                    if v2 and v2 not in out:
                        out.append(v2)
        return tuple(out)

    def expand_all(self, terms: Iterable[str]) -> tuple[str, ...]:
        """批量展开，去重保序。"""
        out: list[str] = []
        for t in terms:
            for x in self.expand(t):
                if x not in out:
                    out.append(x)
        return tuple(out)

    def to_dict(self) -> dict[str, list[str]]:
        """导出成可直接写盘的 JSON 结构。"""
        return {k: list(v) for k, v in self._map.items()}


__all__ = ["DEFAULT_SYNONYMS", "SynonymMap"]
