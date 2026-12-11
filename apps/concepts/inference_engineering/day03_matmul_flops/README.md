# Day 03: Linear layers & matmul: counting params and FLOPs

Days 01 and 02 treated the model as a black box that "takes 4 ms per step". Today you open the
box one level and learn to answer two questions about any model, on paper:

1. **How big is it?** (how many numbers it stores, so how much memory it needs)
2. **How much work is one token?** (how many arithmetic operations, so how long it should take)

This README assumes no machine-learning background. Part 1 gives you the vocabulary, part 2 the
idea for today, part 3 the formulas, part 4 a worked example.

---

## Part 1: Background you need

### Vectors and matrices

- A **vector** is a list of numbers, e.g. `x = [1, 2, 3]`. Its **length** (or dimension) is 3.
  In numpy: `np.array([1, 2, 3])`, shape `(3,)`.
- A **matrix** is a grid of numbers with rows and columns. A matrix with 3 rows and 2 columns has
  **shape** `3 × 2`. In numpy: shape `(3, 2)`.
- A **batch** of vectors is just a matrix where each row is one vector. 64 vectors of length 768
  stacked together are a `64 × 768` matrix.

### Matrix multiplication ("matmul")

Multiplying a vector by a matrix, written `x @ W` (Python's `@` operator), produces a new vector.
Each output number is a **dot product**: multiply the input numbers pairwise with one *column* of
`W` and add them up.

```
x = [1, 2, 3]            (1 × 3)

W = [[4, 7],             (3 × 2)
     [5, 8],
     [6, 9]]

y₁ = 1·4 + 2·5 + 3·6 = 4 + 10 + 18 = 32     (column 1: 3 multiplies, 2 adds)
y₂ = 1·7 + 2·8 + 3·9 = 7 + 16 + 27 = 50     (column 2: 3 multiplies, 2 adds)

y = x @ W = [32, 50]     (1 × 2)
```

**The shape rule:** `(m × k) @ (k × n)` gives `(m × n)`. The inner sizes (`k`) must match and
disappear; the outer ones remain. If `x` is a batch of `m` rows, every row is multiplied by the same
`W` independently, and you get `m` output rows.

### What a neural network is

A neural network is a big function, `output = f(input)`, built from simple steps. Most of those
steps contain matrices of numbers called **weights** (or **parameters**, same thing). The weights are
not written by hand: **training** adjusts them, over weeks of compute, until the function gives
useful answers. **Inference** (this whole course) is just running the function with the weights
frozen. Nothing is learned during inference; it's pure arithmetic on fixed numbers.

So for inference, a model is two things: a recipe (which steps, in what order) and a big file of
weights. "An 8B model" means the file holds 8 billion numbers.

### How text gets in: tokens and embeddings

An LLM can't read text, only numbers. Two steps turn text into vectors:

1. A **tokenizer** splits the text into **tokens** (whole words or pieces of words) and replaces each
   one with an integer id. GPT-2 knows 50,257 different tokens; that list is its **vocabulary**.
   `"Hello world"` might become `[15496, 995]`.
2. An **embedding table** is a matrix with one row per vocabulary entry (`50,257 × 768` for GPT-2
   small). Token id 995 simply looks up row 995. That row, 768 numbers, is the token's vector.
   It's a table lookup, not a matmul.

The length of that vector is the model's width, called **d_model** (or `d`). The vector that
flows from step to step for each token is called the **hidden state**.

GPT-2 also has a **position embedding** table (`n_ctx × d`, where `n_ctx = 1024` is the longest
input it accepts, its **context length**). Row `i` is added to the token at position `i`, so the
model knows word order.

### What happens inside: the transformer, at a glance

Modern LLMs are **transformers**. After the embedding lookup, the hidden states pass through a stack
of identical **layers** (12 in GPT-2 small, 80+ in big models). Each layer has two parts:

- **Attention**: lets each token look at the earlier tokens and pull in information from them
  (that's how "it" can learn what "it" refers to). Built from 4 linear layers plus some extra
  maths you'll write on Day 04.
- **MLP** (multi-layer perceptron, also called the **feed-forward network**, FFN): processes each
  token's vector on its own. Two linear layers with an activation function between them.

Each part is preceded by a **LayerNorm**, which rescales a vector so its numbers stay in a sensible
range. It has two learned vectors of length `d` (a "scale" and a "shift") and does very little
arithmetic.

At the end, a final LayerNorm, then the **LM head** ("language model head"): one more linear layer
that turns the final hidden state (`d` numbers) into one score per vocabulary token (50,257
numbers). The highest-scoring token, more or less, is the next word. GPT-2 reuses the embedding
table as the LM head's weight matrix (**tied weights**), so those numbers are stored only once.

```
token ids → [embedding lookup] → layer 1 → layer 2 → … → layer N → [LayerNorm] → [LM head] → scores
                                    │
                                    ├─ LayerNorm → Attention (4 linear layers)
                                    └─ LayerNorm → MLP (linear → activation → linear)
```

Today you only need this map to know **where the weights are**. Day 04 builds the inside.

### Numbers in memory

Each weight is a floating-point number. How many bytes it takes depends on the **format**:

| Format | Bytes per number | Where you'll see it |
|---|---|---|
| float32 (FP32) | 4 | numpy's usual choice, training, today's TODO 4 |
| FP16 / BF16 | 2 | the normal format for serving LLMs on GPUs (two different 16-bit layouts, Day 17) |
| INT8 / FP8 | 1 | quantized models (Days 17–18) |

So weight memory = params × bytes per param. 124 M params in FP16 ≈ 248 MB.

### Measuring work: FLOPs and FLOP/s

- A **FLOP** is one floating-point operation: one add or one multiply. **FLOPs** (lower-case s) is
  a *count* of them: "this layer costs 5 MFLOPs".
- **FLOP/s** is a *rate*: how many a chip does per second. A laptop CPU: tens to hundreds of
  **GFLOP/s**. A modern data-centre GPU: around 1,000 **TFLOP/s** in 16-bit formats.
- Prefixes: **K** = 10³, **M** = 10⁶, **G** = 10⁹, **T** = 10¹². Write the units down every time.
  `time = FLOPs ÷ FLOP/s`.

### Memory bandwidth

A chip can only multiply numbers it has already fetched from memory. **Memory bandwidth** is how
many bytes per second it can fetch (a laptop: ~100 GB/s; a data-centre GPU: ~3 TB/s). If an
operation needs lots of bytes but only a little arithmetic on each, the chip spends most of its time
waiting for data. That's called being **memory-bound**. If it does lots of arithmetic per byte, the
arithmetic units are the bottleneck: **compute-bound**. You'll see both in TODO 4.

---

## Part 2: The idea

### A linear layer is one matmul

A **linear layer** takes an input vector `x` (length `d_in`), multiplies it by a weight matrix `W`
(shape `d_in × d_out`), and adds a **bias** vector `b` (length `d_out`, a learned offset per output):

```
y = x @ W + b          # y has length d_out
```

Its parameters are every number in `W` and `b`: `d_in × d_out + d_out`.

### Where the 2 comes from

In the example in Part 1 (`d_in = 3`, `d_out = 2`), each output took 3 multiplies and 2 adds.
Exactly: 6 multiplies (`d_in × d_out`) + 4 adds (`(d_in − 1) × d_out`) = 10 FLOPs. The standard
formula `2 × d_in × d_out` gives 12, because it rounds `d_in − 1` up to `d_in`. Hardware does each
multiply-and-add as one fused instruction (**FMA**, fused multiply-add), and the convention counts an
FMA as 2 FLOPs. GPU spec sheets use the same convention, so keep the 2 and your counts compare
directly with them. At real sizes the rounding doesn't matter: with `d_in = 4096` it's off by
0.02%. One token through a `4096 × 4096` layer costs `2 × 4096 × 4096 ≈ 33.5 MFLOPs`.

For one linear layer and many tokens:

```
FLOPs = 2 × d_in × d_out × num_tokens
```

Notice that `d_in × d_out` is (almost exactly) the layer's parameter count. Each weight is used for
one multiply and one add per token. Since nearly all of an LLM's weights sit in linear layers, that
gives the most useful rule of thumb in inference:

> **A forward pass costs about 2 FLOPs per parameter per token.**

(A **forward pass** is one run of the whole network on its input.) An 8B-parameter model needs
about 16 GFLOPs to produce one token, whatever hardware it runs on.

### Why there's an activation between linear layers

Stacking linear layers on their own is pointless: `(x @ W1) @ W2` equals `x @ (W1 @ W2)`, so two
layers collapse into one layer with matrix `W1 @ W2`. You'd pay for two layers and get the power of
one. An **activation function** is a simple non-linear function applied to every number between
the layers, which stops the collapse. The simplest is **ReLU** (rectified linear unit):
`relu(v) = max(0, v)`, i.e. negatives become 0. GPT-2 uses a smoother cousin called GELU; Llama
uses SiLU. All of them cost a few FLOPs per number, which is nothing next to a matmul. You'll prove
the collapse with numbers in TODO 1.

### Batching turns matrix × vector into matrix × matrix

With a batch of `m` tokens, `x` is a `m × d_in` matrix and the cost is `2 × m × d_in × d_out`.
The weights are the same for every row, so the chip fetches `W` from memory once and uses it `m`
times. At batch 1 it fetches every weight to do just 2 FLOPs with it, so it's memory-bound and
the arithmetic units mostly sit idle. That's exactly Day 02's `STEP_FIXED` (the 4 ms "read the
weights" cost per step). In TODO 4 you'll measure this on your own CPU.

---

## Part 3: Formulas and terms

| Term | Meaning |
|---|---|
| **Parameters / weights** | All the learned numbers in the model. |
| **Linear layer** | `y = x @ W + b`. Params `d_in·d_out + d_out`. FLOPs `2·d_in·d_out` per token. |
| **Matmul** | `(m × k) @ (k × n)` → `(m × n)`, costs `2·m·k·n` FLOPs. |
| **Bias** | The `b` in a linear layer: one learned number per output. |
| **Activation function** | Non-linear function between linear layers (ReLU, GELU, SiLU). |
| **d_model** (`d`) | Width of the hidden state, e.g. 768 for GPT-2 small, 4096 for an 8B Llama. |
| **Vocabulary** | All tokens the model knows (50,257 for GPT-2). |
| **n_ctx** | Context length: the longest token sequence the model accepts. |
| **Embedding table** | `vocab × d` matrix, looked up by token id (no arithmetic). |
| **LM head** | Final linear layer `d → vocab`, producing a score per token. |
| **Tied weights** | LM head reuses the embedding table, so it's stored (and counted) once. |
| **Weight memory** | params × bytes per param (2 for FP16/BF16). |
| **FLOPs vs FLOP/s** | A count vs a rate. `time = FLOPs ÷ FLOP/s`. |
| **Memory-bound / compute-bound** | Limited by fetching bytes vs by doing arithmetic. |

### Where the parameters live in GPT-2

Per transformer layer, with width `d`:

| Piece | Linear layers inside | Params (ignoring biases) |
|---|---|---|
| Attention | Three projections called Q, K, V (query, key, value; `d → d` each, Day 04 explains them). GPT-2 stores them as one fused `d → 3d` layer. Plus an output projection `d → d`. | `3d² + d² = 4·d²` |
| MLP | `d → 4d` ("expand" to 4× width), activation, `4d → d` ("project back") | `4d² + 4d² = 8·d²` |
| LayerNorm ×2 | a scale and a shift vector each, length `d` | `4·d` |

So each layer is about `12·d²`, and the MLP is two-thirds of it. On top of the layers: the token
embedding table (`vocab × d`, also the LM head), the position embedding table (`n_ctx × d`), and
one final LayerNorm (`2·d`).

---

## Part 4: Worked example

GPT-2 small: `d = 768`, 12 layers, vocab 50,257, n_ctx 1,024.

```
per layer ≈ 12 × 768²             =   7.1 M params
12 layers                         ≈  85   M
token embeddings 50,257 × 768     ≈  38.6 M
position embeddings 1,024 × 768   ≈   0.8 M
total                             ≈ 124   M   (the real number is 124,439,808)
weights in FP16                   ≈ 124 M × 2 bytes ≈ 249 MB
```

FLOPs per generated token ≈ 2 × 124 M ≈ 0.25 GFLOPs (you'll refine this in Q2).
A laptop CPU doing ~100 GFLOP/s could, in theory, produce ~400 tokens/s. TODO 4 shows why batch-1
decode gets nowhere near the CPU's best FLOP/s.

### How to read TODO 4's output

You'll time the GPT-2 MLP's first matmul, `(m × 768) @ (768 × 3072)`, for `m` = 1, 8, 64, 512
rows. The weight matrix is the same size every time (768 × 3072 × 4 bytes ≈ 9.4 MB in float32);
only the number of rows using it changes. Two timing habits:

- **Warm-up**: the first call can be slow for one-off reasons (memory allocation, caches, thread
  start-up), so run it once without timing.
- **Best of N**: background noise only ever makes a run *slower*, so the fastest of 20 runs is the
  best estimate of what the hardware can do.

Expect GFLOP/s to rise a lot from `m = 1` to `m = 512`. numpy hands matmuls to a highly tuned
library (BLAS) that uses every core, so the absolute numbers depend on your machine; the trend is
the lesson.

---

## Why it matters

Params tell you **memory** (does the model fit on the GPU? Day 08). FLOPs tell you **compute**
(how long prefill takes, Day 05). The ratio between them is **arithmetic intensity**, which decides
whether a step is memory-bound or compute-bound (Day 07) and lets you predict tokens/sec from a
GPU's spec sheet (Day 11). Tomorrow (Day 04) you'll build attention and the MLP out of today's
`linear`.

## Today's TODOs (`exercise.py`)

1. `linear`, `relu` and `collapse`: a linear layer in numpy, plus proof that two linear layers
   without an activation are one linear layer.
2. `linear_params` and `matmul_flops`: the two counting formulas.
3. `gpt2_params`: count GPT-2's parameters by piece and match the real totals exactly (the
   "real" numbers come from loading each model with the Hugging Face `transformers` library and
   adding up the sizes of all its weight arrays).
4. `measure_gflops`: time a real matmul at batch 1, 8, 64, 512 and see the achieved FLOP/s change.
5. Answer the 4 questions at the bottom. Q4 uses a Llama-style 8B model (Meta's open model family;
   same recipe as GPT-2, bigger) and a GPU with made-up round numbers.

Run with: `python exercise.py` (needs numpy, takes a few seconds).

## Further reading (optional)

Book §2.1 "Neural Networks", including 2.1.1 (linear layers and matmul) and 2.1.2 (activation
functions) (~5 min). For params and FLOPs per token in more depth, Kipply's blog post
"Transformer Inference Arithmetic" (~15 min). For a visual intro to matrix multiplication,
3Blue1Brown's "Essence of linear algebra" chapter on matrix multiplication (~10 min).
