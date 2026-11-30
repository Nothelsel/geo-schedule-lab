//! C1a: `geo_core::base_schedule` against Agave's own sampler, bit for bit.
//!
//! Reference: the published crate `solana-leader-schedule =4.4.2` (Agave tag
//! v4.4.2, commit 1def29ed), `LeaderSchedule::new(vote_accounts, epoch, len,
//! repeat = 4)`, the vote-keyed schedule mainnet runs today (SIMD-0180). Both
//! sides get the same `(vote address, stake)` pairs and must pick the same vote
//! address for every window.
//!
//! Duplicate keys cannot be passed to Agave through this public API (its input
//! is a `HashMap`, the dedup lives in a private function), so duplicates are
//! covered metamorphically: a set with exact duplicate `(key, stake)` entries
//! must give the schedule of the deduplicated set, which is compared to Agave.

use geo_core::base_schedule;
use solana_leader_schedule::LeaderSchedule;
use solana_pubkey::Pubkey;
use solana_vote::vote_account::{VoteAccount, VoteAccountsHashMap};
use std::collections::HashMap;
use std::num::NonZeroUsize;

/// Small deterministic generator (splitmix64), so the cases are reproducible.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn key(&mut self) -> [u8; 32] {
        let mut k = [0u8; 32];
        for c in k.chunks_mut(8) {
            c.copy_from_slice(&self.next().to_le_bytes());
        }
        k
    }
}

/// Agave's schedule, one vote address per 4-slot window.
fn agave(
    pool: &VoteAccount,
    entries: &[([u8; 32], u64)],
    epoch: u64,
    windows: usize,
) -> Vec<[u8; 32]> {
    let mut map: VoteAccountsHashMap = HashMap::new();
    for (k, s) in entries {
        let prev = map.insert(Pubkey::from(*k), (*s, pool.clone()));
        assert!(prev.is_none(), "reference input needs distinct keys");
    }
    let sched = LeaderSchedule::new(&map, epoch, windows * 4, NonZeroUsize::new(4).unwrap());
    (0..windows)
        .map(|w| {
            sched
                .get_slot_leader_at_index(w * 4)
                .vote_address
                .to_bytes()
        })
        .collect()
}

fn ours(entries: &[([u8; 32], u64)], epoch: u64, windows: usize) -> Vec<[u8; 32]> {
    base_schedule(entries, epoch, windows)
        .into_iter()
        .map(|i| entries[i as usize].0)
        .collect()
}

struct Stats {
    cases: usize,
    windows: usize,
}

fn check(
    pool: &VoteAccount,
    entries: &[([u8; 32], u64)],
    epoch: u64,
    windows: usize,
    st: &mut Stats,
) {
    // Agave drops zero stakes; so does base_schedule. Pass them to both.
    let want = agave(pool, entries, epoch, windows);
    let got = ours(entries, epoch, windows);
    assert_eq!(
        got,
        want,
        "mismatch: {} entries, epoch {epoch}, first diff at window {:?}",
        entries.len(),
        got.iter().zip(&want).position(|(a, b)| a != b)
    );
    st.cases += 1;
    st.windows += windows;
}

const EPOCHS: [u64; 6] = [0, 1, 454, 1101, 1_000_000, u64::MAX];

fn pool() -> VoteAccount {
    VoteAccount::new_random()
}

#[test]
fn random_stake_sets() {
    let pool = pool();
    let mut rng = Rng(1);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for case in 0..300u64 {
        let n = 1 + rng.below(if case % 10 == 0 { 40 } else { 400 }) as usize;
        // Mix of scales: small stakes, mainnet-like (1e13..1e16), huge.
        let scale = match case % 4 {
            0 => 1_000,
            1 => 10_000_000_000_000,
            2 => 1_000_000_000_000_000,
            _ => u64::MAX / (n as u64 + 1),
        };
        let entries: Vec<([u8; 32], u64)> = (0..n)
            .map(|_| (rng.key(), rng.below(scale).max(1)))
            .collect();
        let epoch = EPOCHS[(case % 6) as usize] ^ rng.below(3);
        check(&pool, &entries, epoch, 600, &mut st);
    }
    println!("random: {} cases, {} windows", st.cases, st.windows);
}

#[test]
fn equal_stakes_break_ties_by_key() {
    let pool = pool();
    let mut rng = Rng(2);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for n in [2usize, 3, 10, 64, 300] {
        for stake in [1u64, 7, 1_000_000_000_000, u64::MAX / n as u64] {
            let entries: Vec<_> = (0..n).map(|_| (rng.key(), stake)).collect();
            for &epoch in &EPOCHS {
                check(&pool, &entries, epoch, 500, &mut st);
            }
        }
    }
    println!("equal: {} cases, {} windows", st.cases, st.windows);
}

#[test]
fn single_validator() {
    let pool = pool();
    let mut rng = Rng(3);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for stake in [1u64, 2, 3, 1 << 32, 1 << 63, u64::MAX] {
        let entries = vec![(rng.key(), stake)];
        for &epoch in &EPOCHS {
            check(&pool, &entries, epoch, 300, &mut st);
        }
    }
    println!("single: {} cases", st.cases);
}

