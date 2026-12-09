# Day 02: Latency vs throughput under concurrency

## The idea

On Day 01 one user had the model to themselves. In production, many users share one GPU at the
same time. The GPU doesn't serve them one after another: it runs their requests together as a
**batch**, producing one token for *every* request in the batch on each decode step.

That creates the central trade-off of inference engineering:

- More requests in the batch → each user's tokens arrive a bit **slower** (worse latency).
- More requests in the batch → the GPU produces far **more tokens per second overall** (better
  throughput), so you need fewer GPUs, so it's cheaper.

Why is the trade so lopsided? Each decode step has to read all the model weights from memory,
and that cost is roughly the same whether the step serves 1 request or 32. Adding a request to the
batch only adds a little extra work on top. So the fixed cost gets shared across more users.
(Day 07 explains this with arithmetic intensity; today you just observe it.)

There's a limit. A GPU can only hold so many requests at once (memory for the KV cache, Day 08).
Once the batch is full, new requests **wait in a queue**. Throughput stops growing, and the waiting
shows up as higher TTFT.

## Key terms

| Term | Meaning |
|---|---|
| **Concurrency** | How many requests are in flight at the same time. |
| **Batch size** | How many requests the GPU is actually running on one step. Equals concurrency until the GPU is full. |
| **Perceived TPS** (per-user) | Day 01's latency metric: `(n - 1) / (total - TTFT)` for one request. |
| **Total TPS** | Throughput: all tokens from all requests ÷ wall-clock time. **Measure it**, don't multiply per-user TPS by concurrency. |
| **Saturation** | The point where adding concurrency no longer adds throughput, only queueing. |
| **SLO** (service-level objective) | The latency promise you must keep, e.g. "p50 ≥ 60 tok/s and p99 TTFT ≤ 300 ms". |
| **Little's law** | `L = λ × W`: average requests in flight = arrival rate × average time each spends in the system. True for any stable system. |

### Online vs offline

- **Online** (chat, code completion, voice): a person is waiting, so you pick the *highest
  throughput that still meets the latency SLO*.
- **Offline** (transcribe a podcast back catalogue, embed a document dump overnight): nobody is
  watching a single request, so you push the batch until throughput stops rising.

The same model can serve both. With enough volume it's usually cheaper to run **two deployments**,
one tuned for latency and one for throughput, than one compromise.

## Worked example

Our fake GPU's decode step takes `4 ms + 0.5 ms × batch`.

```
batch 1:  step = 4.5 ms  → per-user 1/0.0045 = 222 tok/s,  total  1 × 222 = 222 tok/s
batch 16: step = 12 ms   → per-user 1/0.012  =  83 tok/s,  total 16 ×  83 = 1333 tok/s
```

Per-user speed dropped 2.7×, total throughput rose 6×. Every user got slower, but each GPU now
serves 16 users instead of 1.

Little's law: if a deployment serves 10 req/s and each request takes 2 s, then on average
`10 × 2 = 20` requests are in flight. If each GPU fits 8 at once, you need at least 3 GPUs.

## Why it matters

This trade-off is behind most later sessions. Continuous batching (Day 15) is a better way to fill
the batch. The KV cache (Days 06, 08, 22) decides how big the batch can get. Quantization (Day 17)
makes each step cheaper. Autoscaling (Day 29) is Little's law plus a concurrency target per replica.

## Today's TODOs (`exercise.py`)

1. `run_at_concurrency`: N simulated users hit one shared GPU via a thread pool; time the whole run.
2. `summarize_run`: TTFT p50/p99, p50 perceived TPS, and the **measured** total TPS and req/s.
3. `littles_l`: check Little's law against your concurrency setting.
4. `best_config`: pick the highest-throughput setting that meets an SLO (online), and with no
   SLO (offline).
5. Answer the 4 questions at the bottom.

Run with: `python exercise.py` (stdlib only, takes ~20 s). Keep times in seconds inside your code;
`print_table` converts to ms for display.

## Further reading (optional)

Book §1.2.2 "Online versus Offline" (~2 min) and §1.4 "Measuring Latency and Throughput" again,
this time paying attention to the perceived vs total TPS distinction (~3 min).
