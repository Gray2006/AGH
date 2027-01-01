"""独立验证器：把「候选自报」的指标换成「可核对的结构证据」。

垂直一致性此前是自报的，候选写一串 `vertical_moves` 就能拿分。这里给一个
不读自报深度、只核对结构证据的打分器：

对骨架里的每个垂直移动节点，要求同时满足
1. 该节点出现在 candidate.parts 里；
2. candidate.content.edges（或签名里的无歧义 `a-b` 特征）里存在一条骨架中真实存在、
   且方向正确的边指向它。父节点可以是候选引用的上下文，不要求也在 parts 里。

两个条件都可核对，且与评分里的结构距离互相牵制：硬塞节点会拉大结构距离。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .contracts import GestaltReconstruction, Skeleton
from .llm import extract_json


class Verifier(Protocol):
    name: str

    def score(self, candidate: GestaltReconstruction, skeleton: Skeleton) -> float: ...


@dataclass(frozen=True)
class StructuralVerifier:
    """按 parts + edges 证据核对垂直移动，不看自报深度。"""

    name: str = "structural"

    def score(self, candidate: GestaltReconstruction, skeleton: Skeleton) -> float:
        vertical_nodes = [m.node for m in skeleton.moves if m.vertical]
        if not vertical_nodes:
            return 0.0
        if candidate.skeleton_id != skeleton.skeleton_id:
            return 0.0
        parts = set(candidate.parts)
        expected = set(skeleton.edges)
        edges: set[tuple[str, str]] = set()
        raw_edges = candidate.content.get("edges")
        if isinstance(raw_edges, (list, tuple)):
            for edge in raw_edges:
                if (
                    isinstance(edge, (list, tuple)) and len(edge) == 2
                    and isinstance(edge[0], str) and isinstance(edge[1], str)
                ):
                    edges.add((edge[0], edge[1]))

        # A hyphen in a node ID must not lead to arbitrary split-at-first
        # interpretation. Accept a legacy feature only when its split is
        # unambiguous among known nodes (explicit structured edges still work).
        nodes = set(skeleton.nodes)
        for feature in candidate.signature.features:
            splits = [
                (feature[:i], feature[i + 1:])
                for i, char in enumerate(feature)
                if char == "-" and feature[:i] in nodes and feature[i + 1:] in nodes
            ]
            if len(splits) == 1:
                edges.add(splits[0])
        supported_nodes = {b for a, b in edges & expected if b in parts}
        return sum(node in supported_nodes for node in vertical_nodes) / len(vertical_nodes)


@dataclass(frozen=True)
class CoverageVerifier:
    """只核对覆盖率：必需项是否都在 parts 里。"""

    name: str = "coverage"

    def score(self, candidate: GestaltReconstruction, skeleton: Skeleton) -> float:
        required = set(skeleton.required_items)
        if not required:
            return 0.0
        return len(required & set(candidate.parts)) / len(required)


@dataclass(frozen=True)
class LlmJudgeVerifier:
    """让另一个模型判断「parts + edges 是否支持这些垂直移动」，返回 0–1。"""

    complete: Callable[[str], str]
    name: str = "llm-judge"
    blind: bool = False

    def score(self, candidate: GestaltReconstruction, skeleton: Skeleton) -> float:
        vertical = [m.node for m in skeleton.moves if m.vertical]
        if self.blind:
            prompt = (
                "你是独立评审。下面是一个多智能体重构结果和它要满足的骨架。\n"
                f"骨架节点：{list(skeleton.nodes)}\n"
                f"骨架边：{json.dumps([list(e) for e in skeleton.edges], ensure_ascii=False)}\n"
                f"垂直移动节点：{vertical}\n"
                f"候选 parts：{list(candidate.parts)}\n"
                f"候选 edges：{json.dumps(candidate.content.get('edges', []), ensure_ascii=False)}\n"
                "请自行判断：这个重构是否真实保留了骨架的层级关系？只输出 JSON。\n"
                '输出：{"support": 0 到 1 的数}'
            )
        else:
            prompt = (
                "判断候选重构是否用结构证据支持了这些垂直移动。只输出 JSON。\n"
                f"骨架边：{json.dumps([list(e) for e in skeleton.edges], ensure_ascii=False)}\n"
                f"垂直移动节点：{vertical}\n"
                f"候选 parts：{list(candidate.parts)}\n"
                f"候选 edges：{json.dumps(candidate.content.get('edges', []), ensure_ascii=False)}\n"
                "规则：节点在 parts 里、且存在骨架中的正确方向边指向它，才算支持。\n"
                '输出：{"support": 0 到 1 的数}'
            )
        try:
            data = extract_json(self.complete(prompt))
            value = float(data.get("support", 0.0))
        except Exception:
            return 0.0
        return min(1.0, max(0.0, value))


def make_verifier(kind: str) -> StructuralVerifier | CoverageVerifier | LlmJudgeVerifier:
    if kind == "structural":
        return StructuralVerifier()
    if kind == "coverage":
        return CoverageVerifier()
    raise ValueError(f"未知验证器: {kind}")


__all__ = ["CoverageVerifier", "StructuralVerifier", "Verifier", "make_verifier"]
