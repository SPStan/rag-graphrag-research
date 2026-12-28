# Which Training Target Should Route a Query to Graph RAG?

[PDF, 10 pages](routing.pdf) · [LaTeX](routing.tex) · [Bibliography](routing.bib) · [Earlier introduction](../../docs/ROUTING_PREPRINT.md)

Working draft for discussion. The supervisor agreed to the [retrospective analysis](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/results/summary/retrospective-c-ridge.json) on 300 + 300 development questions with frozen C_Ridge predictions. Neither hypothesis was confirmed. No independent evaluation or new model call took place. The [code and interpretation review](https://github.com/SPStan/rag-graphrag-research/pull/65#pullrequestreview-6527550271) found no objections. The updated branch [a877aa7](https://github.com/SPStan/rag-graphrag-research/tree/a877aa778cc3edd02440fd95253330de78f5a7cb) incorporates master with the same files as 8571234. [New CI](https://github.com/SPStan/rag-graphrag-research/actions/runs/52278929882) and final merge authorization are separate from that review.

The [journal guidelines](https://cljournal.org/index.php/cljournal/about/submissions) allow short papers reporting negative results, typically up to 20 pages initially and 25 after revision. The earlier 15–25 page range was a planning estimate. This ten-page Short Paper covers one controlled comparison, its limitations and references within the project target of 8–10 pages.

## Build

Use the official [Computational Linguistics submission checklist](https://cljournal.org/index.php/cljournal/OriginalSubmissionChecklist) to obtain the journal class and bibliography style. Place the two unchanged files next to `routing.tex` in this directory. The journal files are external dependencies. Their SHA-256 checksums for this build are

```text
3649df00d8c9ee7fb1c36276c43dcc5976715acc2f440a718805f27fd61e5aa4  clv2025.cls
4637633147e5416519dfde23f4bf3729231fc0fe5d77bc2c23d1d19fbe19a51c  compling.bst
```

With Tectonic 0.17.0 and the TeX bundle already cached, run the following from this directory in a disposable copy. The output folder must be new.

```sh
mkdir build
tectonic --only-cached --untrusted --keep-logs --outdir build routing.tex
shasum -a 256 -c SHA256SUMS
```

[Build record](BUILD.md) for the revised PDF. The manifest checks the archived source, PDF and three figures. Compare the newly built PDF with the archived version by page count, text, charts and references. PDF creation timestamps can change the binary checksum. The reference build had no unresolved citations or overflowing boxes. The journal class emitted vertical spacing warnings.

## How to check the numbers

Use [master at 8b21161](https://github.com/SPStan/rag-graphrag-research/tree/8b21161592e512fd6be9aedd8047407c84ca51e3) for the main evaluation and [8571234](https://github.com/SPStan/rag-graphrag-research/tree/8571234fc61c68e3bc2b416a1532f00f8f86041a) for disagreement controls and transfer. Paths in the table are relative to the repository root. F1 is stored on a 0–1 scale. Multiply a difference by 100 for percentage points.

| Part of the paper | Evidence and calculation |
|---|---|
| Initial comparison | [E3](../../results/summary/e3.md) gives F1, completed outcomes and failures on 500 questions per dataset. The graph branch has two HotpotQA failures here. Only one enters the development sample. [E4](../../results/summary/e4-cost.json) separates reader, filter, embedding and index costs. |
| Introduction and Table 1 | [Routing protocol](../../docs/ROUTER_PROTOCOL.md) and [audit](../../docs/CASCADE_DATA_AUDIT.md) describe the paired opportunities, frozen order and denominator. The three F1 relations sum to 300 in each column. |
| Table 2 and Figure 1 | [Cascade](../../results/summary/e6-cascade.json), [entities](../../results/summary/e6-ner.json), [oracle](../../results/summary/e6-oracle.json) and [targets](../../results/summary/e7-targets.json). Compare each dataset's policy means, graph shares and token counts. The mixture uses the probability (C cost − Dense cost) / (Hippo cost − Dense cost). |
| Abstract, Table 3 and Figure 2 | In `e7-targets.json` compare `datasets.macro.point`, `id` and `support` for `C_Ridge.f1_margin`, `C_Ridge.llm_margin`, `C-A.f1`, `C_Ridge.G`, `C-A.llm` and `C-A.G`. The macro average gives each dataset half the weight. The MuSiQue quality margin rounds to zero at two decimals. Its sign matters. |
| Disagreement, transfer and Table 4 | [Paired report at 8571234](https://github.com/SPStan/rag-graphrag-research/blob/8571234fc61c68e3bc2b416a1532f00f8f86041a/results/summary/e7-transfer-paired.json) contains `sections` with within-dataset and directional results. Check `point`, `paired`, `settings` and `intervals`. A transferred threshold is fixed at the source. |
| Figure 3 | The [figure code at a44f4f3](https://github.com/SPStan/rag-graphrag-research/tree/a44f4f357702048f89322de3e4d1cf6577e354c7) reconstructs all three figures and 130 rows. Add each required index build once, divided by 100, 1,000, 10,000 or 100,000 questions. Incomplete usage gives a lower bound. |

The switch counts come from [retro52-oof-v1](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/results/summary/retrospective-c-ridge.json). [Selection code](https://github.com/SPStan/rag-graphrag-research/blob/a44f4f357702048f89322de3e4d1cf6577e354c7/scripts/routing_examples.py) takes the first eligible graph choice in sorted ID order for each event. The 12 and 9 recall counterexamples concern switches only. Table 1 describes all pairs. The summary files allow readers to check reported contrasts. Individual decisions, questions and answers are excluded. Full replication of the original analysis requires permission to access the private inputs.

## Before submission

SPStan is the repository handle used for this draft. The author should confirm the byline, affiliation, claims, bibliography and disclosure of AI help with writing and checks. The supervisor still needs to authorize merging #65. After completing the study, allow the first month for scientific review, the second for revisions and reproducibility checks, and the third for a final submission decision with the supervisor. No submission has been made.
