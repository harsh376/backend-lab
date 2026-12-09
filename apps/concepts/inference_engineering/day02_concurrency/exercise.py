"""Day 02: Latency vs throughput under concurrency (perceived TPS vs total TPS).

Read README.md first. Fill in the TODOs, then run:  python exercise.py
Stdlib only. Takes ~30 seconds because the fake model really sleeps.
"""

from __future__ import annotations

import concurrent.futures
import math
import random
import threading
import time
from collections.abc import Iterator
from concurrent.futures.thread import ThreadPoolExecutor
from contextlib import contextmanager

# ---------------------------------------------------------------------------
# PROVIDED: a fake GPU shared by everyone. Don't edit. Treat it like a black box.
#
# It's Day 01's fake_llm_stream, except the sleeps now depend on how many requests
# are running on the GPU at the same time (the "batch").
# ---------------------------------------------------------------------------

MAX_BATCH = (
    32  # the GPU runs at most this many requests at once; the rest wait in a queue
)


class SharedGPU:
    """One GPU that many requests share.

    Decode step time = STEP_FIXED + STEP_PER_SEQ * batch.
      - STEP_FIXED: reading all the model weights from memory once per step. Paid once
        per step no matter how many requests are in the batch.
      - STEP_PER_SEQ: the small extra work each request in the batch adds.
    """

    STEP_FIXED = 0.004  # 4 ms
    STEP_PER_SEQ = 0.0005  # 0.5 ms per request in the batch

    def __init__(self, max_batch: int = MAX_BATCH) -> None:
        self.max_batch = max_batch
        self._cond = threading.Condition()
        self._next_ticket = 0  # first come, first served queue
        self._now_serving = 0
        self.active = 0
        self.peak_active = 0

    def step_time(self) -> float:
        return self.STEP_FIXED + self.STEP_PER_SEQ * self.active

    @contextmanager
    def slot(self):
        with self._cond:
            ticket = self._next_ticket
            self._next_ticket += 1
            # Wait (queue) until it's our turn AND the batch has room.
            while ticket != self._now_serving or self.active >= self.max_batch:
                self._cond.wait()
            self._now_serving += 1
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
            self._cond.notify_all()
        try:
            yield
        finally:
            with self._cond:
                self.active -= 1
                self._cond.notify_all()


def gpu_llm_stream(
    gpu: SharedGPU, prompt: str, max_tokens: int = 30, seed: int | None = None
) -> Iterator[str]:
    """Inference on a shared GPU. Waits in a FIFO queue for a batch slot, then runs
    prefill (slower when the GPU is busy), then decode (one step per token).
    Unlike Day 01 there's no random "busy GPU" spike: the slowdown now comes from
    real contention with the other requests."""
    rng = random.Random(seed)
    with gpu.slot():
        prefill = (0.010 + 0.0005 * len(prompt.split())) * (1 + 0.03 * gpu.active)
        time.sleep(prefill)
        for i in range(max_tokens):
            if i > 0:
                time.sleep(gpu.step_time() * rng.lognormvariate(0, 0.2))
            yield f"tok{i} "


PROMPTS = [
    "Summarize this paragraph",
    "Write a haiku about GPUs " * 3,
    "Explain the attention mechanism in transformers in simple terms " * 6,
]

CONCURRENCY_LEVELS = [1, 2, 4, 8, 16, 32, 64]


# ---------------------------------------------------------------------------
# PROVIDED: from Day 01 (reference versions).
# ---------------------------------------------------------------------------


def measure_stream(stream: Iterator[str]) -> dict:
    start = time.perf_counter()
    arrivals = [time.perf_counter() for _ in stream]
    ttft = arrivals[0] - start
    total = arrivals[-1] - start
    n = len(arrivals)
    return {
        "ttft": ttft,
        "itls": [b - a for a, b in zip(arrivals, arrivals[1:])],
        "total": total,
        "n_tokens": n,
        "perceived_tps": (n - 1) / (total - ttft),
    }


