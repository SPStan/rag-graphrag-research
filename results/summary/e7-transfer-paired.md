# E7 · 300 + 300 · tuning

| Block | Policy | Source threshold | N | EM % | F1 % | Graph % | LLM | BGE | 60% H | Status | Random same share % | Random same cost % | G pp |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| musique-to-hotpotqa | C_Ridge | 0.16768479474840717 | 300 | 62.667 | 73.855 | 47.333 | 2888.100 | 24.440 | 2726.798 | over | 74.420 | 74.419 | -0.564 |
| musique-to-hotpotqa | C_Ridge_EM | 0.4511187647449848 | 300 | 61.000 | 72.795 | 45.667 | 2837.137 | 24.440 | 2726.798 | over | 74.298 | 74.300 | -1.505 |
| musique-to-hotpotqa | EA_logit_EM | 0.7751221837758738 | 300 | 61.333 | 72.578 | 32.000 | 2397.777 | 24.440 | 2726.798 | within | 73.296 | 73.275 | -0.697 |
| hotpotqa-to-musique | C_Ridge | 0.28323404749977427 | 300 | 33.667 | 44.392 | 27.000 | 2350.593 | 26.453 | 2800.596 | within | 45.682 | 45.669 | -1.277 |
| hotpotqa-to-musique | C_Ridge_EM | 0.8961308798314183 | 300 | 33.333 | 44.179 | 39.333 | 2739.080 | 26.453 | 2800.596 | within | 46.900 | 46.880 | -2.701 |
| hotpotqa-to-musique | EA_logit_EM | 0.9281377009717913 | 300 | 33.333 | 44.367 | 44.000 | 2888.193 | 26.453 | 2800.596 | over | 47.361 | 47.345 | -2.978 |
| hotpotqa | C_Ridge | per fold | 300 | 59.667 | 71.279 | 39.667 | 2649.280 | 24.440 | 2726.798 | within | 73.858 | 73.862 | -2.582 |
| hotpotqa | C_Ridge_EM | per fold | 300 | 61.000 | 73.045 | 38.667 | 2618.240 | 24.440 | 2726.798 | within | 73.785 | 73.789 | -0.744 |
| hotpotqa | EA_logit_EM | per fold | 300 | 63.333 | 74.617 | 62.667 | 3375.063 | 24.440 | 2726.798 | over | 75.545 | 75.555 | -0.938 |
| musique | C_Ridge | per fold | 300 | 39.000 | 50.244 | 41.333 | 2815.330 | 26.453 | 2800.596 | over | 47.097 | 47.118 | 3.126 |
| musique | C_Ridge_EM | per fold | 300 | 36.667 | 47.191 | 36.000 | 2628.030 | 26.453 | 2800.596 | within | 46.570 | 46.534 | 0.657 |
| musique | EA_logit_EM | per fold | 300 | 36.333 | 46.802 | 37.000 | 2658.797 | 26.453 | 2800.596 | within | 46.669 | 46.630 | 0.172 |

| Block | Paired contrast | F1 pp | ID 95% | Support 95% | LLM | ΔG pp |
|---|---|---:|---|---|---:|---:|
| musique-to-hotpotqa | C_Ridge_EM-C_Ridge | -1.060 | -3.210, 1.109 | -3.282, 1.095 | -50.963 | -0.941 |
| musique-to-hotpotqa | EA_logit_EM-C_Ridge_EM | -0.217 | -1.772, 1.333 | -1.810, 1.333 | -439.360 | 0.808 |
| musique-to-hotpotqa | C_Ridge-EA_logit_EM | 1.277 | -0.670, 3.306 | -0.718, 3.344 | 490.323 | 0.133 |
| hotpotqa-to-musique | C_Ridge_EM-C_Ridge | -0.213 | -2.822, 2.421 | -2.860, 2.450 | 388.487 | -1.424 |
| hotpotqa-to-musique | EA_logit_EM-C_Ridge_EM | 0.187 | -2.069, 2.452 | -2.075, 2.461 | 149.113 | -0.277 |
| hotpotqa-to-musique | C_Ridge-EA_logit_EM | 0.025 | -2.918, 2.903 | -2.872, 2.882 | -537.600 | 1.701 |
| hotpotqa | C_Ridge_EM-C_Ridge | 1.766 | -0.212, 3.892 | -0.230, 3.922 | -31.040 | 1.838 |
| hotpotqa | EA_logit_EM-C_Ridge_EM | 1.571 | -0.936, 4.120 | -0.909, 4.145 | 756.823 | -0.194 |
| hotpotqa | C_Ridge-EA_logit_EM | -3.337 | -5.873, -0.974 | -5.928, -1.032 | -725.783 | -1.644 |
| musique | C_Ridge_EM-C_Ridge | -3.053 | -5.624, -0.624 | -5.613, -0.534 | -187.300 | -2.469 |
| musique | EA_logit_EM-C_Ridge_EM | -0.389 | -1.444, 0.611 | -1.432, 0.669 | 30.767 | -0.485 |
| musique | C_Ridge-EA_logit_EM | 3.441 | 0.875, 6.144 | 0.816, 6.102 | 156.533 | 2.954 |

## Frozen source settings and receiver budget

| Direction | Arm | Examples | Regularization | Source threshold | Source feasible | Price / H | LLM minus limit |
|---|---|---:|---:|---:|---|---:|---:|
| musique-to-hotpotqa | C_Ridge | 300 | 0.1 | 0.16768479474840717 | True | 63.549% | 161.302 |
| musique-to-hotpotqa | C_Ridge_EM | 54 | 0.1 | 0.4511187647449848 | True | 62.428% | 110.339 |
| musique-to-hotpotqa | EA_logit_EM | 54 | 1 | 0.7751221837758738 | True | 52.760% | -329.021 |
| hotpotqa-to-musique | C_Ridge | 300 | 0.1 | 0.28323404749977427 | True | 50.359% | -450.003 |
| hotpotqa-to-musique | C_Ridge_EM | 39 | 0.1 | 0.8961308798314183 | True | 58.682% | -61.516 |
| hotpotqa-to-musique | EA_logit_EM | 39 | 10 | 0.9281377009717913 | True | 61.877% | 87.597 |
