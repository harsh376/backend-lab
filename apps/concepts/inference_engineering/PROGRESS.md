# Progress

**Next:** Day 02: Latency vs throughput under concurrency

| Day | Status | Notes |
|---|---|---|
| 01 | done | Latency metrics. Pure stdlib; uses a fake streaming LLM with simulated sleeps. Day 02 should reuse `fake_llm_stream` and add a shared "GPU" that slows down as concurrency rises. |

## Learner notes
- Day 01 review: percentile/summarize correct; Q1, Q3 right. Mistakes: included TTFT gap in ITL list, estimated total from mean ITL instead of measuring it, mixed units (×1000 twice), Q4 reasoning (missed that 2.85 s of p99 is outside the model). Worth reinforcing: measure don't derive; keep units consistent.
- Strong Python, no prior inference background.
- Wants short chats; all material lives in this folder.
