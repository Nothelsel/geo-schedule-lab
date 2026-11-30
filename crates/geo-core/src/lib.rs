//! SIMD-0675: geo-aware leader schedule.
//!
//! The crate implements the radius of each validator, the reordering of a base
//! leader schedule, and (for simulation and conformance) the Agave
//! stake-weighted base schedule sampler, [`base_schedule`]. The reorder takes
//! the base schedule as an input, so it can be tested against any base
//! schedule, produced by Agave, Firedancer or a simulation.
//!
//! Determinism is the whole point: the output is a pure function of
//! `(base schedule, stake, location, epoch, parameters)`.

mod chacha;

use sha2::{Digest, Sha256};

pub use chacha::ChaCha20;

/// A validator location: Earth-centered, Earth-fixed coordinates in meters,
/// as registered by SIMD-0674.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Location {
    pub x: i32,
    pub y: i32,
    pub z: i32,
}

impl Location {
    pub const fn new(x: i32, y: i32, z: i32) -> Self {
        Self { x, y, z }
    }
}

/// Squared chord distance in square meters, the `dist2` of SIMD-0674.
///
/// Coordinates are bounded by the Earth radius, so each squared difference is
/// below `(2 * 6.4e6)^2`, and the sum fits comfortably in a `u64`.
pub fn dist2(a: &Location, b: &Location) -> u64 {
    let dx = a.x as i64 - b.x as i64;
    let dy = a.y as i64 - b.y as i64;
    let dz = a.z as i64 - b.z as i64;
    (dx * dx + dy * dy + dz * dz) as u64
}

/// Largest allowed absolute value of any coordinate, per SIMD-0674: the WGS84
/// semi-major axis plus one meter.
pub const MAX_COORD: i32 = 6_378_138;

const A2: u64 = 40_680_631_590_769; // a^2, WGS84 semi-major axis squared
const K: u64 = 442; // round((a^2 - b^2) / b^2 * 2^16)
const TOL: u64 = 12_756_274_000; // about 2 * a * 1000, a 1 km margin

/// `q` of the SIMD-0674 validity check. Requires `|x|,|y|,|z| <= MAX_COORD`
/// to be free of overflow; callers must check the bound first.
pub fn surface_q(l: &Location) -> u64 {
    let x = l.x as i64;
    let y = l.y as i64;
    let z = l.z as i64;
    let z2 = (z * z) as u64;
    let xy = (x * x + y * y) as u64;
    xy + z2 + ((K * z2) >> 16)
}

/// The SIMD-0674 validity check: the point must lie within one kilometer of
/// the WGS84 ellipsoid, and each component must be inside the coordinate
/// bound. Computed in exact integer arithmetic.
pub fn is_valid_location(l: &Location) -> bool {
    for c in [l.x, l.y, l.z] {
        if (c as i64).unsigned_abs() > MAX_COORD as u64 {
            return false;
        }
    }
    surface_q(l).abs_diff(A2) <= TOL
}

/// One validator in the active set used to compute a schedule.
#[derive(Clone, Copy, Debug)]
pub struct Validator {
    /// Stake in lamports. Zero-stake validators must not be passed in.
    pub stake: u64,
    pub location: Location,
}

/// Stake floor as an exact fraction, `num / den`. SIMD-0675 uses 10%, i.e.
/// `Fraction::new(10, 100)`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Fraction {
    num: u64,
    den: u64,
}

impl Fraction {
    /// `num / den` must be a fraction in `(0, 1]`, with `den` inside the
    /// `u32` range: `total * num` and `acc * den` are then bounded by 2^96 for
    /// any 64-bit stake table, so the radius comparison cannot overflow.
    pub const fn new(num: u64, den: u64) -> Self {
        assert!(num > 0 && num <= den, "the fraction must be in (0, 1]");
        assert!(den <= u32::MAX as u64, "denominator must fit in a u32");
        Self { num, den }
    }
}

pub const SIMD_STAKE_FLOOR: Fraction = Fraction::new(10, 100);
pub const SIMD_RUN_LENGTH: usize = 3;

/// Parameters of the reordering step.
#[derive(Clone, Copy, Debug)]
pub struct Params {
    /// `RUN_LENGTH`: leaders per bin. Must be at least 1.
    pub run_length: usize,
    /// `STAKE_FLOOR`: minimum stake diversity per bin.
    pub stake_floor: Fraction,
}

impl Default for Params {
    fn default() -> Self {
        Self {
            run_length: SIMD_RUN_LENGTH,
            stake_floor: SIMD_STAKE_FLOOR,
        }
    }
}

impl Params {
    pub fn with_run_length(run_length: usize) -> Self {
        assert!(run_length >= 1, "RUN_LENGTH must be at least 1");
        Self {
            run_length,
            ..Self::default()
        }
    }
}