#[test]
fn skewed_weights() {
    let pool = pool();
    let mut rng = Rng(4);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for n in [2usize, 5, 50, 300] {
        for big in [1_000u64, 1 << 40, 1 << 62] {
            // One whale and dust, the dust being 1 lamport.
            let mut entries: Vec<_> = (0..n).map(|_| (rng.key(), 1u64)).collect();
            entries[0].1 = big;
            for &epoch in &EPOCHS {
                check(&pool, &entries, epoch, 800, &mut st);
            }
            // Geometric decay.
            let entries: Vec<_> = (0..n)
                .map(|i| (rng.key(), ((big >> 4) >> (i % 40)).max(1)))
                .collect();
            for &epoch in &EPOCHS {
                check(&pool, &entries, epoch, 800, &mut st);
            }
        }
    }
    println!("skewed: {} cases, {} windows", st.cases, st.windows);
}

/// Totals close to `u64::MAX` and to `2^63 + 1`: the second makes the
/// rejection zone of the uniform sampler about half of the draws, which
/// exercises the rejection path (and a stream desync would show at once).
#[test]
fn totals_near_u64_max_and_heavy_rejection() {
    let pool = pool();
    let mut rng = Rng(5);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    let totals = [
        u64::MAX,
        u64::MAX - 1,
        (1u64 << 63) + 1,
        (1u64 << 63) + (1 << 40),
        (u64::MAX / 3) * 2 + 1,
        (1u64 << 62) + 3,
    ];
    for &total in &totals {
        for n in [1usize, 2, 3, 17, 200] {
            // Split `total` into n positive parts, exactly.
            let mut cuts: Vec<u64> = (0..n - 1).map(|_| 1 + rng.below(total - 1)).collect();
            cuts.sort_unstable();
            cuts.dedup();
            let mut parts = Vec::new();
            let mut prev = 0u64;
            for &c in &cuts {
                parts.push(c - prev);
                prev = c;
            }
            parts.push(total - prev);
            parts.retain(|&p| p > 0);
            assert_eq!(
                parts.iter().map(|&p| p as u128).sum::<u128>(),
                total as u128
            );
            let entries: Vec<_> = parts.iter().map(|&p| (rng.key(), p)).collect();
            for &epoch in &EPOCHS {
                check(&pool, &entries, epoch, 2_000, &mut st);
            }
        }
    }
    println!("near-max: {} cases, {} windows", st.cases, st.windows);
}

#[test]
fn zero_stakes_are_ignored() {
    let pool = pool();
    let mut rng = Rng(6);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for _ in 0..40 {
        let n = 2 + rng.below(100) as usize;
        let entries: Vec<_> = (0..n)
            .map(|_| {
                (
                    rng.key(),
                    if rng.below(3) == 0 {
                        0
                    } else {
                        1 + rng.below(1 << 50)
                    },
                )
            })
            .collect();
        if entries.iter().all(|e| e.1 == 0) {
            continue;
        }
        check(&pool, &entries, rng.next(), 400, &mut st);
    }
    println!("zero: {} cases", st.cases);
}

/// Exact duplicate `(key, stake)` entries collapse (Agave `sort_stakes`
/// dedup): the schedule equals the one of the deduplicated set, itself equal to
/// Agave's.
#[test]
fn duplicate_entries_collapse_like_agave() {
    let pool = pool();
    let mut rng = Rng(7);
    let mut st = Stats {
        cases: 0,
        windows: 0,
    };
    for _ in 0..60 {
        let n = 1 + rng.below(60) as usize;
        let base: Vec<([u8; 32], u64)> = (0..n)
            .map(|_| (rng.key(), 1 + rng.below(1 << 45)))
            .collect();
        let mut dup = base.clone();
        for _ in 0..(1 + rng.below(30)) {
            dup.push(base[rng.below(n as u64) as usize]);
        }
        // Shuffle so the duplicates are not adjacent.
        for i in (1..dup.len()).rev() {
            dup.swap(i, rng.below(i as u64 + 1) as usize);
        }
        let epoch = rng.next();
        let want = agave(&pool, &base, epoch, 500);
        assert_eq!(ours(&dup, epoch, 500), want);
        assert_eq!(ours(&base, epoch, 500), want);
        st.cases += 1;
    }
    println!("duplicates: {} cases", st.cases);
}

/// Same key with two different stakes: Agave's `sort_stakes` keeps both
/// (dedup needs equal stake). The HashMap input cannot express it, so only the
/// documented behaviour of the local sampler is pinned here: both entries
/// stay, and the heavier one sorts first.
#[test]
fn same_key_different_stake_keeps_both() {
    let k = [9u8; 32];
    let entries = vec![(k, 5u64), (k, 7u64)];
    let s = base_schedule(&entries, 3, 2_000);
    let a = s.iter().filter(|&&i| i == 0).count();
    let b = s.iter().filter(|&&i| i == 1).count();
    assert_eq!(a + b, 2_000);
    assert!(a > 0 && b > 0, "both entries are sampled: {a} {b}");
}

/// A total above `u64::MAX` is rejected by both (Agave: `WeightedU64Index::new`
/// returns `Overflow`, unwrapped; here: explicit panic).
#[test]
fn total_overflow_panics_on_both_sides() {
    let pool = pool();
    let mut rng = Rng(8);
    let entries = vec![(rng.key(), u64::MAX), (rng.key(), 1)];
    let a = std::panic::catch_unwind(|| ours(&entries, 1, 10));
    let b = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        agave(&pool, &entries, 1, 10)
    }));
    assert!(a.is_err() && b.is_err());
}
