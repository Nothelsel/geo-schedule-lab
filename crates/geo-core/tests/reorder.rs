//! Reorder conformance: a differential test against an independent, literal
//! transcription of the SIMD-0675 pseudo-code, plus the properties the spec
//! claims (permutation, run length bound, identity at RUN_LENGTH = 1).

use geo_core::{dist2, radii, reorder, Location, Params, Validator};

/// Literal transcription of the spec pseudo-code, written differently on
/// purpose: bins are `(anchor, members)` tuples in a Vec, removal by
/// `swap_remove` is avoided (order matters), and the radius test recomputes
/// distances instead of trusting a precomputed matrix.
fn reference(base: &[u32], v: &[Validator], r: &[u64], epoch: u64, run_length: usize) -> Vec<u32> {
    reference_binned(base, v, r, epoch, run_length).0
}

/// Same transcription, also labelling every window with the creation rank of
/// the bin that emitted it (the first bin ever opened is 0, the next 1, ...).
/// The label travels inside the bin tuple, so removing a bin from the middle
/// of the Vec cannot change the label of the others.
fn reference_binned(
    base: &[u32],
    v: &[Validator],
    r: &[u64],
    epoch: u64,
    run_length: usize,
) -> (Vec<u32>, Vec<u32>) {
    if run_length == 1 {
        return (base.to_vec(), (0..base.len() as u32).collect());
    }
    let mut rng = geo_core::ReorderRng::from_epoch(epoch);
    // (anchor, creation rank, members)
    let mut bins: Vec<(u32, u32, Vec<u32>)> = Vec::new();
    let mut opened = 0u32;
    let mut out: Vec<u32> = Vec::new();
    let mut labels: Vec<u32> = Vec::new();
    for &l in base {
        let mut near: Vec<usize> = Vec::new();
        for (i, (anchor, _, _)) in bins.iter().enumerate() {
            let d = dist2(&v[l as usize].location, &v[*anchor as usize].location);
            if d <= r[*anchor as usize].max(r[l as usize]) {
                near.push(i);
            }
        }
        let idx = if near.is_empty() {
            bins.push((l, opened, vec![l]));
            opened += 1;
            bins.len() - 1
        } else {
            let pick = near[rng.roll(near.len() as u64) as usize];
            bins[pick].2.push(l);
            pick
        };
        if bins[idx].2.len() == run_length {
            let (_, rank, mut m) = bins.remove(idx);
            rng.shuffle(&mut m);
            labels.resize(labels.len() + m.len(), rank);
            out.extend(m);
        }
    }
    let mut order: Vec<usize> = (0..bins.len()).collect();
    rng.shuffle(&mut order);
    for i in order {
        let rank = bins[i].1;
        let mut m = bins[i].2.clone();
        rng.shuffle(&mut m);
        labels.resize(labels.len() + m.len(), rank);
        out.extend(m);
    }
    (out, labels)
}

/// Deterministic pseudo-random fixture without external crates.
struct Lcg(u64);
impl Lcg {
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0 >> 11
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
}

fn cities() -> Vec<Location> {
    // Roughly Frankfurt, Amsterdam, Ashburn, Los Angeles, Tokyo, Singapore,
    // Sao Paulo, Sydney, in ECEF meters.
    vec![
        Location::new(4_100_000, 500_000, 4_900_000),
        Location::new(3_900_000, 300_000, 5_000_000),
        Location::new(1_100_000, -4_800_000, 3_900_000),
        Location::new(-2_500_000, -4_600_000, 3_500_000),
        Location::new(-3_900_000, 3_300_000, 3_600_000),
        Location::new(-1_500_000, 6_200_000, 150_000),
        Location::new(4_000_000, -4_300_000, -2_500_000),
        Location::new(-4_600_000, 2_500_000, -3_500_000),
    ]
}

fn fixture(seed: u64, n_validators: usize, n_windows: usize) -> (Vec<Validator>, Vec<u32>) {
    let mut rng = Lcg(seed);
    let c = cities();
    let mut v = Vec::with_capacity(n_validators);
    let mut total = 0u64;
    for _ in 0..n_validators {
        let stake = 1 + rng.below(50_000_000);
        total += stake;
        let mut loc = c[rng.below(c.len() as u64) as usize];
        // Small jitter so that "near" is not purely city equality.
        loc.x += rng.below(200_000) as i32;
        loc.z += rng.below(200_000) as i32;
        v.push(Validator {
            stake,
            location: loc,
        });
    }
    assert!(total > 0);
    let mut base = Vec::with_capacity(n_windows);
    for _ in 0..n_windows {
        base.push(rng.below(n_validators as u64) as u32);
    }
    (v, base)
}

