# Day 01: How do we measure "fast"?

## The idea

When a chatbot streams an answer, you experience two separate things:

1. **The wait**: how long until the first word appears.
2. **The flow**: how quickly words keep arriving after that.

These two come from different phases inside the model. Before it can produce anything, the model
must process your whole prompt at once (**prefill**). After that it produces tokens one at a time
(**decode**). Prefill is limited by raw compute, and decode is limited by memory bandwidth (you'll
see why on Day 07). Because the causes differ, so do the fixes, so the two are measured separately.

## Key terms

| Term | Meaning |
|---|---|
| **TTFT** (time to first token) | Time from sending the request to receiving the first token. Mostly prefill. Lower is better. |
| **ITL** (inter-token latency) | Gap between consecutive tokens. Mostly decode. |
| **Perceived TPS** | Tokens/sec *one user* sees after the first token: `(n_tokens - 1) / (total_time - TTFT)`. ITL of 10 ms ≈ 100 TPS. This is a **latency** metric. |
| **Total TPS** | Tokens/sec the *whole service* produces across all users. A **throughput** metric. |
| **Total response time** | What matters when output isn't streamed to a human, e.g. an agent's tool call, where partial tokens are useless. |

"TPS" on its own is ambiguous. Most people mean perceived (per-user) TPS, so say which one you mean.

### Percentiles, not averages

Response times are **right-skewed**: most requests cluster around a typical value, but a few are
much slower (busy GPU, long queue, a long prompt). The **mean** gets pulled up by those outliers and
describes nobody's experience well. Use percentiles instead:

| Percentile | Reads as |
|---|---|
| p50 | the median; half of requests are slower |
| p90 | 1 in 10 is slower |
| p95 | 1 in 20 is slower |
| p99 | 1 in 100 is slower |

If 1 in 10 responses takes several seconds, users notice and stop trusting the product, even if the
median is snappy. A lot of serious performance work is about the **tail** (p90/p99).

### Inference-only vs end-to-end

- **Inference-only:** time spent actually running the model. Tells you if *model optimizations* work.
- **End-to-end:** what the client sees: network + queueing + inference. Tells you what *users* feel.

If inference is fast but end-to-end is slow, stop tuning the model and look at infrastructure
(queues, routing, network).

## Worked example

A response of 200 tokens with TTFT = 300 ms and a steady ITL = 20 ms:

```
total     = TTFT + (n - 1) × ITL = 0.300 + 199 × 0.020 = 4.28 s
perceived = (n - 1) / (total - TTFT) = 199 / 3.98 = 50 tokens/s
```

## Why it matters

Every later session is judged against these metrics. KV caching (Day 06) and quantization (Day 17)
mainly improve ITL. Prefix caching (Day 21) mainly improves TTFT. Batching (Days 02, 15) trades
per-user TPS for total TPS. Autoscaling (Day 29) is mostly about tail end-to-end latency.

## Today's TODOs (`exercise.py`)

1. `measure_stream`: time a streaming response → TTFT, ITLs, total, perceived TPS.
2. `percentile` + `summarize`: compute mean / p50 / p90 / p95 / p99 yourself.
3. Run 100 requests *inference-only* and look at mean vs p50.
4. Run the same 100 requests *end-to-end* and see which numbers move.
5. Answer the 4 questions at the bottom.

Run with: `python exercise.py` (stdlib only, takes ~25 s).

## Further reading (optional)

Book §1.4 "Measuring Latency and Throughput" (~6 min).
