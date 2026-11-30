//! C1b: the base-schedule sampler is exact up to post-snapshot reward crediting
//! on a real mainnet leader schedule.
//!
//! Fixture (see `tools/c1/fetch.py` and `docs/sweep.md`): epoch 1101's schedule
//! as served by `getLeaderSchedule`, and the stakes it was drawn from. The
//! sampler is keyed by vote account address (Agave
//! `leader-schedule/src/vote_keyed.rs`, SIMD-0180 active on mainnet) over the
//! SIMD-0357 admitted vote accounts (`vat == 1`).

use geo_core::base_schedule;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fmt::Write as _;

const TSV: &str = include_str!("fixtures/c1-stakes-1101.tsv");
const SCHEDULE: &[u8] = include_bytes!("fixtures/c1-schedule-1101.bin");
const EPOCH: u64 = 1101;
const WINDOWS: usize = 108_000;

fn b58(s: &str) -> [u8; 32] {
    const ALPHA: &[u8] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
    let mut n = [0u8; 32]; // big-endian
    for c in s.bytes() {
        let mut carry = ALPHA.iter().position(|&a| a == c).expect("base58 char") as u32;
        for b in n.iter_mut().rev() {
            carry += *b as u32 * 58;
            *b = carry as u8;
            carry >>= 8;
        }
        assert_eq!(carry, 0, "base58 value does not fit 32 bytes");
    }
    let zeros = s.bytes().take_while(|&c| c == b'1').count();
    assert!(zeros <= 32);
    n
}

struct Fixture {
    votes: Vec<[u8; 32]>,
    identities: Vec<[u8; 32]>,
    stakes: Vec<u64>,
    vat: Vec<bool>,
    expected_hash: String,
    /// Expected identity of every window, from getLeaderSchedule.
    expected: Vec<[u8; 32]>,
}

fn load() -> Fixture {
    let mut f = Fixture {
        votes: vec![],
        identities: vec![],
        stakes: vec![],
        vat: vec![],
        expected_hash: String::new(),
        expected: vec![],
    };
    for line in TSV.lines() {
        if let Some(h) = line.strip_prefix("# schedule_sha256: ") {
            f.expected_hash = h.trim().to_string();
        } else if !line.starts_with('#') && !line.is_empty() {
            let c: Vec<&str> = line.split('\t').collect();
            assert_eq!(c.len(), 4, "{line}");
            f.votes.push(b58(c[0]));
            f.identities.push(b58(c[1]));
            f.stakes.push(c[2].parse().unwrap());
            f.vat.push(c[3] == "1");
        }
    }
    // The schedule file indexes the sorted list of distinct identities.
    let mut distinct = f.identities.clone();
    distinct.sort();
    distinct.dedup();
    assert_eq!(SCHEDULE.len(), WINDOWS * 2);
    f.expected = SCHEDULE
        .chunks_exact(2)
        .map(|c| distinct[u16::from_le_bytes([c[0], c[1]]) as usize])
        .collect();
    f
}

fn sha(ids: &[[u8; 32]]) -> String {
    let mut h = Sha256::new();
    for i in ids {
        h.update(i);
    }
    h.finalize()
        .iter()
        .fold(String::with_capacity(64), |mut s, b| {
            let _ = write!(s, "{b:02x}");
            s
        })
}

/// Windows of the regenerated schedule, as identities, for a chosen subset of
/// the vote accounts.
fn regenerate(f: &Fixture, keep: impl Fn(usize) -> bool) -> Vec<[u8; 32]> {
    let idx: Vec<usize> = (0..f.votes.len()).filter(|&i| keep(i)).collect();
    let entries: Vec<([u8; 32], u64)> = idx.iter().map(|&i| (f.votes[i], f.stakes[i])).collect();
    base_schedule(&entries, EPOCH, WINDOWS)
        .into_iter()
        .map(|k| f.identities[idx[k as usize]])
        .collect()
}

