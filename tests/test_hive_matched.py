"""Matched-compute evaluation instruments, not inference-quality assertions."""

import pytest

from agh.hive_experiment import HiveCase
from agh.hive_matched import MatchedCase, ModelReply, run_matched_case, summarize_matched


class ToyBackend:
    def __init__(self, *, unknown=False, mismatch=False, unfinished=False):
        self.calls = []
        self.unknown = unknown
        self.mismatch = mismatch
        self.unfinished = unfinished

    def count_prompt(self, prompt):
        return 20

    def complete(self, prompt, *, max_output_tokens, seed):
        assert "ANSWER_KEY_ONLY" not in prompt
        self.calls.append((prompt, max_output_tokens, seed))
        return ModelReply(
            '{"figure":["alpha"],"ground":["beta"],"gaps":[],"closure":0.9}',
            None if self.unknown else (21 if self.mismatch else 20),
            min(4, max_output_tokens),
            not self.unfinished,
        )


def case():
    return MatchedCase(HiveCase("toy", "alpha beta", ("alpha", "ANSWER_KEY_ONLY")), "test")


def test_merge_ablation_shares_trace_and_no_label_leakage():
    backend = ToyBackend()
    report = run_matched_case(case(), backend, token_ceiling=100, output_ceiling=10)
    rows = {r["arm"]: r for r in report["rows"]}
    assert rows["fixed_union"]["trace"] == rows["fixed_hive"]["trace"]
    assert rows["fixed_union"]["known_tokens"] == rows["fixed_hive"]["known_tokens"] == 72
    assert rows["single"]["known_tokens"] == rows["adaptive"]["known_tokens"] == 24
    assert rows["adaptive"]["attempted_reads"] == 1
    assert report["physical_dispatches"] == len(backend.calls) == 6
    assert report["physical_known_tokens"] == 144
    summary = summarize_matched([report])
    assert summary["paired"]["fixed_hive_vs_fixed_union"]["mean_observed_token_delta"] == 0
    assert summary["arms"]["adaptive"]["cases_with_success"] == 1


def test_preflight_limits_all_arms_and_refuses_exhaustion():
    backend = ToyBackend()
    report = run_matched_case(case(), backend, token_ceiling=25, output_ceiling=100)
    assert all(row["known_tokens"] <= 25 for row in report["rows"])
    assert all(row["dispatched"] == 1 for row in report["rows"])
    assert all(limit == 5 for _, limit, _ in backend.calls)
    assert report["physical_dispatches"] == 2


@pytest.mark.parametrize("kwargs", [{"unknown": True}, {"mismatch": True}])
def test_accounting_failure_stops_dispatch_and_disables_matched_claim(kwargs):
    backend = ToyBackend(**kwargs)
    result = run_matched_case(case(), backend, token_ceiling=100, output_ceiling=10)
    assert all(r["dispatched"] == 1 and not r["accounting_valid"] for r in result["rows"])
    assert all(not r["successful_reads"] for r in result["rows"])
    assert summarize_matched([result])["paired"]["fixed_hive_vs_fixed_union"]["mean_observed_token_delta"] is None


def test_unfinished_read_is_charged_but_cannot_score():
    report = run_matched_case(case(), ToyBackend(unfinished=True), token_ceiling=100, output_ceiling=10)
    assert report["physical_known_tokens"] > 0
    assert all(r["shape_f1"] == 0 and not r["successful_reads"] for r in report["rows"])


def test_bad_config_rejected():
    with pytest.raises(ValueError):
        run_matched_case(case(), ToyBackend(), max_reads=4)
    with pytest.raises(ValueError):
        summarize_matched([])


def test_replay_uses_saved_raw_outputs_and_checks_scores():
    from copy import deepcopy

    from agh.hive_matched import verify_matched_case

    report = run_matched_case(case(), ToyBackend(), token_ceiling=100, output_ceiling=10)
    assert verify_matched_case(case(), report, token_ceiling=100, output_ceiling=10)
    altered = deepcopy(report)
    altered["rows"][-1]["shape_f1"] = 1.0
    assert not verify_matched_case(case(), altered, token_ceiling=100, output_ceiling=10)
    altered = deepcopy(report)
    altered["rows"][-1]["trace"][0]["prompt_sha256"] = "0" * 64
    assert not verify_matched_case(case(), altered, token_ceiling=100, output_ceiling=10)
