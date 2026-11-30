# SIMD-0675 run exposure on real mainnet stake: P3 results (epoch 1101, DB-IP Lite snapshot)

Question: how much does the geo-aware schedule (SIMD-0675) increase runs of consecutive 4-slot leader windows for operators, hosting providers and builder families, against the random (stake-weighted base) schedule, as a function of RUN_LENGTH R and STAKE_FLOOR?

**Geolocation source.** Every number in this file comes from the committed **DB-IP Lite (City + ASN, CC BY 4.0)** snapshot. An earlier run of the same pipeline used a second IP database (IPDB2, used for an internal sensitivity check); its per-validator values are not published, only aggregates appear in the section "Sensitivity to the geolocation source (IPDB2 vs DB-IP)". The setup is the pre-registered one, unchanged: same seeds, floors, R values, k values, rules and thresholds. Nothing was tuned; where a verdict moved, it is reported as a flip.

Everything below is reproduced by `results/run_all.sh` (about 25 s of sweeps on 8 cores, see `walltimes.csv`). Code: this repository (snapshot `epoch-1101`, 654 validators, 139 distinct ip points, 108,000 windows). Environment, binary hash, snapshot sha256: `env.txt`. Runs are synthetic epochs over the real stake (`base_s` drawn from the snapshot stake, seed `s`, identical for every R and floor, so R and base are paired by seed); `--include-real` rows are the actual epoch-1101 schedule reordered once and agree in direction with the synthetic means (Figment alias runs>=3, floor 1/10: 31 -> 106 at R=3, synthetic 21.8 -> 99.2; one schedule, no CI).

Terms: `runs>=k` = maximal runs of at least k consecutive windows led by one entity, per epoch. `A3 = mean(R=3 runs>=3) / mean(base runs>=3)`. CIs: 20 seeds, t-based 95% CI on means; amplification and extra runs are paired by seed with a 95% percentile bootstrap (B=2000). Ratios are shown only when the base mean is >= 1, otherwise extra runs per epoch.

## Limitations of the DB-IP snapshot (read first)

- **4 vote accounts (2.02% of stake) have no hosting ASN under DB-IP**: Solflare plus 3 `wd:FhTtxoWPze` accounts. They have a location but are in no hosting group, so hosting-grouped numbers undercount whatever ASN they truly sit in (the AS198727 gap, a known limitation).
- **No location overrides were applied.** Kraken 2, HimWQUK6 and JitoSOL Prime (about 3.9% of stake together) are placed by DB-IP at different locations than by IPDB2/stakewiz. Which one is right was not checked; these three are in the data as DB-IP places them.
- DB-IP Lite is a free database with city-level accuracy at best; IPDB2 and DB-IP disagree on a good part of the 139 vs 152 distinct points, and the headline effects move a lot between them (see Sensitivity). Treat the absolute figures as conditional on the geolocation source.

## Headlines

**C4 calibration: FAIL (pre-registered), by a wider margin than under IPDB2.** Run: `results/run_all.sh` step `c4` (ip, ADV 5% at -33.87,151.21, `--drop-within-km 5000`, floor 1/10, R base,1,2,3, 200 seeds). Rows: `csv/c4_table.csv`. R=1 passes (max gap 0.3 pp). R=2 fails: bucket 1 75.7% vs SIMD 55.2% (+20.5 pp), bucket 2 23.7% vs 44.0% (-20.3 pp). R=3 fails: bucket 1 72.2% vs 53.5% (+18.7 pp), bucket 3 7.0% vs 22.3% (-15.3 pp); bucket 2 passes (20.8 vs 24.0, -3.3 pp). Full table and driver analysis in section C4. The implementation is not at fault as far as we can tell (bit-exact vs Agave sampler and Firedancer vector); the SIMD table is not reproducible on the real 1101 stake geography, but is reproduced within 2.4 pp once the Asia-Pacific stake near Sydney is removed (post hoc, labelled as such, 9,000 km drop; the max gap was 1.7 pp under IPDB2).

