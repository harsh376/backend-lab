"""Day 01: Latency metrics (TTFT, ITL, TPS, percentiles, end-to-end).

Read README.md first. Fill in the TODOs, then run:  python exercise.py
Stdlib only. Takes ~25 seconds because the fake model really sleeps.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterator

# ---------------------------------------------------------------------------
# PROVIDED: a fake streaming LLM. Don't edit. Treat it like a black box.
# ---------------------------------------------------------------------------


def fake_llm_stream(
    prompt: str, max_tokens: int = 30, seed: int | None = None
) -> Iterator[str]:
    """Inference-only: yields tokens like a model running on a GPU.

    - Prefill time grows with prompt length; ~5% of the time the GPU is busy and it's much slower.
    - Each subsequent token arrives after a small, slightly noisy gap (decode).
    """
    rng = random.Random(seed)
    prefill = 0.010 + 0.0005 * len(prompt.split())
    if rng.random() < 0.05:
        prefill *= rng.uniform(4, 10)
    time.sleep(prefill)
    for i in range(max_tokens):
        if i > 0:
            time.sleep(rng.lognormvariate(math.log(0.003), 0.35))
        yield f"tok{i} "


def client_stream(
    prompt: str, max_tokens: int = 30, seed: int | None = None
) -> Iterator[str]:
    """End-to-end: what a client sees. Adds network round trip + time waiting in a queue."""
    rng = random.Random(None if seed is None else seed + 10_000)
    network = rng.uniform(0.010, 0.020)  # one-way-ish network delay
    queue = rng.expovariate(1 / 0.004)  # usually tiny...
    if rng.random() < 0.08:
        queue += rng.uniform(0.10, 0.25)  # ...occasionally stuck behind others
    time.sleep(network + queue)
    yield from fake_llm_stream(prompt, max_tokens, seed)


PROMPTS = [
    "Summarize this paragraph",
    "Write a haiku about GPUs " * 3,
    "Explain the attention mechanism in transformers in simple terms " * 6,
]


# ---------------------------------------------------------------------------
# TODO 1: measure a single streaming response.
# ---------------------------------------------------------------------------


def measure_stream(stream: Iterator[str]) -> dict:
    """Consume `stream` and return:
        {
          "ttft": seconds until the first token,
          "itls": list of gaps between consecutive tokens (seconds),
          "total": seconds until the last token,
          "n_tokens": number of tokens,
          "perceived_tps": (n_tokens - 1) / (total - ttft),
        }
    Hint: start the clock *before* pulling the first token (time.perf_counter()).
    Note: a generator doesn't run until you call next() on it, so the "request is sent"
    at the moment you start iterating.
    """
    start_time = time.perf_counter()
    prev = start_time
    ttft = None
    itl_latencies = []
    num_tokens = 0

    for _ in stream:
        num_tokens += 1
        current = time.perf_counter()
        if ttft is None:
            ttft = current - prev
        else:
            itl_latencies.append(current - prev)
        prev = current

    total_time = prev - start_time
    perceived_ms = (num_tokens - 1) / (total_time - ttft)
    return {
        "ttft": ttft,
        "itls": [gap for gap in itl_latencies],
        "total": total_time,
        "n_tokens": num_tokens,
        "perceived_tps": perceived_ms,
    }


# ---------------------------------------------------------------------------
# TODO 2: percentiles, computed by hand.
# ---------------------------------------------------------------------------


def percentile(values: list[float], p: float) -> float:
    """Return the p-th percentile (0-100) using linear interpolation between closest ranks.

    This matches numpy.percentile's default. Recipe:
      sort the values; rank = (p / 100) * (len - 1);
      interpolate between values[floor(rank)] and values[ceil(rank)].
    """
    sorted_values = sorted(values)
    n = len(sorted_values)

    # Compute fractional index
    h = (n - 1) * p / 100

    # Interpolate
    lo, hi = math.floor(h), math.ceil(h)
    result = sorted_values[lo] + (h - lo) * (sorted_values[hi] - sorted_values[lo])
    return result


def summarize(values: list[float]) -> dict:
    """Return {"mean", "p50", "p90", "p95", "p99"} for `values`."""
    return {
        "mean": sum(values) / len(values),
        "p50": percentile(values, 50),
        "p90": percentile(values, 90),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
    }


def print_summary(
    label: str, values: list[float], unit_scale: float = 1000, unit: str = "ms"
) -> None:
    s = summarize(values)
    cells = "  ".join(f"{k}={v * unit_scale:7.1f}" for k, v in s.items())
    print(f"{label:<28} {cells}  ({unit})")


def run_many(stream_fn, n: int = 100) -> list[dict]:
    results = []
    for i in range(n):
        prompt = PROMPTS[i % len(PROMPTS)]
        results.append(measure_stream(stream_fn(prompt, seed=i)))
    return results


def main() -> None:
    # Quick self-check for TODO 2
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10, 20, 30], 0) == 10 and percentile([10, 20, 30], 100) == 30
    assert abs(percentile(list(range(1, 101)), 90) - 90.1) < 1e-9
    print("percentile() self-check passed\n")

    # -----------------------------------------------------------------------
    # TODO 3: inference-only. Run 100 requests with fake_llm_stream and print
    # summaries for TTFT, total time, perceived TPS (unit_scale=1, unit="tok/s"),
    # and ALL ITLs pooled together.
    # Look at mean vs p50 for TTFT. Which is bigger, and why?
    # -----------------------------------------------------------------------
    print("== Inference-only ==")
    inference = run_many(fake_llm_stream)
    print_summary("TTFT", [r["ttft"] for r in inference])
    print_summary("ITLS", [x for r in inference for x in r["itls"]])
    # Prefill time depends on the length of the prompt (the input), not on how many tokens are generated. The main reason is skew. About 5% of requests hit the "busy GPU" case and take 4–10× longer, and you can see them in your p99 of 92 ms. Those few slow requests pull the mean up, while the median doesn't change. Different prompt lengths add some spread too, but that's the smaller effect.

    # -----------------------------------------------------------------------
    # TODO 4: end-to-end. Same thing with client_stream (same seeds, so the
    # model behaves identically). Compare to inference-only.
    # Which metric changes the most: TTFT or ITL? Which percentile of TTFT
    # changes the most: p50 or p99?
    # TTFT changes most. And p99.
    # -----------------------------------------------------------------------
    print("\n== End-to-end ==")
    e2e = run_many(client_stream)
    print_summary("TTFT", [r["ttft"] for r in e2e])
    print_summary("ITLS", [x for r in e2e for x in r["itls"]])


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------------------
# QUESTIONS (answer in comments below, then compare with solution.py)
#
# Q1. A response has TTFT 400 ms, steady ITL 25 ms, and 300 tokens.
#     What is the total response time and the perceived TPS?
#
# Q2. In your TODO 3 output, why is mean TTFT higher than p50 TTFT?
#     What in fake_llm_stream causes it?
#
# Q3. An agent calls an LLM to produce a JSON tool call that's parsed only once
#     it's complete. Which metric should you optimize: TTFT, perceived TPS,
#     or total response time? Why?
#
# Q4. A dashboard shows end-to-end p99 TTFT = 3 s, inference-only p99 TTFT = 150 ms.
#     Your teammate wants to quantize the model to speed it up. Good idea?
#
# Your answers:
# Q1: Total response time = 400 + (299 * 25) = 7875ms = 7.875s. Perceived TPS = 299 / (7.875 -
# 0.4) = 299 / 7.475 = 40 tokens/s
# Q2: `prefill *= rng.uniform(4, 10)` and the subsequent sleep
# Q3: total response time because parsing requires the entire response
# Q4: quantization only helps ITL and not TTFT
# ---------------------------------------------------------------------------
