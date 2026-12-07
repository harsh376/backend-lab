"""Summarize where an agent loop eval run's model time went, per turn.

Reads the eval workflow's result (a JSON list of case results, or an object
with a "results" list) and reports load, prefill and decode time across every
agent loop turn, by turn number and overall. Timing is recorded only for local
Ollama models; other providers report wall time alone.

    uv run python -m apps.evals.timing_summary results.json
"""

import argparse
import json
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

PHASES = ("wall_ms", "load_ms", "prefill_ms", "decode_ms")


def turn_timings(results: Iterable[dict]) -> list[tuple[int, dict[str, int]]]:
    """(turn number, timing) for every agent loop turn that recorded timing."""
    turns = []
    for result in results:
        answer = (result.get("output") or {}).get("result") or {}
        for turn in answer.get("loop_turns") or []:
            if turn.get("timing"):
                turns.append((turn["number"], turn["timing"]))
    return turns


def _quantile(values: list[float], q: float) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[round(q * 100) - 1]


def summarize(timings: list[dict[str, int]]) -> dict:
    """Median and p90 per phase, throughput, and how much prompt was cached."""
    summary: dict = {"turns": len(timings)}
    for phase in PHASES:
        values = [t[phase] for t in timings if phase in t]
        if values:
            summary[phase] = {
                "median": statistics.median(values),
                "p90": _quantile(values, 0.9),
                "total": sum(values),
            }
    for phase, tokens, name in (
        ("prefill_ms", "prefill_tokens", "prefill_tokens_per_s"),
        ("decode_ms", "decode_tokens", "decode_tokens_per_s"),
    ):
        both = [t for t in timings if t.get(phase) and tokens in t]
        if both:
            summary[name] = round(
                1000 * sum(t[tokens] for t in both) / sum(t[phase] for t in both), 1
            )
    both = [
        t for t in timings if "prefill_tokens" in t and t.get("prompt_tokens_estimate")
    ]
    if both:
        evaluated = sum(t["prefill_tokens"] for t in both)
        prompt = sum(t["prompt_tokens_estimate"] for t in both)
        # Ollama evaluates only the prompt past a cached prefix. The estimate
        # uses LiteLLM's default tokenizer, so this is approximate.
        summary["prompt_cached_share"] = round(max(0.0, 1 - evaluated / prompt), 3)
    return summary


def summarize_run(results: list[dict]) -> dict:
    turns = turn_timings(results)
    by_number: dict[int, list[dict[str, int]]] = defaultdict(list)
    for number, timing in turns:
        by_number[number].append(timing)
    return {
        "all_turns": summarize([timing for _, timing in turns]),
        "by_turn": {n: summarize(by_number[n]) for n in sorted(by_number)},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", type=Path, help="the eval workflow's result JSON")
    args = parser.parse_args(argv)
    data = json.loads(args.results.read_text())
    if isinstance(data, dict):
        data = data["results"]
    json.dump(summarize_run(data), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