**H1. At R=3 (spec text), real groups below 10% stake still get large amplification of runs>=3 (GO on the pre-registered rule), but about 3.5x smaller for Figment than under IPDB2.** Run: `run_all.sh` step `main_ip` (ip, floor 1/10, 20 seeds, groupings operator and hosting). Row: `csv/main_entities.csv` `ip,1/10,operator,alias:Figment,...,R=3,k=3`: Figment (2 vote accounts, 5.96% stake) 21.8 [19.6,24.0] -> 99.2 [94.4,103.9] runs>=3 per epoch, **A3 = 4.5x [4.1,5.1]**, **+77 [72,82] extra runs per epoch** (about 3.0 per hour: epoch 1099 lasted 25.6 h, 92,326 s for 432,000 slots = 0.2137 s/slot, from getBlockTime of slot 474,768,000 = 1795829273 and slot 475,200,000 = 1795921599). Hosting row `ip,1/10,hosting,AS395201,R=3,k=3`: AS395201 (DB-IP org "Allnodes Inc", 8.45%) 57.5 -> 285.2 [277.5,292.9], A3 5.0x [4.7,5.2], +228 [221,235]. Single-account check without any grouping: Figment vote `CcaHc2L4` (3.76%) 5.9 -> 71.4, A3 12x [10.6,14.1], +65 [61,70] (`validator` grouping). Groups meeting the GO test at R=3, runs>=3: **1 operator** (Figment; Helius 3.97%: 6.7 -> 53.5, +47 [44,50] is below the 50-run threshold, so the operator GO rests on Figment alone, as it effectively did before) and 4 hosting ASNs (AS7979 +247, AS395201 +228, AS16276 +136, AS16125 +75; DB-IP ASN Lite orgs: "Servers.com, Inc.", "Allnodes Inc", "OVH SAS", "UAB Cherry Servers"). Sensitivity: **this headline still does not survive location snapping** (metro mode: weak, see Sensitivity).

**H2. R=3 vs R=7: the "very marginal (~1 pp)" claim holds for runs>=3 and, in absolute terms, for the longer runs too; in relative terms it fails for runs>=5.** Rows: `csv/r3_vs_r7_aggregate_operators_lt10.csv` (ip), `csv/r3_vs_r7_top.csv`. Summed over all 602 real operator entities below 10% stake, ip, floor 1/10: runs>=3 368 -> 667 per epoch (+299 [285,313], i.e. P(a window starts a >=3 run) 0.34% -> 0.62%, **+0.28 pp**); runs>=5 1.65 -> 14.4 (**+12.8 [11.0,14.5], x8.7**, +0.012 pp); runs>=7 0 -> 0.25 (+0.25 [0.05,0.45], +0.0002 pp). Figment alone: P(start of >=3 run) 0.092% -> 0.146% (+0.05 pp), runs>=5 0.95 -> 5.85, runs>=7 0 -> 0.15. Under IPDB2 the same aggregate was +375 / +54.6 (x26) / +3.9; under DB-IP the R=7 benefit for small groups is much smaller, and the "false for runs>=7" conclusion of the first version does not hold on this data: at most 0.25 such runs per epoch exist in aggregate.

**Pre-registered verdict (rule copied unchanged, evaluated on `ip`, floor 1/10, 20 seeds; operator and hosting separately; families > 10% outside the rule). "flip" = differs from the IPDB2 run:**

| R | runs>=k | operator (<10%) | hosting (<10%) |
|---|---|---|---|
| 3 | >=3 | **GO** (Figment +77; Helius +47 does not qualify) | **GO** (4 ASNs, AS7979 +247, AS395201 +228) |
| 3 | >=5 | NO-GO (best Figment +0.9) | NO-GO (best AS395201 +7.8); **flip** (was weak) |
| 7 | >=3 | **GO** (3 operators: Figment +136, Helius +90, Binance staking +51) | **GO** (8 ASNs, AS395201 +423) |
| 7 | >=5 | NO-GO (best Figment +5.8); **flip** (was weak) | weak (best AS7979 +42.4 < 50, AS395201 +35.3); **flip** (was GO: AS16125 +84.4, AS395201 +75) |
| 7 | >=7 | NO-GO (best Figment +0.15) | NO-GO (best AS7979 +4.5); **flip** (was weak) |

