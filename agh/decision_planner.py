"""Optional genuinely model-planned mother-hive DAG.

The host provides the authorized worker IDs and their permitted source refs.
The planner proposes a bounded plan; the mother kernel independently checks
all scopes, task identities, dependencies, distinct workers and budgets.
No plan grants new action/tool authority. Default partitioning in
agh.decision is still zero-model-token; this planner is opt-in.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .decision import DecisionProblem, _planner
from .decision_model import DecisionBackend
from .decision_mother import ChildAssignment, MotherConfig, MotherPlan, MotherTask, _ordered_plan


def _unique_json(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate plan field")
        out[key] = value
    return out


@dataclass
class ModelMotherPlanner:
    problem: DecisionProblem
    backend: DecisionBackend
    allowed_sources: Mapping[str, Sequence[str]]
    max_tasks: int = 8
    max_output_tokens: int = 384
    seed: int = 17
    fallback_to_partition: bool = False
    records: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if type(self.fallback_to_partition) is not bool:
            raise ValueError("fallback_to_partition must be bool")
        if type(self.max_tasks) is not int or not 2 <= self.max_tasks <= 32:
            raise ValueError("max_tasks must be between 2 and 32")
        if type(self.max_output_tokens) is not int or self.max_output_tokens < 1:
            raise ValueError("positive output limit required")
        refs = set(dict(self.problem.sources))
        if len(self.allowed_sources) < 2 or any(
            not isinstance(worker, str) or not worker
            or not set(scope) <= refs or len(set(scope)) != len(scope)
            for worker, scope in self.allowed_sources.items()
        ):
            raise ValueError("invalid host source permissions")
        # Copy caller containers. A model cannot modify host permissions.
        self.allowed_sources = {worker: tuple(scope) for worker, scope in self.allowed_sources.items()}

    def __call__(self, task: MotherTask, workers: tuple[str, ...], budget: int) -> MotherPlan:
        if task != self.problem.mother_task() or set(workers) != set(self.allowed_sources):
            raise ValueError("planner manifest does not match authorized task")
        if type(budget) is not int or budget < 0:
            raise ValueError("invalid planner budget")
        ids = [f"t{i+1}" for i in range(self.max_tasks)]
        input_data = {
            "question": task.question,
            "options": dict(self.problem.options),
            "criteria": dict(self.problem.criteria),
            # Planner receives only declared source IDs, not all private text.
            "source_ids": [s.id for s in task.sources],
            "worker_permissions": {k: list(v) for k, v in self.allowed_sources.items()},
            "task_ids": ids,
        }
        prompt = (
            "You are the mother task planner. Assign separate evidence subproblems to at least two different "
            "authorized workers. Cover the necessary options and hard criteria, use only that worker's permitted "
            "source IDs, express dependencies only where needed. Each assignment MUST have a different scope. "
            "For two options and one criterion, assign the first option to one worker and the second option "
            "to another worker. Include all permitted source IDs if their relevance is not known. "
            "Do not execute actions, invent tools or decide "
            "the answer. Return JSON {tasks:[{id,agent,options,criteria,sources,depends_on}]}. "
            + json.dumps(input_data, ensure_ascii=False, separators=(",", ":"))
        )

        def enum(values):
            return {"type": "string", "enum": list(values)}

        def array(values, minimum=1):
            return {"type": "array", "items": enum(values), "minItems": minimum, "maxItems": len(values)}

        fields = {
            "id": enum(ids),
            "agent": enum(workers),
            "options": array(task.options),
            "criteria": array(task.criteria),
            "sources": array([s.id for s in task.sources], 0),
            "depends_on": array(ids, 0),
        }
        schema = {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array", "minItems": 2, "maxItems": self.max_tasks,
                    "items": {"type": "object", "properties": fields, "required": list(fields),
                              "additionalProperties": False},
                }
            },
            "required": ["tasks"], "additionalProperties": False,
        }
        record: dict[str, Any] = {"dispatched": False, "raw": None, "used_tokens": 0, "error": None}
        self.records.append(record)

        def fail_known(reason: str, used: int) -> MotherPlan:
            record["error"] = reason
            if self.fallback_to_partition and used <= budget:
                # Safe fallback only when actual spent tokens are known. The
                # host-generated partition cannot broaden worker permissions.
                candidate = _planner(task, workers[:self.max_tasks], budget - used, self.allowed_sources)
                fallback = MotherPlan(candidate.assignments, used)
                _ordered_plan(task, fallback, self.allowed_sources, MotherConfig(max_tasks=self.max_tasks))
                record["fallback"] = "deterministic_partition"
                return fallback
            return MotherPlan((), used)

        try:
            n = self.backend.count_prompt(prompt)
            if type(n) is not int or n < 1:
                raise ValueError("invalid preflight token count")
        except Exception:
            return fail_known("preflight failed", 0)
        cap = min(self.max_output_tokens, budget - n)
        record.update(preflight_prompt_tokens=n, output_cap=max(0, cap))
        if cap < 1:
            return fail_known("insufficient planner budget", 0)
        record.update(dispatched=True, used_tokens=None)
        try:
            reply = self.backend.complete_decision(prompt, schema=schema, max_output_tokens=cap, seed=self.seed)
        except Exception:
            record["error"] = "dispatch failed, usage unknown"
            return MotherPlan((), None)
        record["raw"] = reply.text
        counts = (reply.prompt_tokens, reply.completion_tokens)
        if any(type(value) is not int or value < 0 for value in counts):
            record["error"] = "unknown token usage"
            return MotherPlan((), None)
        record.update(prompt_tokens=counts[0], completion_tokens=counts[1], used_tokens=sum(counts))
        if counts[0] != n or counts[1] > cap:
            record["error"] = "accounting mismatch"
            return MotherPlan((), None)
        if not reply.complete:
            return fail_known("incomplete plan", sum(counts))
        try:
            parsed = json.loads(reply.text, object_pairs_hook=_unique_json)
            if not isinstance(parsed, dict) or set(parsed) != {"tasks"}:
                raise ValueError("invalid plan object")
            tasks = parsed["tasks"]
            if not isinstance(tasks, list) or not 2 <= len(tasks) <= self.max_tasks:
                raise ValueError("invalid task list")
            assignments = []
            for entry in tasks:
                if not isinstance(entry, dict) or set(entry) != set(fields):
                    raise ValueError("invalid task fields")
                if entry["id"] not in ids or entry["agent"] not in workers:
                    raise ValueError("unknown task/worker ID")
                for key in ("options", "criteria", "sources", "depends_on"):
                    if not isinstance(entry[key], list) or any(not isinstance(v, str) for v in entry[key]):
                        raise ValueError("invalid task scope")
                # Defense in depth; mother independently validates every plan.
                if not set(entry["sources"]) <= set(self.allowed_sources[entry["agent"]]):
                    raise ValueError("worker source permission violation")
                assignments.append(ChildAssignment(
                    entry["id"], entry["agent"], tuple(entry["options"]), tuple(entry["criteria"]),
                    tuple(entry["sources"]), tuple(entry["depends_on"]),
                ))
            result = MotherPlan(tuple(assignments), sum(counts))
            _ordered_plan(task, result, self.allowed_sources, MotherConfig(max_tasks=self.max_tasks))
        except (TypeError, ValueError):
            return fail_known("invalid model plan", sum(counts))
        return result