fn mismatches(a: &[[u8; 32]], b: &[[u8; 32]]) -> usize {
    a.iter().zip(b).filter(|(x, y)| x != y).count()
}

#[test]
fn fixture_is_consistent() {
    let f = load();
    assert_eq!(f.votes.len(), 670);
    assert_eq!(f.vat.iter().filter(|&&v| v).count(), 656);
    assert_eq!(sha(&f.expected), f.expected_hash, "fixture hash vs windows");
}

fn first_mismatch(a: &[[u8; 32]], b: &[[u8; 32]]) -> usize {
    a.iter().zip(b).position(|(x, y)| x != y).unwrap_or(a.len())
}

/// C1 result: NOT bit-exact, and the divergence is documented here (see
/// `docs/sweep.md`). `getVoteAccounts` is served from the live bank, while the
/// epoch 1101 schedule was drawn from the stakes frozen at the first slot of
/// epoch 1100. In between, the epoch 1099 staking rewards were credited to the
/// stake accounts (partitioned distribution), so every `activatedStake` is
/// slightly too high and the total is off by an estimated few parts per ten
/// thousand. The
/// first 44 windows still match exactly (chance level is about 1% per window),
/// then a draw lands on a cumulative boundary that moved. The sampler
/// rejects a draw when `lo = v * total mod 2^64 > u64::MAX - (2^64 mod total)` (top values) (1.18% of the draws
/// for the admitted total 4.24e17); a total that moves by about 1e14 changes
/// `lo` completely, so the two sides' accept decisions are nearly independent
/// and disagree on 2p(1-p) = 2.3% of the draws. Measured: the first miss is at
/// window 44, window 81 is an isolated non-boundary miss, windows 82-120
/// match, and the streams first desync at window 121; the offset then does a
/// random walk (see `offset_tracking_alignment_supports_same_stream_different_stakes`).
///
/// The numbers are pinned: a change of the sampler, the fixture or the
/// admission rule shows up here. The test never adjusts an input to pass.
#[test]
fn mainnet_epoch_1101_is_not_bit_exact_from_live_stakes() {
    let f = load();
    let got = regenerate(&f, |i| f.vat[i]);
    let bad = mismatches(&got, &f.expected);
    let first = first_mismatch(&got, &f.expected);
    println!("vat-filtered: {bad} of {WINDOWS} windows differ, first at {first}");
    assert_eq!(first, 44);
    assert_eq!(bad, 105_861);
    assert_ne!(sha(&got), f.expected_hash);
}

/// Result of an offset-tracking alignment of a regenerated schedule against
/// the real one.
#[derive(Debug)]
struct Alignment {
    /// Windows where `mine[w + offset] == expected[w]` for the tracked offset.
    aligned: usize,
    /// Number of times the tracked offset changed.
    realigns: usize,
    /// Offset (in draws) at the last window.
    final_offset: isize,
    /// First window where the tracked offset leaves 0.
    first_desync: Option<usize>,
}

/// The two streams are the same ChaCha20 stream sampled with slightly
/// different cumulative stakes, so the only way they separate is by one side
/// consuming a different number of draws (a rejection on one side only). Track
/// the offset `o` such that `mine[w + o] == expected[w]`: while the current
/// offset matches nothing changes; at a miss, try every other offset within
/// +-`MAX_SHIFT` draws and switch to the best one if at least `NEED` of the
/// next `LOOK` windows match under it. `aligned` counts windows that match
/// under the tracked offset after that decision.
fn align(mine: &[[u8; 32]], expected: &[[u8; 32]]) -> Alignment {
    const MAX_SHIFT: isize = 6;
    const LOOK: usize = 8;
    const NEED: usize = 5;
    let n = expected.len() as isize;
    let hit = |w: isize, o: isize| -> bool {
        let m = w + o;
        m >= 0 && m < mine.len() as isize && w < n && mine[m as usize] == expected[w as usize]
    };
    let mut a = Alignment {
        aligned: 0,
        realigns: 0,
        final_offset: 0,
        first_desync: None,
    };
    let mut o = 0isize;
    for w in 0..n {
        if !hit(w, o) {
            let mut best: Option<(usize, isize)> = None;
            for c in o - MAX_SHIFT..=o + MAX_SHIFT {
                if c == o {
                    continue;
                }
                let score = (0..LOOK as isize).filter(|&k| hit(w + k, c)).count();
                if score >= NEED
                    && best.is_none_or(|(s, bc)| {
                        score > s || (score == s && (c - o).abs() < (bc - o).abs())
                    })
                {
                    best = Some((score, c));
                }
            }
            if let Some((_, c)) = best {
                o = c;
                a.realigns += 1;
                if a.first_desync.is_none() && o != 0 {
                    a.first_desync = Some(w as usize);
                }
            }
        }
        if hit(w, o) {
            a.aligned += 1;
        }
    }
    a.final_offset = o;
    a
}

