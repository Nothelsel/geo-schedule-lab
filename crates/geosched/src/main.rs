//! `geosched`: reorder a base leader schedule with SIMD-0675 and report runs.
//!
//! The tool never fetches anything. It reads a snapshot (validators with stake
//! and location, plus a base schedule), which keeps every result reproducible
//! from the file alone.

mod snapshot;
mod sweep;

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::process::ExitCode;

use geo_core::{Location, Params, Validator};
use serde::Serialize;
use snapshot::Snapshot;

#[derive(Debug, Serialize)]
struct Report {
    epoch: u64,
    run_length: usize,
    windows: usize,
    validators: usize,
    /// Adjacent window pairs whose two leaders are geographically close
    /// (`dist2 <= max(r(a), r(b))`), the latency proxy this SIMD cares about.
    adjacent_close: usize,
    /// Pairs emitted by the same run (same bin), and how many are close.
    within_run_pairs: usize,
    within_run_close: usize,
    /// Pairs that straddle two runs (bin boundaries), and how many are close.
    boundary_pairs: usize,
    boundary_close: usize,
    /// Longest run of consecutive windows held by one entity.
    max_run: usize,
    /// Distribution of maximal run lengths over all entities.
    run_histogram: BTreeMap<usize, usize>,
    /// Per entity: windows, maximal runs of length >= 2 and >= 3, longest run.
    per_entity: BTreeMap<String, EntityStats>,
    order: Vec<u32>,
}

#[derive(Debug, Default, Serialize)]
struct EntityStats {
    windows: usize,
    runs: usize,
    runs_ge2: usize,
    runs_ge3: usize,
    max_run: usize,
}

fn usage() -> ! {
    eprintln!(
        "usage: geosched reorder --snapshot FILE [--run-length N] [--stake-floor NUM/DEN]\n\
         \x20                     [--format json|md] [--top N] [--out FILE]\n\
         \x20      geosched sweep --snapshot FILE --out summary.csv [options]   (see docs/sweep.md)\n\
         \n\
         reorder reads a snapshot (epoch, validators with stake and ECEF location, base\n\
         schedule) and writes the reordered schedule plus run statistics.\n\
         sweep evaluates run statistics over many synthetic epochs, run lengths and floors."
    );
    std::process::exit(2)
}

