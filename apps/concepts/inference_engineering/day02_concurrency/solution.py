"""Day 02 reference solution. Try exercise.py first!

Run:  python solution.py
"""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor

# Reuse the provided black-box GPU and helpers from the exercise.
from exercise import (
    CONCURRENCY_LEVELS,
    PROMPTS,
    SharedGPU,
    gpu_llm_stream,
    measure_stream,
    percentile,
    print_table,
)


# TODO 1 -----------------------------------------------------------------------
def run_at_concurrency(concurrency: int, n_requests: int) -> dict:
    gpu = SharedGPU()

    def one_request(i: int) -> dict:
        prompt = PROMPTS[i % len(PROMPTS)]
        return measure_stream(gpu_llm_stream(gpu, prompt, seed=i))

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(one_request, range(n_requests)))
    wall = time.perf_counter() - start
    return {
        "concurrency": concurrency,
        "results": results,
        "wall": wall,
        "peak_batch": gpu.peak_active,
    }


# TODO 2 -----------------------------------------------------------------------
def summarize_run(run: dict) -> dict:
    res, wall = run["results"], run["wall"]
    return {
        "concurrency": run["concurrency"],
        "ttft_p50": percentile([r["ttft"] for r in res], 50),
        "ttft_p99": percentile([r["ttft"] for r in res], 99),
        "perceived_tps_p50": percentile([r["perceived_tps"] for r in res], 50),
        "total_p50": percentile([r["total"] for r in res], 50),
        "total_tps": sum(r["n_tokens"] for r in res) / wall,
        "req_per_s": len(res) / wall,
        "peak_batch": run["peak_batch"],
    }


# TODO 3 -----------------------------------------------------------------------
def littles_l(row: dict, mean_total: float) -> float:
    return row["req_per_s"] * mean_total


# TODO 4 -----------------------------------------------------------------------
def best_config(
    rows: list[dict],
    min_user_tps_p50: float = 0.0,
    max_ttft_p99: float = math.inf,
) -> dict | None:
    ok = [
        r
        for r in rows
        if r["perceived_tps_p50"] >= min_user_tps_p50 and r["ttft_p99"] <= max_ttft_p99
    ]
    return max(ok, key=lambda r: r["total_tps"]) if ok else None


def main() -> None:
    rows = []
    for c in CONCURRENCY_LEVELS:
        run = run_at_concurrency(c, n_requests=max(30, 3 * c))
        row = summarize_run(run)
        mean_total = sum(r["total"] for r in run["results"]) / len(run["results"])
        row["littles_l"] = littles_l(row, mean_total)
        rows.append(row)
        print(f"  done: concurrency={c}")
    print()
    print_table(rows)

    def show(r: dict | None) -> None:
        if r is None:
            print("no setting meets this SLO")
        else:
            print(
                f"concurrency={r['concurrency']}  total TPS={r['total_tps']:.0f}"
                f"  user TPS p50={r['perceived_tps_p50']:.0f}"
                f"  TTFT p99={r['ttft_p99'] * 1000:.0f}ms"
            )

    print("\n== Online chat: p50 user TPS >= 60, p99 TTFT <= 300 ms ==")
    show(best_config(rows, min_user_tps_p50=60, max_ttft_p99=0.300))
    print("\n== Offline batch job: no latency limit ==")
    show(best_config(rows))


if __name__ == "__main__":
    main()


# ANSWERS ----------------------------------------------------------------------
#
# Q1. Total TPS rises ~7x (about 160 -> 1150) while p50 user TPS falls only ~2.3x
#     (about 180 -> 80). A decode step costs 4 ms (read the weights once) + 0.5 ms per
#     request. At batch 1 the step is 4.5 ms; at batch 16 it's 12 ms. Each user's
#     tokens slow down by 12/4.5 = 2.7x, but every step now yields 16 tokens instead
#     of 1, so the GPU emits 16/2.7 = 6x more per second (the measurement differs a
#     little because prefill and noise don't scale the same way). The fixed
#     weight-reading cost is shared across the batch. That's the whole case for
#     batching (and why decode is "memory-bound", Day 07).
#
# Q2. User TPS, total TPS and peak batch barely move: the GPU is already full at 32.
#     TTFT jumps, p50 AND p99 (about 35 ms -> 700 ms), because half the users now wait
#     in the queue for a slot before prefill starts. Same lesson as Day 01 Q4:
#     queueing shows up in TTFT, not in ITL. Past saturation, more concurrency buys
#     only waiting. (That's also why the "offline" pick in TODO 4 may land on 32 or
#     64: their total TPS is the same within noise.)
#
# Q3. batch 8:  step = 4 + 4 = 8 ms   -> per-user 125 tok/s, total 8/0.008  = 1000 tok/s
#     batch 32: step = 4 + 16 = 20 ms -> per-user  50 tok/s, total 32/0.020 = 1600 tok/s
#     >= 60 tok/s means step <= 1/60 s = 16.7 ms -> 4 + 0.5b <= 16.7 -> b <= 25.
#     (At b = 25: step 16.5 ms, total ~1515 tok/s.) Keep units in seconds or in ms,
#     never both in the same line.
#
# Q4. L = λ × W = 20 × 1.5 = 30 requests in flight. At 100 req/s: 100 × 1.5 = 150 in
#     flight; 150 / 32 = 4.7 -> at least 5 GPUs, and in practice more, because running
#     at exactly 32 sends latency up (Q2) and traffic is bursty. This is the
#     concurrency-target maths an autoscaler uses (Day 29).
