import dataclasses
import hashlib
import json
import random
import unittest

from agh.decision import DecisionProblem
from agh.decision_bound import decide_bound_records
from agh.decision_coverage import audit_source_coverage
from agh.decision_records import RecordBinding, RecordPredicate, TypedRecordVerifier


def make(records, options=("A", "B"), fields=("x", "y")):
    data = tuple(
        (f"r{i}", d if isinstance(d, str) else json.dumps(d, sort_keys=True)) for i, (o, d) in enumerate(records)
    )
    p = DecisionProblem("test case", tuple((o, o) for o in options), tuple((f, f) for f in fields), data)
    bindings = {
        r: RecordBinding(o, hashlib.sha256(s.encode()).hexdigest())
        for (r, s), (o, d) in zip(data, records, strict=True)
    }
    predicates = {f: RecordPredicate((f,), "eq", 1) for f in fields}
    return p, bindings, predicates


class TestBound(unittest.TestCase):
    def test_unique(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        a = decide_bound_records(p, b, k)
        self.assertEqual((a.option_id, a.reason, a.checks, a.required_checks, a.model_tokens), ("A", "unique", 4, 4, 0))
        self.assertEqual(a.facts[0].source_ref, "r0")

    def test_two_qualify(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 1, "y": 1})])
        self.assertIsNone(decide_bound_records(p, b, k).option_id)

    def test_no_qualify(self):
        p, b, k = make([("A", {"x": 0, "y": 1}), ("B", {"x": 1, "y": 0})])
        self.assertIsNone(decide_bound_records(p, b, k).option_id)

    def test_missing_eliminated(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0})])
        r = decide_bound_records(p, b, k)
        self.assertEqual((r.option_id, r.reason, r.missing), (None, "missing", ("B:y",)))
        self.assertEqual(audit_source_coverage(p, TypedRecordVerifier(p, b, k)).decision, "A")

    def test_missing_option(self):
        p, b, k = make([("A", {"x": 1, "y": 1})])
        self.assertEqual(decide_bound_records(p, b, k).missing, ("B:x", "B:y"))

    def test_conflict(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("A", {"x": 0, "y": 1}), ("B", {"x": 0, "y": 1})])
        r = decide_bound_records(p, b, k)
        self.assertEqual((r.option_id, r.conflicts), (None, ("A:x",)))

    def test_duplicate_support(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        self.assertEqual(decide_bound_records(p, b, k).option_id, "A")

    def test_budget(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        r = decide_bound_records(p, b, k, max_checks=3)
        self.assertEqual((r.option_id, r.reason, r.checks, r.required_checks), (None, "budget", 0, 4))

    def test_budget_type(self):
        p, b, k = make([("A", {"x": 1, "y": 1})])
        for n in (True, -1, 2.0):
            with self.subTest(n=n), self.assertRaises(ValueError):
                decide_bound_records(p, b, k, max_checks=n)

    def test_forged_digest(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        b["r0"] = RecordBinding("A", "0" * 64)
        self.assertEqual(decide_bound_records(p, b, k).reason, "unresolved")

    def test_binding_contract(self):
        p, b, k = make([("A", {"x": 1, "y": 1})])
        for b2, k2 in (
            ({}, k),
            (b, {}),
            ({"r0": RecordBinding("C", b["r0"].sha256)}, k),
            ({"r0": {"option_id": "A"}}, k),
            (b, {"x": k["x"], "y": "x"}),
        ):
            with self.subTest(b=b2, k=k2), self.assertRaises(ValueError):
                decide_bound_records(p, b2, k2)

    def test_strict_json(self):
        for bad in (
            '{"x":1,"x":0,"y":1}',
            '{"x":1,"y":NaN}',
            '{"x":true,"y":1}',
            '{"x":"1","y":1}',
            "[]",
            '{"x":{},"y":1}',
            '{"x":1,"y":1,"s":"\\ud800"}',
        ):
            p, b, k = make([("A", bad), ("B", {"x": 0, "y": 1})])
            with self.subTest(bad=bad):
                self.assertEqual(decide_bound_records(p, b, k).reason, "unresolved")

    def test_randomized_complete_against_exhaustive(self):
        rng = random.Random(917)
        for _i in range(300):
            options = ("A", "B", "C")
            records = [(o, {"x": rng.randint(0, 1), "y": rng.randint(0, 1)}) for o in options]
            for _j in range(rng.randint(0, 4)):
                records.append((rng.choice(options), {"x": rng.randint(0, 1), "y": rng.randint(0, 1)}))
            rng.shuffle(records)
            p, b, k = make(records, options)
            a = decide_bound_records(p, b, k)
            old = audit_source_coverage(p, TypedRecordVerifier(p, b, k))
            self.assertEqual(
                (a.option_id, set(a.facts), set(a.conflicts)), (old.decision, set(old.evidence), set(old.conflicts))
            )
            self.assertEqual(old.attempted_probes, a.checks * 2 * len(options))

    def test_fresh_snapshot_not_stale(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        self.assertEqual(decide_bound_records(p, b, k).option_id, "A")
        p2 = dataclasses.replace(p, sources=(("r0", '{"x":0,"y":0}'), p.sources[1]))
        self.assertIsNone(decide_bound_records(p2, b, k).option_id)

    def test_no_mutation(self):
        p, b, k = make([("A", {"x": 1, "y": 1}), ("B", {"x": 0, "y": 1})])
        before = (dataclasses.asdict(p), dict(b), dict(k))
        self.assertEqual(decide_bound_records(p, b, k), decide_bound_records(p, b, k))
        self.assertEqual(before, (dataclasses.asdict(p), b, k))
