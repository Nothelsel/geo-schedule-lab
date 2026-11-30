//! The reorder PRNG must match `rand 0.7`'s `Uniform<u64>`, which is the
//! compatibility target Firedancer documents for `fd_chacha_rng_ulong_roll`.
//! These tests pin the stream and the sampler against an independent
//! implementation (`rand_chacha`).

use geo_core::accept;
use geo_core::ReorderRng;
use rand::{distributions::Uniform, Rng, RngCore, SeedableRng};
use rand_chacha::ChaCha20Rng;
use sha2::{Digest, Sha256};

/// Known-answer values computed outside this crate: the key with a plain
/// SHA-256 over the literal tag and the little-endian epoch, and the first
/// stream word. Hard-coded so that a typo in `ReorderRng::DOMAIN` cannot hide
/// behind a test helper that re-derives it.
#[test]
fn known_answers_do_not_depend_on_the_crate_constant() {
    const TAG: &[u8] = b"geo-aware-leader-schedule";
    let cases: [(u64, [u8; 32], u64); 3] = [
        (
            0,
            [
                0x2d, 0x3a, 0x04, 0x75, 0x5b, 0x2d, 0x2a, 0x91, 0xb7, 0xc7, 0x03, 0x33, 0x0b, 0xe7,
                0xb4, 0xee, 0x7f, 0x12, 0xc5, 0xd6, 0x1e, 0x69, 0x97, 0x8c, 0x3c, 0xa3, 0x0c, 0x93,
                0x24, 0x4a, 0xae, 0x30,
            ],
            0x0d0c_502c_a633_d203,
        ),
        (
            13,
            [
                0xdd, 0x31, 0x4d, 0xc7, 0xe2, 0xb1, 0xf8, 0xc2, 0xe1, 0x33, 0x3b, 0x04, 0x5d, 0x4e,
                0xcd, 0x28, 0xb1, 0xdb, 0x34, 0xed, 0x60, 0xcd, 0xe7, 0xd4, 0x43, 0xff, 0xab, 0x2c,
                0x74, 0x01, 0x20, 0x16,
            ],
            0x435c_9845_f33c_e260,
        ),
        (
            1099,
            [
                0x82, 0xb0, 0x21, 0x27, 0xb1, 0x3f, 0x84, 0xef, 0x8f, 0x78, 0xd4, 0x04, 0x3f, 0x28,
                0x22, 0x35, 0x90, 0x41, 0x3a, 0x9e, 0xa5, 0xe9, 0x64, 0xe6, 0x0d, 0xfd, 0x83, 0x7c,
                0xeb, 0x08, 0xc6, 0xe4,
            ],
            0x430c_628b_0807_521a,
        ),
    ];
    for (epoch, expected_key, first) in cases {
        let mut h = Sha256::new();
        h.update(TAG);
        h.update(epoch.to_le_bytes());
        let key: [u8; 32] = h.finalize().into();
        assert_eq!(key, expected_key, "key for epoch {epoch}");
        let mut rng = ReorderRng::from_epoch(epoch);
        assert_eq!(rng.next_u64(), first, "first word for epoch {epoch}");
    }
}

#[test]
fn rejection_vector_is_exact() {
    // n = 2^63 + 1 rejects about half the draws. These eight values and the
    // nine rejected draws were computed independently of this crate.
    const EXPECTED: [u64; 8] = [
        2_426_960_962_299_785_520,
        8_715_665_437_423_868_552,
        2_099_301_117_363_977_135,
        6_628_988_739_191_264_227,
        7_329_920_016_045_973_414,
        7_491_228_052_261_411_304,
        993_840_432_481_359_982,
        7_271_922_884_440_751_595,
    ];
    let n = (1u64 << 63) + 1;
    let mut rng = ReorderRng::from_epoch(13);
    let mut rejected = 0;
    for expected in EXPECTED {
        let (v, attempts) = rng.roll_counted(n);
        assert_eq!(v, expected);
        rejected += attempts - 1;
    }
    assert_eq!(rejected, 9);
}

#[test]
fn acceptance_boundary_is_inclusive() {
    assert!(accept(0, 0));
    assert!(accept(7, 7), "a draw equal to the zone must be accepted");
    assert!(!accept(8, 7));
    assert!(accept(u64::MAX, u64::MAX));
}

fn seed(epoch: u64) -> [u8; 32] {
    let mut h = Sha256::new();
    h.update(ReorderRng::DOMAIN);
    h.update(epoch.to_le_bytes());
    h.finalize().into()
}

#[test]
fn keystream_matches_rand_chacha() {
    for epoch in [0u64, 1, 13, 675, 1038, 1099, u32::MAX as u64, u64::MAX] {
        let mut ours = ReorderRng::from_epoch(epoch);
        let mut theirs = ChaCha20Rng::from_seed(seed(epoch));
        for i in 0..1024 {
            assert_eq!(
                ours.next_u64(),
                theirs.next_u64(),
                "epoch {epoch}, word {i}"
            );
        }
    }
}

#[test]
fn roll_matches_uniform_u64() {
    let ns = [
        1u64,
        2,
        3,
        4,
        5,
        7,
        8,
        10,
        16,
        100,
        1000,
        432_000,
        (1 << 32) - 1,
        1 << 32,
        u64::MAX / 3,
        u64::MAX - 1,
        u64::MAX,
    ];
    for epoch in [3u64, 13, 1099] {
        for &n in &ns {
            let mut ours = ReorderRng::from_epoch(epoch);
            let mut theirs = ChaCha20Rng::from_seed(seed(epoch));
            let dist = Uniform::new(0u64, n);
            for i in 0..500 {
                assert_eq!(
                    ours.roll(n),
                    theirs.sample(dist),
                    "epoch {epoch}, n {n}, draw {i}"
                );
            }
        }
    }
}

#[test]
fn roll_rejection_path_is_exercised() {
    // Moduli just above 2^63 leave a rejection zone of about half the word
    // space, so the retry loop in `roll` actually runs.
    let mut rejections = 0usize;
    let mut rng = ReorderRng::from_epoch(11);
    for n in [
        (1u64 << 63) + 1,
        (1u64 << 63) + (1u64 << 62),
        3 * (1u64 << 62) + 1,
        (u64::MAX / 2) + 2,
    ] {
        for _ in 0..200 {
            let (v, attempts) = rng.roll_counted(n);
            assert!(v < n);
            if attempts > 1 {
                rejections += 1;
            }
        }
    }
    assert!(
        rejections > 50,
        "expected many rejected draws, saw {rejections}"
    );
}

#[test]
fn roll_stays_in_range() {
    let mut rng = ReorderRng::from_epoch(7);
    for n in [1u64, 2, 3, 9, 1000, u64::MAX] {
        for _ in 0..1000 {
            assert!(rng.roll(n) < n);
        }
    }
}

#[test]
fn shuffle_matches_fisher_yates_with_uniform() {
    // Same algorithm, driven by the reference sampler, must give the same
    // permutation for the same stream position.
    for len in [0usize, 1, 2, 3, 5, 17, 64] {
        let mut ours = ReorderRng::from_epoch(2024);
        let mut theirs = ChaCha20Rng::from_seed(seed(2024));

        let mut a: Vec<u32> = (0..len as u32).collect();
        ours.shuffle(&mut a);

        let mut b: Vec<u32> = (0..len as u32).collect();
        for i in (1..len).rev() {
            let j = theirs.sample(Uniform::new(0u64, i as u64 + 1)) as usize;
            b.swap(i, j);
        }
        assert_eq!(a, b, "len {len}");
    }
}
