# `geosched sweep` and the C1 conformance check

`geosched sweep` measures how often an entity holds consecutive leader windows
under the SIMD-0675 reorder, against the stake-weighted base schedule
(the random baseline), over many synthetic epochs.

## Command

```
geosched sweep --snapshot FILE --out summary.csv
  [--run-length base,1,3,5,7] [--stake-floor 1/20,1/10,3/20]
  [--seeds N] [--seed-start 1000000] [--include-real] [--windows W]
  [--group-by validator,identity,operator,hosting,family,country]
  [--inject NAME:PCT:LAT,LON]... [--drop-within-km D]
  [--global-out F] [--per-seed-out F] [--schedule-out F]
  [--hist ENTITY,.. --hist-grouping G --hist-out F]
```

Defaults: run lengths `base,1,3,5,7`, floor `1/10`, 20 seeds, groupings
`validator,operator,hosting,family`.

- **Seeds.** Seed `s` draws `base_s = geo_core::base_schedule(stakes, epoch = s)`
  and reorders it with the epoch-`s` ChaCha20 stream. Every run length and floor
  sees the same `base_s` (paired). `--windows` overrides the epoch length
  (default: the snapshot's `base` length, else 108,000).
- **`--include-real`** adds set `real`: the snapshot's own `base`, reordered with
  `snapshot.epoch`. Rows of the other set are labelled `synthetic`.
- **`base`** is the base schedule with no reorder. **R = 1 equals `base`**: a
  run of length 1 never moves anything (`reorder` returns the base unchanged), and
  the tests assert identical rows for `1` and `base`.
- **Snapshots.** Schema 1 (no `schema` field: `key` is the identity, `group` is
  grouping `group`) and schema 2 (`key` = vote account, `identity`, `groups{}`).
  A missing or null group value makes the validator its own entity
  (`solo:<key>`); unknowns are never merged. The sort key of the sampler is the
  base58 `key` (vote account) decoded to 32 bytes; a non-pubkey placeholder name
  is hashed with SHA-256 instead.
- **Synthetic bases sample only the snapshot's stake.** `base_s` is drawn from
  exactly the validators present in the snapshot (after drops, plus injections),
  with their snapshot stake; nothing else is added. A schema 2 snapshot already
  excludes vote accounts that are not admitted to the validator admission set
  (SIMD-0357, skip reason `not_vat_admitted`), so synthetic bases sample the
  admitted stake, like the real schedule does. Older schema 1 snapshots predate that filter and are unfiltered: their
  synthetic bases include every staked vote account in the file. No schema 1
  snapshot is shipped.
- **`--inject NAME:PCT:LAT,LON`** adds a synthetic vote account. Stakes are
  computed in integers so that all injections hold their percentages of the
  total after injection: `X_i = floor(a_i * S / (100% - sum a))`, `a` in
  micro-percent (up to 6 decimals), `S` the real stake left after drops. Rounding
  is at most 1 lamport per injection. The same NAME is one entity in every
  grouping (`inject:NAME`), so `A:5` twice and `A:10` once are the same entity at
  the same share (sybil test). The key of the i-th injection under NAME is
  `SHA-256("geosched-inject-v1" 00 NAME 00 i as u32 LE)`. The location is the
  WGS84 ECEF formula of SIMD-0674, rounded to meters, and must pass the
  validity check.
- **`--drop-within-km D`** removes real validators whose chord distance to the
  first injection is within the chord of the great-circle distance D (the
  "no other stake in Oceania" scenario). It is incompatible with `--include-real`
  (the real schedule refers to the dropped validators) and needs an injection.
  **`--include-real` is also rejected with any `--inject`**: the real schedule has
  no window for an injected entity, whose stake would still enter the radii and
  the shares, so the real set would be measured against a world it was not
  drawn from.
- Parallelism: rayon over `(set, run length, floor, seed)`. The reorder and
  sampler are integer code in `geo-core`; f64 is used only for geodesics and
  summary statistics. Tasks run in chunks, results are folded in task order, so
  all files are byte-identical for any `RAYON_NUM_THREADS` (tested at 1 and 4).
  `--schedule-out` writes every evaluated order, for independent checks. Its
  indexes address the **evaluated validator list**: the snapshot validators in
  snapshot order, minus those removed by `--drop-within-km`, followed by the
  injections in `--inject` order. Without a drop and without injections that is
  the snapshot order; after a drop the indexes are shifted and no longer match
  the snapshot's `validators` array.

## Outputs

`--out` (one row per set, run length, floor, grouping, entity):
`stake_share`, `n_seeds`, `windows_mean`, `runs_ge{2..8}_mean` and `_sd` (sample
SD, n-1, from exact integer sums), `max_run_mean`, `max_run_max`,
`amp_ge{k} = mean(R) / mean(base)` (empty if the base mean is 0),
`extra_ge{k} = mean(R) - mean(base)`.

A **run** is a maximal sequence of consecutive 4-slot windows led by the same
entity; `runs_ge{k}` counts runs of at least k windows. Two adjacent windows of
two different validators of one entity form a run of 2 under that grouping.

`--global-out` (per set, run length, floor, seed): `adjacent_close_frac` (as in
`reorder`'s report: `dist2 <= max(radius_a, radius_b)` over adjacent pairs),
handover great-circle km mean, median and p90 (nearest rank), and `max_run_<grouping>`.

`--drop-within-km` prints to stderr the number of validators dropped and their
stake share (on epoch 1101 `ip.json`, 3,000 km around Sydney drops 0 of 654
validators, so that scenario is a no-op and the message says so; 8,000 km drops
105, 9.10% of the stake).

`--per-seed-out` is the long form of the run counts per entity and seed.
`--hist` writes the maximal-run-length histogram per run length and floor,
pooled over seeds: buckets 1..8 and 9+, in % of that entity's runs. An entity is
given by its name in the `--hist-grouping`; an injection can be given by its
bare NAME (`--hist ADV`) or by its entity name (`--hist inject:ADV`): an exact
entity name wins, otherwise `NAME` resolves to `inject:NAME`. The output keeps
the label as typed.

Wall time (release, 8-core machine, `snapshots/epoch-1101/ip.json`,
`--seeds 20 --run-length base,1,3,5,7 --stake-floor 1/10,1/5,1/3
--group-by validator,identity`, 300 tasks, 108,000 windows). Summary only:
**0.63 s** on the default 6 rayon threads, 2.82 s with `RAYON_NUM_THREADS=1`.
With `--global-out`, `--per-seed-out` and `--schedule-out` as well: 3.17 s on 6
threads, 5.52 s on 1 thread. The heavy outputs (a 98 MB schedule file and a
38 MB per-seed file) are I/O-bound, so the wall time is a few seconds whatever
the thread count.

## C1: conformance of the base-schedule sampler

C1 has two parts. **C1a is the bit-exact gate**, against Agave's own sampler.
**C1b is mainnet evidence**: the sampler is **exact up to post-snapshot reward
crediting**, which public live RPC data cannot remove (below).

### C1a: differential test against Agave v4.4.2 (bit-exact)

`tools/c1-diff/` is a separate, non-workspace crate (own `[workspace]`, so the
Agave dependency tree stays out of the main build). It pins the published crates
`solana-leader-schedule =4.4.2` and `solana-vote =4.4.2` (built from Agave tag
v4.4.2, commit `1def29ed`) and compares `geo_core::base_schedule` with
`LeaderSchedule::new(vote_accounts, epoch, 4 * windows, repeat = 4)`: the same
vote address must be picked in every window.

```
cd tools/c1-diff && cargo test --release -- --nocapture
```

Cases (all pass; 9 tests, 880 reference comparisons, 772,000 windows in total,
including the duplicate test's 30,000 and the zero-stake test's 16,000):
300 random stake sets (1 to 400 entries, stake scales from 1e3 to
`u64::MAX / n`); equal stakes (120: key-order ties); single validator (36, with
stakes up to `u64::MAX`); skewed weights (144: whale + 1-lamport dust, geometric
decay); totals near `u64::MAX` and near `2^63 + 1` (180: about half of the draws
fall in the rejection zone of `UniformU64Sampler`); zero stakes ignored (40).
Each is run over epochs `0, 1, 454, 1101, 1e6, u64::MAX` (xor a small
perturbation for the random sets). A total above `u64::MAX` panics on both sides.
Exact duplicate `(key, stake)` entries cannot be fed to Agave through its public
API (the input is a `HashMap`; the dedup is in a private function), so they are
covered metamorphically: a set with duplicates gives the schedule of the
deduplicated set, which equals Agave's (60 cases). The behaviour for one key
with two different stakes (kept twice, like Agave's `sort_stakes`) is pinned
locally only.

### C1b: mainnet epoch 1101 (exact up to post-snapshot reward crediting)

Result: **not bit-exact from public data; 105,861 of 108,000 windows differ.**
The first 44 windows are exact. The cause below is an inference from Agave
source and from the evidence, not proven by reconstructing the frozen stakes.
The sampler matches the Firedancer golden vector and the pinned hash, and C1a
shows it equal to Agave's for identical inputs, so the difference is in the
input stakes.

Sources (Agave tag v4.4.2, commit `1def29ed`; mainnet reports `apiVersion 4.4.2`):

- Sampler: `leader-schedule/src/lib.rs` (`stake_weighted_slot_leaders`:
  sort by stake descending then key descending, dedup, ChaCha20 seeded with the
  epoch in the first 8 bytes LE, one sample per 4 slots), `random/src/weighted.rs`
  and `random/src/range.rs` (`WeightedU64Index`, `UniformU64Sampler`).
- Key: `leader-schedule/src/vote_keyed.rs` keys the stakes by **vote account**
  (SIMD-0180, feature `enable_vote_address_leader_schedule`, active on mainnet;
  the feature account was read with getAccountInfo). Identities are only mapped
  at the end.
- Admitted set: `runtime/src/bank.rs` `process_new_epoch` calls
  `update_epoch_stakes(.., Some(filtered_distribution_vote_accounts))`;
  `vote/src/vote_account.rs` `clone_and_filter_for_vat` keeps vote accounts with
  a BLS key, stake > 0 and enough balance, at most 2000 (SIMD-0357). In the first
  block of epoch 1100 (slot 475,200,000) 656 accounts have a `VATDebit` reward;
  all 656 are in getVoteAccounts. The fixture's `vat` column marks them.
  No unadmitted account is scheduled.

Fixture (`crates/geo-core/tests/fixtures/`, regenerate with `tools/c1/fetch.py`):
`c1-stakes-1101.tsv` (vote, identity, activated_stake, vat; 670 staked accounts,
current + delinquent, dumped at slots 475,565,910..920 in epoch 1100) and
`c1-schedule-1101.bin` (u16 LE per window, index into the sorted distinct
identities). Header hash: SHA-256 over the 32-byte identity of each window,
`e2388e46d7fe5f172d89aa78ec46d4f6e7aa641500b42b0ab14b284753f95802`.
One input is an explicit override: vote account `2NXwP6K1..` changed identity to
`DHbQA53X..` (UpdateValidatorIdentity, slot 475,276,565) after the epoch boundary,
but the schedule uses the old identity `9AW87WqA..`; the fixture keeps the old one.

Pair used: stakes dumped in epoch 1100, schedule of epoch 1101.

Probable cause (inference). The rule "getVoteAccounts during epoch N equals the stakes of the
epoch N+1 schedule" does not hold exactly: getVoteAccounts reads the live bank,
the schedule uses the stakes frozen at the first slot of epoch N. In Agave
v4.4.2 `runtime/src/bank.rs` `process_new_epoch`, `update_epoch_stakes(..)`
(line 1959) runs before `begin_partitioned_rewards(..)` (line 1966), so the
epoch stakes are frozen before the previous epoch's rewards are credited. Epoch
N-1 rewards are credited to stake accounts after that slot (partitioned distribution),
so each live `activatedStake` is higher, the total is off by an estimated few parts
per 10,000 (about one epoch of inflation; an estimate, not measured), and the cumulative boundaries move. Evidence:

- 44 leading windows match (chance is about 1% per window); the first miss sits
  on a cumulative boundary (window 44, adjacent leaders in sorted order,
  positions 136 vs 135).
- The ChaCha stream is the same, the stakes are slightly different. Measured on
  the fixture (`divergence_structure_and_rejection_rate`): window 81 is an
  isolated non-boundary miss; windows 82-120 match; the first stream desync is
  at window **121** (offset -1 for windows 121-127, back to 0 at 128, +1 from
  145). The offset then does a random walk: an offset-tracking alignment
  re-aligns 2,135 times and ends at offset -4. Only 2,039 of 108,000 windows
  satisfy `mine[w+1] == expected[w]`, so the rest is **not** shifted by one draw.
- Why the streams separate. `UniformU64Sampler` rejects a draw when
  `lo = v * total mod 2^64 > u64::MAX - (2^64 mod total)` (the top values). For the admitted total
  423,947,535,349,729,958 the rejected fraction is `(2^64 mod total) / 2^64` =
  **1.18%**. A total that differs by about 1e14 changes `lo` completely, so the
  accept decisions of the two sides are nearly independent: the per-draw chance
  that one side rejects and the other accepts is `2p(1-p)` = **2.3%**, and each
  such event shifts one stream by one draw relative to the other.
- Positive alignment evidence
  (`offset_tracking_alignment_supports_same_stream_different_stakes`). Track the
  offset `o` with `mine[w+o] == expected[w]`; at a miss, try offsets within +-6
  draws of the current one and switch if at least 5 of the next 8 windows match
  under it. With the SIMD-0357 filter **106,020 of 108,000 windows (98.17%)**
  align; without it **87,573 (81.09%)**. The 1,980 unaligned windows
  (measured) break down as: 1,101 are the offset-switch window itself, 264 are
  1-2 windows from a switch, 135 are 3-8 windows away, 480 are more than 8
  away; only 300 of the 1,980 are boundary misses (adjacent leaders in the
  sampler's order; 209 of them in the more-than-8 group). This
  is the evidence for "same stream, slightly different stakes"; the test
  asserts at least 97% with the filter and a rate more than 10 points lower
  without it, and pins the numbers above.
- Window counts are consistent with the admitted live stakes
  (`window_counts_match_admitted_stakes_within_noise`): per identity,
  `z = (windows - W p) / sqrt(W p (1-p))` with `p` its admitted stake share.
  Over 533 bins (identities with at least 20 expected windows, the rest pooled)
  the maximum `|z|` is 3.12 and `chi2/bins` is 1.012, so there is no `|z| > 4`:
  the live stakes are close to the frozen ones, as the reward-crediting
  explanation predicts (a wrong set, key or large stake error would not be).
- Without the SIMD-0357 filter the match is lost at window 4 (105,791 differ), so
  the admission filter is part of the real input.

The tests (`crates/geo-core/tests/c1_mainnet.rs`) pin these numbers (44, 105,861,
4, 105,791, 81/121, 2,039, 106,020, 2,135, 87,573), the z-score bounds and the fixture hash; no input is adjusted to pass. To get a
bit-exact C1, dump the stakes in the first slots of an epoch (before the reward
distribution, about 523 partitions) and fetch the next epoch's schedule, or use
a stakes snapshot from a node. That is a follow-up, not done here.
