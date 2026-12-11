# Inference Engineering: 30-session course

A hands-on course that follows the book *Inference Engineering* (copy in `book/`).
There's one 30-minute session per day, started whenever you want.
Everything runs on a laptop CPU (Python 3.10+, numpy, PyTorch CPU, small HF models).

## How a session works

Each `dayNN_<topic>/` folder contains:

| File | Purpose | Time |
|---|---|---|
| `README.md` | The theory: the idea, key terms and formulas, a worked example, why it matters, further reading | ~5 min |
| `exercise.py` | Provided code + `TODO`s. Run it, fill in the TODOs | ~20 min |
| `solution.py` | Reference implementation + answers to the questions. Don't peek until you've tried | ~5 min |

To continue, start a **new chat** and say **"next inference session"**.
To get feedback, start a new chat and say **"review day NN"**.

## Curriculum

| Day | Topic | Book section |
|---|---|---|
| **Week 1: Foundations** | | |
| 01 | Latency metrics: TTFT, ITL, TPS, percentiles, end-to-end vs inference-only | 1.4 |
| 02 | Latency vs throughput under concurrency (perceived vs total TPS) | 1.2, 1.4 |
| 03 | Linear layers & matmul: counting params and FLOPs | 2.1 |
| 04 | A transformer block in numpy (attention + MLP) | 2.2.1–2.2.3 |
| 05 | Generation loop with GPT-2: timing prefill vs decode | 2.2 |
| **Week 2: Bottlenecks** | | |
| 06 | KV cache from scratch (add to day 04's block) and measure the speedup | 2.2.3, 2.5 |
| 07 | Arithmetic intensity & ops:byte ratio: why decode is memory-bound | 2.4.1–2.4.2 |
| 08 | KV-cache memory calculator: how many users fit on one GPU | 2.4.2, 5.3 |
| 09 | Mixture of experts: router + top-k experts, active vs total params | 2.2.4 |
| 10 | Toy diffusion loop: why step count dominates image-gen cost | 2.3, 2.4.3 |
| **Week 3: Hardware & software** | | |
| 11 | Roofline calculator for H100 / B200 / L4: predict tokens/sec | 3.1–3.2 |
| 12 | Multi-GPU communication cost model (NVLink vs PCIe) | 3.3 |
| 13 | Kernel fusion: memory traffic of fused vs unfused ops, `torch.compile` | 4.1 |
| 14 | Model formats: safetensors inspection, ONNX export | 4.2 |
| 15 | Static vs continuous batching scheduler | 4.3 |
| 16 | An asyncio load tester + benchmarking pitfalls | 4.5 |
| **Week 4: Techniques** | | |
| 17 | Number formats: FP16 / BF16 / FP8 / INT8 / INT4 quantize-dequantize | 5.1.1 |
| 18 | Quantize GPT-2 to INT8, measure perplexity impact | 5.1.2–5.1.3 |
| 19 | Speculative decoding (distilgpt2 drafts → gpt2 verifies) | 5.2.1 |
| 20 | N-gram / lookahead speculation | 5.2.4 |
| 21 | Prefix caching with a trie: hit rate on simulated chat traffic | 5.3.1 |
| 22 | Paged KV-block allocator | 5.3.2 |
| 23 | Cache-aware routing simulation | 5.3.3 |
| 24 | Tensor parallelism across simulated devices | 5.4 |
| 25 | Disaggregation simulator: prefill pool vs decode pool | 5.5 |
| **Week 5: Modalities** | | |
| 26 | Embedding models: batching inputs, padding waste | 6.2 |
| 27 | Splitting long audio into chunks for speech recognition | 6.3 |
| 28 | Time to first audio in streaming TTS | 6.4 |
| **Week 6: Production** | | |
| 29 | Autoscaler simulator: concurrency targets, cold starts, scale to zero | 7.2 |
| 30 | Capstone: $/M tokens + mini server (continuous batching, streaming, metrics) | 7.4–7.5 |

Ch 3.4–3.5, 4.4, 6.1, 6.5–6.6, 7.1, 7.3 are covered as reading notes in the
nearest session's README rather than as separate coding sessions.

---

## Instructions for Claude (when starting a session)

1. Read `PROGRESS.md` to find the next day and any notes on earlier sessions.
2. Read the book section(s) for that day from `book/Inference_Engineering.epub`
   (it's a zip; chapter N's text is in `OPS/p{N+1}chap1.xhtml`, e.g. Ch 1 → `p2chap1.xhtml`).
   Read only the sections needed.
3. Create `dayNN_<topic>/` with `README.md`, `exercise.py`, `solution.py`, following day 01's format:
   - README: The idea / Key terms / Worked example / Why it matters / Today's TODOs / Further reading.
     Write the theory in your own words. Never copy book passages.
     The learner is NOT reading the book, so the README must be self-contained: start with a
     "Background you need" part that introduces every term from scratch (plain-language definition,
     a tiny numeric example where it helps) before using it. Never assume ML background beyond
     earlier days' READMEs; when a term first appears, define it right there.
   - exercise.py: runnable as-is (TODOs raise `NotImplementedError` or are clearly marked),
     ~20 min of work, 3–5 TODOs, check-yourself questions at the bottom.
   - solution.py: full working code + answers. Run it and make sure it works before saving.
   - Reuse code from earlier days where the plan says so.
4. Update `PROGRESS.md`: mark the day done, set "Next", add a one-line note.
5. Keep the chat reply short: just tell the user the folder is ready, in one or two sentences.
