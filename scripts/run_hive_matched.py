"""Run a small paired real-model screen via a local llama.cpp server."""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from agh.hive_experiment import HiveCase
from agh.hive_llm import reading_schema
from agh.hive_matched import MatchedCase, ModelReply, run_matched_case, summarize_matched


class LocalQwen:
    def __init__(self, url: str) -> None:
        parsed = urlsplit(url)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("This no-key evaluation adapter is loopback HTTP only")
        self.url = url.rstrip("/")
        self._last_prompt: str | None = None
        self._tokens: list[int] = []

    def post(self, path: str, data: dict) -> dict:
        request = urllib.request.Request(
            self.url + path,
            data=json.dumps(data, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=120) as response:  # nosec B310: loopback only
            return json.load(response)

    def count_prompt(self, prompt: str) -> int:
        # Qwen2.5-Instruct's ChatML template, tokenized including special markers.
        rendered = (
            "<|im_start|>system\nYou follow the user's instructions. Output only requested JSON.<|im_end|>\n"
            f"<|im_start|>user\n{prompt}<|im_end|>\n<|im_start|>assistant\n"
        )
        tokens = self.post("/tokenize", {"content": rendered, "add_special": True, "parse_special": True})["tokens"]
        if not isinstance(tokens, list) or any(type(n) is not int for n in tokens):
            raise ValueError("invalid tokenized prompt")
        self._last_prompt, self._tokens = prompt, tokens
        return len(tokens)

    def complete(self, prompt: str, *, max_output_tokens: int, seed: int) -> ModelReply:
        if prompt != self._last_prompt:
            raise ValueError("prompt not preflighted")
        reply = self.post(
            "/completion",
            {
                "prompt": self._tokens,
                "n_predict": max_output_tokens,
                "seed": seed,
                "temperature": 0.2,
                "json_schema": reading_schema(),
                "cache_prompt": False,
                "stream": False,
            },
        )
        return ModelReply(
            text=reply["content"],
            prompt_tokens=reply.get("tokens_evaluated"),
            completion_tokens=reply.get("tokens_predicted"),
            complete=not reply.get("truncated") and reply.get("stop_type") in ("eos", "word"),
        )


def load_cases(path: Path) -> list[MatchedCase]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or len({r["case_id"] for r in rows}) != len(rows):
        raise ValueError("empty dataset or duplicate case ids")
    return [
        MatchedCase(
            HiveCase(r["case_id"], r["material"], tuple(r["key_items"]), tuple(r["open_gaps"])),
            r["family"],
            r["incomplete"],
        )
        for r in rows
    ]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:18452")
    p.add_argument("--cases", type=Path, default=Path("data/evaluation/hive_516_holdout.jsonl"))
    p.add_argument("--output", type=Path, required=True, help="new output directory")
    p.add_argument("--model-id", required=True, help="model identifier, pinned revision and weight hash")
    p.add_argument("--engine-id", required=True, help="runtime version/commit")
    p.add_argument("--token-ceiling", type=int, default=2400)
    p.add_argument("--max-output", type=int, default=192)
    p.add_argument("--max-reads", type=int, default=3)
    p.add_argument("--case-ids", help="comma-separated subset of exact case IDs; original order is retained")
    args = p.parse_args()
    cases = load_cases(args.cases)
    case_indices = {case.case.case_id: index for index, case in enumerate(cases)}
    if args.case_ids:
        requested = set(args.case_ids.split(","))
        if not requested or not requested <= {case.case.case_id for case in cases}:
            raise ValueError("unknown case IDs")
        cases = [case for case in cases if case.case.case_id in requested]
    args.output.mkdir(parents=True, exist_ok=False)
    model = LocalQwen(args.url)
    results = []
    with (args.output / "trace.jsonl").open("w", encoding="utf-8") as trace:
        for case in cases:
            i = case_indices[case.case.case_id]
            result = run_matched_case(
                case,
                model,
                token_ceiling=args.token_ceiling,
                output_ceiling=args.max_output,
                max_reads=args.max_reads,
                seed=17 + 1009 * i,
            )
            results.append(result)
            trace.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
            trace.flush()
            print(case.case.case_id, result["physical_dispatches"], result["physical_known_tokens"], flush=True)
    summary = summarize_matched(results)
    summary["model"] = args.model_id
    summary["engine"] = args.engine_id
    summary["corpus_sha256"] = hashlib.sha256(args.cases.read_bytes()).hexdigest()
    summary["token_ceiling_per_arm"] = args.token_ceiling
    summary["max_completion_tokens_per_dispatch"] = args.max_output
    summary["max_reads_per_arm"] = args.max_reads
    summary["case_ids"] = [case.case.case_id for case in cases]
    summary["families"] = {
        family: summarize_matched([r for r in results if r["rows"][0]["family"] == family])
        for family in sorted({case.family for case in cases})
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
