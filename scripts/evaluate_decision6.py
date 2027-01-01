"""Frozen Decision6 benchmark loader, curated source verifier and paired scoring.

The verifier is an annotation lookup for this benchmark, not a general semantic
verifier. Only public_case(case) may be given to a model. The gold labels, source
relation annotations and provenance remain on the evaluation side of the bridge.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "evaluation"
FROZEN_SHA256 = {
    "calibration": "157147fcdf776f288b3584643e046750ade9befbb5e8f682f90da143f61925c7",
    "holdout": "6aef673f0e036b79b0d544c28b4fe88dac4ca978d1778da38bccda404856316a",
}
BASELINES = ("greedy", "verified_one", "fixed")
CANDIDATES = ("route_a", "route_b")
STANCES = {"support", "refute"}


def _text(x: Any, field: str) -> str:
    if not isinstance(x, str) or not x.strip():
        raise ValueError(f"{field} must be nonempty text")
    return x


def _compact_id(x: Any, field: str) -> str:
    x = _text(x, field)
    if not x.isascii() or not x.replace("-", "").replace("_", "").isalnum():
        raise ValueError(f"{field} must be a compact ASCII identifier")
    return x


def _integer(x: Any, field: str, *, nullable: bool = False) -> int | None:
    if x is None and nullable:
        return None
    if type(x) is not int or x < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return x


def _key(o: str, c: str) -> str:
    return f"{o}:{c}"


def _ids(values: list[dict], name: str) -> set[str]:
    listed = [_compact_id(value[name], name) for value in values]
    if not listed or len(listed) != len(set(listed)):
        raise ValueError(f"{name} must be present and unique")
    return set(listed)


def _sets(values: Any, allowed: set[str], field: str) -> set[str]:
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ValueError(f"{field} must be a list of strings")
    actual = set(values)
    if len(actual) != len(values) or not actual <= allowed:
        raise ValueError(f"{field} has duplicate or unknown IDs")
    return actual


def claim_keys(case: dict) -> set[str]:
    return {
        _key(option["option_id"], criterion["criterion_id"])
        for option in case["options"]
        for criterion in case["criteria"]
    }


def relation_matrix(case: dict) -> dict[str, set[str]]:
    """Gold incidence annotation for evaluator-side assertions only."""
    matrix: dict[str, set[str]] = {k: set() for k in claim_keys(case)}
    for source in case["sources"]:
        for relation in source["relations"]:
            matrix[_key(relation["option_id"], relation["criterion_id"])].add(relation["stance"])
    return matrix


def closure(matrix: dict[str, set[str]]) -> dict[str, Any]:
    """Independent conservative closure on a relation matrix."""
    missing = sorted(k for k, values in matrix.items() if not values)
    conflicts = sorted(k for k, values in matrix.items() if values == STANCES)
    grouped: dict[str, list[set[str]]] = defaultdict(list)
    for k, values in matrix.items():
        grouped[k.partition(":")[0]].append(values)
    eligible = [o for o, values in grouped.items() if all(v == {"support"} for v in values)]
    selected = None
    if len(eligible) == 1 and not conflicts:
        only = eligible[0]
        if all(o == only or {"refute"} in values for o, values in grouped.items()):
            selected = only
    return {
        "status": "decided" if selected else "abstain",
        "option_id": selected,
        "missing": missing,
        "conflicts": conflicts,
    }


def validate_case(case: dict) -> None:
    """Reject malformed records, label inconsistencies and reference/quote errors."""
    _compact_id(case["case_id"], "case_id")
    if case["split"] not in FROZEN_SHA256:
        raise ValueError("unknown split")
    _text(case["domain"], "domain")
    _text(case["family"], "family")
    _text(case["question"], "question")
    if not case["provenance"]:
        raise ValueError("missing provenance")
    for item in case["provenance"]:
        if not _text(item["url"], "url").startswith("https://"):
            raise ValueError("provenance must point to HTTPS")
        _text(item["note"], "note")
        _text(item["anchor"], "anchor")
    options = _ids(case["options"], "option_id")
    criteria = _ids(case["criteria"], "criterion_id")
    if len(options) < 2:
        raise ValueError("at least two options required")
    keys = claim_keys(case)
    if _sets(case["required_claim_keys"], keys, "required_claim_keys") != keys:
        raise ValueError("global evidence coverage must include all option/criterion combinations")
    for option in case["options"]:
        _text(option["label"], "option.label")
        seen: set[str] = set()
        for req in option["requirements"]:
            if req["claim_key"] in seen or req["text"] != "support":
                raise ValueError("invalid option requirement")
            seen.add(req["claim_key"])
        if seen != {_key(option["option_id"], c) for c in criteria}:
            raise ValueError("option requirements must cover every criterion")
    for criterion in case["criteria"]:
        _text(criterion["description"], "criterion.description")
    _ids(case["sources"], "source_ref")
    for source in case["sources"]:
        body = _text(source["text"], "source.text")
        observed: set[tuple] = set()
        for relation in source["relations"]:
            o, c, s = relation["option_id"], relation["criterion_id"], relation["stance"]
            quote = _text(relation["quote"], "relation.quote")
            identity = (o, c, s, quote)
            if o not in options or c not in criteria or s not in STANCES or quote not in body or identity in observed:
                raise ValueError("invalid relation annotation")
            observed.add(identity)
    if case["gold"] != closure(relation_matrix(case)):
        raise ValueError("gold decision conflicts with independently annotated source incidence")


def read_jsonl(path: str | Path) -> list[dict]:
    def reject_constant(value: str):
        raise ValueError(f"non-finite JSON number: {value}")

    def strict_object(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON field: {key}")
            result[key] = value
        return result

    rows = []
    for index, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=reject_constant, object_pairs_hook=strict_object)
            if not isinstance(row, dict):
                raise ValueError("each line must be a JSON object")
        except ValueError as exc:
            raise ValueError(f"{path}:{index}: {exc}") from exc
        rows.append(row)
    return rows


def load_cases(
    path: str | Path = DATA / "decision6_holdout.jsonl", *, expected_sha256: str | None = None
) -> list[dict]:
    path = Path(path)
    if expected_sha256 and hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError("dataset hash differs from preregistration")
    cases = read_jsonl(path)
    for case in cases:
        validate_case(case)
    _ids(cases, "case_id")
    return cases


def frozen_cases(split: str) -> list[dict]:
    if split not in FROZEN_SHA256:
        raise ValueError("unknown split")
    cases = load_cases(DATA / f"decision6_{split}.jsonl", expected_sha256=FROZEN_SHA256[split])
    if any(case["split"] != split for case in cases):
        raise ValueError("mixed dataset split")
    return cases


def public_case(case: dict) -> dict:
    """Return a fresh, explicit public projection. Never expose relation labels."""
    return {
        "case_id": case["case_id"],
        "question": case["question"],
        "options": [
            {"option_id": o["option_id"], "label": o["label"], "requirements": [dict(r) for r in o["requirements"]]}
            for o in case["options"]
        ],
        "criteria": [dict(c) for c in case["criteria"]],
        "sources": [{"source_ref": s["source_ref"], "text": s["text"]} for s in case["sources"]],
        "required_claim_keys": list(case["required_claim_keys"]),
    }


def verify_relation(case: dict, option_id: str, criterion_id: str, stance: str, source_ref: str, quote: str) -> bool:
    """Curated benchmark verifier: bind relation, reference and complete quote.

    Accept the exact annotated quote, or full source text containing it. Never
    accept just a source ID, substring, model vote, or a quote copied from a
    different source. Full-source quoting is not attributed to model generation.
    """
    if not all(isinstance(v, str) for v in (option_id, criterion_id, stance, source_ref, quote)):
        return False
    if stance not in STANCES or not quote:
        return False
    for source in case["sources"]:
        if source["source_ref"] != source_ref:
            continue
        for relation in source["relations"]:
            if (
                (relation["option_id"], relation["criterion_id"], relation["stance"])
                == (option_id, criterion_id, stance)
                and (quote == relation["quote"] or quote == source["text"])
                and relation["quote"] in source["text"]
            ):
                return True
    return False


def verify_claims(case: dict, claims: list[dict]) -> tuple[dict[str, set[str]], int, int]:
    """Return incidence from verified reported claims, verified count, rejected count."""
    if not isinstance(claims, list):
        raise ValueError("claims must be a list")
    matrix: dict[str, set[str]] = {k: set() for k in claim_keys(case)}
    accepted = rejected = 0
    for claim in claims:
        if not isinstance(claim, dict):
            rejected += 1
            continue
        values = tuple(claim.get(k) for k in ("option_id", "criterion_id", "stance", "source_ref", "quote"))
        # Corrupt model data are not allowed to crash the evaluator.
        if not all(isinstance(value, str) for value in values) or not verify_relation(case, *values):
            rejected += 1
            continue
        o, c, stance, *_ = values
        matrix[_key(o, c)].add(stance)
        accepted += 1
    return matrix, accepted, rejected


def _usage(record: dict) -> tuple[int | None, int | None, int, int, bool]:
    inp = _integer(record.get("input_tokens"), "input_tokens", nullable=True)
    out = _integer(record.get("output_tokens"), "output_tokens", nullable=True)
    attempts = _integer(record["attempts"], "attempts")
    failures = _integer(record["failures"], "failures")
    if failures > attempts:
        raise ValueError("failures exceed attempts")
    if attempts == 0 and (inp not in (None, 0) or out not in (None, 0)):
        raise ValueError("zero attempts cannot have positive tokens")
    if "calls" in record:
        calls = record["calls"]
        if not isinstance(calls, list) or len(calls) != attempts:
            raise ValueError("calls must include every attempted dispatch")
        for field, total in (("input_tokens", inp), ("output_tokens", out)):
            values = [_integer(call.get(field), field, nullable=True) for call in calls]
            intended = None if any(v is None for v in values) else sum(values)
            if total != intended:
                raise ValueError("aggregate token count inconsistent with call ledger")
    budget = _integer(record["budget_tokens"], "budget_tokens")
    maximum = _integer(record["max_calls"], "max_calls")
    if budget == 0 or maximum == 0:
        raise ValueError("positive shared ceilings are required")
    known = inp is not None and out is not None
    bounded = known and attempts <= maximum and inp + out <= budget
    return inp, out, attempts, failures, bounded


def score_record(case: dict, record: dict) -> dict:
    if case["case_id"] != record.get("case_id"):
        raise ValueError("case mismatch")
    _text(record["model_id"], "model_id")
    _text(record["arm"], "arm")
    status = record["status"]
    selected = record.get("option_id")
    options = {o["option_id"] for o in case["options"]}
    if not isinstance(status, str) or status not in {"decided", "abstain", "failed"}:
        raise ValueError("unknown output status")
    if (status == "decided" and (not isinstance(selected, str) or selected not in options)) or (
        status != "decided" and selected is not None
    ):
        raise ValueError("invalid selected option")
    keys = claim_keys(case)
    missing = _sets(record["missing"], keys, "missing")
    conflicts = _sets(record["conflicts"], keys, "conflicts")
    gold = case["gold"]
    gm, gc = set(gold["missing"]), set(gold["conflicts"])
    matrix, accepted, rejected = verify_claims(case, record["claims"])
    observed = closure(matrix)
    target_matrix = relation_matrix(case)
    distinct_relations = sum(len(v) for v in matrix.values())
    target_relations = sum(len(v) for v in target_matrix.values())
    inp, out, attempts, failures, bounded = _usage(record)
    # Failure never receives credit for refusing an answer.
    correct = status == gold["status"] and selected == gold["option_id"]
    return {
        "case_id": case["case_id"],
        "split": case["split"],
        "domain": case["domain"],
        "family": case["family"],
        "model_id": record["model_id"],
        "arm": record["arm"],
        "status": status,
        "gold_status": gold["status"],
        "correct": int(correct),
        "false_closure": int(gold["status"] == "abstain" and status == "decided"),
        "unnecessary_abstention": int(gold["status"] == "decided" and status != "decided"),
        "decision_supported": int(
            status == "decided" and selected == observed["option_id"]
        ) if status == "decided" else None,
        "gold_missing_case": bool(gm),
        "gold_conflict_case": bool(gc),
        "missing_exact": int(status != "failed" and missing == gm),
        "conflict_exact": int(status != "failed" and conflicts == gc),
        "reported_missing": sorted(missing),
        "reported_conflicts": sorted(conflicts),
        "verified_missing": observed["missing"],
        "verified_conflicts": observed["conflicts"],
        "missing_report_supported": missing == set(observed["missing"]),
        "conflict_report_supported": conflicts == set(observed["conflicts"]),
        "missing_tp": len(missing & gm),
        "missing_fp": len(missing - gm),
        "missing_fn": len(gm - missing),
        "conflict_tp": len(conflicts & gc),
        "conflict_fp": len(conflicts - gc),
        "conflict_fn": len(gc - conflicts),
        "verified_claims": accepted,
        "rejected_claims": rejected,
        "unique_verified_relations": distinct_relations,
        "gold_relations": target_relations,
        "input_tokens": inp,
        "output_tokens": out,
        "actual_tokens": None if inp is None or out is None else inp + out,
        "attempts": attempts,
        "failures": failures,
        "within_budget": bool(bounded),
        "budget_tokens": record["budget_tokens"],
        "max_calls": record["max_calls"],
    }


def _ratio(n: int | float, d: int | float) -> float | None:
    return n / d if d else None


def _set_metrics(rows: list[dict], name: str) -> dict:
    tp, fp, fn = (sum(row[f"{name}_{k}"] for row in rows) for k in ("tp", "fp", "fn"))
    return {"tp": tp, "fp": fp, "fn": fn, "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
            "f1": _ratio(2 * tp, 2 * tp + fp + fn)}


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        raise ValueError("empty arm")
    known = [row["actual_tokens"] for row in rows if row["actual_tokens"] is not None]
    decided = [row for row in rows if row["gold_status"] == "decided"]
    emitted_decisions = [row for row in rows if row["status"] == "decided"]
    missing = [row for row in rows if row["gold_missing_case"]]
    conflicts = [row for row in rows if row["gold_conflict_case"]]
    accepted = sum(row["verified_claims"] for row in rows)
    rejected = sum(row["rejected_claims"] for row in rows)
    unique_relations = sum(row["unique_verified_relations"] for row in rows)
    return {
        "n": n,
        "accuracy": mean(row["correct"] for row in rows),
        "decided_case_accuracy": _ratio(sum(row["correct"] for row in decided), len(decided)),
        "status_failures": sum(row["status"] == "failed" for row in rows),
        "false_closure": sum(row["false_closure"] for row in rows),
        "unnecessary_abstentions": sum(row["unnecessary_abstention"] for row in rows),
        "unsupported_decisions": sum(row["decision_supported"] == 0 for row in emitted_decisions),
        "missing_cases": len(missing),
        "missing_detection_exact": _ratio(sum(row["missing_exact"] for row in missing), len(missing)),
        "conflict_cases": len(conflicts),
        "conflict_detection_exact": _ratio(sum(row["conflict_exact"] for row in conflicts), len(conflicts)),
        "missing_set_metrics": _set_metrics(rows, "missing"),
        "conflict_set_metrics": _set_metrics(rows, "conflict"),
        "supported_missing_reports": sum(row["missing_report_supported"] for row in rows),
        "supported_conflict_reports": sum(row["conflict_report_supported"] for row in rows),
        "verified_claims": accepted,
        "rejected_claims": rejected,
        "unique_verified_relations": unique_relations,
        "gold_relations": sum(row["gold_relations"] for row in rows),
        "citation_precision": _ratio(accepted, accepted + rejected),
        "unique_relation_precision_lower_bound": _ratio(unique_relations, unique_relations + rejected),
        "relation_recall": _ratio(unique_relations, sum(row["gold_relations"] for row in rows)),
        "unknown_usage_cases": n - len(known),
        "total_known_tokens": sum(known),
        "mean_actual_tokens": mean(known) if len(known) == n else None,
        "attempts": sum(row["attempts"] for row in rows),
        "failures": sum(row["failures"] for row in rows),
        "budget_violations_or_unknown": sum(not row["within_budget"] for row in rows),
        "domain_accuracy": {
            d: mean(row["correct"] for row in rows if row["domain"] == d)
            for d in sorted({row["domain"] for row in rows})
        },
    }


def _quantile(values: list[float], q: float) -> float:
    if not values:
        raise ValueError("empty bootstrap")
    values.sort()
    idx = (len(values) - 1) * q
    lo, hi = math.floor(idx), math.ceil(idx)
    return values[lo] + (values[hi] - values[lo]) * (idx - lo)


def pairwise(candidate: list[dict], baseline: list[dict], *, resamples: int = 4000, seed: int = 600,
             alpha: float = 0.05) -> dict:
    """Paired, domain-stratified family-cluster bootstrap.

    Tasks within a documentation family are correlated; resample whole
    families, not rows. Partial evaluation is reported but cannot pass the
    preregistered gate. Confidence intervals are exploratory with only 20
    source-topic families.
    """
    by_case = {row["case_id"]: row for row in baseline}
    if not candidate or len(candidate) != len(by_case) or {row["case_id"] for row in candidate} != set(by_case):
        raise ValueError("pairing requires the identical set of nonempty cases")
    if resamples < 100 or not 0 < alpha < 1:
        raise ValueError("invalid bootstrap settings")
    clusters: dict[str, dict[str, list[tuple]]] = defaultdict(lambda: defaultdict(list))
    diffs, candidate_cost, baseline_cost = [], [], []
    for row in candidate:
        other = by_case[row["case_id"]]
        if (row["model_id"], row["split"], row["domain"], row["family"]) != (
            other["model_id"], other["split"], other["domain"], other["family"]
        ):
            raise ValueError("paired rows have different model or case metadata")
        diff = row["correct"] - other["correct"]
        c, b = row["actual_tokens"], other["actual_tokens"]
        diffs.append(diff)
        candidate_cost.append(c)
        baseline_cost.append(b)
        clusters[row["domain"]][row["family"]].append((diff, c, b))
    shared = all(
        (r["budget_tokens"], r["max_calls"]) == (by_case[r["case_id"]]["budget_tokens"],
                                                by_case[r["case_id"]]["max_calls"])
        for r in candidate
    )
    known = None not in candidate_cost and None not in baseline_cost
    savings = 1 - sum(candidate_cost) / sum(baseline_cost) if known and sum(baseline_cost) else None
    rng = random.Random(seed)
    buckets = [list(families.values()) for _, families in sorted(clusters.items())]
    qdiff, cost_savings = [], []
    for _ in range(resamples):
        sample = [row for domain in buckets for _ in domain for row in rng.choice(domain)]
        qdiff.append(mean(row[0] for row in sample))
        if known:
            base_total = sum(row[2] for row in sample)
            if base_total:
                cost_savings.append(1 - sum(row[1] for row in sample) / base_total)
    return {
        "n": len(candidate), "families": sum(len(d) for d in clusters.values()), "resamples": resamples,
        "alpha": alpha, "seed": seed, "shared_per_case_ceilings": shared,
        "accuracy_difference": mean(diffs),
        "accuracy_difference_ci": [_quantile(qdiff, alpha / 2), _quantile(qdiff, 1 - alpha / 2)],
        "token_savings_fraction": savings,
        "token_savings_ci": [_quantile(cost_savings, alpha / 2), _quantile(cost_savings, 1 - alpha / 2)]
        if cost_savings else None,
        "wins_ties_losses": [sum(diff == n for diff in diffs) for n in (1, 0, -1)],
        "domain_diffs": {
            d: mean(row[0] for rows in families.values() for row in rows)
            for d, families in sorted(clusters.items())
        },
    }


def evaluate_records(cases: list[dict], records: list[dict], *, resamples: int = 4000) -> dict:
    by_case = {c["case_id"]: c for c in cases}
    if len(by_case) != len(cases) or not by_case:
        raise ValueError("case IDs must be unique; nonempty split required")
    arms: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    seen = set()
    for record in records:
        case = by_case.get(record["case_id"])
        if case is None:
            raise ValueError("unknown case ID")
        identity = (record["model_id"], record["arm"], record["case_id"])
        if identity in seen:
            raise ValueError("duplicate model-arm-case result")
        seen.add(identity)
        row = score_record(case, record)
        arms[record["model_id"]][record["arm"]].append(row)
    if not arms:
        raise ValueError("no results")
    expected_ids = set(by_case)
    # Full frozen dataset identity, not just row count.
    frozen = {c["case_id"]: c for c in frozen_cases("holdout")}
    full = by_case == frozen
    models = {}
    for model_id, model_arms in sorted(arms.items()):
        metrics = {arm: summarize(rows) for arm, rows in sorted(model_arms.items())}
        matched = set(BASELINES + CANDIDATES) <= set(model_arms) and all(
            {r["case_id"] for r in model_arms[arm]} == expected_ids for arm in BASELINES + CANDIDATES
        )
        comparisons = {}
        gates = {}
        for candidate in CANDIDATES:
            if candidate not in model_arms:
                continue
            cand = model_arms[candidate]
            available = [
                name for name in BASELINES
                if name in model_arms and {r["case_id"] for r in cand} == {r["case_id"] for r in model_arms[name]}
            ]
            comparisons[candidate] = {
                name: pairwise(cand, model_arms[name], resamples=resamples, alpha=0.05 / len(BASELINES))
                for name in available
            }
            strongest = None
            if available:
                strongest = sorted(available, key=lambda n: (
                    -metrics[n]["accuracy"], metrics[n]["mean_actual_tokens"]
                    if metrics[n]["mean_actual_tokens"] is not None else math.inf, n
                ))[0]
            comp = comparisons[candidate].get(strongest, {})
            saving = comp.get("token_savings_fraction")
            ci = comp.get("accuracy_difference_ci")
            lower = ci[0] if ci else None
            all_shared = all(v["shared_per_case_ceilings"] for v in comparisons[candidate].values())
            all_noninferior = all(v["accuracy_difference_ci"][0] >= -0.02 for v in comparisons[candidate].values())
            comparable = saving is not None and -0.10 <= saving <= 0.10
            cost_quality = (
                all_noninferior and saving is not None and saving >= 0.20
            ) or (comparable and lower is not None and lower > 0)
            m = metrics[candidate]
            domain_gate = all(d >= -0.05 for d in comp.get("domain_diffs", {}).values())
            safety = (
                m["false_closure"] == 0 and m["unsupported_decisions"] == 0
                and m["missing_detection_exact"] is not None and m["missing_detection_exact"] >= 0.95
                and m["conflict_detection_exact"] is not None and m["conflict_detection_exact"] >= 0.95
                and m["supported_missing_reports"] == m["n"] and m["supported_conflict_reports"] == m["n"]
                and m["status_failures"] == 0
            )
            budget = all(metrics[n]["budget_violations_or_unknown"] == 0 for n in [candidate, *available])
            gates[candidate] = {
                "strongest_available_baseline": strongest,
                "full_frozen_holdout": full,
                "all_arms_complete": matched,
                "fair_ceilings": all_shared,
                "actual_usage_known_and_within_budget": budget,
                "cost_quality": cost_quality,
                "domain_noncollapse": domain_gate,
                "safety_and_explicit_gap_conflict_detection": safety,
                "empirical_pass": bool(
                    full and matched and all_shared and budget and cost_quality and domain_gate and safety
                ),
            }
        models[model_id] = {"arms": metrics, "pairwise": comparisons, "gates": gates}
    return {
        "schema": "agh.decision6-evaluation/1",
        "cases": len(cases),
        "domain_counts": dict(Counter(c["domain"] for c in cases)),
        "full_frozen_holdout": full,
        "models": models,
        # This benchmark uses a curated oracle and one frozen test collection.
        # Even numerical passes cannot establish independent general verification,
        # second independently sourced test round, or real-world broad AGH benefit.
        "major_release_gate_complete": False,
        "limitations": [
            "Synthetic decision scenarios backed by primary-document semantics, not real system observations.",
            "Four technical domains only; cases are correlated within source-topic families.",
            "The evidence verifier is a curated relation oracle for this dataset, "
            "not an independent general semantic verifier.",
            "Model capacity diversity and second independent source collection must be reported "
            "outside this single-run summary.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, help="JSONL result records (no gold in model inputs)")
    parser.add_argument("--split", choices=tuple(FROZEN_SHA256), default="holdout")
    parser.add_argument("--resamples", type=int, default=4000)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    summary = evaluate_records(frozen_cases(args.split), read_jsonl(args.records), resamples=args.resamples)
    encoded = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.out:
        args.out.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
