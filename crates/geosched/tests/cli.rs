//! End-to-end test of the CLI on a small synthetic snapshot.

use std::process::Command;

fn temp_dir(name: &str) -> std::path::PathBuf {
    let mut p = std::env::temp_dir();
    p.push(format!("geosched-test-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&p).unwrap();
    p
}

#[test]
fn reorder_writes_a_report() {
    let dir = temp_dir("reorder");
    let snapshot = dir.join("snapshot.json");
    let out = dir.join("out.json");

    // 8 validators in 2 locations, 40 windows, entity grouping by group field.
    let mut validators = Vec::new();
    for i in 0..8 {
        // SIMD-0674 test vectors: Frankfurt and New York, valid locations.
        let (loc, group) = if i % 2 == 0 {
            ("4051542,618526,4870645", "east")
        } else {
            ("1333729,-4654333,4138065", "west")
        };
        validators.push(format!(
            r#"{{"key":"v{i}","group":"{group}","stake":{},"location":[{loc}]}}"#,
            1_000_000 + i
        ));
    }
    let base: Vec<String> = (0..40).map(|i| (i % 8).to_string()).collect();
    let json = format!(
        r#"{{"epoch":42,"validators":[{}],"base":[{}]}}"#,
        validators.join(","),
        base.join(",")
    );
    std::fs::write(&snapshot, json).unwrap();

    let status = Command::new(env!("CARGO_BIN_EXE_geosched"))
        .args([
            "reorder",
            "--snapshot",
            snapshot.to_str().unwrap(),
            "--run-length",
            "3",
            "--out",
            out.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(status.success());

    let report: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&out).unwrap()).unwrap();
    assert_eq!(report["windows"], 40);
    assert_eq!(report["run_length"], 3);
    assert_eq!(report["validators"], 8);
    assert_eq!(report["order"].as_array().unwrap().len(), 40);
    // Every entity keeps its number of windows: the reorder is a permutation.
    let mut windows: Vec<u64> = report["per_entity"]
        .as_object()
        .unwrap()
        .values()
        .map(|e| e["windows"].as_u64().unwrap())
        .collect();
    windows.sort_unstable();
    assert_eq!(windows.iter().sum::<u64>(), 40);
    // 4 validators per group field, 5 windows each: two entities of 20 windows.
    assert_eq!(windows, vec![20, 20]);

    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn run_length_one_is_the_identity() {
    let dir = temp_dir("identity");
    let snapshot = dir.join("snapshot.json");
    let out = dir.join("out.json");
    std::fs::write(
        &snapshot,
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[4051542,618526,4870645]},{"key":"b","stake":1,"location":[1333729,-4654333,4138065]}],"base":[0,1,1,0,1]}"#,
    )
    .unwrap();

    let status = Command::new(env!("CARGO_BIN_EXE_geosched"))
        .args([
            "reorder",
            "--snapshot",
            snapshot.to_str().unwrap(),
            "--run-length",
            "1",
            "--out",
            out.to_str().unwrap(),
        ])
        .status()
        .unwrap();
    assert!(status.success());
    let report: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&out).unwrap()).unwrap();
    assert_eq!(report["order"], serde_json::json!([0, 1, 1, 0, 1]));

    std::fs::remove_dir_all(&dir).ok();
}

/// Run the binary and return (exit code, stderr). Never panics on a non-zero
/// exit: the point is to observe it.
fn run(args: &[&str]) -> (i32, String) {
    let out = Command::new(env!("CARGO_BIN_EXE_geosched"))
        .args(args)
        .output()
        .expect("spawn");
    let code = out.status.code().unwrap_or(-1);
    (code, String::from_utf8_lossy(&out.stderr).to_string())
}

fn snapshot_with(dir: &std::path::Path, name: &str, body: &str) -> String {
    let p = dir.join(name);
    std::fs::write(&p, body).unwrap();
    p.to_str().unwrap().to_string()
}

