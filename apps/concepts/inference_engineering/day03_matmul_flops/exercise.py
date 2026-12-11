"""Day 03: Linear layers & matmul: counting params and FLOPs.

Read README.md first. Fill in the TODOs, then run:  python exercise.py
Needs numpy. Takes ~10 seconds (TODO 4 times real matmuls on your CPU).

Shapes convention (same as GPT-2's weights):
  x is (batch, d_in), W is (d_in, d_out), b is (d_out,), y = x @ W + b is (batch, d_out).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

# ---------------------------------------------------------------------------
# TODO 1: a linear layer, ReLU, and why you need the ReLU.
# ---------------------------------------------------------------------------


def linear(x: np.ndarray, W: np.ndarray, b: np.ndarray | None = None) -> np.ndarray:
    """y = x @ W + b. Works for x of shape (d_in,) or (batch, d_in). b may be None."""
    result = x @ W

    if b is not None:
        result += b
    return result


def relu(x: np.ndarray) -> np.ndarray:
    """max(0, x), elementwise."""
    return np.maximum(0, x)


def collapse(
    W1: np.ndarray, b1: np.ndarray, W2: np.ndarray, b2: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Two linear layers with NO activation between them:
        y = linear(linear(x, W1, b1), W2, b2)
    are the same as ONE linear layer y = linear(x, W, b). Return that (W, b).
    Hint: expand (x @ W1 + b1) @ W2 + b2.
    """
    W = W1 @ W2
    b = b1 @ W2 + b2
    return W, b


# ---------------------------------------------------------------------------
# TODO 2: the two counting formulas.
# ---------------------------------------------------------------------------


def linear_params(d_in: int, d_out: int, bias: bool = True) -> int:
    """Number of parameters in a linear layer d_in -> d_out."""
    result = d_in * d_out
    if bias:
        result += d_out
    return result


def matmul_flops(m: int, k: int, n: int) -> int:
    """FLOPs for (m x k) @ (k x n). Count a multiply and an add as 2 FLOPs.
    Ignore the bias add (it's tiny)."""
    return m * 2 * k * n


# ---------------------------------------------------------------------------
# TODO 3: count GPT-2's parameters.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GPT2Config:
    name: str
    n_layer: int
    d_model: int
    vocab: int = 50257
    n_ctx: int = 1024


GPT2_SIZES = [
    GPT2Config("gpt2", n_layer=12, d_model=768),
    GPT2Config("gpt2-medium", n_layer=24, d_model=1024),
    GPT2Config("gpt2-large", n_layer=36, d_model=1280),
    GPT2Config("gpt2-xl", n_layer=48, d_model=1600),
]

# What Hugging Face reports for these checkpoints (sum of p.numel(), tied LM head counted once).
REAL_TOTALS = {
    "gpt2": 124_439_808,
    "gpt2-medium": 354_823_168,
    "gpt2-large": 774_030_080,
    "gpt2-xl": 1_557_611_200,
}


def gpt2_params(cfg: GPT2Config) -> dict[str, int]:
    """Return a breakdown with keys:
      "embeddings"  token embeddings (vocab x d) + position embeddings (n_ctx x d)
      "attention"   all layers: fused QKV linear d -> 3d, plus output proj d -> d (with biases)
      "mlp"         all layers: d -> 4d and 4d -> d (with biases)
      "layernorm"   2 per layer + 1 final; each has a scale AND a shift vector of length d
      "total"       sum of the above
    The LM head is tied to the token embeddings, so don't count it again.
    Use linear_params() from TODO 2.
    """
    attention = cfg.n_layer * (
        linear_params(cfg.d_model, 3 * cfg.d_model)
        + linear_params(cfg.d_model, cfg.d_model)
    )
    mlp = cfg.n_layer * (
        linear_params(cfg.d_model, 4 * cfg.d_model)
        + linear_params(4 * cfg.d_model, cfg.d_model)
    )
    token_embeddings = cfg.vocab * cfg.d_model
    position_embeddings = cfg.n_ctx * cfg.d_model
    embeddings = token_embeddings + position_embeddings
    # There are 2 LayerNorms per layer plus 1 final one, and each has 2d params
    layer_norm = (2 * cfg.n_layer + 1) * 2 * cfg.d_model
    total = attention + mlp + embeddings + layer_norm

    return {
        "embeddings": embeddings,
        "attention": attention,
        "mlp": mlp,
        "layernorm": layer_norm,
        "total": total,
    }


