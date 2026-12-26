# E7 · Offline tuning, 5 × 4

Means per question. G and Δ in percentage points. Equal-price random uses each dataset separately.

| Dataset | Policy | EM % | F1 % | Recall@5 % | Hippo % | LLM | BGE | Random F1 at cost % | G |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| hotpotqa | dense | 58.67 | 70.95 | 87.17 | 0.00 | 1400.62 | 24.44 | — | — |
| hotpotqa | hippo | 67.67 | 78.28 | 93.50 | 100.00 | 4544.66 | 24.44 | — | — |
| hotpotqa | A_Ridge | 62.33 | 73.78 | 90.00 | 39.67 | 2654.01 | 24.44 | 73.87 | -0.10 |
| hotpotqa | B_Ridge | 62.33 | 74.14 | 90.83 | 41.00 | 2685.31 | 24.44 | 73.95 | 0.19 |
| hotpotqa | C_Ridge | 59.67 | 71.28 | 88.83 | 39.67 | 2649.28 | 24.44 | 73.86 | -2.58 |
| hotpotqa | A_logit | 62.00 | 73.67 | 89.83 | 39.00 | 2625.78 | 24.44 | 73.81 | -0.14 |
| musique | dense | 32.33 | 43.02 | 60.89 | 0.00 | 1499.02 | 26.45 | — | — |
| musique | hippo | 42.33 | 52.89 | 70.86 | 100.00 | 4667.66 | 26.45 | — | — |
| musique | A_Ridge | 35.67 | 46.96 | 64.03 | 37.67 | 2703.06 | 26.45 | 46.77 | 0.19 |
| musique | B_Ridge | 37.00 | 48.51 | 65.64 | 34.67 | 2598.47 | 26.45 | 46.44 | 2.07 |
| musique | C_Ridge | 39.00 | 50.24 | 65.64 | 41.33 | 2815.33 | 26.45 | 47.12 | 3.13 |
| musique | A_logit | 34.33 | 45.53 | 63.72 | 45.33 | 2939.15 | 26.45 | 47.50 | -1.98 |
| macro | dense | 45.50 | 56.98 | 74.03 | 0.00 | 1449.82 | 25.45 | — | — |
| macro | hippo | 55.00 | 65.59 | 82.18 | 100.00 | 4606.16 | 25.45 | — | — |
| macro | A_Ridge | 49.00 | 60.37 | 77.01 | 38.67 | 2678.53 | 25.45 | 60.32 | 0.05 |
| macro | B_Ridge | 49.67 | 61.32 | 78.24 | 37.83 | 2641.89 | 25.45 | 60.19 | 1.13 |
| macro | C_Ridge | 49.33 | 60.76 | 77.24 | 40.50 | 2732.31 | 25.45 | 60.49 | 0.27 |
| macro | A_logit | 48.17 | 59.60 | 76.78 | 42.17 | 2782.46 | 25.45 | 60.66 | -1.06 |

| Dataset | Contrast | Mean | 95% ID | 95% support |
|---|---|---:|---:|---:|
| hotpotqa | C-A.f1 | -2.50 | -4.79, -0.37 | -4.81, -0.34 |
| hotpotqa | C-A.llm | -4.73 | -217.50, 201.18 | -213.31, 210.57 |
| hotpotqa | C-A.G | -2.49 | -4.68, -0.40 | -4.69, -0.39 |
| hotpotqa | C_Ridge.G | -2.58 | -4.06, -1.18 | -4.05, -1.14 |
| hotpotqa | A_Ridge.G | -0.10 | -1.71, 1.55 | -1.75, 1.58 |
| hotpotqa | C_Ridge.f1_margin | -3.09 | -6.18, -0.19 | -6.21, -0.18 |
| hotpotqa | C_Ridge.llm_margin | -77.52 | -244.24, 94.74 | -252.62, 99.92 |
| musique | C-A.f1 | 3.28 | -0.03, 6.58 | -0.01, 6.64 |
| musique | C-A.llm | 112.27 | -121.62, 343.99 | -195.94, 414.85 |
| musique | C-A.G | 2.93 | -0.19, 6.07 | -0.33, 6.08 |
| musique | C_Ridge.G | 3.13 | 0.86, 5.41 | 0.77, 5.34 |
| musique | A_Ridge.G | 0.19 | -1.94, 2.36 | -2.10, 2.47 |
| musique | C_Ridge.f1_margin | -0.00 | -3.31, 3.31 | -3.41, 3.27 |
| musique | C_Ridge.llm_margin | 14.73 | -158.43, 191.83 | -203.30, 246.78 |
| macro | C-A.f1 | 0.39 | -1.60, 2.34 | -1.66, 2.36 |
| macro | C-A.llm | 53.77 | -104.70, 208.74 | -133.57, 241.08 |
| macro | C-A.G | 0.22 | -1.68, 2.09 | -1.81, 2.12 |
| macro | C_Ridge.G | 0.27 | -1.07, 1.61 | -1.12, 1.61 |
| macro | A_Ridge.G | 0.05 | -1.27, 1.43 | -1.35, 1.49 |
| macro | C_Ridge.f1_margin | -1.55 | -3.79, 0.68 | -3.82, 0.66 |
| macro | C_Ridge.llm_margin | -31.39 | -153.60, 90.78 | -172.37, 114.48 |

### Shared supporting passages across training and validation

| Dataset | Direct | Mixed component | Total |
|---|---:|---:|---:|
| hotpotqa | 2 | 2 | 300 |
| musique | 161 | 162 | 300 |

Direct counts questions sharing a supporting passage with a training question in their outer fold. Mixed components include indirect links. New question IDs do not imply unseen evidence.