#[test]
fn rejects_bad_inputs_without_aborting() {
    let dir = temp_dir("validation");
    let good = snapshot_with(
        &dir,
        "good.json",
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[4051542,618526,4870645]}],"base":[0,0]}"#,
    );
    let zero_stake = snapshot_with(
        &dir,
        "zero.json",
        r#"{"epoch":1,"validators":[{"key":"a","stake":0,"location":[4051542,618526,4870645]}],"base":[0]}"#,
    );
    let origin = snapshot_with(
        &dir,
        "origin.json",
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[0,0,0]}],"base":[0]}"#,
    );
    let out_of_range = snapshot_with(
        &dir,
        "range.json",
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[4051542,618526,4870645]}],"base":[0,1]}"#,
    );
    let duplicate = snapshot_with(
        &dir,
        "dup.json",
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[4051542,618526,4870645]},{"key":"a","stake":2,"location":[1333729,-4654333,4138065]}],"base":[0]}"#,
    );
    let empty = snapshot_with(
        &dir,
        "empty.json",
        r#"{"epoch":1,"validators":[],"base":[]}"#,
    );
    let malformed = snapshot_with(
        &dir,
        "malformed.json",
        r#"{"epoch":1,"validators":[{"key":"a","#,
    );

    // Argument errors: exit 2.
    let arg_cases: Vec<Vec<&str>> = vec![
        vec!["reorder", "--snapshot", &good, "--run-length", "0"],
        vec!["reorder", "--snapshot", &good, "--run-length", "10000001"],
        // The overflow class behind the original abort (capacity overflow).
        vec![
            "reorder",
            "--snapshot",
            &good,
            "--run-length",
            "18446744073709551615",
        ],
        vec!["reorder", "--snapshot", &good, "--stake-floor", "1/0"],
        vec!["reorder", "--snapshot", &good, "--stake-floor", "0/10"],
        vec!["reorder", "--snapshot", &good, "--stake-floor", "11/10"],
        vec![
            "reorder",
            "--snapshot",
            &good,
            "--stake-floor",
            "1/4294967296",
        ],
        vec!["reorder", "--snapshot", &good, "--format", "xml"],
        vec!["reorder", "--snapshot", &good, "--nope"],
        vec!["reorder"],
    ];
    for args in arg_cases {
        let (code, err) = run(&args);
        assert_eq!(code, 2, "args {args:?} -> {code} ({err})");
    }

    // Snapshot errors: exit 1.
    for snap in [
        &zero_stake,
        &origin,
        &out_of_range,
        &duplicate,
        &empty,
        &malformed,
    ] {
        let (code, err) = run(&["reorder", "--snapshot", snap]);
        assert_eq!(code, 1, "snapshot {snap} -> {code} ({err})");
        assert!(!err.is_empty());
    }

    let (code, _) = run(&["reorder", "--snapshot", "/nonexistent/snap.json"]);
    assert_eq!(code, 1);

    // Valid input still works.
    let (code, err) = run(&["reorder", "--snapshot", &good, "--run-length", "2"]);
    assert_eq!(code, 0, "{err}");

    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn report_exposes_within_run_and_boundary_counts() {
    let dir = temp_dir("breakdown");
    let mut validators = Vec::new();
    for i in 0..6 {
        let loc = if i % 2 == 0 {
            "4051542,618526,4870645"
        } else {
            "1333729,-4654333,4138065"
        };
        validators.push(format!(
            r#"{{"key":"v{i}","stake":{},"location":[{loc}]}}"#,
            1_000 + i
        ));
    }
    let base: Vec<String> = (0..60).map(|i| (i % 6).to_string()).collect();
    let snap = snapshot_with(
        &dir,
        "snap.json",
        &format!(
            r#"{{"epoch":9,"validators":[{}],"base":[{}]}}"#,
            validators.join(","),
            base.join(",")
        ),
    );
    let out = dir.join("out.json");
    let (code, err) = run(&[
        "reorder",
        "--snapshot",
        &snap,
        "--run-length",
        "3",
        "--out",
        out.to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");

    let report: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&out).unwrap()).unwrap();
    let within_pairs = report["within_run_pairs"].as_u64().unwrap();
    let boundary_pairs = report["boundary_pairs"].as_u64().unwrap();
    assert_eq!(within_pairs + boundary_pairs, 59);
    assert!(within_pairs > 0 && boundary_pairs > 0);
    assert!(report["within_run_close"].as_u64().unwrap() <= within_pairs);
    assert!(report["boundary_close"].as_u64().unwrap() <= boundary_pairs);

    std::fs::remove_dir_all(&dir).ok();
}

