//! `geosched sweep`: run statistics over many synthetic epochs, run lengths
//! and stake floors, with optional adversary injection. See `docs/sweep.md`.
//!
//! Everything that decides a schedule is integer arithmetic in `geo-core`.
//! Floating point appears only in the geodesic conversions (injection
//! location, great-circle kilometers) and in the summary statistics.
//!
//! Determinism: tasks `(run length, floor, seed)` run in parallel in chunks;
//! each chunk is folded into the integer accumulators and written to the
//! streaming outputs sequentially in task order, so the files do not depend on
//! the number of threads.

use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Instant;

use geo_core::{
    base_schedule, dist2, is_valid_location, radii, reorder, Fraction, Location, Params, Validator,
};
use rayon::prelude::*;
use sha2::{Digest, Sha256};

use crate::snapshot::{b58_decode32, Snapshot};

/// Mean Earth radius, meters, for great-circle distances.
const EARTH_R: f64 = 6_371_008.8;
/// WGS84 (SIMD-0674): semi-major axis and first eccentricity squared.
const WGS84_A: f64 = 6_378_137.0;
const WGS84_E2: f64 = 6.694_379_990_14e-3;
/// Run-length histogram buckets: lengths 1..=8 and 9 or more.
pub const BUCKETS: usize = 9;
/// Thresholds reported: runs of at least `K_MIN..=K_MAX` windows.
pub const K_MIN: usize = 2;
pub const K_MAX: usize = 8;
const NK: usize = K_MAX - K_MIN + 1;
const DEFAULT_WINDOWS: usize = 108_000;
/// Percent resolution of `--inject`: micro-percent, 100% = `PCT_SCALE`.
const PCT_SCALE: u128 = 100_000_000;
const INJECT_DOMAIN: &[u8] = b"geosched-inject-v1";

// ---------------------------------------------------------------- options

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RunLen {
    /// The stake-weighted base schedule, no reorder: the random baseline.
    Base,
    N(usize),
}

