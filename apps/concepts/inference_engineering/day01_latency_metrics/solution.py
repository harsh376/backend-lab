"""Day 01 reference solution. Try exercise.py first!

Run:  python solution.py
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator

# Reuse the provided black-box model and helpers from the exercise.
from exercise import PROMPTS, client_stream, fake_llm_stream  # noqa: F401


# TODO 1 -----------------------------------------------------------------------
def measure_stream(stream: Iterator[str]) -> dict:
    start = time.perf_counter()
    arrivals = []
    for _ in stream:
        arrivals.append(time.perf_counter())
    if not arrivals:
        raise ValueError("stream produced no tokens")

    ttft = arrivals[0] - start
    total = arrivals[-1] - start
    itls = [b - a for a, b in zip(arrivals, arrivals[1:])]
    n = len(arrivals)
    decode_time = total - ttft
    return {
        "ttft": ttft,
        "itls": itls,
        "total": total,
        "n_tokens": n,
        "perceived_tps": (n - 1) / decode_time if decode_time > 0 else float("inf"),
    }


# TODO 2 -----------------------------------------------------------------------
def percentile(values: list[float], p: float) -> float:
    if not values:
        raise ValueError("empty")
    xs = sorted(values)
    rank = (p / 100) * (len(xs) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    frac = rank - lo
    return xs[lo] + (xs[hi] - xs[lo]) * frac


def summarize(values: list[float]) -> dict:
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
    return [
        measure_stream(stream_fn(PROMPTS[i % len(PROMPTS)], seed=i)) for i in range(n)
    ]


def report(results: list[dict]) -> None:
    print_summary("TTFT", [r["ttft"] for r in results])
    print_summary("ITL (all tokens pooled)", [x for r in results for x in r["itls"]])
    print_summary("Total response time", [r["total"] for r in results])
    print_summary(
        "Perceived TPS",
        [r["perceived_tps"] for r in results],
        unit_scale=1,
        unit="tok/s",
    )


def main() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10, 20, 30], 0) == 10 and percentile([10, 20, 30], 100) == 30
    assert abs(percentile(list(range(1, 101)), 90) - 90.1) < 1e-9
    print("percentile() self-check passed\n")

    # TODO 3
    print("== Inference-only ==")
    inference = run_many(fake_llm_stream)
    report(inference)

    # TODO 4
    print("\n== End-to-end ==")
    e2e = run_many(client_stream)
    report(e2e)

    print("\n== End-to-end minus inference-only (TTFT) ==")
    a, b = (
        summarize([r["ttft"] for r in inference]),
        summarize([r["ttft"] for r in e2e]),
    )
    print("  ".join(f"{k}=+{(b[k] - a[k]) * 1000:.1f}ms" for k in a))


if __name__ == "__main__":
    main()


# ANSWERS ----------------------------------------------------------------------
#
# Q1. total = 0.400 + 299 × 0.025 = 7.875 s.
#     perceived TPS = 299 / (7.875 - 0.400) = 40 tok/s  (= 1 / ITL).
#
# Q2. TTFT is right-skewed: ~5% of requests hit a "busy GPU" and prefill is 4–10× slower,
#     and longer prompts also take longer. Those few slow requests pull the mean up, while
#     the median ignores how slow they were. You'll see p99 TTFT several times p50.
#
# Q3. Total response time. The tool call is useless until it's complete and parseable,
#     so neither a fast first token nor a smooth stream helps. That means TTFT + all of
#     decode, and decode usually dominates. (Shorter outputs help too!)
#
# Q4. Probably not, at least not for this problem. Inference-only p99 is 150 ms, so ~2.85 s
#     of the p99 is spent outside the model: queueing, network, routing. Quantization speeds
#     up the 150 ms part. Look at queueing/autoscaling/load balancing first. (In your TODO 4
#     output, ITL barely changed and TTFT p99 jumped far more than p50: queue delays hit
#     the tail.)
