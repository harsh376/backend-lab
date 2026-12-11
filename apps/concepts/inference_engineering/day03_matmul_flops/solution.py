"""Day 03 reference solution. Try exercise.py first!

Run:  python solution.py
"""

from __future__ import annotations

import time

import exercise
import numpy as np
from exercise import GPT2Config


# TODO 1 -----------------------------------------------------------------------
def linear(x: np.ndarray, W: np.ndarray, b: np.ndarray | None = None) -> np.ndarray:
    y = x @ W
    return y if b is None else y + b


def relu(x: np.ndarray) -> np.ndarray:
    return np.maximum(x, 0)


def collapse(W1, b1, W2, b2):
    # (x @ W1 + b1) @ W2 + b2 = x @ (W1 @ W2) + (b1 @ W2 + b2)
    return W1 @ W2, b1 @ W2 + b2


# TODO 2 -----------------------------------------------------------------------
def linear_params(d_in: int, d_out: int, bias: bool = True) -> int:
    return d_in * d_out + (d_out if bias else 0)


def matmul_flops(m: int, k: int, n: int) -> int:
    return 2 * m * k * n


# TODO 3 -----------------------------------------------------------------------
def gpt2_params(cfg: GPT2Config) -> dict[str, int]:
    d, L = cfg.d_model, cfg.n_layer
    embeddings = cfg.vocab * d + cfg.n_ctx * d
    attention = L * (linear_params(d, 3 * d) + linear_params(d, d))
    mlp = L * (linear_params(d, 4 * d) + linear_params(4 * d, d))
    layernorm = (2 * L + 1) * 2 * d
    return {
        "embeddings": embeddings,
        "attention": attention,
        "mlp": mlp,
        "layernorm": layernorm,
        "total": embeddings + attention + mlp + layernorm,
    }


# TODO 4 -----------------------------------------------------------------------
def measure_gflops(m: int, k: int, n: int, repeats: int = 20) -> float:
    rng = np.random.default_rng(0)
    x = rng.standard_normal((m, k), dtype=np.float32)
    W = rng.standard_normal((k, n), dtype=np.float32)
    x @ W  # warm-up
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        x @ W
        best = min(best, time.perf_counter() - t0)
    return matmul_flops(m, k, n) / best / 1e9


if __name__ == "__main__":
    # Plug the reference versions into the exercise's checks and report.
    for name in [
        "linear",
        "relu",
        "collapse",
        "linear_params",
        "matmul_flops",
        "gpt2_params",
        "measure_gflops",
    ]:
        setattr(exercise, name, globals()[name])
    exercise.main()


# ANSWERS ----------------------------------------------------------------------
#
# Q1. Embeddings are ~31% of gpt2 (39.4M of 124M) but only ~5% of gpt2-xl (82M of
#     1.56B). Embeddings grow linearly with d (vocab x d), while each layer grows with
#     d^2 (12·d^2), and bigger models also add layers. So at scale, almost all params
#     (and almost all FLOPs) are in the layers. Within a layer, attention is 4·d^2
#     (Q, K, V, out: four d x d matrices) and the MLP is 8·d^2 (d x 4d and 4d x d), so
#     the MLP is 8/12 = 2/3. That's why MLP tricks such as mixture of experts (Day 09)
#     matter so much.
#
# Q2. Not multiplied: the position embeddings (n_ctx x d, a table lookup: add one row)
#     and, on the way in, the token embeddings (also a lookup). LayerNorm params and
#     biases are used, but with ~1 FLOP each, not a matmul. Not separately counted: the
#     LM head. GPT-2 reuses the token-embedding matrix as the output layer, so that
#     d x vocab matmul (2 x 768 x 50,257 ≈ 77 MFLOP) runs every token even though its
#     params were counted once as "embeddings". More exact:
#         FLOPs/token ≈ 2 x (attention + mlp params) + 2 x d x vocab
#                     ≈ 2 x 85M + 77M ≈ 0.25 GFLOP for gpt2,
#     which happens to land close to 2 x total because the lookup tables we wrongly
#     counted (~39M x 2) about equal the LM head we forgot. For big models the
#     difference is tiny and "2 x params" is the standard quick estimate.
#
# Q3. Same FLOPs per row, but at batch 1 the CPU must stream the whole 768 x 3072
#     weight matrix (9.4 MB in float32) from memory to do just 2 FLOPs per weight. It
#     spends its time waiting for memory, not multiplying. At batch 512 each weight is
#     loaded once and used 512 times, so the arithmetic units stay busy. That's Day 02's
#     STEP_FIXED: reading the weights is a fixed cost per step, shared by the batch.
#     Prediction: decode at small batch is limited by memory bandwidth (low FLOP/s, the
#     GPU's compute mostly idle), while prefill processes hundreds of prompt tokens per
#     weight read and is limited by compute. Day 07 makes this precise with arithmetic
#     intensity; Day 05 measures it on GPT-2.
#
# Q4. (a) 8e9 params x 2 bytes = 16 GB.
#     (b) ~2 x 8e9 = 16 GFLOP per token. Prefill: 2,000 x 16 GFLOP = 32 TFLOP.
#     (c) Prefill: compute 32e12 / 1e15 = 32 ms; memory 16e9 / 3.35e12 = 4.8 ms.
#         The longer one wins: ≥ 32 ms, compute-bound.
#         Decode at batch 1: compute 16e9 / 1e15 = 0.016 ms; memory still 4.8 ms
#         (every weight must be read for one token). ≥ 4.8 ms per step, so at most
#         ~210 tokens/s per user, memory-bound, with the compute units ~99.7% idle.
#         That gap is why batching (Day 02) is nearly free: you could batch hundreds of
#         requests before compute becomes the limit.