Overall: **GO** in the literal sense of the rule (R=3, runs>=3, both groupings), unchanged under DB-IP, **conditional on the location data**: with locations snapped to the 39-metro list the same rule gives weak, and the C4 calibration against the SIMD table failed. Verdict flips vs IPDB2: 4 of the 10 rule cells above flip (all toward weaker), 30 of the 243 `rule_eval.csv` cells flip overall (GO->weak 12, weak->NO-GO 12, NO-GO->weak 4, GO->NO-GO 1, weak->GO 1). The pre-registered R=7, runs>=5 hosting GO of the first version did not survive the change of geolocation source. Read the GO as "a real, sizeable effect exists on IP-geolocated locations", not as a calibrated number. Wording: an honest operator running validators in one city gaining runs is the design working as intended, not an attack. These are exposure counts (how many multi-window runs a group holds), not MEV revenue.

## Integration

| Item | Value |
|---|---|
| Code | this repository, single commit; DB-IP Lite snapshot |
| Previous results | IPDB2 run: not published; no IPDB2-derived per-validator file is committed (the aggregate table in the Sensitivity section is the record) |
| Binary | release build, `--locked`; hash in `env.txt` |
| Snapshots | `epoch-1101/{ip,metro,jitter50}.json`, sha256 in `env.txt` |

Raw per-seed files (about 400 MB) are not committed. `run_all.sh` writes them to `$P3_RAW` (default `results/raw`, git-ignored; set `P3_RAW` to a roomy disk) and regenerates them.

Rule conventions: amplification A = mean(R) / mean(base); when the base mean over seeds is 0 the rule treats A as infinite (amp=inf) and only the extra-runs criterion is informative. **Scope of this convention:** in the headline configuration (ip, floor 1/10, the verdict table above) no verdict depends on amp=inf under DB-IP (under IPDB2, in the R in {3,7} verdict table exactly one did: hosting R=7, runs>=5, AS16125; IPDB2 had 2 `ip`/1/10 GO amp=inf rows over the whole file: hosting R=5 k=5 and R=7 k=5). Across the full `csv/rule_eval.csv` (243 cells) **12 GO rows have amp=inf under DB-IP (17 under IPDB2)**; all are at runs>=5 or >=7 where the base mean is 0, and, for DB-IP only, none is an `ip`, floor 1/10 cell (they are at floor 1/20, metro/jitter50 or `validator` grouping).

## C4 calibration

