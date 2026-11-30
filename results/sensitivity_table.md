| Headline | IPDB2 | DB-IP | delta |
|---|---|---|---|
| C4 R=1 bucket 1 diff vs SIMD (pp) [verdict] | +0.32 [PASS] | +0.32 [PASS] | +0.00 |
| C4 R=1 bucket 2 diff vs SIMD (pp) [verdict] | -0.27 [PASS] | -0.27 [PASS] | +0.00 |
| C4 R=1 bucket 3 diff vs SIMD (pp) [verdict] | -0.06 [PASS] | -0.06 [PASS] | +0.00 |
| C4 R=2 bucket 1 diff vs SIMD (pp) [verdict] | +11.50 [FAIL] | +20.50 [FAIL] | +9.00 |
| C4 R=2 bucket 2 diff vs SIMD (pp) [verdict] | -11.40 [FAIL] | -20.30 [FAIL] | -8.90 |
| C4 R=3 bucket 1 diff vs SIMD (pp) [verdict] | +9.75 [FAIL] | +18.70 [FAIL] | +8.95 |
| C4 R=3 bucket 2 diff vs SIMD (pp) [verdict] | -0.79 [PASS] | -3.25 [PASS] | -2.46 |
| C4 R=3 bucket 3 diff vs SIMD (pp) [verdict] | -8.90 [FAIL] | -15.30 [FAIL] | -6.40 |
| C4b 9,000 km (post hoc) R=2 bucket 1 diff (pp) | +0.81 [PASS] | +1.42 [PASS] | +0.61 |
| C4b 9,000 km (post hoc) R=2 bucket 2 diff (pp) | -0.72 [PASS] | -1.32 [PASS] | -0.60 |
| C4b 9,000 km (post hoc) R=3 bucket 1 diff (pp) | +1.68 [PASS] | +2.30 [PASS] | +0.62 |
| C4b 9,000 km (post hoc) R=3 bucket 2 diff (pp) | +0.10 [PASS] | +0.14 [PASS] | +0.04 |
| C4b 9,000 km (post hoc) R=3 bucket 3 diff (pp) | -1.73 [PASS] | -2.37 [PASS] | -0.64 |
| H1 Figment alias (operator): stake % | 5.96 | 5.96 | +0.00 |
| H1 Figment alias (operator): runs>=3 base -> R=3 | 21.8 -> 297.8 | 21.8 -> 99.15 |  |
| H1 Figment alias (operator): A3 [95% CI] | 13.7x [12.5,15.1] | 4.5x [4.1,5.1] | -9.1x |
| H1 Figment alias (operator): extra runs/epoch [95% CI] | +276 [268,285] | +77 [72,82] | -199 |
| H1 AS395201 (hosting; DB-IP org Allnodes Inc): stake % | 8.45 | 8.45 | +0.00 |
| H1 AS395201 (hosting; DB-IP org Allnodes Inc): runs>=3 base -> R=3 | 57.45 -> 454.9 | 57.45 -> 285.2 |  |
| H1 AS395201 (hosting; DB-IP org Allnodes Inc): A3 [95% CI] | 7.9x [7.6,8.2] | 5.0x [4.7,5.2] | -3.0x |
| H1 AS395201 (hosting; DB-IP org Allnodes Inc): extra runs/epoch [95% CI] | +397 [389,407] | +228 [221,235] | -170 |
| H1 verdict ip (floor 1/10, R=3, runs>=3; n GO) | operator GO (2); hosting GO (4) | operator GO (1); hosting GO (4) | same |
| H1 verdict metro (floor 1/10, R=3, runs>=3; n GO) | operator weak (0); hosting weak (0) | operator weak (0); hosting weak (0) | same |
| H1 verdict jitter50 (floor 1/10, R=3, runs>=3; n GO) | operator GO (3); hosting GO (6) | operator GO (2); hosting GO (6) | same |
| Figment alias R=3 runs>=3, metro mode (base 21.8) | 60.95 (A3 2.8x) | 59.95 (A3 2.8x) | -1.0 |
| Figment alias R=3 runs>=3, jitter50 mode (base 21.8) | 318.85 (A3 14.6x) | 259.85 (A3 11.9x) | -59.0 |
| Figment alias R=3 runs>=3, ip mode | 297.8 (A3 13.7x) | 99.15 (A3 4.5x) | -198.7 |
| H2 602 ops <10%, runs>=3: R3 -> R7 runs/epoch | 607.15 -> 982.45 | 368.2 -> 666.7 | R7-R3 +375.3 -> +298.5 |
| H2 runs>=3: delta P(window starts run) (pp), R7-R3 | +0.347 | +0.276 | -0.071 |
| H2 602 ops <10%, runs>=5: R3 -> R7 runs/epoch | 2.25 -> 56.9 | 1.65 -> 14.4 | R7-R3 +54.6 -> +12.8 |
| H2 runs>=5: delta P(window starts run) (pp), R7-R3 | +0.051 | +0.012 | -0.039 |
| H2 602 ops <10%, runs>=7: R3 -> R7 runs/epoch | 0.05 -> 4 | 0 -> 0.25 | R7-R3 +4.0 -> +0.2 |
| H2 runs>=7: delta P(window starts run) (pp), R7-R3 | +0.004 | +0.000 | -0.003 |
| BAM runs>=7: base | 104.8 | 104.8 | +0.0 |
| BAM runs>=7: R=3 | 310.2 | 244.9 | -65.3 |
| BAM runs>=7: R=7 | 841.1 | 707.4 | -133.8 |
| Adv 5% R=3 runs>=3 Mumbai (A3) | 739.9 (55.0x) | 212.2 (15.8x) | -527.7 |
| Adv 5% R=3 runs>=3 Sydney (A3) | 489.4 (36.4x) | 286.1 (21.3x) | -203.2 |
| Adv 5% R=3 runs>=3 Frankfurt (A3) | 309.2 (23.0x) | 165.1 (12.3x) | -144.2 |
| Adv 5% R=3 runs>=3 Ashburn (A3) | 80.9 (6.0x) | 67.5 (5.0x) | -13.4 |
| Adv 5% R=3 runs>=3 min over metros (metro) | 80.9 (Ashburn, n=39) | 54.3 (Prague, n=39) | -26.6 |
| Adv 5% R=3 runs>=3 max over metros (metro) | 739.9 (Mumbai) | 726.0 (São Paulo) | -13.9 |
| Adv 5% R=3 runs>=3: metros down / up (of those with IPDB2 value > 0) | n=39 | 23 down / 16 up |  |
| Adv 5% R=3 runs>=3: largest drop (% change) |  | Dubai (DXB) -81.7% |  |
| Adv 5% R=3 runs>=3: largest rise (% change) |  | Chicago (CHI) +91.1% |  |
| Sybil Frankfurt R=7 P(3 consecutive) 1x10 (%) | 2.423 [2.401,2.444] | 1.457 [1.441,1.472] | -0.966 pp |
| Sybil Frankfurt R=7 P(3 consecutive) 2x5 (%) | 2.417 [2.395,2.439] | 1.456 [1.439,1.473] | -0.961 pp |
| Sybil P(3 consec.) range over cities x variants at R=7 (%) | 2.417-2.814 (n=4) | 1.456-2.522 (n=4) |  |
| Sybil FRA R=7: 1x10 minus 2x5 (pp) | +0.0052 | +0.0005 |  |
| Sybil SYD R=7: 1x10 minus 2x5 (pp) | +0.0038 | -0.0032 |  |
| Co-location (E): stake on ip points shared by >=2 validators (%) | 88.6 | 91.3 | +2.8 |