/// The numbers in the README table are the product's headline claim, so they
/// are pinned here: every aggregate of the report (pair counts, run histogram,
/// run totals, per-entity sums) plus one entity's row in full. The reordered
/// `order` itself is covered by the golden and reference-differential tests.
#[test]
fn committed_snapshot_metrics_are_pinned() {
    let snap = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../snapshots/epoch-1101/ip.json"
    );
    let dir = temp_dir("pinned");
    let mut reports = Vec::new();
    for (r, adjacent) in [(1u32, 18_740u64), (3, 71_802), (7, 86_374)] {
        let out = dir.join(format!("r{r}.json"));
        let (code, err) = run(&[
            "reorder",
            "--snapshot",
            snap,
            "--run-length",
            &r.to_string(),
            "--out",
            out.to_str().unwrap(),
        ]);
        assert_eq!(code, 0, "R={r}: {err}");
        let rep: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&out).unwrap()).unwrap();
        assert_eq!(rep["windows"].as_u64().unwrap(), 108_000, "R={r}");
        assert_eq!(rep["validators"].as_u64().unwrap(), 654, "R={r}");
        assert_eq!(rep["adjacent_close"].as_u64().unwrap(), adjacent, "R={r}");
        reports.push(rep);
    }

    let rep3 = &reports[1];
    let num = |v: &serde_json::Value, k: &str| v[k].as_u64().unwrap();
    assert_eq!(num(rep3, "within_run_pairs"), 71_999);
    assert_eq!(num(rep3, "within_run_close"), 69_062);
    assert_eq!(num(rep3, "boundary_pairs"), 36_000);
    assert_eq!(num(rep3, "boundary_close"), 2_740);
    assert_eq!(num(rep3, "max_run"), 5);
    let ents = rep3["per_entity"].as_object().unwrap();
    assert_eq!(ents.len(), 637);
    let runs: u64 = ents.values().map(|e| num(e, "runs")).sum();
    let ge3: u64 = ents.values().map(|e| num(e, "runs_ge3")).sum();
    assert_eq!(runs, 103_210, "total maximal runs");
    assert_eq!(ge3, 330, "runs of length >= 3");
    let ge2: u64 = ents.values().map(|e| num(e, "runs_ge2")).sum();
    assert_eq!(ge2, 4_454, "runs of length >= 2");
    let long = ents.values().filter(|e| num(e, "max_run") >= 4).count();
    assert_eq!(long, 2, "entities whose longest run is at least 4");
    let hist: std::collections::BTreeMap<String, u64> = rep3["run_histogram"]
        .as_object()
        .unwrap()
        .iter()
        .map(|(k, v)| (k.clone(), v.as_u64().unwrap()))
        .collect();
    let want: std::collections::BTreeMap<String, u64> =
        [("1", 98_756), ("2", 4_124), ("3", 326), ("4", 2), ("5", 2)]
            .into_iter()
            .map(|(k, v)| (k.to_string(), v))
            .collect();
    assert_eq!(hist, want, "run histogram");
    // One entity in full, so a per-entity field cannot drift on its own.
    let figment = &ents["CcaHc2L43ZWjwCHART3oZoJvHLAe9hzT2DJNUpBzoTN1"];
    assert_eq!(
        [
            num(figment, "windows"),
            num(figment, "runs"),
            num(figment, "runs_ge2"),
            num(figment, "runs_ge3"),
            num(figment, "max_run"),
        ],
        [4_104, 3_530, 508, 64, 4]
    );
    let rep7 = &reports[2];
    assert_eq!(num(rep7, "within_run_pairs"), 92_567);
    assert_eq!(num(rep7, "within_run_close"), 85_215);
    assert_eq!(num(rep7, "boundary_pairs"), 15_432);
    assert_eq!(num(rep7, "boundary_close"), 1_159);

    std::fs::remove_dir_all(&dir).ok();
}

/// The Markdown view must carry the same split as the JSON view, otherwise the
/// README's "reproduce with --format md" cannot reproduce the table.
#[test]
fn markdown_shows_the_run_boundary_split() {
    let snap = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../snapshots/epoch-1101/ip.json"
    );
    let out = Command::new(env!("CARGO_BIN_EXE_geosched"))
        .args([
            "reorder",
            "--snapshot",
            snap,
            "--run-length",
            "3",
            "--format",
            "md",
        ])
        .output()
        .expect("spawn");
    assert!(out.status.success());
    let md = String::from_utf8_lossy(&out.stdout);
    assert!(
        md.contains("within a run: 69062 of 71999 pairs (95.9%)"),
        "{md}"
    );
    assert!(
        md.contains("across a run boundary: 2740 of 36000 pairs (7.6%)"),
        "{md}"
    );
    assert!(
        md.contains("adjacent close: 71802 of 107999 pairs (66.5%)"),
        "{md}"
    );
}

/// A failing write must be a clean error exit, not a panic. `println!` panics
/// on a write error: that is exit 101 in this debug test binary, and exit 134
/// with a core dump in release, where the profile sets `panic = "abort"`.
#[test]
fn write_error_does_not_abort() {
    let dir = temp_dir("devfull");
    let snap = dir.join("snap.json");
    std::fs::write(
        &snap,
        r#"{"epoch":1,"validators":[{"key":"a","stake":1,"location":[4051542,618526,4870645]}],"base":[0,0,0]}"#,
    )
    .unwrap();
    let status = Command::new("sh")
        .arg("-c")
        .arg(format!(
            "{} reorder --snapshot {} > /dev/full",
            env!("CARGO_BIN_EXE_geosched"),
            snap.display()
        ))
        .status()
        .expect("spawn sh");
    let code = status.code().unwrap_or(-1);
    assert_eq!(code, 1, "a full stdout must exit 1, not {code}");
    std::fs::remove_dir_all(&dir).ok();
}