/// Radius of every validator: the smallest distance `DIST` such that the stake
/// within `DIST` (the validator included) reaches `stake_floor` of the total.
///
/// Ties on distance are included wholesale, which is what makes the result
/// deterministic and independent of the sort order.
pub fn radii(validators: &[Validator], stake_floor: Fraction) -> Vec<u64> {
    assert!(!validators.is_empty(), "no validators");
    let total: u128 = validators.iter().map(|v| v.stake as u128).sum();
    let target = total * stake_floor.num as u128;

    let mut out = vec![0u64; validators.len()];
    let mut order: Vec<(u64, u64)> = Vec::with_capacity(validators.len());
    for (i, v) in validators.iter().enumerate() {
        order.clear();
        for u in validators.iter() {
            order.push((dist2(&v.location, &u.location), u.stake));
        }
        order.sort_unstable_by_key(|&(d, _)| d);

        let mut acc: u128 = 0;
        let mut idx = order.len() - 1;
        for (k, &(_d, stake)) in order.iter().enumerate() {
            acc += stake as u128;
            if acc * stake_floor.den as u128 >= target {
                idx = k;
                break;
            }
        }
        out[i] = order[idx].0;
    }
    out
}

/// The reorder PRNG of SIMD-0675: ChaCha20 keyed with
/// `SHA-256("geo-aware-leader-schedule" || epoch_le_u64)`.
pub struct ReorderRng {
    inner: ChaCha20,
}

impl ReorderRng {
    pub const DOMAIN: &'static [u8] = b"geo-aware-leader-schedule";