/// Positive evidence for "same ChaCha stream, slightly different stakes". With
/// the SIMD-0357 filter, 106,020 of 108,000 windows (98.17%) match under the
/// tracked offset; without it 87,573 (81.09%). The tracked offset does a random
/// walk (2,135 re-alignments, final offset -4): the streams separate whenever
/// one side rejects a draw the other accepts, and re-converge on the same
/// stream shifted by a few draws. Of the 1,980 unaligned windows (measured),
/// 1,101 are the offset-switch window itself, 264 are 1-2 windows from a
/// switch, 135 are 3-8 away and 480 are more than 8 away; only 300 are
/// boundary misses (leaders adjacent in the sampler's order).
#[test]
fn offset_tracking_alignment_supports_same_stream_different_stakes() {
    let f = load();
    let with = align(&regenerate(&f, |i| f.vat[i]), &f.expected);
    let without = align(&regenerate(&f, |_| true), &f.expected);
    println!("aligned with the VAT filter: {with:?}");
    println!("aligned without the filter:  {without:?}");
    let pct = |a: &Alignment| 100.0 * a.aligned as f64 / WINDOWS as f64;
    assert!(pct(&with) >= 97.0, "{:.2}%", pct(&with));
    assert!(
        pct(&without) < 90.0 && pct(&with) - pct(&without) > 10.0,
        "{:.2}%",
        pct(&without)
    );
    // Pinned measurements.
    assert_eq!(with.aligned, 106_020);
    assert_eq!(with.realigns, 2_135);
    assert_eq!(with.final_offset, -4);
    assert_eq!(with.first_desync, Some(121));
    assert_eq!(without.aligned, 87_573);
}

/// The early structure of the divergence, as measured: window 44 is the first
/// miss (a cumulative boundary), window 81 an isolated non-boundary miss,
/// windows 82-120 match, the first stream desync is at window 121 (offset -1
/// for 121-127, back to 0 at 128, +1 from 145). Only 2,039 windows satisfy
/// `mine[w + 1] == expected[w]`, so the stream is not simply shifted by one.
/// Also pins the rejected fraction: `(2^64 mod total) / 2^64` is 1.18% for the
/// admitted total; 2.3% is `2p(1-p)`, the per-draw chance that the two sides
/// disagree (their accept tests `v * total mod 2^64` are nearly independent).
#[test]
fn divergence_structure_and_rejection_rate() {
    let f = load();
    let got = regenerate(&f, |i| f.vat[i]);
    let miss: Vec<usize> = (0..WINDOWS).filter(|&w| got[w] != f.expected[w]).collect();
    assert_eq!(&miss[..3], &[44, 81, 121]);
    assert!((82..121).all(|w| got[w] == f.expected[w]));
    let shift1 = (0..WINDOWS - 1)
        .filter(|&w| got[w + 1] == f.expected[w])
        .count();
    assert_eq!(shift1, 2_039);

    let total: u128 = (0..f.votes.len())
        .filter(|&i| f.vat[i])
        .map(|i| f.stakes[i] as u128)
        .sum();
    assert_eq!(total, 423_947_535_349_729_958);
    let p = ((1u128 << 64) % total) as f64 / 2f64.powi(64);
    println!(
        "rejected fraction {:.4}%, 2p(1-p) {:.4}%",
        100.0 * p,
        200.0 * p * (1.0 - p)
    );
    assert!((p - 0.0118).abs() < 0.0001, "{p}");
    assert!((2.0 * p * (1.0 - p) - 0.0233).abs() < 0.0002);
}

