# MuSiQue v1 held-out dataset

60 answerable MuSiQue dev cases, 20 each of 2, 3 and 4 hops, disjoint from
`musique-v1` by case ID, question and question group. Runtimes were tuned on
`musique-v1`; nobody inspected these cases while tuning, so final results are
reported on this set.

Built with the `musique-v1` builder using `--per-hop 40 --seed 42`. The seeded
shuffle reproduces `musique-v1` as the first 20 cases of each hop stratum, and
these are the next 20. All 60 are `page_verified` and `passage_verified`
against the `musique` index. Select it with `dataset="musique-v1-heldout"`.
Source, license and citations are in `../musique-v1/README.md`.
