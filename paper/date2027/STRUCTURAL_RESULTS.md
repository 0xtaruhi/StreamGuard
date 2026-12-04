# Structural stress-test results

Parameterized arithmetic stress tests, one input vector/case. Pre-HLS and post-HLS repairs kept separate. Wall times under concurrent jobs are not controlled speedups.

RTL: 50 configurations; {'DEADLOCK': 16, 'PASS': 34}. Routed: 6. Prediction agreement: 50/50.

Seeded source fault localization: 44/44; 7 healthy controls. RTL-checked injected sites localized: 7/7.

## Capacity and latency

Each cell is source FIFO bits / actual RTL cycles. DL remains a failure. — means no selected point or unavailable source result.

| Network | FIFOs | Uniform | R2 | FA random (seed 7) | FA heuristic | FA annealing | Post-HLS repair |
|---|---:|---:|---:|---:|---:|---:|---:|
| cascade_k2_n64 | 9 | 18432 / 1511 | 2624 / 1505 | 2752 / 1504 | 3520 / 1504 | 4416 / 1504 | — |
| cascade_k4_n64 | 17 | 34816 / 2755 | 6528 / 2743 | 12800 / 2742 | 8000 / 2742 | 81280 / 2744 | — |
| cascade_k8_n64 | 33 | 67584 / 5444 | 12320 / 5420 | 34624 / 5423 | 15936 / 5419 | 157760 / 5423 | — |
| cascade_k16_n64 | 65 | 133120 / 10822 | 23904 / 10774 | — | 31808 / 10773 | 535296 / 10795 | — |
| bank_k2_n64 | 10 | 20480 / 1088 | 2912 / 1084 | 3584 / 1084 | 4608 / 1084 | 2560 / 1084 | — |
| bank_k4_n64 | 20 | 40960 / 1124 | 13376 / DEADLOCK | 16128 / 1120 | 19872 / 1121 | 17984 / 1120 | 13472 / 1121 |
| bank_k8_n64 | 40 | 81920 / 1164 | 28768 / DEADLOCK | 41344 / 1161 | 39744 / 1161 | 106560 / 1160 | 28960 / 1161 |

## Cost and search coverage

Source times are one observed run (under overlapping jobs), not speedup claims. Extended runs do not erase the original 180 s timeout. Search times exclude JSON serialization.

| Network | Source 180 s result | Completed sizing s | HLS s | Cold trace s | Random median s | Discrete space | Feasible samples / 1000 (five seeds) |
|---|---|---:|---:|---:|---:|---:|---|
| cascade_k2_n64 | COMPLETE | 1.733 | 16 | 3.125 | 0.016 | 8748 | 453, 440, 454, 427, 449 |
| cascade_k4_n64 | COMPLETE | 17.951 | 19 | 4.221 | 0.028 | 6377292 | 52, 46, 53, 39, 50 |
| cascade_k8_n64 | COMPLETE | 126.201 | 24 | 4.907 | 0.044 | 13556617751088 | 2, 2, 4, 1, 1 |
| cascade_k16_n64 | TIMEOUT | 973.010 | 38 | 4.934 | 0.080 | 61260628283038087575061248 | 0, 0, 0, 0, 0 |
| bank_k2_n64 | COMPLETE | 1.015 | 16 | 2.866 | 0.021 | 26244 | 442, 461, 453, 446, 475 |
| bank_k4_n64 | COMPLETE | 39.985 | 19 | 4.303 | 0.031 | 172186884 | 33, 32, 41, 36, 33 |
| bank_k8_n64 | TIMEOUT | 322.034 | 25 | 4.100 | 0.041 | 29648323021629456 | 2, 4, 1, 1, 3 |

## Routed implementations

BRAM means 18-Kib blocks. Source FIFO bits are not total circuit memory or a physical-area estimate.

| Network / configuration | LUT | FF | BRAM18 | DSP | Fmax MHz | Met 5 ns |
|---|---:|---:|---:|---:|---:|---|
| cascade_k4_n64 / fa_heuristic | 3220 | 7013 | 3 | 40 | 208.63759649488838 | True |
| cascade_k4_n64 / r2 | 3233 | 6792 | 3 | 40 | 214.041095890411 | True |
| cascade_k4_n64 / uniform | 3358 | 6200 | 17 | 40 | 215.0537634408602 | True |
| bank_k4_n64 / fa_heuristic | 4077 | 8056 | 9 | 49 | 210.3049421661409 | True |
| bank_k4_n64 / r2_handshake | 4102 | 8308 | 5 | 49 | 211.64021164021165 | True |
| bank_k4_n64 / uniform | 4153 | 7689 | 20 | 49 | 210.70375052675936 | True |