/// Write to stdout without panicking when the reader goes away: `geosched ...
/// | head` closes the pipe, which must look like a normal termination. The
/// binary is built with `panic = "abort"`, so a `println!` failure would abort
/// the process (exit 134) instead of unwinding.
fn write_stdout(body: &str) -> ExitCode {
    use std::io::Write;
    let mut out = std::io::stdout().lock();
    match out.write_all(body.as_bytes()).and_then(|()| out.flush()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) if e.kind() == std::io::ErrorKind::BrokenPipe => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("cannot write to stdout: {e}");
            ExitCode::from(1)
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("sweep") {
        return sweep::main(&args[1..]);
    }
    if args.is_empty() || args[0] != "reorder" {
        usage();
    }

    let mut snapshot_path: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut params = Params::default();
    let mut format = String::from("json");
    let mut top = 10usize;

    let mut i = 1;
    while i < args.len() {
        let take = |i: &mut usize| -> &str {
            *i += 1;
            args.get(*i).map(String::as_str).unwrap_or_else(|| usage())
        };
        match args[i].as_str() {
            "--snapshot" => snapshot_path = Some(PathBuf::from(take(&mut i))),
            "--out" => out_path = Some(PathBuf::from(take(&mut i))),
            "--run-length" => {
                let n: usize = take(&mut i).parse().unwrap_or_else(|_| usage());
                if !(1..=10_000_000).contains(&n) {
                    eprintln!("--run-length must be between 1 and 10,000,000");
                    std::process::exit(2);
                }
                params.run_length = n;
            }
            "--format" => {
                format = take(&mut i).to_string();
                if format != "json" && format != "md" {
                    eprintln!("--format must be json or md");
                    std::process::exit(2);
                }
            }
            "--top" => {
                top = take(&mut i).parse().unwrap_or_else(|_| usage());
                if top == 0 || top > 100_000 {
                    eprintln!("--top must be between 1 and 100,000");
                    std::process::exit(2);
                }
            }
            "--stake-floor" => {
                let s = take(&mut i);
                let (num, den) = s.split_once('/').unwrap_or_else(|| usage());
                let (num, den): (u64, u64) = (
                    num.parse().unwrap_or_else(|_| usage()),
                    den.parse().unwrap_or_else(|_| usage()),
                );
                if num == 0 || num > den || den > u32::MAX as u64 {
                    eprintln!("--stake-floor must satisfy 0 < NUM <= DEN <= 2^32-1");
                    std::process::exit(2);
                }
                params.stake_floor = geo_core::Fraction::new(num, den);
            }
            other => {
                eprintln!("unknown argument: {other}");
                usage();
            }
        }
        i += 1;
    }

    let snapshot_path = snapshot_path.unwrap_or_else(|| usage());
    let raw = std::fs::read_to_string(&snapshot_path).unwrap_or_else(|e| {
        eprintln!("cannot read {}: {e}", snapshot_path.display());
        std::process::exit(1)
    });
    let snap = Snapshot::parse(&raw).unwrap_or_else(|e| {
        eprintln!("invalid snapshot {}: {e}", snapshot_path.display());
        std::process::exit(1)
    });

    if let Err(e) = snap.validate() {
        eprintln!("invalid snapshot {}: {e}", snapshot_path.display());
        std::process::exit(1);
    }

    let validators: Vec<Validator> = snap
        .validators
        .iter()
        .map(|v| Validator {
            stake: v.stake,
            location: Location::new(v.location[0], v.location[1], v.location[2]),
        })
        .collect();
    let (entity_of, entity_names): (Vec<u32>, Vec<String>) = {
        let mut ids: BTreeMap<String, u32> = BTreeMap::new();
        let mut names: Vec<String> = Vec::new();
        let mut of = Vec::with_capacity(snap.validators.len());
        for s in &snap.validators {
            let name = s
                .groups
                .get("group")
                .cloned()
                .unwrap_or_else(|| s.key.clone());
            let id = *ids.entry(name.clone()).or_insert_with(|| {
                names.push(name);
                (names.len() - 1) as u32
            });
            of.push(id);
        }
        (of, names)
    };

    let radii = geo_core::radii(&validators, params.stake_floor);
    let (order, bins) =
        geo_core::reorder_binned(&snap.base, &validators, &radii, snap.epoch, params);
    let report = report(
        &snap,
        &validators,
        &radii,
        &entity_of,
        &entity_names,
        &order,
        &bins,
        params,
    );

    let mut body = if format == "md" {
        render_markdown(&report, top)
    } else {
        serde_json::to_string_pretty(&report).expect("serialize")
    };
    body.push('\n');
    match out_path {
        Some(p) => {
            std::fs::write(&p, body).unwrap_or_else(|e| {
                eprintln!("cannot write {}: {e}", p.display());
                std::process::exit(1)
            });
            eprintln!(
                "{} windows, {} entities, max run {}, wrote {}",
                report.windows,
                report.per_entity.len(),
                report.max_run,
                p.display()
            );
        }
        None => return write_stdout(&body),
    }
    ExitCode::SUCCESS
}