# ---------------------------------------------------------------------------
# TODO 4: how fast is your CPU at matmul, really?
# ---------------------------------------------------------------------------


def measure_gflops(m: int, k: int, n: int, repeats: int = 20) -> float:
    """Time `x @ W` for x of shape (m, k) and W of shape (k, n), float32.
    Return the achieved GFLOP/s (1e9 FLOP/s).

    - Create x and W once, outside the timed region (np.random.default_rng(0) is fine).
    - Do one warm-up matmul that you don't time.
    - Time `repeats` matmuls with time.perf_counter() and take the BEST (minimum) time:
      the fastest run is the closest to what the hardware can do; slower ones are noise.
    - GFLOP/s = matmul_flops(m, k, n) / best_seconds / 1e9.
    """
    # .standard_normal((m, k)) fills an (m, k) array with values from
    # N(0, 1). It returns float64 by default
    x = np.random.default_rng(0).standard_normal((m, k)).astype(np.float32)
    W = np.random.default_rng(0).standard_normal((k, n)).astype(np.float32)

    # Warmup call
    x @ W

    best_seconds = float("inf")
    for _ in range(repeats):
        start = time.perf_counter()
        x @ W
        end = time.perf_counter()
        best_seconds = min(best_seconds, end - start)

    flops_per_s = matmul_flops(m, k, n) / best_seconds
    # / 1e9 -> billions of FLOPs per second
    return flops_per_s / 1e9


# ---------------------------------------------------------------------------
# PROVIDED: checks and the report. Don't edit below.
# ---------------------------------------------------------------------------


def check_todo1() -> None:
    rng = np.random.default_rng(0)
    x = rng.standard_normal((3, 4))
    W = rng.standard_normal((4, 5))
    b = rng.standard_normal(5)
    # Reference with plain Python loops, so there's no numpy magic to trust.
    ref = [
        [sum(x[i, j] * W[j, o] for j in range(4)) + b[o] for o in range(5)]
        for i in range(3)
    ]
    assert np.allclose(linear(x, W, b), ref), "linear() is wrong"
    assert np.allclose(linear(x[0], W, b), ref[0]), (
        "linear() should accept a single vector"
    )
    assert np.allclose(linear(x, W), np.array(ref) - b), "linear() should allow b=None"
    assert np.array_equal(relu(np.array([-2.0, 0.0, 3.0])), [0.0, 0.0, 3.0]), (
        "relu() is wrong"
    )

    W1, b1 = rng.standard_normal((4, 8)), rng.standard_normal(8)
    W2, b2 = rng.standard_normal((8, 5)), rng.standard_normal(5)
    two_layers = linear(linear(x, W1, b1), W2, b2)
    Wc, bc = collapse(W1, b1, W2, b2)
    assert Wc.shape == (4, 5) and bc.shape == (5,), (
        "collapse() returned the wrong shapes"
    )
    assert np.allclose(two_layers, linear(x, Wc, bc)), (
        "collapse() doesn't match two layers"
    )
    with_relu = linear(relu(linear(x, W1, b1)), W2, b2)
    print("TODO 1 ok: linear, relu, collapse")
    print(
        f"  two layers vs collapsed: max diff {np.abs(two_layers - linear(x, Wc, bc)).max():.1e};"
        f"  with ReLU in between: max diff {np.abs(with_relu - linear(x, Wc, bc)).max():.2f}"
    )


def check_todo2() -> None:
    assert linear_params(768, 3072) == 768 * 3072 + 3072
    assert linear_params(768, 3072, bias=False) == 768 * 3072
    assert matmul_flops(1, 768, 3072) == 2 * 768 * 3072
    assert matmul_flops(64, 768, 3072) == 64 * matmul_flops(1, 768, 3072)
    print("TODO 2 ok: linear_params, matmul_flops")