Setup: ip snapshot, injection `ADV:5:-33.87,151.21`, floor 1/10, 200 seeds (>= 50 required), `--hist ADV` (pooled over seeds, % of ADV's maximal runs), tolerance 6 pp per bucket.

**AU+NZ validators and D.** `c4_au_nz.txt` lists validators by distance to Sydney: **there are 0 validators with country AU or NZ in the snapshot** (the nearest validator is in Singapore, 6298 km; DB-IP locates no staked validator in Oceania in epoch 1101, same as IPDB2). So the drop is a no-op: any D below 6298 km removes exactly the AU+NZ set, which is empty. Used D = 5000 km; the sweep reports 655 validators (654 + 1 injected), 0 dropped. Stake of AU+NZ: 0%.

| R | bucket (run length) | ours % | SIMD % | diff pp | within 6 pp |
|---|---|---|---|---|---|
| base/1 | 1 / 2 / 3 / 4 | 95.01 / 4.74 / 0.24 / 0.01 | 94.7 / 5.0 / 0.3 / 0.0 | +0.3 / -0.3 / -0.1 / +0.0 | PASS (all) |
| 2 | 1 | 75.70 | 55.2 | +20.5 | **FAIL** |
| 2 | 2 | 23.66 | 44.0 | -20.3 | **FAIL** |
| 2 | 3 / 4 / 5 | 0.48 / 0.15 / 0.004 | 0.4 / 0.3 / 0.0 | +0.1 / -0.1 / 0.0 | PASS |
| 3 | 1 | 72.17 | 53.5 | +18.7 | **FAIL** |
| 3 | 2 | 20.75 | 24.0 | -3.3 | PASS |
| 3 | 3 | 6.96 | 22.3 | -15.3 | **FAIL** |
| 3 | 4 / 5 | 0.09 / 0.03 | 0.1 / 0.0 | 0.0 / 0.0 | PASS |

Pooled n = 1.03M (R=1), 0.86M (R=2), 0.80M (R=3) runs; pooled over 200 iid seeds, the sampling error of a bucket share is far below the 6 pp tolerance (not computed formally).

**Driver of the gap (hypothesis with a dose-response test, not proof).** ADV's radius is the distance at which the stake within it (ADV included) reaches the floor: ADV 5% of the total plus 5.26% of real stake from neighbours. On epoch 1101 under DB-IP that stake sits in Singapore (3.56%, 6298 km), Hong Kong (0.71%, 7370 km) and Osaka/Tokyo (4.8%, about 7800 km): **ADV's radius is about 7,800 km and ends at Tokyo** (`adv_radius.txt`: stake-by-distance from Sydney, from `adv_radius.py`; its `?` row aggregates all validators outside the 39-metro list, not one point, and its cumulative column skips it). ADV is therefore "near" a large pool of Asia-Pacific validators, which dilute its runs (more R=1 and fewer full R=3 runs). The radius is practically the same under both sources (re-computed independently from the two snapshots, script not included: 7,805 km IPDB2, 7,798 km DB-IP), so the radius alone does **not** explain why the failure is wider under DB-IP. Nor does the stake near the radius: the comparison of real stake within a fixed 7,800 km is a cutoff artefact (6.4% vs 4.5%: the IPDB2 radius point sits at 7,805 km, just outside the cutoff). At each source's own radius the cumulative real stake is 5.42% (IPDB2) vs 5.55% (DB-IP), and within 8,400 km both are 9.79% (same recomputation). So the stake-near-ADV numbers do not explain why the C4 gap is wider under DB-IP: **the widening is unexplained**. The SIMD authors' stake set is unpublished; their R=2/R=3 buckets are what one gets if ADV's neighbours are far away. Post hoc tests (NOT the pre-registered C4, `csv/c4_table.csv` rows `C4b`, `csv/c4_sensitivity.csv`):

- also drop all validators within 9000 km of Sydney (removes SG/HK/JP/KR; the nearest remaining stake is more than 9000 km away, so ADV's radius grows): R=2 56.6/42.7/0.4 (+1.4/-1.3 pp), R=3 55.8/24.1/19.9 (+2.3/+0.1/-2.4): all buckets pass; within 11000 km: identical rows (no stake between 9000 and 11000 km), all pass.
- ADV stake dose-response (no drop of Asia): R=3 bucket 3: stake 3% -> 3.1%; 5% -> 7.0%; 8% -> 13.3%; 10% -> 17.4%; floor 1/20 -> 79.5%; floor 3/20 -> 5.4%. Monotone in stake here (under IPDB2 it was not: 6.9/13.4/41.7/19.5). The run-length mix is extremely sensitive to the ratio of ADV's stake to the floor and to who is within its radius, so the SIMD table is a statement about its stake set as much as about the algorithm.
- An earlier, unpublished Python prototype saw the pattern 59.7/23.8/16.4 at R=3 ("nearest stake ~LA"); that is closer to the 9000 km row above than to the pre-registered one.

Consequence: absolute adversary numbers at Sydney below are for the real 1101 geography and are not comparable one-to-one with the SIMD table or the prototype Sydney numbers (see Prototype comparison).

## Main grid: pre-registered rule, sensitivity

`csv/rule_eval.csv` (every mode x floor x R x k x grouping) and `csv/rule_sensitivity.csv`. Verdict columns order: ip 1/20, ip 1/10, ip 3/20, metro 1/20, 1/10, 3/20, jitter50 1/20, 1/10, 3/20.

| Rule cell | ip (1/20, 1/10, 3/20) | metro (1/20, 1/10, 3/20) | jitter50 (1/20, 1/10, 3/20) | flips |
|---|---|---|---|---|
| operator R=3 >=3 | GO, GO, GO | GO, weak, weak | GO, GO, GO | yes (metro) |
| hosting R=3 >=3 | GO, GO, GO | GO, weak, weak | GO, GO, GO | yes (metro) |
| operator R=7 >=3 | GO x3 | GO x3 | GO x3 | stable |
| hosting R=7 >=3 | GO x3 | GO x3 | GO x3 | stable |
| operator R=7 >=5 | GO, NO-GO, NO-GO | weak, NO-GO, NO-GO | GO, weak, weak | yes |
| hosting R=7 >=5 | GO, weak, weak | GO, NO-GO, NO-GO | GO, GO, weak | yes |
| operator R=3 >=5 | NO-GO x3 | NO-GO x3 | weak, NO-GO, NO-GO | mostly |

Mechanism (measured, `location_mass.txt`): in metro mode one point holds 35.0% of stake (162 validators) and another 19.2% (119): every validator there has radius 0 and the bins fill from the whole hub, so no operator keeps runs (Figment alias runs>=3 at R=3, floor 1/10: ip 99, metro 60, jitter50 260). In ip mode the heaviest point holds 12.4% (35 validators). So the headline depends on how finely the data centre location is known: a hub-level snap removes most of the effect, ip and jitter50 (+-50 km) keep it, though under DB-IP ip mode itself keeps much less than under IPDB2 (99 vs 298; DB-IP has fewer distinct ip points, 139 vs 152, and more stake on the heavy ones: top-3 points 12.4/9.7/6.8% vs 12.5/7.5/5.4%; cause of the size of the drop not isolated). Floors move magnitudes strongly (Figment alias R=3 runs>=3: floor 1/20 508, 1/10 99, 3/20 111 in ip) but not the R=3, runs>=3 verdict on ip/jitter50.

Operator rows are only as good as the grouping: Figment is merged by an `alias` row with sources (two vote accounts, Limburg and Frankfurt am Main, AS16276/AS396356), documented in `docs/data.md` section 3; the single vote account Figment (3.76%) alone gives GO, so the operator headline does not hinge on the merge. Hosting groups are ASNs, not economic actors: the qualifying hosts (AS7979, AS395201, AS16276, AS16125) hold many unrelated operators; their runs are a **correlated-infrastructure exposure** (one provider incident or one hosting-level coordinator), not one decision-maker. AS organisation names, where given, are the DB-IP IP to ASN Lite org field (`groups.json` `asn_org`; AS7979 "Servers.com, Inc.", AS395201 "Allnodes Inc", AS16276 "OVH SAS", AS16125 "UAB Cherry Servers"); no other source is used. Hosting groups are ASNs, so a provider spread over several ASNs (DB-IP org "UAB Cherry Servers" is on at least AS16125, AS214159, AS59642) is split by the grouping.

Families above 10% (outside the rule), ip, floor 1/10, runs per epoch base -> R=3 -> R=7 (`csv/main_entities.csv`): BAM (40.0%) runs>=5 670 -> 1160 -> 1725, runs>=7 105 -> 245 -> 707; Harmonic (33.1%) runs>=5 285 -> 450 -> 639; Jito (19.7%) runs>=5 27 -> 71 -> 163; hosting AS20326 (26.4%) runs>=5 101 -> 337 -> 741. Their A3 for runs>=3 is only 1.2-1.9x since random schedules already give such stake large runs.

## Adversary grid

`csv/adv_grid.csv` (every metro in `tools/metros.csv` x stake 1/3/5% x R 3,7; the four named cities Sydney, Sao Paulo, Johannesburg, Mumbai are already rows of `metros.csv`, so the 39 metros cover them), rendered in `tables.md` (runs>=3, >=5, >=7, max run, with CIs; ip, floor 1/10, 20 seeds, base 13.45 runs>=3 at 5%, 3.15 at 3%, 0.2 at 1%). Highlights at 5% stake:

| Metro | runs>=3 R=3 (A3) | runs>=3 R=7 | runs>=5 R=7 | runs>=7 R=7 | max run R=7 (mean/max) |
|---|---|---|---|---|---|
| Mumbai | 212.2 [204,220] (15.8x) | 331.4 | 24.4 | 1.3 | 6.75 / 8 |
| Sydney | 286.2 [277,295] (21.3x) | 414.1 | 51.5 | 5.45 | 7.0 / 7 |
| Frankfurt | 165.1 [158,172] (12.3x) | 283.3 | 22.9 | 1.35 | 6.7 / 8 |
| Ashburn | 67.6 [64,71] (5.0x) | 190.4 | 8.5 | 0.05 | 5.8 / 7 |

Over the 39 metros at 5%, R=3, runs>=3: min 54.3 (Prague), max 726.0 (Sao Paulo; Buenos Aires 724). Mumbai, the maximum under IPDB2 (740), falls to 212 under DB-IP (cause not investigated). Dense locations do get less (Ashburn 9% of Sao Paulo at R=3), but still 5-21x random for the four named cities at R=3 and runs of 5-7 only appear at R=7 (R=3 caps runs at ~6 by chaining two bins). A 1% adversary: 0.7-7.9 runs>=3 at R=3 (A3 not reported, base 0.2), 1.3-14 at R=7. The SIMD statement "dense location much less of a threat" holds for runs>=7, not for runs>=3 (Frankfurt keeps 58% of Sydney's at R=3).

## Sybil test

`csv/sybil.csv`, 50 seeds, ip, floor 1/10; P(3 consecutive windows) = fraction of windows `w` with `w,w+1,w+2` all led by the entity, counted over the emitted schedule (`--schedule-out`):

| City | R | 1 x 10% | 2 x 5% (same entity, same point) | difference |
|---|---|---|---|---|
| Frankfurt | 3 | 0.633% [0.626,0.639] | 0.626% [0.619,0.634] | -0.006 pp (CIs overlap) |
| Frankfurt | 7 | 1.457% [1.441,1.472] | 1.456% [1.439,1.473] | -0.001 pp |
| Sydney | 3 | 1.198% [1.187,1.209] | 1.196% [1.186,1.206] | -0.003 pp |
| Sydney | 7 | 2.519% [2.496,2.542] | 2.522% [2.503,2.541] | +0.003 pp |

Qualitative claim confirmed: splitting 10% into two co-located 5% accounts changes nothing measurable (runs>=3 per epoch, operator grouping, Frankfurt R=3: 622.2 vs 618.9; runs>=5 14.0 vs 12.6; R=7 967 vs 959). By construction: co-located sybils are in each other's radius, so each has the same radius as the merged entity. **The absolute figure of the claim (7.146%) is not reproduced** (note: we have no way to see the claim's computation, only its text; the 7.146 vs 7.147 pair is consistent with our finding that co-located sybils change nothing, but 7.146% itself is unverified here) (ours 0.63% at R=3 for 10% in Frankfurt, 1.46% at R=7; random would be 0.1%); the claim's probability definition is unknown here. The absolute level moves with the geolocation source (Frankfurt R=7: 2.42% under IPDB2, 1.46% under DB-IP), the null difference between 1x10 and 2x5 does not. Splitting across different locations was not asked and not tested.

## Prototype comparison

Full table with differences: `tables.md` (section Prototype comparison), `csv/prototype_compare.csv`. Under DB-IP the agreement with the prototype (IPDB2 locations) is much worse than under IPDB2. Differences above 25% (H = hypothesis, not tested):

- **Adversary at R=3, runs>=3: Sydney 286 vs 735 (-61%), Frankfurt 165 vs 386 (-57%); R=7 runs>=5: Sydney 51 vs 236 (-78%), Frankfurt 23 vs 95 (-76%); runs>=7: -90% both.** Partly explained (E) by the Asia-Pacific stake near Sydney (C4); with it removed (post hoc, 9000 km) Sydney is 657 / 673 / 185 / 43 for R=3 runs>=3 / R=7 runs>=3 / R=7 runs>=5 / R=7 runs>=7 = -11% / -11% / -22% / -25% vs the prototype. The Frankfurt gap is H: a different hub weight at Frankfurt under DB-IP (the injection sits on the exact `tools/metros.csv` Frankfurt point), and 8 vs 20 seeds in the prototype.
- **Single vote accounts are not compared**: the prototype ran on IPDB2 locations, whose per-validator values are not published. The prototype ran 5 bases x 4 seeds with three location modes and a 639-leader set; ours uses the v2 admitted set (654 validators, SIMD-0357) and DB-IP. Random baselines agree (within 9%).
- **AS16276 (DB-IP org OVH SAS) R=3: 158 vs 326 (-52%); Kraken extra runs R=3: 15 vs 39 (-62%), R=7: 33 vs 66 (-50%)** (H, same; Kraken 2 is one of the 3 accounts DB-IP places differently, see Limitations). AS7979 (DB-IP org Servers.com, Inc.) R=3: 261 vs 210 (+24%, within the 25% line).
- **Amazon: 22 vs 178**: not comparable (prototype 4.6% = AS14618 + AS16509 merged by org; the snapshot groups by ASN, AS14618 alone is 2.93%).
- Ashburn adversary runs>=3 (-13%, -8%) agree; runs>=5 R=7 8.5 vs 5.9 (+44%, small counts). Families BAM/Jito runs>=5 agree within 21%; Harmonic R=7 -34%.

## Limits

20 seeds for the main and adversary grids (CI widths shown; bootstrap CIs for ratios with small bases are wide), one epoch of stake and locations (1101), locations are IP geolocation from one free database (proxy for SIMD-0674 self-reported locations; the IPDB2 vs DB-IP comparison shows the source matters), unstaked or not-admitted vote accounts excluded, stake is from `getVoteAccounts` in epoch 1100 (exact up to post-snapshot rewards, see `docs/data.md`). The DB-IP-specific limitations (4 accounts without ASN, no location overrides, about 3.9% of stake placed differently from IPDB2/stakewiz) are listed at the top. `--drop-within-km` is a no-op in C4 (no Oceania stake). No MEV revenue is estimated.

## Sensitivity to the geolocation source (IPDB2 vs DB-IP)

IPDB2 = a second IP database, first run (snapshot of 152 distinct ip points; its raw values are not published); DB-IP = this run (139 points). Same seeds, floors, R, k, rules, thresholds; the only input that changed is the geolocation snapshot (and, through it, the hosting ASN of 4 accounts). Table generated once by `sensitivity_table.py` from the IPDB2 baseline CSVs (not published) and `csv/` (`sensitivity_table.md`; the script exits cleanly with a message when the baseline is absent). Floor 1/10, 20 seeds unless noted; H1 at R=3, runs>=3; delta = DB-IP minus IPDB2.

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

Reading:

- **C4 fails under both sources and fails more under DB-IP** (R=2 +20.5 pp vs +11.5; R=3 bucket 3 -15.3 vs -8.9). The post hoc 9,000 km check passes under both (max gap 2.4 vs 1.7 pp). The R=1 rows are identical (no run structure at R=1).
- **H1 survives in sign and verdict, not in size.** Figment A3 drops 13.7x -> 4.5x (CI [4.1,5.1] vs [12.5,15.1], disjoint), AS395201 7.9x -> 5.0x. The GO/weak verdict per location mode is identical (ip GO, metro weak, jitter50 GO) but the number of qualifying operators falls (ip 2 -> 1, jitter50 3 -> 2), because one operator falls under the +50 threshold. Under DB-IP the hosting leader is AS7979 (DB-IP org Servers.com, Inc.), not Allnodes.
- **H2 shrinks.** Aggregate runs>=5: R3 -> R7 +54.6 -> +12.8 per epoch; runs>=7: +3.9 -> +0.25. The "~1 pp" claim for run starts holds under both sources (+0.35 vs +0.28 pp for runs>=3).
- **Adversary numbers are reshuffled, not uniformly smaller**: at 5%, R=3, runs>=3, 23 of 39 metros go down and 16 go up, from -82% (DXB) to +91% (CHI). Named cities: Mumbai 740 -> 212 (-71%), Frankfurt -47%, Ashburn -17%; the ordering of cities changes (the max metro is now Sao Paulo, 726). The min is now Prague (54) instead of Ashburn (81).
- **Sybil null result is robust** (1x10 vs 2x5 differ by <0.01 pp under both), but the absolute P(3 consecutive) at Frankfurt R=7 falls 2.42% -> 1.46%; the 2.4-2.8% range over cities becomes 1.5-2.5%.
- **Metro mode**: the top point holds 35.0% of stake (DB-IP, 65 distinct points) vs 35.1% (64 points); Figment R=3 runs>=3 in metro mode is 60 vs 61, i.e. insensitive to the source, which is expected once everything is snapped to hubs. The difference between modes shrinks: ip 99 / metro 60 / jitter50 260 under DB-IP vs 298 / 61 / 319 under IPDB2.
- **Verdict flips in the rule table**: 4 of the 10 pre-registered cells (all toward weaker) and 30 of 243 `rule_eval.csv` cells flip: 25 toward weaker (GO->weak 12, weak->NO-GO 12, GO->NO-GO 1) and 5 toward stronger (NO-GO->weak 4, weak->GO 1). The GO at R=7, runs>=5 (hosting) of the first version does not survive.
- **Co-location (E, measured; `sensitivity_table.py`, last row of the table).** Stake sitting on ip points shared by >=2 validators: 88.6% (IPDB2) -> 91.3% (DB-IP, 91.35 unrounded); shared points are 78 in both, the points that vanished (74 -> 61 single-validator points) were singletons. Under DB-IP, Figment's points hold 4.77% / 11 validators (CcaHc2L4) and 9.74% / 42 (26pV97Ce); per-point values under IPDB2 are not published. **(H, not tested)** this extra co-location (more validators on exactly one coordinate, hence radius 0 and bins drawn from the same hub) drives the size of the drop in H1 and the reshuffle of the adversary numbers (the metros that drop; 16 of 39 go up, so it is not a uniform effect); a counterfactual that moves only these points was not run, so causation is not established.
- **Which is closer to truth is not established here.** The two sources disagree on a large share of points; neither was checked against operator-declared locations. The honest summary is that the size of the effect is not stable across free geolocation sources, while its existence at R=3, runs>=3 and its absence under hub-level snapping are.

## Files

`run_all.sh`, `analyze.py`, `render_tables.py`, `location_mass.py`, `au_nz.py`, `adv_radius.py`, `sensitivity_table.py` (the exact steps); `env.txt`, `walltimes.csv`, `c4_au_nz.txt`, `adv_radius.txt`, `location_mass.txt`, `analysis_log.txt` (every printed number); `csv/` (c4_table, c4_sensitivity, c4_hist*, rule_eval, rule_sensitivity, main_entities, r3_vs_r7_*, adv_grid, adv_summary, sybil, prototype_compare, `main_*_global.csv`); `tables.md`; `sensitivity_table.md` (the IPDB2 baseline is not published; without it the script exits cleanly and the committed table is the record).