#[allow(clippy::too_many_arguments)]
fn report(
    snap: &Snapshot,
    v: &[Validator],
    radii: &[u64],
    entity_of: &[u32],
    entity_names: &[String],
    order: &[u32],
    bins: &[u32],
    params: Params,
) -> Report {
    let mut per: Vec<EntityStats> = (0..entity_names.len())
        .map(|_| EntityStats::default())
        .collect();
    let mut histogram: BTreeMap<usize, usize> = BTreeMap::new();
    let mut max_run = 0usize;
    let mut run_len = 0usize;

    for i in 0..order.len() {
        let e = entity_of[order[i] as usize] as usize;
        per[e].windows += 1;

        let same_as_prev = i > 0 && entity_of[order[i - 1] as usize] as usize == e;
        if same_as_prev {
            run_len += 1;
        } else {
            run_len = 1;
            per[e].runs += 1;
        }
        per[e].max_run = per[e].max_run.max(run_len);
        max_run = max_run.max(run_len);

        let ends = i + 1 == order.len() || entity_of[order[i + 1] as usize] as usize != e;
        if ends {
            *histogram.entry(run_len).or_default() += 1;
            if run_len >= 2 {
                per[e].runs_ge2 += 1;
            }
            if run_len >= 3 {
                per[e].runs_ge3 += 1;
            }
        }
    }

    let mut adjacent_close = 0usize;
    let mut within_run_pairs = 0usize;
    let mut within_run_close = 0usize;
    let mut boundary_pairs = 0usize;
    let mut boundary_close = 0usize;
    for i in 1..order.len() {
        let (a, b) = (order[i - 1] as usize, order[i] as usize);
        let close = geo_core::dist2(&v[a].location, &v[b].location) <= radii[a].max(radii[b]);
        if close {
            adjacent_close += 1;
        }
        if bins[i] == bins[i - 1] {
            within_run_pairs += 1;
            if close {
                within_run_close += 1;
            }
        } else {
            boundary_pairs += 1;
            if close {
                boundary_close += 1;
            }
        }
    }

    Report {
        epoch: snap.epoch,
        run_length: params.run_length,
        windows: order.len(),
        validators: v.len(),
        adjacent_close,
        within_run_pairs,
        within_run_close,
        boundary_pairs,
        boundary_close,
        max_run,
        run_histogram: histogram,
        per_entity: entity_names
            .iter()
            .cloned()
            .zip(per)
            .filter(|(_, s)| s.windows > 0)
            .collect(),
        order: order.to_vec(),
    }
}

/// Compact Markdown report: aggregate distribution and the entities that hold
/// the longest runs. Entity names are shown as given in the snapshot, so the
/// snapshot decides whether they are named or anonymised.
fn render_markdown(r: &Report, top: usize) -> String {
    let mut out = String::new();
    out.push_str(&format!(
        "# Epoch {} - RUN_LENGTH {}, {} windows, {} validators, {} entities\n\n",
        r.epoch,
        r.run_length,
        r.windows,
        r.validators,
        r.per_entity.len()
    ));
    if r.windows >= 2 {
        out.push_str(&format!(
            "- adjacent close: {} of {} pairs ({:.1}%)\n",
            r.adjacent_close,
            r.windows - 1,
            100.0 * r.adjacent_close as f64 / (r.windows - 1) as f64
        ));
    } else {
        out.push_str("- adjacent close: not defined for fewer than 2 windows\n");
    }
    out.push_str(&format!(
        "- longest run held by one entity: {}\n\n",
        r.max_run
    ));
    let w = r.within_run_close;
    let wp = r.within_run_pairs;
    let b = r.boundary_close;
    let bp = r.boundary_pairs;
    out.push_str(&format!(
        "- within a run: {} of {} pairs ({:.1}%)\n\
         - across a run boundary: {} of {} pairs ({:.1}%)\n\n",
        w,
        wp,
        if wp == 0 {
            0.0
        } else {
            100.0 * w as f64 / wp as f64
        },
        b,
        bp,
        if bp == 0 {
            0.0
        } else {
            100.0 * b as f64 / bp as f64
        }
    ));

    let total_runs: usize = r.per_entity.values().map(|s| s.runs).sum();
    let ge3: usize = r.per_entity.values().map(|s| s.runs_ge3).sum();
    out.push_str(&format!(
        "- maximal runs: {} total, {} of length >= 3 ({:.1}%)\n\n",
        total_runs,
        ge3,
        100.0 * ge3 as f64 / total_runs.max(1) as f64
    ));

    let mut rows: Vec<(&String, &EntityStats)> = r.per_entity.iter().collect();
    rows.sort_by(|a, b| {
        b.1.runs_ge3
            .cmp(&a.1.runs_ge3)
            .then(b.1.max_run.cmp(&a.1.max_run))
    });
    out.push_str("| entity | windows | runs | runs >= 2 | runs >= 3 | longest |\n");
    out.push_str("|---|---:|---:|---:|---:|---:|\n");
    for (name, s) in rows.iter().take(top) {
        out.push_str(&format!(
            "| {} | {} | {} | {} | {} | {} |\n",
            name.replace('|', "\\|"),
            s.windows,
            s.runs,
            s.runs_ge2,
            s.runs_ge3,
            s.max_run
        ));
    }
    out
}
