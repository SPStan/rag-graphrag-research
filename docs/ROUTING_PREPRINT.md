# Which Training Target Should Route a Query to Graph RAG?

Working draft for the **Short Paper** section of *Computational Linguistics*.
The journal covers focused empirical NLP studies. This study has one question,
a controlled comparison and an explicit negative-result criterion. The
journal asks for an English, single-spaced PDF, an informative abstract of
roughly 150–250 words and author information on the first page. Its Short
Paper guidance is 15–25 journal pages. The final manuscript should use the
current CLV3 shortpaper layout. This repository draft contains the opening.
Any submission remains subject to agreement with the supervisor.
[Submission guidelines](https://www.cljournal.org/submissions.html) ·
[CLV3 manual](https://cljournal.org/Docs/COLI-manual3.0.pdf)

## 1 Introduction

Dense and graph retrieval can give different answers to the same question,
even when a system uses the same reader. Graph retrieval can find useful
connections, but it can also spend more tokens on evidence selection and
generation. A router must decide where this extra cost is justified. Predicting
an error made by Dense is one approach. Yet both methods may give a wrong
answer on the same question. Predicting a gain in retrieval recall is another
approach, but extra evidence does not always improve the answer.

We ask which learning target gives a better trade-off between answer quality
and token cost. We compare three targets on the same questions: a Dense exact
match error, the difference in passage recall@5, and the signed difference in
answer F1 between HippoRAG 2 and Dense. We use the same text features, search
budget for hyperparameters, and fixed retrieval and reader settings. We keep
zero and negative F1 differences so the prediction can express when graph
retrieval is unlikely to help.

We first run a nested retrospective evaluation on 300 saved pairs each from
MuSiQue and HotpotQA. Our primary comparison is between `C_Ridge`, which predicts the
signed F1 gain, and `A_Ridge`, which predicts Dense's exact-match error. The two
routers use the same training rows, features, folds, regularization grid, and threshold
selection procedure. We tune regularization and the threshold separately for
each target under the same cost cap. The primary effect is the paired difference
in mean answer F1 between `C_Ridge` and `A_Ridge`. We include the passage-recall
target as `B_Ridge` and keep `A_logit` as a separate baseline. We compare the
policies with constant methods and random routing at each policy's expected cost.
We ask whether the F1-gain router can retain at least 95% of the F1 achieved by
HippoRAG 2 while using at most 60% of its LLM tokens on a ready index. We will
also test whether the lower bounds of the paired 95% intervals reach one percentage
point for both the difference from `A_Ridge` and the difference from random
routing at `C_Ridge`'s cost. We report results on development data and check
sensitivity to shared supporting passages. A later evaluation on new questions using the same
indexes would require separate approval. The [protocol](ROUTER_PROTOCOL.md)
defines positive, negative and incomplete outcomes before evaluation.

## 2 Related Work

**Routing before retrieval.** R²Adapter learns suitability scores from the
ranks of supporting documents. It chooses passage or graph search and may
rewrite uncertain graph queries. EA-GraphRAG learns from examples on which
dense and graph systems disagree in answer correctness. It routes by query
features and can fuse retrieved lists at intermediate scores. These are
precedents for retrieval-based and answer-based supervision. We use fixed
backends and compare continuous answer improvement with the other targets
on shared examples. [Guo et al., 2026, R²Adapter](https://arxiv.org/html/2609.02894v1) ·
[Dong et al., 2026](https://arxiv.org/pdf/2602.03578)

**Routing during reasoning.** RouteRAG chooses among passage, graph and
hybrid search during reasoning, with rewards based on answer correctness
and retrieval time. GraphRAG-Router makes hierarchical choices among
graph frameworks and generator sizes. Its reward encourages cheaper
generators when they can answer reliably. Our primary comparison makes
one decision before retrieval and uses one reader across both branches.
[Guo et al., 2026, RouteRAG](https://aclanthology.org/2026.findings-acl.1502/) ·
[Fan et al., 2026](https://aclanthology.org/2026.emnlp-main.2218/)

[Comparison table and source sections](related-work-comparison.md#маршрутизаторы-для-dense-и-графового-поиска)