#[test]
fn differential_against_literal_spec() {
    for seed in 0..40u64 {
        let (v, base) = fixture(
            seed,
            1 + (seed as usize % 17),
            1 + (seed as usize * 7) % 300,
        );
        for run_length in [2usize, 3, 5, 7] {
            let r = radii(&v, geo_core::SIMD_STAKE_FLOOR);
            let epoch = 1000 + seed;
            let got = reorder(&base, &v, &r, epoch, Params::with_run_length(run_length));
            let want = reference(&base, &v, &r, epoch, run_length);
            assert_eq!(got, want, "seed {seed}, run_length {run_length}");
        }
    }
}

#[test]
fn is_a_permutation() {
    let (v, base) = fixture(7, 23, 500);
    for run_length in [1usize, 2, 3, 7] {
        let out = geo_core::schedule(&base, &v, 42, Params::with_run_length(run_length));
        let mut a = base.clone();
        let mut b = out.clone();
        a.sort_unstable();
        b.sort_unstable();
        assert_eq!(a, b, "run_length {run_length}");
    }
}

#[test]
fn run_length_one_is_identity() {
    let (v, base) = fixture(11, 9, 200);
    let out = geo_core::schedule(&base, &v, 42, Params::with_run_length(1));
    assert_eq!(out, base);
}

#[test]
fn deterministic() {
    let (v, base) = fixture(13, 15, 400);
    let p = Params::with_run_length(3);
    let a = geo_core::schedule(&base, &v, 1099, p);
    let b = geo_core::schedule(&base, &v, 1099, p);
    assert_eq!(a, b);
    let c = geo_core::schedule(&base, &v, 1100, p);
    assert_ne!(a, c, "the epoch must seed the reorder");
}

#[test]
fn empty_and_single_inputs() {
    let v = vec![Validator {
        stake: 1,
        location: Location::new(1, 0, 0),
    }];
    assert!(geo_core::schedule(&[], &v, 1, Params::default()).is_empty());
    let out = geo_core::schedule(&[0, 0, 0, 0, 0], &v, 1, Params::default());
    assert_eq!(out, vec![0; 5]);
}

#[test]
fn single_location_groups_consecutive_windows() {
    let mut rng = Lcg(5);
    let n = 200usize;
    let v: Vec<Validator> = (0..n)
        .map(|_| Validator {
            stake: 1 + rng.below(1000),
            location: Location::new(4_100_000, 500_000, 4_900_000),
        })
        .collect();
    let base: Vec<u32> = (0..1000).map(|_| rng.below(n as u64) as u32).collect();
    for run_length in [2usize, 3, 5] {
        let out = geo_core::schedule(&base, &v, 9, Params::with_run_length(run_length));
        // Every complete run must be a permutation of the matching base block,
        // except for the last partial bin, so compare window counts per block.
        for block in 0..(base.len() / run_length) {
            let mut a = base[block * run_length..(block + 1) * run_length].to_vec();
            let mut b = out[block * run_length..(block + 1) * run_length].to_vec();
            a.sort_unstable();
            b.sort_unstable();
            assert_eq!(a, b, "block {block}, run_length {run_length}");
        }
    }
}

#[test]
fn radius_of_a_dominant_validator_is_zero() {
    let v = vec![
        Validator {
            stake: 90,
            location: Location::new(0, 0, 0),
        },
        Validator {
            stake: 5,
            location: Location::new(1_000_000, 0, 0),
        },
        Validator {
            stake: 5,
            location: Location::new(-1_000_000, 0, 0),
        },
    ];
    let r = radii(&v, geo_core::SIMD_STAKE_FLOOR);
    assert_eq!(r[0], 0, "90% of the stake at its own location");
    assert!(r[1] > 0 && r[2] > 0);
}

