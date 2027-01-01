"""Scoped shadow execution. Reference results alone drive decisions and tools."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class Comparison:
    evidence: int = 0
    schedules: int = 0
    decisions: int = 0
    replays: int = 0
    errors: int = 0
    differences: int = 0


_active = ContextVar("agh_rust_preview", default=None)


@contextmanager
def shadow():
    import agh_evidence

    if agh_evidence.API_VERSION != 1:
        raise RuntimeError("incompatible evidence extension")
    report = Comparison()
    token = _active.set((agh_evidence, report))
    try:
        yield report
    finally:
        _active.reset(token)


def compare_evidence(accepted, result):
    active = _active.get()
    if active is None:
        return
    native, report = active
    report.evidence += 1
    try:
        from .decision_single import VerifiedClaim
        from .hive_evidence import EvidenceCandidate, EvidenceVerdict

        other = native.aggregate(accepted, VerifiedClaim, EvidenceCandidate, EvidenceVerdict)
        if result != other or list(result[0]) != list(other[0]):
            report.differences += 1
    except Exception:
        report.errors += 1


def compare_schedule(assignments, order):
    active = _active.get()
    if active is None:
        return
    native, report = active
    report.schedules += 1
    try:
        ids = {a.id: i for i, a in enumerate(assignments)}
        edges = [[ids[d] for d in a.depends_on] for a in assignments]
        if native.schedule(edges) != [ids[a.id] for a in order]:
            report.differences += 1
    except Exception:
        report.errors += 1


def compare_decision(task, values, conflicts, result):
    active = _active.get()
    if active is None:
        return
    native, report = active
    report.decisions += 1
    try:
        options = [(o.option_id, [(r.claim_key, r.text) for r in o.requirements]) for o in task.options]
        if native.decision(list(task.required_claim_keys), options, values, bool(conflicts)) != result:
            report.differences += 1
    except Exception:
        report.errors += 1


def compare_replay(result):
    active = _active.get()
    if active is None or result.plan is None:
        return
    native, report = active
    report.replays += 1
    try:
        tasks = result.plan.assignments
        ids = {a.id: i for i, a in enumerate(tasks)}
        order = native.schedule([[ids[d] for d in a.depends_on] for a in tasks])
        cfg = result.config
        attempts = [(a.assignment_id, a.status, a.used_tokens) for a in result.attempts]
        receipt = native.replay_tasks(
            [tasks[i].id for i in order], attempts, (cfg.max_calls, cfg.max_tokens, cfg.max_retries),
            result.planner_usage, result.stop_reason,
        )
        if receipt != (result.calls, result.spent_tokens, sum(a.status == "complete" for a in result.attempts)):
            report.differences += 1
    except Exception:
        report.errors += 1
