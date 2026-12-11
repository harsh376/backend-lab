# Progress

**Next:** Day 03 (built, in progress). After that: Day 04: A transformer block in numpy (attention + MLP)

| Day | Status | Notes |
|---|---|---|
| 01 | done | Latency metrics. Pure stdlib; uses a fake streaming LLM with simulated sleeps. Day 02 should reuse `fake_llm_stream` and add a shared "GPU" that slows down as concurrency rises. |
| 02 | done | Concurrency sweep on a stdlib `SharedGPU` (step = 4 ms + 0.5 ms × batch, MAX_BATCH 32, FIFO queue), threads via ThreadPoolExecutor. Covers per-user vs total TPS, saturation, SLO pick, Little's law. |
| 03 | built | numpy. `linear`/`relu`/`collapse`, `linear_params`/`matmul_flops`, `gpt2_params` (matches HF totals for all 4 GPT-2 sizes), `measure_gflops` at batch 1/8/64/512 (batch-1 GFLOP/s far lower: weight reads, ties to Day 02 STEP_FIXED). Day 04 should import `linear`/`relu` from here. |

## Learner notes
- Day 01 review: percentile/summarize correct; Q1, Q3 right. Mistakes: included TTFT gap in ITL list, estimated total from mean ITL instead of measuring it, mixed units (×1000 twice), Q4 reasoning (missed that 2.85 s of p99 is outside the model). Worth reinforcing: measure don't derive; keep units consistent.
- Strong Python, no prior inference background.
- Wants short chats; all material lives in this folder.
- Day 02 review: TODOs 2–4 and Q3 correct. Mistakes: TODO 1 first gave every worker the full request list (concurrency × n requests, same seeds per user) instead of splitting n requests across the pool (fixed on re-check); Q1 described the effect but not the cause (fixed weight-read cost amortised over the batch); Q4 called L "throughput" and said 2 GPUs for 30 in flight (1 fits, though headroom is wise). Worth reinforcing: name units (req/s vs requests), explain the mechanism not just the trend.
- Doesn't read the book. READMEs must define every term from scratch with small examples (Day 03 README rewritten this way after feedback that it assumed too much).