#[test]
fn radius_includes_ties() {
    // X holds 4%, two validators hold 3% each at the same far point, and A
    // holds 90% even further. X reaches the 10% floor only by counting both
    // 3% validators, which sit at the same distance: the radius is that
    // distance, not the one to A.
    let near = Location::new(500_000, 0, 0);
    let far = Location::new(5_000_000, 0, 0);
    let v = vec![
        Validator {
            stake: 4,
            location: Location::new(0, 0, 0),
        },
        Validator {
            stake: 3,
            location: near,
        },
        Validator {
            stake: 3,
            location: near,
        },
        Validator {
            stake: 90,
            location: far,
        },
    ];
    let r = radii(&v, geo_core::SIMD_STAKE_FLOOR);
    assert_eq!(r[0], 500_000u64 * 500_000);
    assert_eq!(r[3], 0, "90% reaches the floor alone");
}

#[test]
fn stake_floor_boundary_is_inclusive() {
    let far = Location::new(3_000_000, 0, 0);
    let v = vec![
        Validator {
            stake: 5,
            location: Location::new(0, 0, 0),
        },
        Validator {
            stake: 5,
            location: far,
        },
    ];
    // Exactly 50% at each location: `>=` makes both radii zero.
    let r = radii(&v, geo_core::Fraction::new(50, 100));
    assert_eq!(r, vec![0, 0]);

    // At 51%, neither location is enough alone, so both radii cover the pair.
    let r = radii(&v, geo_core::Fraction::new(51, 100));
    assert_eq!(r, vec![9_000_000_000_000u64, 9_000_000_000_000u64]);
}

#[test]
fn bin_ids_are_a_contiguous_partition() {
    for seed in 0..12u64 {
        let (v, base) = fixture(
            seed,
            5 + (seed as usize % 20),
            40 + (seed as usize * 11) % 400,
        );
        for run_length in [1usize, 2, 3, 7] {
            let r = radii(&v, geo_core::SIMD_STAKE_FLOOR);
            let (out, ids) = geo_core::reorder_binned(
                &base,
                &v,
                &r,
                500 + seed,
                Params::with_run_length(run_length),
            );
            assert_eq!(out.len(), ids.len());

            if run_length == 1 {
                assert_eq!(ids, (0..base.len() as u32).collect::<Vec<_>>(), "R=1 ids");
                continue;
            }

            // An id never reappears once its block has ended, and consecutive
            // equal ids form one block.
            let mut seen = std::collections::HashSet::new();
            let mut prev: Option<u32> = None;
            for &id in &ids {
                if prev != Some(id) {
                    assert!(seen.insert(id), "bin id {id} reappears after its run ended");
                    prev = Some(id);
                }
            }

            // No block exceeds RUN_LENGTH.
            let mut run = 1usize;
            for i in 1..ids.len() {
                if ids[i] == ids[i - 1] {
                    run += 1;
                    assert!(run <= run_length, "run of {run} > {run_length}");
                } else {
                    run = 1;
                }
            }

            // Every adjacent pair is either within a run or across a boundary.
            let within = ids.windows(2).filter(|w| w[0] == w[1]).count();
            let boundary = ids.windows(2).filter(|w| w[0] != w[1]).count();
            assert_eq!(within + boundary, ids.len() - 1);
        }
    }
}

#[test]
fn bin_ids_match_the_reference_transcription() {
    // Every window must carry the id of the bin it was emitted from, even
    // though bins are removed from the middle of the vector. A bin index used
    // instead of a stable id shifts after a removal and mislabels windows; the
    // reference keeps the creation rank inside the bin, so comparing the two
    // label vectors exactly catches that, and any other id bug.
    let mut windows_checked = 0usize;
    for seed in 0..12u64 {
        let (v, base) = fixture(
            seed,
            5 + (seed as usize % 20),
            40 + (seed as usize * 11) % 400,
        );
        let r = radii(&v, geo_core::SIMD_STAKE_FLOOR);
        for run_length in [1usize, 2, 3, 7] {
            let epoch = 900 + seed;
            let (out, ids) =
                geo_core::reorder_binned(&base, &v, &r, epoch, Params::with_run_length(run_length));
            let (ref_out, ref_ids) = reference_binned(&base, &v, &r, epoch, run_length);
            assert_eq!(out, ref_out, "schedule, seed {seed} R={run_length}");
            assert_eq!(ids, ref_ids, "bin ids, seed {seed} R={run_length}");
            assert_eq!(
                out,
                geo_core::reorder(&base, &v, &r, epoch, Params::with_run_length(run_length)),
                "reorder() and reorder_binned() disagree"
            );
            windows_checked += ids.len();
        }
    }
    assert!(windows_checked > 1_000);
}
