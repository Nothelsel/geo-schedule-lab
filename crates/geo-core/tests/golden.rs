//! Firedancer's `test_golden()` reproduced end to end.
//!
//! The reference test (`src/flamenco/leaders/test_leaders_geo.c`) builds a base
//! schedule from the first 300 records of `epoch-stakes-454.bin`, with locations
//! from `city_loc(i)`, for epoch 13 over 108,000 windows, reorders it, and
//! compares the SHA-256 of the result with a constant. If this test passes, the
//! crate agrees with Firedancer's implementation of SIMD-0675 (not activated),
//! bit for bit, on the reference fixture.

use geo_core::{Params, ReorderRng, Validator};
use sha2::{Digest, Sha256};

const FIXTURE: &[u8] = include_bytes!("fixtures/epoch-stakes-454-300.bin");
const GOLDEN: [u8; 32] = [
    0xf4, 0x56, 0xaf, 0x83, 0x04, 0x0d, 0xa5, 0xc6, 0x79, 0xc4, 0x32, 0x2a, 0x15, 0x9f, 0x00, 0x4e,
    0x3d, 0x5f, 0xc4, 0x76, 0x37, 0xb3, 0x07, 0xd1, 0xc0, 0x2c, 0x27, 0xd0, 0xcc, 0x14, 0xe6, 0x39,
];

const CITY: [(i32, i32, i32); 8] = [
    (4_051_542, 618_526, 4_870_645),
    (3_977_778, 0, 4_969_055),
    (1_333_729, -4_654_333, 4_138_065),
    (-3_955_214, 3_355_452, 3_699_409),
    (-4_646_017, 2_553_114, -3_534_483),
    (4_017_263, -4_252_595, -2_532_673),
    (-1_523_141, 6_191_788, 149_262),
    (1_074_501, -4_842_760, 3_995_767),
];

fn city_loc(i: usize) -> (i32, i32, i32) {
    let (x, y, z) = CITY[i % 8];
    (x + 7 * ((i / 8) % 41) as i32, y, z)
}

/// Firedancer's base schedule, via the library sampler. The fixture is already
/// in FD's order (stake then key, descending), which is the order the library
/// sorts into, so the two agree.
fn base_schedule(stakes: &[u64], keys: &[[u8; 32]], epoch: u64, windows: usize) -> Vec<u32> {
    let entries: Vec<([u8; 32], u64)> = keys.iter().copied().zip(stakes.iter().copied()).collect();
    geo_core::base_schedule(&entries, epoch, windows)
}

fn parse_fixture() -> (Vec<u64>, Vec<[u8; 32]>, Vec<Validator>) {
    // FD record layout is `fd_stake_weight`: 32-byte key, then u64 stake.
    assert_eq!(FIXTURE.len(), 300 * 40);
    let mut stakes = Vec::with_capacity(300);
    let mut keys = Vec::with_capacity(300);
    let mut validators = Vec::with_capacity(300);
    for i in 0..300 {
        let rec = &FIXTURE[i * 40..(i + 1) * 40];
        let key: [u8; 32] = rec[..32].try_into().unwrap();
        let stake = u64::from_le_bytes(rec[32..40].try_into().unwrap());
        keys.push(key);
        stakes.push(stake);
        let (x, y, z) = city_loc(i);
        validators.push(Validator {
            stake,
            location: geo_core::Location::new(x, y, z),
        });
    }
    (stakes, keys, validators)
}

fn schedule_hash(schedule: &[u32]) -> [u8; 32] {
    let mut h = Sha256::new();
    for &v in schedule {
        h.update(v.to_le_bytes());
    }
    h.finalize().into()
}

#[test]
fn firedancer_golden_vector() {
    let (stakes, keys, validators) = parse_fixture();
    let base = base_schedule(&stakes, &keys, 13, 108_000);

    // The base schedule itself must differ from the reordered one, otherwise
    // the golden value could be a statement about the base schedule.
    let radii = geo_core::radii(&validators, geo_core::SIMD_STAKE_FLOOR);
    let geo = geo_core::reorder(&base, &validators, &radii, 13, Params::with_run_length(7));
    assert_ne!(base, geo);

    assert_eq!(
        schedule_hash(&geo),
        GOLDEN,
        "SHA-256 of the reordered schedule at RUN_LENGTH 7"
    );
}

#[test]
fn base_schedule_hash_is_pinned() {
    // The base schedule is not reordered here: its hash pins the sampler on
    // its own, so a golden failure can be attributed to the sampler or to the
    // reorder instead of being an opaque mismatch.
    let (stakes, keys, _) = parse_fixture();
    let base = base_schedule(&stakes, &keys, 13, 108_000);
    assert_eq!(
        schedule_hash(&base),
        [
            0xb9, 0xcb, 0xcc, 0x5d, 0xa4, 0x5e, 0xf7, 0xba, 0x2e, 0xff, 0xaa, 0x06, 0x59, 0x91,
            0x2f, 0x8b, 0x1c, 0x3b, 0x3a, 0x7a, 0x3b, 0xbe, 0x40, 0x75, 0x1f, 0x7e, 0xfa, 0x06,
            0xc0, 0xed, 0x24, 0xa2,
        ],
        "SHA-256 of the base schedule for epoch 13"
    );
}

#[test]
fn epoch_seed_changes_the_reorder() {
    let (stakes, keys, validators) = parse_fixture();
    let base = base_schedule(&stakes, &keys, 13, 5_000);
    let radii = geo_core::radii(&validators, geo_core::SIMD_STAKE_FLOOR);
    let a = geo_core::reorder(&base, &validators, &radii, 13, Params::default());
    let b = geo_core::reorder(&base, &validators, &radii, 14, Params::default());
    assert_ne!(a, b);
    let _ = ReorderRng::from_epoch(13);
}