    pub fn from_epoch(epoch: u64) -> Self {
        let mut h = Sha256::new();
        h.update(Self::DOMAIN);
        h.update(epoch.to_le_bytes());
        let key: [u8; 32] = h.finalize().into();
        Self {
            inner: ChaCha20::new(key),
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        self.inner.next_u64()
    }

    /// Uniform integer in `[0, n)`, matching `rand 0.7`'s `Uniform<u64>`.
    pub fn roll(&mut self, n: u64) -> u64 {
        self.roll_counted(n).0
    }

    /// Same as [`roll`](Self::roll), also returning the number of 64-bit
    /// words drawn, so that callers can observe the rejection path.
    pub fn roll_counted(&mut self, n: u64) -> (u64, usize) {
        assert!(n > 0, "roll(0) is undefined");
        let zone = u64::MAX - ((u64::MAX - n + 1) % n);
        let mut attempts = 0usize;
        loop {
            attempts += 1;
            let v = self.next_u64() as u128;
            let p = v * n as u128;
            let lo = p as u64;
            let hi = (p >> 64) as u64;
            if accept(lo, zone) {
                return (hi, attempts);
            }
        }
    }

    /// Fisher-Yates shuffle, as specified: `for i in (2..=len).rev()`.
    pub fn shuffle<T>(&mut self, a: &mut [T]) {
        for i in (1..a.len()).rev() {
            let j = self.roll(i as u64 + 1) as usize;
            a.swap(i, j);
        }
    }
}

/// Acceptance test of the rejection sampling: the closed interval `[0, zone]`
/// is kept, so a draw whose low word equals `zone` is accepted. This is the
/// boundary that distinguishes `<=` from `<`; it is exposed for testing.
#[inline]
pub fn accept(lo: u64, zone: u64) -> bool {
    lo <= zone
}

/// `rand 0.7`-compatible uniform draw over any 64-bit stream, used by the
/// base-schedule sampler in the golden test. Returns the value and the number
/// of words drawn.
pub fn roll_uniform(next: &mut impl FnMut() -> u64, n: u64) -> (u64, usize) {
    assert!(n > 0, "roll(0) is undefined");
    let zone = u64::MAX - ((u64::MAX - n + 1) % n);
    let mut attempts = 0usize;
    loop {
        attempts += 1;
        let v = next() as u128;
        let p = v * n as u128;
        let lo = p as u64;
        let hi = (p >> 64) as u64;
        if accept(lo, zone) {
            return (hi, attempts);
        }
    }
}

/// Reorder a base schedule according to SIMD-0675.
///
/// Returns the reordered schedule and, for every window, the id of the bin it
/// was flushed from. Two consecutive windows share an id exactly when they
/// were emitted by the same run.
///
/// `base[i]` is the validator that leads window `i`; values must be valid
/// indices into `validators`. With `run_length == 1` the base schedule is
/// returned unchanged, every window gets its own id, and no random value is
/// drawn.
pub fn reorder_binned(
    base: &[u32],
    validators: &[Validator],
    radii: &[u64],
    epoch: u64,
    params: Params,
) -> (Vec<u32>, Vec<u32>) {
    assert_eq!(validators.len(), radii.len(), "one radius per validator");
    assert!(params.run_length >= 1, "run_length must be at least 1");
    assert!(
        base.len() <= u32::MAX as usize,
        "the schedule must fit in u32 ids"
    );
    for &l in base {
        assert!((l as usize) < validators.len(), "leader index out of range");
    }
    if params.run_length == 1 || base.is_empty() {
        let ids = (0..base.len() as u32).collect();
        return (base.to_vec(), ids);
    }

    struct Bin {
        anchor: u32,
        id: u32,
    }

    fn flush(
        rng: &mut ReorderRng,
        bins: &mut Vec<Bin>,
        members: &mut Vec<Vec<u32>>,
        b: usize,
        out: &mut Vec<u32>,
        ids: &mut Vec<u32>,
    ) {
        let id = bins[b].id;
        let mut m = std::mem::take(&mut members[b]);
        rng.shuffle(&mut m);
        ids.resize(ids.len() + m.len(), id);
        out.extend_from_slice(&m);
        bins.remove(b);
        members.remove(b);
    }

    let mut rng = ReorderRng::from_epoch(epoch);
    let mut out: Vec<u32> = Vec::with_capacity(base.len());
    let mut ids: Vec<u32> = Vec::with_capacity(base.len());
    let mut bins: Vec<Bin> = Vec::new();
    let mut members: Vec<Vec<u32>> = Vec::new();
    let mut near: Vec<usize> = Vec::new();
    let mut next_id: u32 = 0;

    for &l in base {
        near.clear();
        for (b, bin) in bins.iter().enumerate() {
            let a = bin.anchor;
            let d = dist2(
                &validators[l as usize].location,
                &validators[a as usize].location,
            );
            if d <= radii[a as usize].max(radii[l as usize]) {
                near.push(b);
            }
        }
        let b = if near.is_empty() {
            bins.push(Bin {
                anchor: l,
                id: next_id,
            });
            next_id += 1;
            // A caller may pass a RUN_LENGTH far larger than any real bin; do
            // not reserve it up front.
            members.push(Vec::with_capacity(params.run_length.min(64)));
            bins.len() - 1
        } else {
            near[rng.roll(near.len() as u64) as usize]
        };

        members[b].push(l);
        if members[b].len() == params.run_length {
            flush(&mut rng, &mut bins, &mut members, b, &mut out, &mut ids);
        }
    }

    // Tail: shuffle the order of the open bins, then each bin's members. The
    // bins are not removed here, so the shuffled indices stay valid.
    let mut order: Vec<usize> = (0..bins.len()).collect();
    rng.shuffle(&mut order);
    for b in order {
        let id = bins[b].id;
        let mut m = std::mem::take(&mut members[b]);
        rng.shuffle(&mut m);
        ids.resize(ids.len() + m.len(), id);
        out.extend_from_slice(&m);
    }
    debug_assert_eq!(out.len(), base.len());
    debug_assert_eq!(ids.len(), base.len());
    (out, ids)
}

/// Reorder a base schedule, returning only the schedule.
pub fn reorder(
    base: &[u32],
    validators: &[Validator],
    radii: &[u64],
    epoch: u64,
    params: Params,
) -> Vec<u32> {
    reorder_binned(base, validators, radii, epoch, params).0
}

/// Convenience wrapper: radii then reorder.
pub fn schedule(base: &[u32], validators: &[Validator], epoch: u64, params: Params) -> Vec<u32> {
    let r = radii(validators, params.stake_floor);
    reorder(base, validators, &r, epoch, params)
}

/// Agave's stake-weighted leader schedule sampler, one leader per 4-slot
/// window (`agave/leader-schedule/src/lib.rs`, `stake_weighted_slot_leaders`).
///
/// `entries` are `(sort key, stake)` pairs; the sort key is the 32-byte vote
/// account address (the schedule has been vote-keyed since SIMD-0180). The
/// pairs are sorted by stake descending then key descending, exact duplicates
/// are removed, zero-stake entries are dropped (Agave filters `stake > 0`
/// before sorting), and `windows` leaders are drawn with a ChaCha20 stream
/// keyed with the epoch in little-endian over 24 zero bytes and the
/// `rand 0.7` `WeightedIndex` rule.
///
/// Returns, for every window, the index of the winning entry in `entries`.
/// Of several exactly equal `(key, stake)` entries the lowest index is kept.
///
/// # Panics
/// If no entry has a positive stake, or the total stake overflows a `u64`
/// (Agave returns an error in both cases).
pub fn base_schedule(entries: &[([u8; 32], u64)], epoch: u64, windows: usize) -> Vec<u32> {
    assert!(
        entries.len() <= u32::MAX as usize,
        "entries must fit in u32 ids"
    );
    let mut order: Vec<usize> = (0..entries.len()).filter(|&i| entries[i].1 > 0).collect();
    order.sort_by(|&a, &b| {
        entries[b]
            .1
            .cmp(&entries[a].1)
            .then(entries[b].0.cmp(&entries[a].0))
            .then(a.cmp(&b))
    });
    order.dedup_by(|b, a| entries[*a] == entries[*b]);
    assert!(!order.is_empty(), "no entry with a positive stake");

    let mut cumulative = Vec::with_capacity(order.len());
    let mut acc = 0u64;
    for &i in &order {
        acc = acc
            .checked_add(entries[i].1)
            .expect("total stake overflows u64");
        cumulative.push(acc);
    }

    let mut key = [0u8; 32];
    key[..8].copy_from_slice(&epoch.to_le_bytes());
    let mut rng = ChaCha20::new(key);
    let mut out = Vec::with_capacity(windows);
    for _ in 0..windows {
        let (r, _) = roll_uniform(&mut || rng.next_u64(), acc);
        out.push(order[cumulative.partition_point(|&c| c <= r)] as u32);
    }
    out
}