impl RunLen {
    fn label(self) -> String {
        match self {
            RunLen::Base => "base".to_string(),
            RunLen::N(n) => n.to_string(),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Grouping {
    /// One entity per vote account (schema 1: per key).
    Validator,
    /// One entity per node identity.
    Identity,
    /// A named group of the snapshot (`operator`, `hosting`, `family`, ...).
    Group(String),
}

impl Grouping {
    fn name(&self) -> &str {
        match self {
            Grouping::Validator => "validator",
            Grouping::Identity => "identity",
            Grouping::Group(g) => g,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Inject {
    pub name: String,
    /// Percent of the total stake after injection, in micro-percent.
    pub pct_micro: u64,
    pub lat: f64,
    pub lon: f64,
}

#[derive(Debug)]
pub struct Config {
    pub snapshot: PathBuf,
    pub run_lengths: Vec<RunLen>,
    pub floors: Vec<(u64, u64)>,
    pub seeds: u64,
    pub seed_start: u64,
    pub include_real: bool,
    pub groupings: Vec<Grouping>,
    pub injects: Vec<Inject>,
    pub drop_km: Option<f64>,
    pub windows: Option<usize>,
    pub out: PathBuf,
    pub global_out: Option<PathBuf>,
    pub per_seed_out: Option<PathBuf>,
    pub schedule_out: Option<PathBuf>,
    pub hist: Vec<String>,
    pub hist_grouping: Option<String>,
    pub hist_out: Option<PathBuf>,
}

const KNOWN_GROUPS: [&str; 6] = ["operator", "hosting", "family", "country", "metro", "group"];

fn parse_grouping(s: &str) -> Result<Grouping, String> {
    match s {
        "validator" => Ok(Grouping::Validator),
        "identity" => Ok(Grouping::Identity),
        g if KNOWN_GROUPS.contains(&g) => Ok(Grouping::Group(g.to_string())),
        other => Err(format!(
            "unknown grouping {other:?}: use validator, identity, {}",
            KNOWN_GROUPS.join(", ")
        )),
    }
}

/// `PCT` as an exact decimal with at most 6 decimals, in micro-percent.
fn parse_pct_micro(s: &str) -> Result<u64, String> {
    let (int, frac) = s.split_once('.').unwrap_or((s, ""));
    if int.is_empty()
        || frac.len() > 6
        || !int.bytes().all(|c| c.is_ascii_digit())
        || !frac.bytes().all(|c| c.is_ascii_digit())
        || int.len() > 3
    {
        return Err(format!(
            "bad percentage {s:?}: expected digits with at most 6 decimals"
        ));
    }
    let mut v: u64 = int.parse().map_err(|_| format!("bad percentage {s:?}"))?;
    v *= 1_000_000;
    let mut f = frac.to_string();
    while f.len() < 6 {
        f.push('0');
    }
    v += f
        .parse::<u64>()
        .map_err(|_| format!("bad percentage {s:?}"))?;
    if v == 0 || v as u128 >= PCT_SCALE {
        return Err(format!("percentage {s:?} must be in (0, 100)"));
    }
    Ok(v)
}

pub fn parse_inject(s: &str) -> Result<Inject, String> {
    let mut it = s.splitn(3, ':');
    let (Some(name), Some(pct), Some(loc)) = (it.next(), it.next(), it.next()) else {
        return Err(format!("--inject {s:?}: expected NAME:PCT:LAT,LON"));
    };
    if name.is_empty()
        || !name
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_.-".contains(&c))
    {
        return Err(format!(
            "--inject name {name:?}: use letters, digits, '_', '.', '-'"
        ));
    }
    let (lat, lon) = loc
        .split_once(',')
        .ok_or_else(|| format!("--inject {s:?}: expected LAT,LON"))?;
    let lat: f64 = lat
        .trim()
        .parse()
        .map_err(|_| format!("bad latitude {lat:?}"))?;
    let lon: f64 = lon
        .trim()
        .parse()
        .map_err(|_| format!("bad longitude {lon:?}"))?;
    if !(-90.0..=90.0).contains(&lat) || !(-180.0..=180.0).contains(&lon) {
        return Err(format!("--inject {s:?}: latitude/longitude out of range"));
    }
    Ok(Inject {
        name: name.to_string(),
        pct_micro: parse_pct_micro(pct)?,
        lat,
        lon,
    })
}

fn parse_floor(s: &str) -> Result<(u64, u64), String> {
    let (n, d) = s
        .split_once('/')
        .ok_or_else(|| format!("bad stake floor {s:?}: expected NUM/DEN"))?;
    let (n, d): (u64, u64) = (
        n.parse().map_err(|_| format!("bad stake floor {s:?}"))?,
        d.parse().map_err(|_| format!("bad stake floor {s:?}"))?,
    );
    if n == 0 || n > d || d > u32::MAX as u64 {
        return Err(format!(
            "stake floor {s:?} must satisfy 0 < NUM <= DEN <= 2^32-1"
        ));
    }
    Ok((n, d))
}

fn parse_run_length(s: &str) -> Result<RunLen, String> {
    if s == "base" {
        return Ok(RunLen::Base);
    }
    let n: usize = s.parse().map_err(|_| format!("bad run length {s:?}"))?;
    if !(1..=10_000_000).contains(&n) {
        return Err("run lengths must be 'base' or between 1 and 10,000,000".into());
    }
    Ok(RunLen::N(n))
}

fn dedup_keep_order<T: PartialEq + Clone>(v: Vec<T>) -> Vec<T> {
    let mut out: Vec<T> = Vec::new();
    for x in v {
        if !out.contains(&x) {
            out.push(x);
        }
    }
    out
}

pub fn parse_args(args: &[String]) -> Result<Config, String> {
    let mut snapshot = None;
    let mut out = None;
    let mut run_lengths = "base,1,3,5,7".to_string();
    let mut floors = "1/10".to_string();
    let mut group_by = "validator,operator,hosting,family".to_string();
    let mut seeds = 20u64;
    let mut seed_start = 1_000_000u64;
    let mut include_real = false;
    let mut injects = Vec::new();
    let mut drop_km: Option<f64> = None;
    let mut windows = None;
    let mut global_out = None;
    let mut per_seed_out = None;
    let mut schedule_out = None;
    let mut hist = Vec::new();
    let mut hist_grouping = None;
    let mut hist_out = None;

    let mut i = 0;
    while i < args.len() {
        let flag = args[i].as_str();
        if flag == "--include-real" {
            include_real = true;
            i += 1;
            continue;
        }
        let val = args
            .get(i + 1)
            .ok_or_else(|| format!("{flag} needs a value"))?
            .clone();
        match flag {
            "--snapshot" => snapshot = Some(PathBuf::from(val)),
            "--out" => out = Some(PathBuf::from(val)),
            "--global-out" => global_out = Some(PathBuf::from(val)),
            "--per-seed-out" => per_seed_out = Some(PathBuf::from(val)),
            "--schedule-out" => schedule_out = Some(PathBuf::from(val)),
            "--hist-out" => hist_out = Some(PathBuf::from(val)),
            "--run-length" => run_lengths = val,
            "--stake-floor" => floors = val,
            "--group-by" => group_by = val,
            "--seeds" => seeds = val.parse().map_err(|_| format!("bad --seeds {val:?}"))?,
            "--seed-start" => {
                seed_start = val
                    .parse()
                    .map_err(|_| format!("bad --seed-start {val:?}"))?
            }
            "--windows" => {
                let w: usize = val.parse().map_err(|_| format!("bad --windows {val:?}"))?;
                if w < 2 {
                    return Err("--windows must be at least 2".into());
                }
                windows = Some(w);
            }
            "--inject" => injects.push(parse_inject(&val)?),
            "--drop-within-km" => {
                let d: f64 = val
                    .parse()
                    .map_err(|_| format!("bad --drop-within-km {val:?}"))?;
                if !(d.is_finite() && d >= 0.0) {
                    return Err("--drop-within-km must be a non-negative number".into());
                }
                drop_km = Some(d);
            }
            "--hist" => hist.extend(val.split(',').map(str::to_string)),
            "--hist-grouping" => hist_grouping = Some(val),
            other => return Err(format!("unknown argument: {other}")),
        }
        i += 2;
    }

    let run_lengths = dedup_keep_order(
        run_lengths
            .split(',')
            .map(parse_run_length)
            .collect::<Result<Vec<_>, _>>()?,
    );
    let floors = dedup_keep_order(
        floors
            .split(',')
            .map(parse_floor)
            .collect::<Result<Vec<_>, _>>()?,
    );
    let mut groupings = dedup_keep_order(
        group_by
            .split(',')
            .map(parse_grouping)
            .collect::<Result<Vec<_>, _>>()?,
    );
    if let Some(g) = &hist_grouping {
        let g = parse_grouping(g)?;
        if !groupings.contains(&g) {
            groupings.push(g);
        }
    } else if !hist.is_empty() {
        return Err("--hist needs --hist-grouping".into());
    }
    if !hist.is_empty() && hist_out.is_none() {
        return Err("--hist needs --hist-out FILE".into());
    }
    if seeds == 0 && !include_real {
        return Err("nothing to do: --seeds 0 without --include-real".into());
    }
    if seed_start.checked_add(seeds).is_none() {
        return Err("--seed-start + --seeds overflows".into());
    }
    if drop_km.is_some() && include_real {
        return Err(
            "--drop-within-km is incompatible with --include-real: the real schedule \
             refers to the validators that would be dropped"
                .into(),
        );
    }
    if !injects.is_empty() && include_real {
        return Err(
            "--inject is incompatible with --include-real: the real schedule has no \
             windows for an injected entity, whose stake would still enter the radii \
             and the shares"
                .into(),
        );
    }
    if drop_km.is_some() && injects.is_empty() {
        return Err(
            "--drop-within-km needs at least one --inject (its first location is the center)"
                .into(),
        );
    }
    Ok(Config {
        snapshot: snapshot.ok_or("--snapshot is required")?,
        run_lengths,
        floors,
        seeds,
        seed_start,
        include_real,
        groupings,
        injects,
        drop_km,
        windows,
        out: out.ok_or("--out is required")?,
        global_out,
        per_seed_out,
        schedule_out,
        hist: dedup_keep_order(hist),
        hist_grouping,
        hist_out,
    })
}

// ------------------------------------------------------------------ world

/// The validator set a sweep runs on: the snapshot after drops and injections.
pub struct World {
    pub epoch: u64,
    pub windows: usize,
    pub validators: Vec<Validator>,
    /// `(sort key, stake)` entries for the base-schedule sampler.
    pub entries: Vec<([u8; 32], u64)>,
    pub total_stake: u64,
    pub groupings: Vec<Grouping>,
    /// `[grouping][validator] -> entity id`.
    pub entity_of: Vec<Vec<u32>>,
    pub entity_names: Vec<Vec<String>>,
    pub entity_stake: Vec<Vec<u64>>,
    /// The snapshot's real base schedule; absent after `--drop-within-km`.
    pub real_base: Option<Vec<u32>>,
    pub injected: usize,
}

/// WGS84 geodetic to ECEF at height 0, rounded to meters (SIMD-0674).
pub fn ecef(lat: f64, lon: f64) -> [i32; 3] {
    let (phi, lam) = (lat.to_radians(), lon.to_radians());
    let n = WGS84_A / (1.0 - WGS84_E2 * phi.sin().powi(2)).sqrt();
    [
        (n * phi.cos() * lam.cos()).round() as i32,
        (n * phi.cos() * lam.sin()).round() as i32,
        (n * (1.0 - WGS84_E2) * phi.sin()).round() as i32,
    ]
}

/// Sort key of a real validator: its base58 public key, or, for a snapshot
/// that uses placeholder names, the SHA-256 of the name.
fn sort_key(key: &str) -> [u8; 32] {
    b58_decode32(key).unwrap_or_else(|| Sha256::digest(key.as_bytes()).into())
}

/// Fixed key of the `index`-th injection under `name`:
/// `SHA-256("geosched-inject-v1" 0x00 name 0x00 index as u32 LE)`.
pub fn inject_key(name: &str, index: u32) -> [u8; 32] {
    let mut h = Sha256::new();
    h.update(INJECT_DOMAIN);
    h.update([0u8]);
    h.update(name.as_bytes());
    h.update([0u8]);
    h.update(index.to_le_bytes());
    h.finalize().into()
}

/// Stakes of the injections so that each holds its percentage of the total
/// after injection. With `S` the remaining real stake, `a_i` the percentages
/// (micro-percent) and `D = 100%` in the same unit, `X_i = floor(a_i * S /
/// (D - sum a))`: then `X_i / (S + sum X) = a_i / D` up to one lamport per
/// injection, and `X_i * (D - sum a) <= a_i * S < (X_i + 1) * (D - sum a)`
/// holds exactly.
pub fn injected_stakes(real_stake: u64, pct_micro: &[u64]) -> Result<Vec<u64>, String> {
    let a_sum: u128 = pct_micro.iter().map(|&a| a as u128).sum();
    if a_sum >= PCT_SCALE {
        return Err("injected percentages add up to 100% or more".into());
    }
    let den = PCT_SCALE - a_sum;
    let mut out = Vec::with_capacity(pct_micro.len());
    let mut total = real_stake as u128;
    for &a in pct_micro {
        let x = a as u128 * real_stake as u128 / den;
        if x == 0 {
            return Err("an injected stake rounds to zero lamports".into());
        }
        total += x;
        out.push(u64::try_from(x).map_err(|_| "injected stake overflows u64".to_string())?);
    }
    if total > u64::MAX as u128 {
        return Err("total stake overflows u64".into());
    }
    Ok(out)
}

/// Squared chord (m^2) of the great-circle distance `km`: a real validator is
/// dropped when `dist2 <= threshold`.
pub fn drop_threshold_dist2(km: f64) -> u64 {
    let angle = (km * 1000.0 / EARTH_R).min(std::f64::consts::PI);
    let chord = 2.0 * EARTH_R * (angle / 2.0).sin();
    (chord * chord).floor() as u64
}

fn entity_name(
    g: &Grouping,
    snap_v: Option<&crate::snapshot::SnapshotValidator>,
    inject: Option<&str>,
) -> String {
    if let Some(n) = inject {
        return format!("inject:{n}");
    }
    let v = snap_v.expect("real validator");
    match g {
        Grouping::Validator => v.key.clone(),
        Grouping::Identity => v.identity.clone(),
        Grouping::Group(name) => match v.groups.get(name) {
            Some(s) if !s.is_empty() => s.clone(),
            _ => format!("solo:{}", v.key),
        },
    }
}

pub fn build_world(
    snap: &Snapshot,
    groupings: &[Grouping],
    injects: &[Inject],
    drop_km: Option<f64>,
    windows: Option<usize>,
) -> Result<World, String> {
    snap.validate()?;
    let n_real = snap.validators.len();

    // Which real validators survive.
    let mut keep: Vec<usize> = (0..n_real).collect();
    let mut dropped = false;
    if let Some(km) = drop_km {
        let first = injects
            .first()
            .ok_or("--drop-within-km needs an injection")?;
        let [x, y, z] = ecef(first.lat, first.lon);
        let center = Location::new(x, y, z);
        let thr = drop_threshold_dist2(km);
        keep.retain(|&i| {
            let l = snap.validators[i].location;
            dist2(&Location::new(l[0], l[1], l[2]), &center) > thr
        });
        dropped = keep.len() != n_real;
        let all_stake: u128 = snap.validators.iter().map(|v| v.stake as u128).sum();
        let kept_stake: u128 = keep.iter().map(|&i| snap.validators[i].stake as u128).sum();
        eprintln!(
            "sweep: --drop-within-km {km}: dropped {} of {n_real} validators, {:.4}% of the stake{}",
            n_real - keep.len(),
            100.0 * (all_stake - kept_stake) as f64 / all_stake.max(1) as f64,
            if dropped { "" } else { " (no-op: nothing within that distance)" }
        );
        if keep.is_empty() {
            return Err("--drop-within-km removed every validator".into());
        }
    }
    let real_stake: u64 = keep.iter().map(|&i| snap.validators[i].stake).sum();

    // Injections.
    let pcts: Vec<u64> = injects.iter().map(|i| i.pct_micro).collect();
    let stakes = if injects.is_empty() {
        vec![]
    } else {
        injected_stakes(real_stake, &pcts)?
    };

    let mut validators = Vec::with_capacity(keep.len() + injects.len());
    let mut entries = Vec::with_capacity(keep.len() + injects.len());
    let mut real_snap_idx: Vec<Option<usize>> = Vec::new();
    let mut inject_name: Vec<Option<&str>> = Vec::new();
    for &i in &keep {
        let v = &snap.validators[i];
        validators.push(Validator {
            stake: v.stake,
            location: Location::new(v.location[0], v.location[1], v.location[2]),
        });
        entries.push((sort_key(&v.key), v.stake));
        real_snap_idx.push(Some(i));
        inject_name.push(None);
    }
    let mut per_name: HashMap<&str, u32> = HashMap::new();
    for (inj, &stake) in injects.iter().zip(&stakes) {
        let idx = per_name.entry(inj.name.as_str()).or_insert(0);
        let key = inject_key(&inj.name, *idx);
        *idx += 1;
        let [x, y, z] = ecef(inj.lat, inj.lon);
        let location = Location::new(x, y, z);
        if !is_valid_location(&location) {
            return Err(format!(
                "injection {} at {},{} fails the SIMD-0674 validity check",
                inj.name, inj.lat, inj.lon
            ));
        }
        validators.push(Validator { stake, location });
        entries.push((key, stake));
        real_snap_idx.push(None);
        inject_name.push(Some(inj.name.as_str()));
    }
    let total_stake: u64 = entries.iter().map(|e| e.1).sum();

    let mut entity_of = Vec::new();
    let mut entity_names = Vec::new();
    let mut entity_stake = Vec::new();
    for g in groupings {
        let mut ids: HashMap<String, u32> = HashMap::new();
        let mut names: Vec<String> = Vec::new();
        let mut stake: Vec<u64> = Vec::new();
        let mut of = Vec::with_capacity(validators.len());
        for (v, (si, inj)) in validators
            .iter()
            .zip(real_snap_idx.iter().zip(inject_name.iter()))
        {
            let name = entity_name(g, si.map(|i| &snap.validators[i]), *inj);
            let id = *ids.entry(name.clone()).or_insert_with(|| {
                names.push(name);
                stake.push(0);
                (names.len() - 1) as u32
            });
            stake[id as usize] += v.stake;
            of.push(id);
        }
        entity_of.push(of);
        entity_names.push(names);
        entity_stake.push(stake);
    }

    // The real base schedule indexes the snapshot's validators, which keep
    // their positions when nothing is dropped (injections are appended).
    let real_base = (!dropped && !snap.base.is_empty()).then(|| snap.base.clone());
    let windows = windows.unwrap_or(if snap.base.is_empty() {
        DEFAULT_WINDOWS
    } else {
        snap.base.len()
    });
    Ok(World {
        epoch: snap.epoch,
        windows,
        validators,
        entries,
        total_stake,
        groupings: groupings.to_vec(),
        entity_of,
        entity_names,
        entity_stake,
        real_base,
        injected: injects.len(),
    })
}

// -------------------------------------------------------------- statistics

/// Run statistics of one entity in one schedule.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct EntityRuns {
    pub windows: u32,
    /// `hist[i]` maximal runs of length `i + 1`; the last bucket is `>= 9`.
    pub hist: [u32; BUCKETS],
    pub max_run: u32,
}

impl EntityRuns {
    /// Maximal runs of at least `k` windows, `1 <= k <= 9`.
    pub fn runs_ge(&self, k: usize) -> u32 {
        self.hist[k - 1..].iter().sum()
    }
}

/// Count the maximal runs of consecutive windows held by the same entity.
/// `order[w]` is the validator of window `w`, `entity_of[v]` its entity.
pub fn count_runs(order: &[u32], entity_of: &[u32], n_entities: usize) -> Vec<EntityRuns> {
    let mut out = vec![EntityRuns::default(); n_entities];
    let mut cur: Option<(u32, u32)> = None; // (entity, run length so far)
    let flush = |out: &mut Vec<EntityRuns>, e: u32, len: u32| {
        let s = &mut out[e as usize];
        s.hist[(len as usize).min(BUCKETS) - 1] += 1;
        s.max_run = s.max_run.max(len);
    };
    for &v in order {
        let e = entity_of[v as usize];
        out[e as usize].windows += 1;
        cur = match cur {
            Some((ce, len)) if ce == e => Some((ce, len + 1)),
            Some((ce, len)) => {
                flush(&mut out, ce, len);
                Some((e, 1))
            }
            None => Some((e, 1)),
        };
    }
    if let Some((ce, len)) = cur {
        flush(&mut out, ce, len);
    }
    out
}

fn chord_to_km(d2: u64) -> f64 {
    let half = (d2 as f64).sqrt() / (2.0 * EARTH_R);
    2.0 * EARTH_R * half.min(1.0).asin() / 1000.0
}

#[derive(Clone, Debug, Default)]
pub struct Global {
    pub windows: usize,
    pub pairs: usize,
    pub adjacent_close: usize,
    pub km_mean: f64,
    pub km_median: f64,
    pub km_p90: f64,
}

/// Adjacent-pair statistics: share of close pairs (`dist2 <= max(r(a), r(b))`)
/// and the great-circle distance between consecutive leaders.
pub fn global_metrics(order: &[u32], validators: &[Validator], radii: &[u64]) -> Global {
    let mut g = Global {
        windows: order.len(),
        pairs: order.len().saturating_sub(1),
        ..Global::default()
    };
    let mut km: Vec<f64> = Vec::with_capacity(g.pairs);
    for w in order.windows(2) {
        let (a, b) = (w[0] as usize, w[1] as usize);
        let d2 = dist2(&validators[a].location, &validators[b].location);
        if d2 <= radii[a].max(radii[b]) {
            g.adjacent_close += 1;
        }
        km.push(chord_to_km(d2));
    }
    if !km.is_empty() {
        g.km_mean = km.iter().sum::<f64>() / km.len() as f64;
        km.sort_unstable_by(|a, b| a.total_cmp(b));
        let n = km.len();
        g.km_median = if n % 2 == 1 {
            km[n / 2]
        } else {
            (km[n / 2 - 1] + km[n / 2]) / 2.0
        };
        // Nearest rank: the smallest value with at least 90% of the pairs at or below it.
        g.km_p90 = km[(n * 9).div_ceil(10) - 1];
    }
    g
}

// -------------------------------------------------------------- aggregation

#[derive(Clone, Copy, Default)]
struct EntityAgg {
    win: u64,
    ge: [u64; NK],
    ge_sq: [u128; NK],
    mr_sum: u64,
    mr_max: u32,
    hist: [u64; BUCKETS],
}

struct Agg {
    n: u64,
    /// `[grouping][entity]`.
    ents: Vec<Vec<EntityAgg>>,
}

impl Agg {
    fn new(world: &World) -> Agg {
        Agg {
            n: 0,
            ents: world
                .entity_names
                .iter()
                .map(|n| vec![EntityAgg::default(); n.len()])
                .collect(),
        }
    }

    fn add(&mut self, runs: &[Vec<EntityRuns>]) {
        self.n += 1;
        for (g, per_entity) in runs.iter().enumerate() {
            for (e, r) in per_entity.iter().enumerate() {
                let a = &mut self.ents[g][e];
                a.win += r.windows as u64;
                for k in 0..NK {
                    let c = r.runs_ge(K_MIN + k) as u64;
                    a.ge[k] += c;
                    a.ge_sq[k] += (c as u128) * (c as u128);
                }
                a.mr_sum += r.max_run as u64;
                a.mr_max = a.mr_max.max(r.max_run);
                for (h, &c) in a.hist.iter_mut().zip(&r.hist) {
                    *h += c as u64;
                }
            }
        }
    }
}

impl EntityAgg {
    fn mean_ge(&self, k: usize, n: u64) -> f64 {
        self.ge[k] as f64 / n as f64
    }

    /// Sample standard deviation (n - 1), from exact integer sums.
    fn sd_ge(&self, k: usize, n: u64) -> f64 {
        if n < 2 {
            return 0.0;
        }
        let n = n as u128;
        let var_num = n * self.ge_sq[k] - (self.ge[k] as u128) * (self.ge[k] as u128);
        (var_num as f64 / (n * (n - 1)) as f64).sqrt()
    }
}

struct TaskResult {
    /// The evaluated schedule, kept only for `--schedule-out`.
    order: Option<Vec<u32>>,
    runs: Vec<Vec<EntityRuns>>,
    global: Global,
    max_run_by_grouping: Vec<u32>,
}

#[derive(Clone, Copy)]
struct Task {
    rl: usize,
    floor: usize,
    seed: Option<u64>,
}

fn run_task(
    world: &World,
    rls: &[RunLen],
    floors: &[(u64, u64)],
    radii: &[Vec<u64>],
    t: Task,
    keep_order: bool,
) -> TaskResult {
    let (base, epoch) = match t.seed {
        Some(s) => (base_schedule(&world.entries, s, world.windows), s),
        None => (
            world
                .real_base
                .clone()
                .expect("real base checked before the sweep"),
            world.epoch,
        ),
    };
    let order = match rls[t.rl] {
        RunLen::Base => base,
        RunLen::N(r) => {
            let (num, den) = floors[t.floor];
            reorder(
                &base,
                &world.validators,
                &radii[t.floor],
                epoch,
                Params {
                    run_length: r,
                    stake_floor: Fraction::new(num, den),
                },
            )
        }
    };
    let runs: Vec<Vec<EntityRuns>> = world
        .entity_of
        .iter()
        .zip(&world.entity_names)
        .map(|(of, names)| count_runs(&order, of, names.len()))
        .collect();
    let max_run_by_grouping = runs
        .iter()
        .map(|r| r.iter().map(|e| e.max_run).max().unwrap_or(0))
        .collect();
    let global = global_metrics(&order, &world.validators, &radii[t.floor]);
    TaskResult {
        global,
        runs,
        max_run_by_grouping,
        order: keep_order.then_some(order),
    }
}

// ----------------------------------------------------------------- output

fn csv_field(s: &str) -> String {
    if s.contains([',', '"', '\n', '\r']) {
        format!("\"{}\"", s.replace('"', "\"\""))
    } else {
        s.to_string()
    }
}

fn create(p: &PathBuf) -> Result<BufWriter<File>, String> {
    File::create(p)
        .map(BufWriter::new)
        .map_err(|e| format!("cannot write {}: {e}", p.display()))
}

fn io<T>(r: std::io::Result<T>) -> Result<T, String> {
    r.map_err(|e| format!("write error: {e}"))
}

fn floor_label((n, d): (u64, u64)) -> String {
    format!("{n}/{d}")
}

fn opt(v: Option<f64>) -> String {
    v.map(|x| x.to_string()).unwrap_or_default()
}

/// Entity ids of one grouping ordered by stake descending, then name.
fn entity_order(world: &World, g: usize) -> Vec<usize> {
    let mut ids: Vec<usize> = (0..world.entity_names[g].len()).collect();
    ids.sort_by(|&a, &b| {
        world.entity_stake[g][b]
            .cmp(&world.entity_stake[g][a])
            .then_with(|| world.entity_names[g][a].cmp(&world.entity_names[g][b]))
    });
    ids
}

pub fn run(cfg: &Config) -> Result<(), String> {
    let raw = std::fs::read_to_string(&cfg.snapshot)
        .map_err(|e| format!("cannot read {}: {e}", cfg.snapshot.display()))?;
    let snap = Snapshot::parse(&raw)
        .map_err(|e| format!("invalid snapshot {}: {e}", cfg.snapshot.display()))?;
    let world = build_world(
        &snap,
        &cfg.groupings,
        &cfg.injects,
        cfg.drop_km,
        cfg.windows,
    )
    .map_err(|e| format!("invalid snapshot {}: {e}", cfg.snapshot.display()))?;
    if cfg.include_real && world.real_base.is_none() {
        return Err("--include-real: the snapshot has no base schedule".into());
    }
    for g in &world.groupings {
        if let Grouping::Group(name) = g {
            if !snap.validators.iter().any(|v| v.groups.contains_key(name)) {
                eprintln!(
                    "warning: no validator has group {name:?}: every validator is its own entity"
                );
            }
        }
    }

    // Run lengths evaluated, with a hidden base when the amplification needs one.
    let mut rls = cfg.run_lengths.clone();
    let base_idx = rls
        .iter()
        .position(|r| *r == RunLen::Base)
        .unwrap_or_else(|| {
            rls.push(RunLen::Base);
            rls.len() - 1
        });
    let requested = cfg.run_lengths.len();
    let floors = &cfg.floors;
    let radii_by_floor: Vec<Vec<u64>> = floors
        .iter()
        .map(|&(n, d)| radii(&world.validators, Fraction::new(n, d)))
        .collect();

    // Sets: synthetic seeds, then the real epoch. Order: set, run length, floor, seed.
    let n_seeds = cfg.seeds;
    let sets: Vec<(&str, Vec<Option<u64>>)> = {
        let mut v = Vec::new();
        if n_seeds > 0 {
            v.push((
                "synthetic",
                (0..n_seeds).map(|i| Some(cfg.seed_start + i)).collect(),
            ));
        }
        if cfg.include_real {
            v.push(("real", vec![None]));
        }
        v
    };
    let mut tasks: Vec<(usize, Task)> = Vec::new();
    for (si, (_, seeds)) in sets.iter().enumerate() {
        for rl in 0..rls.len() {
            for floor in 0..floors.len() {
                // A hidden base does not depend on the floor: one evaluation.
                if rl >= requested && floor > 0 {
                    continue;
                }
                for &seed in seeds {
                    tasks.push((si, Task { rl, floor, seed }));
                }
            }
        }
    }

    let nfl = floors.len();
    let agg_idx = |si: usize, rl: usize, fl: usize| (si * rls.len() + rl) * nfl + fl;
    let mut aggs: Vec<Option<Agg>> = (0..sets.len() * rls.len() * nfl).map(|_| None).collect();

    let mut global_w = cfg.global_out.as_ref().map(create).transpose()?;
    if let Some(w) = global_w.as_mut() {
        let mut h = String::from(
            "set,run_length,stake_floor,seed,windows,adjacent_close_frac,handover_km_mean,handover_km_median,handover_km_p90",
        );
        for g in &world.groupings {
            h.push_str(&format!(",max_run_{}", g.name()));
        }
        io(writeln!(w, "{h}"))?;
    }
    let mut seed_w = cfg.per_seed_out.as_ref().map(create).transpose()?;
    if let Some(w) = seed_w.as_mut() {
        io(writeln!(
            w,
            "set,run_length,stake_floor,seed,grouping,entity,windows,{},max_run",
            (K_MIN..=K_MAX)
                .map(|k| format!("runs_ge{k}"))
                .collect::<Vec<_>>()
                .join(",")
        ))?;
    }

    let keep_order = cfg.schedule_out.is_some();
    let mut sched_w = cfg.schedule_out.as_ref().map(create).transpose()?;
    if let Some(w) = sched_w.as_mut() {
        io(writeln!(
            w,
            "# set,run_length,stake_floor,seed,order: indexes into the evaluated validator list, space separated, one per 4-slot window; the list is the snapshot validators in snapshot order, minus the ones removed by --drop-within-km, followed by the injections in --inject order"
        ))?;
    }
    let started = Instant::now();
    const CHUNK: usize = 256;
    for chunk in tasks.chunks(CHUNK) {
        let results: Vec<TaskResult> = chunk
            .par_iter()
            .map(|&(_, t)| run_task(&world, &rls, floors, &radii_by_floor, t, keep_order))
            .collect();
        for (&(si, t), res) in chunk.iter().zip(&results) {
            let slot = &mut aggs[agg_idx(si, t.rl, t.floor)];
            slot.get_or_insert_with(|| Agg::new(&world)).add(&res.runs);
            if t.rl >= requested {
                continue; // hidden base: aggregate only
            }
            let seed_label = t
                .seed
                .map(|s| s.to_string())
                .unwrap_or_else(|| "real".into());
            let prefix = format!(
                "{},{},{},{}",
                sets[si].0,
                rls[t.rl].label(),
                floor_label(floors[t.floor]),
                seed_label
            );
            if let (Some(w), Some(order)) = (sched_w.as_mut(), res.order.as_ref()) {
                let list: Vec<String> = order.iter().map(u32::to_string).collect();
                io(writeln!(w, "{prefix},{}", list.join(" ")))?;
            }
            if let Some(w) = global_w.as_mut() {
                let g = &res.global;
                let frac = (g.pairs > 0).then(|| g.adjacent_close as f64 / g.pairs as f64);
                let mut line = format!(
                    "{prefix},{},{},{},{},{}",
                    g.windows,
                    opt(frac),
                    g.km_mean,
                    g.km_median,
                    g.km_p90
                );
                for m in &res.max_run_by_grouping {
                    line.push_str(&format!(",{m}"));
                }
                io(writeln!(w, "{line}"))?;
            }
            if let Some(w) = seed_w.as_mut() {
                for (gi, g) in world.groupings.iter().enumerate() {
                    for (e, r) in res.runs[gi].iter().enumerate() {
                        if r.windows == 0 {
                            continue;
                        }
                        let ges: Vec<String> =
                            (K_MIN..=K_MAX).map(|k| r.runs_ge(k).to_string()).collect();
                        io(writeln!(
                            w,
                            "{prefix},{},{},{},{},{}",
                            g.name(),
                            csv_field(&world.entity_names[gi][e]),
                            r.windows,
                            ges.join(","),
                            r.max_run
                        ))?;
                    }
                }
            }
        }
    }
    if let Some(mut w) = global_w {
        io(w.flush())?;
    }
    if let Some(mut w) = seed_w {
        io(w.flush())?;
    }
    if let Some(mut w) = sched_w {
        io(w.flush())?;
    }

    // Summary.
    let mut w = create(&cfg.out)?;
    let mut head =
        String::from("set,run_length,stake_floor,grouping,entity,stake_share,n_seeds,windows_mean");
    for k in K_MIN..=K_MAX {
        head.push_str(&format!(",runs_ge{k}_mean,runs_ge{k}_sd"));
    }
    head.push_str(",max_run_mean,max_run_max");
    for k in K_MIN..=K_MAX {
        head.push_str(&format!(",amp_ge{k}"));
    }
    for k in K_MIN..=K_MAX {
        head.push_str(&format!(",extra_ge{k}"));
    }
    io(writeln!(w, "{head}"))?;
    let orders: Vec<Vec<usize>> = (0..world.groupings.len())
        .map(|g| entity_order(&world, g))
        .collect();
    for (si, (set, _)) in sets.iter().enumerate() {
        for rl in 0..requested {
            for fl in 0..nfl {
                let Some(agg) = &aggs[agg_idx(si, rl, fl)] else {
                    continue;
                };
                // The base schedule does not depend on the floor.
                let base = aggs[agg_idx(si, base_idx, if base_idx < requested { fl } else { 0 })]
                    .as_ref()
                    .expect("base evaluated");
                for (gi, g) in world.groupings.iter().enumerate() {
                    for &e in &orders[gi] {
                        let a = &agg.ents[gi][e];
                        let b = &base.ents[gi][e];
                        let n = agg.n;
                        let mut line = format!(
                            "{set},{},{},{},{},{},{},{}",
                            rls[rl].label(),
                            floor_label(floors[fl]),
                            g.name(),
                            csv_field(&world.entity_names[gi][e]),
                            world.entity_stake[gi][e] as f64 / world.total_stake as f64,
                            n,
                            a.win as f64 / n as f64
                        );
                        for k in 0..NK {
                            line.push_str(&format!(",{},{}", a.mean_ge(k, n), a.sd_ge(k, n)));
                        }
                        line.push_str(&format!(",{},{}", a.mr_sum as f64 / n as f64, a.mr_max));
                        for k in 0..NK {
                            let bm = b.mean_ge(k, base.n);
                            let amp = (bm > 0.0).then(|| a.mean_ge(k, n) / bm);
                            line.push_str(&format!(",{}", opt(amp)));
                        }
                        for k in 0..NK {
                            line.push_str(&format!(",{}", a.mean_ge(k, n) - b.mean_ge(k, base.n)));
                        }
                        io(writeln!(w, "{line}"))?;
                    }
                }
            }
        }
    }
    io(w.flush())?;

    // Histogram of maximal run lengths, pooled over seeds.
    if let (Some(path), Some(hg)) = (&cfg.hist_out, &cfg.hist_grouping) {
        let hg = parse_grouping(hg)?;
        let gi = world
            .groupings
            .iter()
            .position(|g| *g == hg)
            .expect("hist grouping is always evaluated");
        let by_name: BTreeMap<&str, usize> = world.entity_names[gi]
            .iter()
            .enumerate()
            .map(|(i, n)| (n.as_str(), i))
            .collect();
        let mut ids = Vec::new();
        for name in &cfg.hist {
            // An exact entity name wins; otherwise a bare injection NAME
            // resolves to its entity `inject:NAME`.
            let found = by_name
                .get(name.as_str())
                .or_else(|| by_name.get(format!("inject:{name}").as_str()));
            ids.push(
                *found.ok_or_else(|| {
                    format!("--hist: no entity {name:?} in grouping {}", hg.name())
                })?,
            );
        }
        let mut w = create(path)?;
        let mut head = String::from("set,run_length,stake_floor,grouping,entity,n_runs");
        for b in 1..BUCKETS {
            head.push_str(&format!(",pct_{b}"));
        }
        head.push_str(",pct_9plus");
        io(writeln!(w, "{head}"))?;
        for (si, (set, _)) in sets.iter().enumerate() {
            for rl in 0..requested {
                for fl in 0..nfl {
                    let Some(agg) = &aggs[agg_idx(si, rl, fl)] else {
                        continue;
                    };
                    for (&e, name) in ids.iter().zip(&cfg.hist) {
                        let h = &agg.ents[gi][e].hist;
                        let total: u64 = h.iter().sum();
                        let mut line = format!(
                            "{set},{},{},{},{},{total}",
                            rls[rl].label(),
                            floor_label(floors[fl]),
                            hg.name(),
                            csv_field(name)
                        );
                        for &c in h {
                            let pct = (total > 0).then(|| 100.0 * c as f64 / total as f64);
                            line.push_str(&format!(",{}", opt(pct)));
                        }
                        io(writeln!(w, "{line}"))?;
                    }
                }
            }
        }
        io(w.flush())?;
    }

    eprintln!(
        "sweep: epoch {} ({} locations), {} tasks, {} validators ({} injected), {} windows, {:.2}s on {} threads, wrote {}",
        snap.epoch,
        snap.location_mode.as_deref().unwrap_or("unspecified"),
        tasks.len(),
        world.validators.len(),
        world.injected,
        world.windows,
        started.elapsed().as_secs_f64(),
        rayon::current_num_threads(),
        cfg.out.display()
    );
    Ok(())
}

pub fn main(args: &[String]) -> ExitCode {
    let cfg = match parse_args(args) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("geosched sweep: {e}");
            return ExitCode::from(2);
        }
    };
    match run(&cfg) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("geosched sweep: {e}");
            ExitCode::from(1)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn runs(order: &[u32], entity_of: &[u32]) -> Vec<EntityRuns> {
        count_runs(
            order,
            entity_of,
            entity_of.iter().max().map_or(0, |m| *m as usize + 1),
        )
    }

    #[test]
    fn maximal_runs_thresholds_and_mapping() {
        // validators 0,1 belong to entity 0; 2 to entity 1; 3 to entity 2.
        let of = [0, 0, 1, 2];
        // entity 0: validators 0,1,1,0 = one run of 4; then 2; then 0 alone; then 3.
        let order = [0, 1, 1, 0, 2, 0, 3, 3, 3];
        let r = runs(&order, &of);
        assert_eq!(r[0].windows, 5);
        assert_eq!(r[0].hist[3], 1); // a run of 4
        assert_eq!(r[0].hist[0], 1); // and a run of 1
        assert_eq!(r[0].runs_ge(2), 1);
        assert_eq!(r[0].runs_ge(4), 1);
        assert_eq!(r[0].runs_ge(5), 0);
        assert_eq!(r[0].max_run, 4);
        assert_eq!(r[1].windows, 1);
        assert_eq!((r[1].runs_ge(2), r[1].max_run), (0, 1));
        assert_eq!(r[2].runs_ge(3), 1);
        assert_eq!(r[2].max_run, 3);
        // Every window is in exactly one run.
        for e in &r {
            let w: u32 = e
                .hist
                .iter()
                .enumerate()
                .map(|(i, c)| (i as u32 + 1) * c)
                .sum();
            if e.hist[BUCKETS - 1] == 0 {
                assert_eq!(w, e.windows);
            }
        }
    }

    #[test]
    fn long_runs_fall_in_the_last_bucket() {
        let order = vec![0u32; 12];
        let r = runs(&order, &[0]);
        assert_eq!(r[0].hist[BUCKETS - 1], 1);
        assert_eq!(r[0].runs_ge(8), 1);
        assert_eq!(r[0].runs_ge(9), 1);
        assert_eq!(r[0].max_run, 12);
        assert_eq!(runs(&[], &[0])[0], EntityRuns::default());
    }

    #[test]
    fn injected_stake_share_is_exact() {
        let s = 424_119_683_504_571_124u64;
        // 5% twice vs 10% once: the same total stake up to one lamport each.
        let two = injected_stakes(s, &[5_000_000, 5_000_000]).unwrap();
        let one = injected_stakes(s, &[10_000_000]).unwrap();
        let den = PCT_SCALE - 10_000_000;
        for (x, a) in two
            .iter()
            .zip([5_000_000u128; 2])
            .chain(one.iter().zip([10_000_000u128]))
        {
            // X * (D - A) <= a * S < (X + 1) * (D - A)
            assert!((*x as u128) * den <= a * s as u128);
            assert!(a * (s as u128) < (*x as u128 + 1) * den);
        }
        assert!((two[0] + two[1]).abs_diff(one[0]) <= 2);
        // Share after injection.
        let total = s as u128 + one[0] as u128;
        let share_1e9 = one[0] as u128 * 1_000_000_000 / total;
        assert!(share_1e9.abs_diff(100_000_000) <= 1, "{share_1e9}"); // 10% to 1e-9
        assert!(injected_stakes(s, &[60_000_000, 40_000_000]).is_err());
        assert!(injected_stakes(1, &[1]).is_err()); // rounds to zero lamports
    }

    #[test]
    fn inject_argument_parsing() {
        let i = parse_inject("A:2.5:-33.9,151.2").unwrap();
        assert_eq!((i.name.as_str(), i.pct_micro), ("A", 2_500_000));
        assert!(parse_inject("A:0:1,2").is_err());
        assert!(parse_inject("A:100:1,2").is_err());
        assert!(parse_inject("A:5.1234567:1,2").is_err());
        assert!(parse_inject("A:5:91,2").is_err());
        assert!(parse_inject("A:5").is_err());
        assert!(parse_inject(":5:1,2").is_err());
    }

    #[test]
    fn ecef_matches_the_spec_formula_and_validity() {
        // On the equator at longitude 0 the point is (a, 0, 0).
        assert_eq!(ecef(0.0, 0.0), [6_378_137, 0, 0]);
        assert_eq!(ecef(90.0, 0.0)[2], 6_356_752);
        for (lat, lon) in [
            (48.85, 2.35),
            (-33.87, 151.21),
            (-90.0, 10.0),
            (35.0, 179.9),
        ] {
            let [x, y, z] = ecef(lat, lon);
            assert!(is_valid_location(&Location::new(x, y, z)), "{lat},{lon}");
        }
    }

    #[test]
    fn drop_threshold_is_a_great_circle_radius() {
        // 0 km drops only coincident points.
        assert_eq!(drop_threshold_dist2(0.0), 0);
        // One degree of arc is about 111.2 km: chord and arc agree closely.
        let km = 111.195;
        let t = drop_threshold_dist2(km) as f64;
        let chord = t.sqrt();
        assert!((chord - km * 1000.0).abs() < 5.0, "{chord}");
        // Far beyond half the circumference everything is within range.
        let max = (2.0 * EARTH_R).powi(2);
        assert!((drop_threshold_dist2(30_000.0) as f64 - max).abs() < 1.0);
    }

    #[test]
    fn handover_distance_statistics() {
        // Three validators on the equator, 0, 1 and 3 degrees east.
        let v: Vec<Validator> = [0.0, 1.0, 3.0]
            .iter()
            .map(|&lon| {
                let [x, y, z] = ecef(0.0, lon);
                Validator {
                    stake: 1,
                    location: Location::new(x, y, z),
                }
            })
            .collect();
        let g = global_metrics(&[0, 1, 2, 2], &v, &[0, 0, 0]);
        assert_eq!((g.windows, g.pairs, g.adjacent_close), (4, 3, 1)); // 2->2 is distance 0
                                                                       // Distances: 1 deg, 2 deg, 0: sorted [0, 111, 222] km.
        assert!((g.km_median - 111.3).abs() < 1.0, "{}", g.km_median);
        assert!((g.km_p90 - 222.6).abs() < 1.0, "{}", g.km_p90);
        assert!((g.km_mean - 111.3).abs() < 1.0);
    }
}