/// Without the SIMD-0357 admission filter the match is lost much earlier
/// (window 4 instead of 44): the filter is part of what the validators sample
/// from, even though live stakes cannot prove it bit for bit.
#[test]
fn without_the_vat_filter_the_match_is_lost_earlier() {
    let f = load();
    let got = regenerate(&f, |_| true);
    let bad = mismatches(&got, &f.expected);
    let first = first_mismatch(&got, &f.expected);
    println!("unfiltered: {bad} of {WINDOWS} windows differ, first at {first}");
    assert_eq!(first, 4);
    assert_eq!(bad, 105_791);
}

/// Sanity of the fixture: the windows of the real schedule add up and cover
/// 637 distinct identities.
#[test]
fn per_identity_windows_sum_to_the_schedule() {
    let f = load();
    let mut count: BTreeMap<[u8; 32], usize> = BTreeMap::new();
    for w in &f.expected {
        *count.entry(*w).or_default() += 1;
    }
    assert_eq!(count.values().sum::<usize>(), WINDOWS);
    assert_eq!(count.len(), 637);
}

/// Window-count consistency of the real schedule with the admitted live
/// stakes. Each window is an independent stake-weighted draw, so the number of
/// windows of an identity is Binomial(W, p) with p = its admitted stake share.
/// If the live stakes were only slightly off the frozen ones (rewards credited
/// after the snapshot, an estimated few parts per ten thousand), the z-scores stay
/// compatible with noise: no |z| > 4, chi2/df near 1. A wrong admission set,
/// key or large stake error would show up here even though the exact stream
/// cannot be reproduced. Identities with fewer than 20 expected windows are
/// pooled in one bin (the normal approximation is poor for them).
#[test]
fn window_counts_match_admitted_stakes_within_noise() {
    let f = load();
    let mut stake: BTreeMap<[u8; 32], u128> = BTreeMap::new();
    for i in 0..f.votes.len() {
        if f.vat[i] {
            *stake.entry(f.identities[i]).or_default() += f.stakes[i] as u128;
        }
    }
    let total: u128 = stake.values().sum();
    let mut count: BTreeMap<[u8; 32], u64> = BTreeMap::new();
    for w in &f.expected {
        *count.entry(*w).or_default() += 1;
    }
    // Every scheduled identity is an admitted one.
    assert!(count.keys().all(|k| stake.contains_key(k)));
    let w = WINDOWS as f64;
    let (mut chi2, mut bins) = (0.0f64, 0usize);
    let (mut max_z, mut pooled_obs, mut pooled_exp) = (0.0f64, 0.0f64, 0.0f64);
    for (id, &s) in &stake {
        let p = s as f64 / total as f64;
        let exp = w * p;
        let obs = *count.get(id).unwrap_or(&0) as f64;
        if exp >= 20.0 {
            let z = (obs - exp) / (w * p * (1.0 - p)).sqrt();
            max_z = max_z.max(z.abs());
            chi2 += z * z;
            bins += 1;
        } else {
            pooled_obs += obs;
            pooled_exp += exp;
        }
    }
    if pooled_exp > 0.0 {
        let z = (pooled_obs - pooled_exp) / pooled_exp.sqrt();
        max_z = max_z.max(z.abs());
        chi2 += z * z;
        bins += 1;
    }
    let ratio = chi2 / bins as f64;
    println!("window counts: {bins} bins, max |z| {max_z:.2}, chi2/bins {ratio:.3}");
    assert!(max_z < 4.0, "max |z| {max_z}");
    assert!((0.8..1.25).contains(&ratio), "chi2/bins {ratio}");
}