def report_todo3() -> dict[str, int]:
    print(
        f"\n{'model':<12} {'embed':>8} {'attn':>8} {'mlp':>8} {'ln':>7} {'total':>14}"
        f" {'real':>14}  {'mlp/layers':>10}  {'FP16 size':>9}"
    )
    small = None
    for cfg in GPT2_SIZES:
        p = gpt2_params(cfg)
        if cfg.name == "gpt2":
            small = p
        layers = p["attention"] + p["mlp"]
        ok = "ok" if p["total"] == REAL_TOTALS[cfg.name] else "MISMATCH"
        print(
            f"{cfg.name:<12} {p['embeddings'] / 1e6:>7.1f}M {p['attention'] / 1e6:>7.1f}M"
            f" {p['mlp'] / 1e6:>7.1f}M {p['layernorm'] / 1e3:>6.0f}K {p['total']:>14,}"
            f" {REAL_TOTALS[cfg.name]:>14,}  {p['mlp'] / layers:>10.0%}"
            f"  {p['total'] * 2 / 1e9:>7.2f}GB  {ok}"
        )
    assert small is not None
    return small


def report_todo4(small: dict[str, int]) -> None:
    k, n = 768, 3072  # GPT-2 small's first MLP layer
    print(f"\nmatmul (m x {k}) @ ({k} x {n}), float32, on this machine:")
    print(f"{'m (batch)':>9} {'GFLOP':>8} {'GFLOP/s':>9} {'time per row':>13}")
    results = {}
    for m in [1, 8, 64, 512]:
        gflops = measure_gflops(m, k, n)
        results[m] = gflops
        seconds = matmul_flops(m, k, n) / (gflops * 1e9)
        print(
            f"{m:>9} {matmul_flops(m, k, n) / 1e9:>8.3f} {gflops:>9.1f} {seconds / m * 1e6:>10.1f} us"
        )

    flops_per_token = 2 * small["total"]
    print(
        f"\nGPT-2 small, ~2 x params = {flops_per_token / 1e9:.2f} GFLOP per token. If every matmul ran at:"
    )
    for m in [1, 512]:
        print(
            f"  batch {m:>3} speed ({results[m]:.0f} GFLOP/s): ~{results[m] * 1e9 / flops_per_token:,.0f} tokens/s"
        )


def main() -> None:
    check_todo1()
    check_todo2()
    small = report_todo3()
    report_todo4(small)


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------------------
# QUESTIONS (answer in comments below, then compare with solution.py)
#
# Q1. In your TODO 3 table, what share of GPT-2 small's params are embeddings, and what
#     share for gpt2-xl? Why does that share shrink as models get bigger? (Look at how
#     each piece grows with d_model.) And within the layers, why is the MLP ~2/3?
# For gpt2 small, 31% of the parameters are embeddings. For gpt2-xl, it is 5.2%. attention
# and mlp parameters grow as the models get
# bigger. The number of layers increases, it only
# impacts attention and mlp. Ignoring bias, attention grows by
#
# Q2. "2 FLOPs per param per token" uses the total param count. For GPT-2 small, which
#     params are NOT multiplied by anything during a forward pass, and which matmul runs
#     that isn't separately counted in the params? Write a more exact FLOPs-per-token
#     formula. (Ignore attention scores QK^T and the softmax: those depend on context
#     length and come on Day 04.)
#
#
#
# Q3. In TODO 4, why is GFLOP/s at batch 1 so much lower than at batch 512 when the
#     maths per row is identical? Connect it to Day 02's STEP_FIXED. What does that
#     predict about decode (1 new token per request per step) vs prefill (a whole
#     prompt at once)?
#
# Q4. Pen and paper. A Llama-style 8B model in BF16:
#     (a) how many GB of weights?
#     (b) about how many FLOPs to generate one token? To prefill a 2,000-token prompt?
#     (c) a GPU does 1,000 TFLOP/s (BF16) and reads memory at 3.35 TB/s. Ignoring
#         everything but the weights, what's the shortest possible prefill time for that
#         prompt, and the shortest possible time per decode step at batch 1?
#         Which limit (compute or memory) binds in each case?
#
# Your answers:
#
# Q1: For gpt2 small, 31% of the parameters are embeddings. For gpt2-xl, it is 5.2%. attention
# and mlp parameters grow as the models get
# bigger. The number of layers increases, it only
# impacts attention and mlp. Ignoring bias, attention grows by

#
# Q2:
#
# Q3:
#
# Q4:
# ---------------------------------------------------------------------------
