# geo-schedule-lab

An independent implementation of **SIMD-0675** (the geo-aware leader schedule) in Rust,
plus a measurement harness: how many runs of consecutive leader windows does the
reorder hand to one operator, hosting provider or builder family, as a function of
`RUN_LENGTH` and `STAKE_FLOOR`, on **epoch-1101 mainnet stake**?

The reorder is a pure function: base schedule + stakes + one location per validator in,
reordered schedule out. Every number in `results/` is a file you can regenerate.

```
crates/geo-core   the algorithm: ChaCha20 reorder PRNG, radii, bins, base sampler
crates/geosched   CLI: `reorder` (one snapshot) and `sweep` (many synthetic epochs)
tools/            raw RPC dump -> snapshot; C1 conformance check against Agave
snapshots/        epoch-1101 snapshots (ip, metro, jitter50 location modes) + groups
results/          run_all.sh, analysis scripts, csv/, RESULTS.md (the full write-up)
docs/             data.md (snapshot report), sweep.md (CLI + C1), data_notes.md
```

## Correctness

- ChaCha20 reorder PRNG pinned against `rand_chacha` / `rand 0.7` (keystream, uniform
  u64 rejection sampling, Fisher-Yates), with hard-coded known answers.
- Location validity and radii pinned to the SIMD-0674 published vectors.
- Reorder checked against a second literal transcription of the spec (160 cases) and
  against the Firedancer `test_leaders_geo.c::test_golden()` hash, **reproduced bit for
  bit at RUN_LENGTH 7** (the SIMD text says 3; Firedancer's code uses 7, pending the SIMD and not activated:
  this repo defaults to 3 and takes `--run-length 7`).
- Base-schedule sampler differential-tested against Agave 4.4.2 (`tools/c1-diff`, bit-exact
  on 880 reference comparisons). On live mainnet data it is exact only up to post-snapshot
  reward crediting, see `docs/sweep.md` (C1b).

## Headline results (epoch 1101, 654 validators, 108,000 windows)

Full tables, confidence intervals and caveats: [results/RESULTS.md](results/RESULTS.md).
Synthetic epochs over the real stake, 20 seeds, STAKE_FLOOR 1/10 unless noted.

- **The SIMD calibration table (C4) is not reproduced** on the real 1101 geography: an
  adversary with 5% stake in Sydney gets run-length buckets (R=3) of 72.2 / 20.8 / 7.0%
  against 53.5 / 24.0 / 22.3% in the SIMD table (bucket 1: +18.7 pp, bucket 3: -15.3 pp).
  The gap closes to within 2.4 pp once the Asia-Pacific stake near Sydney is removed
  (post hoc, labelled as such). There is no validator in Oceania in the snapshot.
- **At R=3 groups below 10% stake still gain many runs of >=3 windows.** Figment (2 vote
  accounts, 5.96% stake): 21.8 -> 99.2 runs>=3 per epoch, amplification 4.5x, +77 runs per
  epoch (about 3 per hour). Hosting AS395201 (8.45%): 57.5 -> 285.2, 5.0x, +228. This is a
  GO on the pre-registered rule for R=3, runs>=3, but it does **not** survive snapping
  locations to a 39-metro list (weak): read it as "a real effect exists on
  IP-geolocated locations", not as a calibrated number.
- **R=3 vs R=7:** the "very marginal (~1 pp)" claim holds for runs>=3 (all 602 operator
  entities below 10%: 368 -> 667 runs per epoch, +0.28 pp) and in absolute terms for longer
  runs; in relative terms it fails for runs>=5 (1.65 -> 14.4, x8.7).
- **Splitting 10% into two co-located 5% accounts changes nothing measurable.**
- **The location source matters a lot.** Against a second IP database, 4 of the 10
  headline rule cells flip (all toward weaker under DB-IP) and 30 of 243 `rule_eval.csv`
  cells flip. Aggregates only: `results/sensitivity_table.md`.

Direct `geosched reorder` measurement on the epoch-1101 `ip` snapshot: share of adjacent
window pairs whose leaders are within `max(r(a), r(b))` of each other.

| RUN_LENGTH | all pairs | within a run | across a run boundary |
| --- | --- | --- | --- |
| 1 (= base) | 17.4% | - | 17.4% |
| 3 | 66.5% | 95.9% (69,062 / 71,999) | 7.6% (2,740 / 36,000) |
| 7 | 80.0% | 92.1% (85,215 / 92,567) | 7.5% (1,159 / 15,432) |