def percentile(values: list[float], p: float) -> float:
    xs = sorted(values)
    rank = (p / 100) * (len(xs) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    return xs[lo] + (xs[hi] - xs[lo]) * (rank - lo)


def print_table(rows: list[dict]) -> None:
    """Rows come from summarize_run(). Times are stored in seconds and shown in ms."""
    print(
        f"{'conc':>4} {'TTFT p50':>9} {'TTFT p99':>9} {'user TPS p50':>13}"
        f" {'total TPS':>10} {'req/s':>6} {'peak batch':>11} {'Little L':>9}"
    )
    for r in rows:
        print(
            f"{r['concurrency']:>4} {r['ttft_p50'] * 1000:>7.0f}ms {r['ttft_p99'] * 1000:>7.0f}ms"
            f" {r['perceived_tps_p50']:>13.0f} {r['total_tps']:>10.0f} {r['req_per_s']:>6.1f}"
            f" {r['peak_batch']:>11} {r.get('littles_l', float('nan')):>9.1f}"
        )


# ---------------------------------------------------------------------------
# TODO 1: run n_requests with `concurrency` simulated users hitting ONE shared GPU.
# ---------------------------------------------------------------------------


def one_request(gpu: SharedGPU, i: int) -> dict:
    return measure_stream(
        gpu_llm_stream(gpu=gpu, prompt=PROMPTS[i % len(PROMPTS)], seed=i),
    )


def run_at_concurrency(concurrency: int, n_requests: int) -> dict:
    """Return {"concurrency", "results", "wall", "peak_batch"}.

    - Create ONE SharedGPU for this run (every request shares it).
    - Use ThreadPoolExecutor(max_workers=concurrency). Each worker is one "user" who
      sends a request, waits for the whole answer, then sends the next one.
    - Request i uses prompt PROMPTS[i % len(PROMPTS)] and seed=i, and is measured with
      measure_stream(gpu_llm_stream(gpu, prompt, seed=i)).
    - "wall" = wall-clock seconds from submitting the first request to the last one
      finishing. You'll need it to MEASURE total TPS in TODO 2 (don't derive it).
    - "peak_batch" = gpu.peak_active after the run.
    """
    gpu = SharedGPU()

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        future_to_i = {
            executor.submit(one_request, gpu, user): user for user in range(n_requests)
        }
        results = []
        for future in concurrent.futures.as_completed(future_to_i):
            try:
                data = future.result()
            except Exception:
                raise
            else:
                results.append(data)
        end = time.perf_counter()
        wall = end - start
        peak_batch = gpu.peak_active
        return {
            "concurrency": concurrency,
            "results": results,
            "wall": wall,
            "peak_batch": peak_batch,
        }


# ---------------------------------------------------------------------------
# TODO 2: turn one run into a row of numbers.
# ---------------------------------------------------------------------------


def summarize_run(run: dict) -> dict:
    """Return a dict with these keys (times in SECONDS, like Day 01):
    concurrency, ttft_p50, ttft_p99, perceived_tps_p50, total_p50,
    total_tps   = all tokens from all requests / wall,
    req_per_s   = number of requests / wall,
    peak_batch  = run["peak_batch"].
    """
    ttft_values = []
    perceived_tps_values = []
    total_values = []
    total_tokens = 0
    num_requests = 0

    for request in run["results"]:
        ttft_values.append(request["ttft"])
        perceived_tps_values.append(request["perceived_tps"])
        total_values.append(request["total"])
        total_tokens += request["n_tokens"]
        num_requests += 1

    ttft_p50 = percentile(values=ttft_values, p=50)
    ttft_p99 = percentile(values=ttft_values, p=99)
    perceived_tps_p50 = percentile(values=perceived_tps_values, p=50)
    total_p50 = percentile(values=total_values, p=50)
    total_mean = sum(total_values) / len(total_values)
    total_tps = total_tokens / run["wall"]
    req_per_s = num_requests / run["wall"]
    return {
        "concurrency": run["concurrency"],
        "ttft_p50": ttft_p50,
        "ttft_p99": ttft_p99,
        "perceived_tps_p50": perceived_tps_p50,
        "total_p50": total_p50,
        "total_mean": total_mean,
        "total_tps": total_tps,
        "req_per_s": req_per_s,
        "peak_batch": run["peak_batch"],
    }


# ---------------------------------------------------------------------------
# TODO 3: Little's law.
# ---------------------------------------------------------------------------


def littles_l(row: dict, mean_total: float) -> float:
    """Little's law: L = λ × W.
    λ = arrival rate (requests/s), W = mean time a request spends in the system.
    Return L, the average number of requests in flight. Compare it to `concurrency`.
    """
    return row["req_per_s"] * mean_total


# ---------------------------------------------------------------------------
# TODO 4: pick the cheapest setting that still meets the SLO.
# ---------------------------------------------------------------------------


def best_config(
    rows: list[dict],
    min_user_tps_p50: float = 0.0,
    max_ttft_p99: float = math.inf,
) -> dict | None:
    """Among rows meeting BOTH limits (p50 perceived TPS >= min, p99 TTFT <= max),
    return the one with the highest total_tps. Return None if no row qualifies.
    More total TPS on one GPU = fewer GPUs for the same traffic = cheaper.
    """
    filtered_rows = []
    for row in rows:
        if (
            row["perceived_tps_p50"] >= min_user_tps_p50
            and row["ttft_p99"] <= max_ttft_p99
        ):
            filtered_rows.append(row)
    sorted_filtered_rows = sorted(filtered_rows, key=lambda row: -row["total_tps"])
    if sorted_filtered_rows:
        return sorted_filtered_rows[0]
    return None


def main() -> None:
    rows = []
    for c in CONCURRENCY_LEVELS:
        run = run_at_concurrency(c, n_requests=max(30, 3 * c))
        row = summarize_run(run)

        # mean_total = sum(r["total"] for r in run["results"]) / len(run["results"])
        mean_total = row["total_mean"]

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


# ---------------------------------------------------------------------------
# QUESTIONS (answer in comments below, then compare with solution.py)
#
# Q1. From concurrency 1 to 16, roughly how many times did total TPS go up, and how
#     many times did p50 user TPS go down? Using SharedGPU's step-time formula,
#     explain why one is much bigger than the other.
#
# Q2. From concurrency 32 to 64, which numbers barely moved and which one jumped?
#     Where did the extra time go? (Hint: MAX_BATCH. Compare with Day 01 Q4.)
#
# Q3. Pen and paper, ignoring noise and prefill: with step = 4 ms + 0.5 ms × batch,
#     what are per-user TPS and total TPS at batch 8 and batch 32? What's the largest
#     batch that still gives every user >= 60 tok/s?
#
# Q4. A deployment handles 20 req/s and the mean request takes 1.5 s end-to-end.
#     How many requests are in flight on average? If traffic grows to 100 req/s at
#     the same latency and each GPU runs at most 32 requests, how many GPUs at least?
#
# conc  TTFT p50  TTFT p99  user TPS p50  total TPS  req/s  peak batch  Little L
#    1      21ms      43ms           180        160    5.3           1       1.0
#    2      22ms      44ms           163        291    9.7           2       2.0
#    4      23ms      47ms           138        480   16.0           4       3.8
#    8      25ms      51ms           107        741   24.7           8       7.4
#   16      28ms      60ms            70       1047   34.9          16      15.5
#   32      37ms      78ms            44       1317   43.9          32      31.1
#   64     752ms     816ms            43       1322   44.1          32      57.7
#
# == Online chat: p50 user TPS >= 60, p99 TTFT <= 300 ms ==
# concurrency=16  total TPS=1047  user TPS p50=70  TTFT p99=60ms
#
# == Offline batch job: no latency limit ==
# concurrency=64  total TPS=1322  user TPS p50=43  TTFT p99=816ms

# Your answers:

# Q1: total TPS became 7x. TPS p50 became 0.39x. As the batch fills up, throughput
# and perceived latency increase. TPS p50 is inversely proportional to perceived
# latency.


# Q2: (user TPS p50, total TPS, req/s, peak batch) didn't change. TTFT jumped. The
# extra time is due to waiting for a slot due to contention. The max batch is capped
# at 30. So the contention becomes is more pronounced.


# Q3:
# step = 4 ms + 0.5 ms × batch; what are per-user TPS and total TPS at batch 8 and
# batch 32
# batch 8: 8ms -> per-user 1/8ms = 125 tok/s -> 8 * 125 = 1000 tok/s
# batch 25: 16.5ms -> per-user 1/16.5ms = 60.6 tok/s
# batch 32: 20ms -> per-user 1/20ms = 50 tok/s -> 32 * 50 = 1600 tok/s
# Therefore, largest batch for the constraint would be 25

# Q4:
# At 20 req/s and the mean request takes 1.5 s end-to-end,
# 20*1.5 = 30 requests in flight. Need 2 GPUs
# At 100 req/s and the mean request takes 1.5 s end-to-end,
# # 100*1.5 = 150 requests in flight. Need ceil(150/32) = 5 GPUs
# ---------------------------------------------------------------------------
