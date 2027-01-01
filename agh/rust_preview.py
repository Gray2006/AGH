"""Scoped shadow comparison and checked native execution."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class Comparison:
    evidence: int = 0
    schedules: int = 0
    decisions: int = 0
    mothers: int = 0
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


@dataclass
class Runtime:
    native: object
    evidence: int = 0
    schedules: int = 0
    decisions: int = 0
    mothers: int = 0
    fallbacks: int = 0
    cycles: int = 0
    reservations: int = 0
    writes: int = 0


_runtime = ContextVar("agh_native_runtime", default=None)


@contextmanager
def rust_runtime():
    """Select native pure computations for this context, never worker authorization."""
    try:
        import agh_evidence
        native = agh_evidence if getattr(agh_evidence, "API_VERSION", None) == 1 else None
    except (ImportError, OSError):
        native = None
    status = Runtime(native)
    token = _runtime.set(status)
    try:
        yield status
    finally:
        _runtime.reset(token)


def dispatch(kind, *args):
    status = _runtime.get()
    if status is None or _active.get() is not None:
        return None
    if status.native is None:
        status.fallbacks += 1
        return None
    try:
        if kind == "evidence":
            from .decision_single import VerifiedClaim
            from .hive_evidence import EvidenceCandidate, EvidenceVerdict

            values, conflicts = status.native.aggregate(args[0], VerifiedClaim, EvidenceCandidate, EvidenceVerdict)
            if type(values) is not dict or type(conflicts) is not tuple or values.keys() & set(conflicts):
                raise ValueError("invalid evidence response")
            status.evidence += 1
            return values, conflicts
        if kind == "decision":
            task, values, conflicts = args
            options = [(o.option_id, [(r.claim_key, r.text) for r in o.requirements]) for o in task.options]
            choice, reason = status.native.decision(list(task.required_claim_keys), options, values, bool(conflicts))
            if type(reason) is not str or (choice is not None and choice not in {o.option_id for o in task.options}):
                raise ValueError("invalid decision response")
            status.decisions += 1
            return choice, reason
        tasks = args[0]
        ids = {a.id: i for i, a in enumerate(tasks)}
        edges = [[ids[d] for d in a.depends_on] for a in tasks]
        try:
            indices = status.native.schedule(edges)
        except ValueError as exc:
            if str(exc) != "cyclic dependency":
                raise
            # Let the host independently confirm a cyclic input.
            status.cycles += 1
            return None
        if len(indices) != len(tasks) or set(indices) != set(range(len(tasks))):
            raise ValueError("invalid schedule")
        levels = {}
        previous = (-1, -1)
        for i in indices:
            level = 1 + max((levels[d] for d in edges[i]), default=-1)
            if (level, i) <= previous:
                raise ValueError("unstable schedule")
            previous = level, i
            levels[i] = level
        status.schedules += 1
        return tuple(tasks[i] for i in indices)
    except Exception:
        status.fallbacks += 1
        status.native = None
        return None


def mother_result(task, accepted, reference):
    active = _active.get()
    status = _runtime.get()
    if active is None and status is None:
        return reference(task, accepted)
    if active is not None:
        native, report = active
    else:
        native, report = status.native, status
    try:
        from .decision_mother import MotherDecision
        options = {name: i for i, name in enumerate(task.options)}
        criteria = {name: i for i, name in enumerate(task.criteria)}
        texts = {source.id: source.text for source in task.sources}
        sources, agents, votes = {}, {}, []
        for entry in accepted:
            claim = entry.claim
            if claim.stance not in ("support", "refute"):
                raise ValueError("unexpected stance")
            source = sources.setdefault(texts[claim.source_id], len(sources))
            agent = agents.setdefault(entry.agent_id, len(agents))
            votes.append((options[claim.option], criteria[claim.criterion], claim.stance == "support", source, agent))
        choice, reason, gaps, conflicts = native.mother(len(options), len(criteria), votes)

        def decode(cells):
            return tuple((task.options[o], task.criteria[c]) for o, c in cells)

        refs = tuple(dict.fromkeys(entry.id for entry in accepted))
        result = MotherDecision("abstained" if choice is None else "decided",
                                None if choice is None else task.options[choice],
                                reason, refs, decode(gaps), decode(conflicts))
        report.mothers += 1
    except Exception:
        if active is None:
            report.fallbacks += 1
            report.native = None
        else:
            report.errors += 1
        return reference(task, accepted)
    if active is None:
        return result
    expected = reference(task, accepted)
    if result != expected:
        report.differences += 1
    return expected


def _runtime_status():
    status = _runtime.get()
    if status is not None and status.native is not None and _active.get() is None:
        return status
    return None


def write_frame(file, frame):
    """False means no write was attempted. Never retry an ambiguous append."""
    status = _runtime_status()
    writer = getattr(status.native, "append_frame", None) if status else None
    if writer is None:
        return False
    writer(file, frame)
    status.writes += 1
    return True


def worker_slots(order, cfg, initial, attempts):
    """Reserve one slot at a time. Never execute a callback inside a retry handler."""
    status = _runtime_status()
    cursor = None
    if status:
        try:
            cursor = status.native.TaskCursor(len(order), cfg.max_calls, cfg.max_retries,
                                              cfg.max_tokens, initial)
        except (AttributeError, TypeError, OverflowError, ValueError):
            status.fallbacks += 1
    remaining = cfg.max_tokens - initial
    index = retry = 0
    while index < len(order):
        stop = ""
        if 1 + len(attempts) >= cfg.max_calls:
            stop = "call_budget"
        elif not remaining and cfg.max_tokens:
            stop = "token_budget"
        slot = (index, retry, remaining, stop)
        if cursor is not None:
            try:
                native = cursor.reserve()
                if native != slot:
                    raise ValueError("reservation mismatch")
                slot = native
                status.reservations += 1
            except (TypeError, ValueError, RuntimeError, OverflowError):
                cursor = None
                status.fallbacks += 1
        yield order[slot[0]], slot[1], slot[2], slot[3]
        # All other outcomes, including cancellation, return from the caller.
        result = attempts[-1]
        again = result.status == "retry"
        if cursor is not None:
            try:
                cursor.settle(index, retry, result.used_tokens, again)
            except (TypeError, ValueError, RuntimeError, OverflowError):
                cursor = None
                status.fallbacks += 1
        remaining -= result.used_tokens
        if again:
            retry += 1
        else:
            index += 1
            retry = 0
