# Build record for 28 December 2026

Build ID `routing56-review2`. Base 69063b4. Inputs are the sources in this folder, the class and style pinned in [README](README.md), and the three figures from [#54](https://github.com/SPStan/rag-graphrag-research/tree/a44f4f357702048f89322de3e4d1cf6577e354c7). The transfer report at a877aa7 matches 8571234. The count check uses [retro52-oof-v1](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/results/summary/retrospective-c-ridge.json). No individual records are included.

In an isolated directory with the cached TeX bundle and both journal files, run

```sh
tectonic --only-cached --untrusted --keep-logs routing.tex
pdfinfo routing.pdf
shasum -a 256 -c SHA256SUMS
```

Run the checksum step on the archived files. Rebuilding can change PDF metadata. The first offline build lacked the math font cmr7 for the superscript in the related-work name. The revised source uses a text superscript. Tectonic 0.17.0 completed in 0.47 seconds. Ten pages, 486 × 720 pt. No unresolved citations, missing glyphs or overfull boxes. The journal class reports underfull vertical boxes. All ten pages were rendered and inspected. Figure 2 shows policy cost and excess separately from the confidence intervals.

The seven work items #52–58 have a combined planning estimate of 21 hours, averaging 3 hours each. The author did not log active time. The build duration measures machine time only.

## Review 3, 28 December 2026

Build `routing56-review3` updates 62edb07. The HotpotQA estimate on page 2 is +5.67 F1 points with a paired 95% interval of [3.37, 8.28] on 500 questions. The lower bound is +3.37. The integrated transfer source is [master at 63415b1](https://github.com/SPStan/rag-graphrag-research/commit/63415b1fe323f6e0368d4206371e3e9d89c640c0), with the same tree as a877aa7. No change to the data, tables or figures.

The offline command above took 0.42 seconds with Tectonic 0.17.0. All ten pages were rendered and inspected. All six archived checksums passed. Warnings concern vertical spacing and PDF page labels. No unresolved citations, missing glyphs or overfull boxes.