## Limitations

- **One epoch** of stake and locations (1101); stake comes from `getVoteAccounts` read in
  epoch 1100, i.e. exact up to post-snapshot reward crediting.
- **Locations are IP geolocation** from a free city-level database (DB-IP Lite), a proxy
  for the self-reported locations of SIMD-0674. Hosting ASN is missing for 4 vote accounts
  (2.02% of stake); no location overrides were applied.
- **Run exposure, not revenue.** The numbers count multi-window runs; no MEV or fee
  revenue is estimated. An operator in one city gaining runs is the design working as
  intended; per-operator numbers are exposure counts, not an attribution claim.
- 20 seeds for the main grids; bootstrap CIs on ratios with small bases are wide.

## Reproduce

Needs Rust (stable) and Python 3 (stdlib only). Raw per-seed outputs (~400 MB) go to
`$P3_RAW` (default `results/raw`, git-ignored); scratch goes to `$TMPDIR`.

```sh
git clone <this repository> geo-schedule-lab && cd geo-schedule-lab

cargo test --workspace                          # Rust tests
python3 -I -m unittest discover -s tools/tests  # Python tests

# every number of results/RESULTS.md (about 25 s of sweeps on 8 cores)
results/run_all.sh                              # rewrites results/csv/*

# one reorder on the committed snapshot
cargo run --release -p geosched -- reorder \
  --snapshot snapshots/epoch-1101/ip.json --run-length 3 --format md
cargo run --release -p geosched -- reorder \
  --snapshot snapshots/epoch-1101/ip.json --run-length 7 --out out.json
```

`results/run_all.sh` also rewrites `results/env.txt` (toolchain, binary and snapshot
hashes) and `results/walltimes.csv`. The aggregate sensitivity table is regenerated only
if the unpublished baseline is supplied via `IPDB2_BASELINE`; otherwise
`results/sensitivity_table.py` prints a message and the committed table is kept.

Rebuilding the snapshot needs the raw dump, which is not in the repository (it holds
gossip IP addresses and third-party records; `snapshots/epoch-1101/MANIFEST.sha256` pins
it). Collect it during epoch 1100 (this also downloads the DB-IP files into `./raw/dbip/`):

```sh
python3 -I tools/collect.py --out ./raw
python3 -I tools/build_snapshot.py --raw ./raw/epoch-1101 --out snapshots/epoch-1101
python3 -I tools/make_report.py --snap snapshots/epoch-1101 --notes docs/data_notes.md --out docs/data.md
```

For the same raw dump the rebuild is byte-identical.

## Data sources and licenses

- **Code:** Apache-2.0 (see `LICENSE`).
- **Locations, city, country, ASN, AS organisation:** *IP Geolocation by DB-IP*
  (https://db-ip.com), IP to City Lite and IP to ASN Lite, 2026-11 editions,
  **CC BY 4.0** (https://creativecommons.org/licenses/by/4.0/). File hashes in `NOTICE`.
- **Cross-checks:** a second IP database (IPDB2) and the stakewiz API were used only to
  count agreements and disagreements; none of their values is published. The IPDB2
  comparison is shipped as an aggregate table only (see `NOTICE`).
- **Stakes, vote accounts, leader schedules, validator-info:** public Solana chain data
  through the public JSON-RPC API. Builder-family corroboration uses the public BAM, Kobe
  and Harmonic explorers.
- No IP address is committed: snapshots hold ECEF coordinates (SIMD-0674) and public stake.

## Snapshot format

```json
{
  "schema": 2, "epoch": 1101, "location_mode": "ip",
  "validators": [
    {"key": "<vote account>", "identity": "<node identity>", "stake": 1234567890,
     "location": [4100000, 500000, 4900000],
     "groups": {"operator": null, "hosting": "AS16276", "family": "Jito", "country": "DE", "metro": "FRA"}}
  ],
  "base": [0, 5, 5, 12],
  "meta": {}
}
```

`location` is WGS84 ECEF at height 0 in meters; `base[i]` indexes `validators`; a null
group value makes the validator its own entity. Schema 1 files (`key` = identity, one
`group` string) are still read by `geosched`. Details: [docs/data.md](docs/data.md) and
[docs/sweep.md](docs/sweep.md).

## Author

Seb (@Nothelsel), Solana researcher at [Circular](https://circular.fi)
