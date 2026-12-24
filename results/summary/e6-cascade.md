# E6 offline report

NER status: measured

## musique

| Policy | EM (%) | F1 (%) | Graph (%) | LLM tokens | BGE tokens |
|---|---:|---:|---:|---:|---:|
| dense | 32.33 | 43.02 | 0.00 | 1499.0200000000002 | 26.453333333333337 |
| hippo | 42.33 | 52.89 | 100.00 | 4667.66 | 26.453333333333337 |
| fixed_crossfit | 32.33 | 43.02 | 0.00 | 1499.0200000000002 | 26.453333333333337 |
| e6_crossfit | 32.33 | 42.61 | 20.67 | 2470.0333333333333 | 32.693333333333335 |
| Random at E6 graph share | 34.40 | 45.06 | 20.67 | 2153.8722666666667 | 26.453333333333337 |
| Random at E6 cost | 35.40 | 46.04 | 30.64 | 2470.0333333333338 | 26.45333333333334 |
| NER-Router | 37.00 | 47.06 | 53.00 | 3181.5733333333337 | 26.453333333333337 |
| Random at NER graph share | 37.63 | 48.25 | 53.00 | 3178.3992000000003 | 26.453333333333337 |
| Random at NER cost | 37.64 | 48.26 | 53.10 | 3181.5733333333337 | 26.453333333333337 |

NER minus random at equal share: -1.19 pp
NER minus random at equal cost: -1.20 pp

## hotpotqa

| Policy | EM (%) | F1 (%) | Graph (%) | LLM tokens | BGE tokens |
|---|---:|---:|---:|---:|---:|
| dense | 58.67 | 70.95 | 0.00 | 1400.6166666666668 | 24.44 |
| hippo | 67.67 | 78.28 | 100.00 | 4544.663333333334 | 24.44 |
| fixed_crossfit | 58.67 | 70.95 | 0.00 | 1400.6166666666668 | 24.44 |
| e6_crossfit | 59.67 | 72.45 | 24.67 | 2523.076666666667 | 30.263333333333335 |
| Random at E6 graph share | 60.89 | 72.76 | 24.67 | 2176.148177777778 | 24.439999999999998 |
| Random at E6 cost | 61.88 | 73.57 | 35.70 | 2523.076666666667 | 24.44 |
| NER-Router | 63.67 | 75.06 | 68.33 | 3552.1200000000003 | 24.44 |
| Random at NER graph share | 64.82 | 75.96 | 68.33 | 3549.048555555556 | 24.44 |
| Random at NER cost | 64.83 | 75.97 | 68.43 | 3552.1200000000003 | 24.44 |

NER minus random at equal share: -0.90 pp
NER minus random at equal cost: -0.91 pp

## NER resources

| Stage | Process CPU (s) | Peak Python allocations (bytes) | Process peak RSS (bytes) |
|---|---:|---:|---:|
| Model loading | 4.718750 | 77620066 | 209080320 |
| musique | 3.625000 | 1959476 | 284598272 |
| hotpotqa | 3.609375 | 1820668 | 284598272 |
