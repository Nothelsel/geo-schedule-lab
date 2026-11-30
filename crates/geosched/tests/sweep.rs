//! End-to-end tests of `geosched sweep` on small handcrafted snapshots.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::Command;

const PARIS: [i32; 3] = [4_200_915, 172_560, 4_780_081];
const LYON: [i32; 3] = [4_441_287, 375_732, 4_546_987];
const TOKYO: [i32; 3] = [-3_953_075, 3_358_351, 3_699_066];
const SYDNEY: [i32; 3] = [-4_646_051, 2_553_206, -3_534_372];

fn dir(name: &str) -> PathBuf {
    let mut p = std::env::temp_dir();
    p.push(format!("geosched-sweep-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&p).unwrap();
    p
}

fn write(dir: &Path, name: &str, body: &str) -> String {
    let p = dir.join(name);
    std::fs::write(&p, body).unwrap();
    p.to_str().unwrap().to_string()
}

fn run_env(args: &[&str], threads: Option<&str>) -> (i32, String) {
    let mut c = Command::new(env!("CARGO_BIN_EXE_geosched"));
    c.arg("sweep").args(args);
    if let Some(t) = threads {
        c.env("RAYON_NUM_THREADS", t);
    }
    let out = c.output().expect("spawn");
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stderr).to_string(),
    )
}

fn run(args: &[&str]) -> (i32, String) {
    run_env(args, None)
}

/// Six validators; operator "opA" holds two of them, two have no operator.
fn v2_snapshot() -> String {
    let v = |key: &str, stake: u64, loc: [i32; 3], op: &str| {
        format!(
            r#"{{"key":"vote-{key}","identity":"id-{key}","stake":{stake},"location":[{},{},{}],"groups":{{"operator":{op},"country":null}}}}"#,
            loc[0], loc[1], loc[2]
        )
    };
    let vs = [
        v("a", 3_000_000, PARIS, r#""opA""#),
        v("b", 2_000_000, LYON, r#""opA""#),
        v("c", 2_000_000, TOKYO, "null"),
        v("d", 1_500_000, SYDNEY, "null"),
        v("e", 1_000_000, PARIS, r#""opE""#),
        v("f", 500_000, TOKYO, r#""opF""#),
    ];
    format!(
        r#"{{"schema":2,"epoch":7,"location_mode":"ip","validators":[{}],"base":[0,0,1,0,0,0,2,3,4,5],"meta":{{}}}}"#,
        vs.join(",")
    )
}

/// Rows of a summary CSV as header-keyed maps.
fn read_csv(path: &str) -> Vec<BTreeMap<String, String>> {
    let text = std::fs::read_to_string(path).unwrap();
    let mut lines = text.lines();
    let head: Vec<&str> = lines.next().unwrap().split(',').collect();
    lines
        .map(|l| {
            let cells: Vec<&str> = l.split(',').collect();
            assert_eq!(cells.len(), head.len(), "{l}");
            head.iter()
                .zip(cells)
                .map(|(h, c)| (h.to_string(), c.to_string()))
                .collect()
        })
        .collect()
}

fn row<'a>(
    rows: &'a [BTreeMap<String, String>],
    set: &str,
    rl: &str,
    grouping: &str,
    entity: &str,
) -> &'a BTreeMap<String, String> {
    rows.iter()
        .find(|r| {
            r["set"] == set
                && r["run_length"] == rl
                && r["grouping"] == grouping
                && r["entity"] == entity
        })
        .unwrap_or_else(|| panic!("no row {set} {rl} {grouping} {entity}"))
}

#[test]
fn real_schedule_run_counting_end_to_end() {
    let d = dir("real");
    let snap = write(&d, "s.json", &v2_snapshot());
    let out = d.join("o.csv");
    let hist = d.join("h.csv");
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--seeds",
        "0",
        "--include-real",
        "--run-length",
        "base",
        "--group-by",
        "validator,operator,identity",
        "--out",
        out.to_str().unwrap(),
        "--hist",
        "vote-a",
        "--hist-grouping",
        "validator",
        "--hist-out",
        hist.to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");
    let rows = read_csv(out.to_str().unwrap());
    // Real base [0,0,1,0,0,0,2,3,4,5]: validator a (index 0) leads runs of 2 and 3.
    let a = row(&rows, "real", "base", "validator", "vote-a");
    assert_eq!(a["windows_mean"], "5");
    assert_eq!(a["runs_ge2_mean"], "2");
    assert_eq!(a["runs_ge3_mean"], "1");
    assert_eq!(a["runs_ge4_mean"], "0");
    assert_eq!(a["max_run_max"], "3");
    // opA = a + b: windows 0,0,1,0,0,0 form one run of 6.
    let op = row(&rows, "real", "base", "operator", "opA");
    assert_eq!(op["windows_mean"], "6");
    assert_eq!(op["runs_ge6_mean"], "1");
    assert_eq!(op["max_run_max"], "6");
    // Unknown operators are singletons, never merged: c and d are distinct entities.
    assert_eq!(
        row(&rows, "real", "base", "operator", "solo:vote-c")["windows_mean"],
        "1"
    );
    assert_eq!(
        row(&rows, "real", "base", "operator", "solo:vote-d")["windows_mean"],
        "1"
    );
    assert!(!rows
        .iter()
        .any(|r| r["entity"] == "null" || r["entity"].is_empty()));
    // The identity grouping uses the identity key.
    assert_eq!(
        row(&rows, "real", "base", "identity", "id-a")["windows_mean"],
        "5"
    );
    // Pooled histogram: a has one run of 2 and one run of 3.
    let h = read_csv(hist.to_str().unwrap());
    assert_eq!(h.len(), 1);
    assert_eq!(h[0]["n_runs"], "2");
    assert_eq!(h[0]["pct_2"], "50");
    assert_eq!(h[0]["pct_3"], "50");
    assert_eq!(h[0]["pct_1"], "0");
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn schema_1_snapshots_still_work() {
    let d = dir("v1");
    let snap = write(
        &d,
        "s.json",
        &format!(
            r#"{{"epoch":3,"validators":[{{"key":"a","group":"g","stake":5,"location":[{},{},{}]}},{{"key":"b","group":"g","stake":5,"location":[{},{},{}]}},{{"key":"c","group":null,"stake":5,"location":[{},{},{}]}}],"base":[0,1,2,0]}}"#,
            PARIS[0], PARIS[1], PARIS[2], LYON[0], LYON[1], LYON[2], TOKYO[0], TOKYO[1], TOKYO[2]
        ),
    );
    let out = d.join("o.csv");
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--seeds",
        "0",
        "--include-real",
        "--run-length",
        "base",
        "--group-by",
        "group,validator",
        "--out",
        out.to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");
    let rows = read_csv(out.to_str().unwrap());
    // v1 `group` is groups["group"]; null falls back to a singleton.
    assert_eq!(
        row(&rows, "real", "base", "group", "g")["windows_mean"],
        "3"
    );
    assert_eq!(
        row(&rows, "real", "base", "group", "solo:c")["windows_mean"],
        "1"
    );
    // The key is the identity.
    assert_eq!(
        row(&rows, "real", "base", "validator", "a")["windows_mean"],
        "2"
    );
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn output_is_byte_identical_across_thread_counts() {
    let d = dir("threads");
    let snap = write(&d, "s.json", &v2_snapshot());
    // Variant 0: the real schedule; variant 1: an injection with a drop. The
    // two cannot be combined (`--include-real` rejects `--inject`).
    for variant in 0..2 {
        let extra: &[&str] = if variant == 0 {
            &["--include-real"]
        } else {
            &["--inject", "X:10:-33.87,151.21", "--drop-within-km", "300"]
        };
        let mut digests = Vec::new();
        for threads in ["1", "4"] {
            let tag = format!("v{variant}t{threads}");
            let paths: Vec<String> = ["sum", "glob", "seed", "sched"]
                .iter()
                .map(|n| {
                    d.join(format!("{tag}-{n}.csv"))
                        .to_str()
                        .unwrap()
                        .to_string()
                })
                .collect();
            let mut args = vec![
                "--snapshot",
                &snap,
                "--seeds",
                "40",
                "--windows",
                "600",
                "--run-length",
                "base,1,3,5",
                "--stake-floor",
                "1/10,3/20",
                "--group-by",
                "validator,identity,operator,country",
                "--out",
                &paths[0],
                "--global-out",
                &paths[1],
                "--per-seed-out",
                &paths[2],
                "--schedule-out",
                &paths[3],
            ];
            args.extend_from_slice(extra);
            let (code, err) = run_env(&args, Some(threads));
            assert_eq!(code, 0, "{err}");
            digests.push(
                paths
                    .iter()
                    .map(|p| std::fs::read(p).unwrap())
                    .collect::<Vec<_>>(),
            );
        }
        for (a, b) in digests[0].iter().zip(&digests[1]) {
            assert!(!a.is_empty());
            assert_eq!(a, b, "output differs between 1 and 4 threads");
        }
    }
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn run_length_one_equals_base_and_amp_is_empty_when_base_is_zero() {
    let d = dir("amp");
    let snap = write(&d, "s.json", &v2_snapshot());
    let out = d.join("o.csv");
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--seeds",
        "6",
        "--windows",
        "300",
        "--run-length",
        "base,1,3,7",
        "--group-by",
        "validator",
        "--out",
        out.to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");
    let rows = read_csv(out.to_str().unwrap());
    let mut empty_amp = 0;
    let mut nonempty_amp = 0;
    for r in &rows {
        let base = row(&rows, &r["set"], "base", "validator", &r["entity"]);
        if r["run_length"] == "1" {
            // R=1 returns the base schedule unchanged.
            let strip = |m: &BTreeMap<String, String>| {
                m.iter()
                    .filter(|(k, _)| *k != "run_length")
                    .map(|(k, v)| format!("{k}={v}"))
                    .collect::<Vec<_>>()
            };
            assert_eq!(strip(r), strip(base));
        }
        for k in 2..=8 {
            let base_mean: f64 = base[&format!("runs_ge{k}_mean")].parse().unwrap();
            let amp = &r[&format!("amp_ge{k}")];
            let mean: f64 = r[&format!("runs_ge{k}_mean")].parse().unwrap();
            let extra: f64 = r[&format!("extra_ge{k}")].parse().unwrap();
            assert!((extra - (mean - base_mean)).abs() < 1e-12);
            if base_mean == 0.0 {
                assert_eq!(amp, "", "amp must be empty when the base mean is 0");
                empty_amp += 1;
            } else {
                let a: f64 = amp.parse().unwrap();
                assert!((a - mean / base_mean).abs() < 1e-12);
                nonempty_amp += 1;
            }
        }
    }
    assert!(
        empty_amp > 0 && nonempty_amp > 0,
        "{empty_amp} {nonempty_amp}"
    );
    // The reorder does lengthen runs: some entity has amp > 1 at R=7.
    assert!(rows
        .iter()
        .any(|r| r["run_length"] == "7" && r["amp_ge2"].parse::<f64>().is_ok_and(|a| a > 1.0)));
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn injection_share_and_sybil_equivalence() {
    let d = dir("inject");
    let snap = write(&d, "s.json", &v2_snapshot());
    let share = |inject: &[&str]| -> f64 {
        let out = d.join(format!("o{}.csv", inject.len()));
        let mut args = vec![
            "--snapshot",
            &snap,
            "--seeds",
            "2",
            "--windows",
            "200",
            "--run-length",
            "3",
            "--group-by",
            "validator,operator",
            "--out",
            out.to_str().unwrap(),
        ];
        for i in inject {
            args.push("--inject");
            args.push(i);
        }
        let (code, err) = run(&args);
        assert_eq!(code, 0, "{err}");
        let rows = read_csv(out.to_str().unwrap());
        // The same NAME is the same entity in every grouping, with the same share.
        let v: f64 = row(&rows, "synthetic", "3", "validator", "inject:A")["stake_share"]
            .parse()
            .unwrap();
        let o: f64 = row(&rows, "synthetic", "3", "operator", "inject:A")["stake_share"]
            .parse()
            .unwrap();
        assert_eq!(v, o);
        v
    };
    let once = share(&["A:10:-33.87,151.21"]);
    let twice = share(&["A:5:-33.87,151.21", "A:5:-33.87,151.21"]);
    assert!((once - 0.10).abs() < 1e-6, "{once}");
    assert!((twice - 0.10).abs() < 1e-6, "{twice}");
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn drop_within_km_uses_the_first_injection_as_center() {
    let d = dir("drop");
    let snap = write(&d, "s.json", &v2_snapshot());
    let entities = |km: &str| -> Vec<String> {
        let out = d.join(format!("o{km}.csv"));
        let (code, err) = run(&[
            "--snapshot",
            &snap,
            "--seeds",
            "1",
            "--windows",
            "100",
            "--run-length",
            "3",
            "--group-by",
            "validator",
            "--inject",
            "P:5:48.8566,2.3522",
            "--drop-within-km",
            km,
            "--out",
            out.to_str().unwrap(),
        ]);
        assert_eq!(code, 0, "{err}");
        let mut e: Vec<String> = read_csv(out.to_str().unwrap())
            .into_iter()
            .map(|r| r["entity"].clone())
            .collect();
        e.sort();
        e.dedup();
        e
    };
    // Paris is 0 km away (validators a and e), Lyon about 392 km, Tokyo 9,700 km.
    let none = entities("0");
    // 0 km drops exactly the validators that sit on the injection point.
    assert!(!none.contains(&"vote-a".to_string()) && !none.contains(&"vote-e".to_string()));
    assert!(none.contains(&"vote-b".to_string()));
    let r100 = entities("100");
    assert!(!r100.contains(&"vote-a".into()) && !r100.contains(&"vote-e".into()));
    assert!(
        r100.contains(&"vote-b".into()),
        "Lyon stays at 100 km: {r100:?}"
    );
    let r500 = entities("500");
    assert!(
        !r500.contains(&"vote-b".into()),
        "Lyon is dropped at 500 km: {r500:?}"
    );
    assert!(r500.contains(&"vote-c".into()) && r500.contains(&"vote-d".into()));
    assert!(r500.contains(&"inject:P".into()));
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn bad_arguments_exit_with_a_message() {
    let d = dir("args");
    let snap = write(&d, "s.json", &v2_snapshot());
    let out = d.join("o.csv");
    let o = out.to_str().unwrap();
    let cases: Vec<(Vec<&str>, i32)> = vec![
        (
            vec!["--snapshot", &snap, "--out", o, "--drop-within-km", "100"],
            2,
        ),
        (
            vec![
                "--snapshot",
                &snap,
                "--out",
                o,
                "--include-real",
                "--drop-within-km",
                "100",
                "--inject",
                "A:5:1,2",
            ],
            2,
        ),
        (
            vec![
                "--snapshot",
                &snap,
                "--out",
                o,
                "--include-real",
                "--inject",
                "A:5:1,2",
            ],
            2,
        ),
        (
            vec![
                "--snapshot",
                &snap,
                "--out",
                o,
                "--inject",
                "A:50:1,2",
                "--inject",
                "B:50:1,2",
            ],
            1,
        ),
        (
            vec!["--snapshot", &snap, "--out", o, "--inject", "A:5:95,2"],
            2,
        ),
        (
            vec!["--snapshot", &snap, "--out", o, "--run-length", "0"],
            2,
        ),
        (
            vec!["--snapshot", &snap, "--out", o, "--stake-floor", "2/1"],
            2,
        ),
        (
            vec!["--snapshot", &snap, "--out", o, "--group-by", "planet"],
            2,
        ),
        (vec!["--snapshot", &snap, "--out", o, "--hist", "vote-a"], 2),
        (vec!["--snapshot", &snap, "--out", o, "--seeds", "0"], 2),
        (vec!["--out", o], 2),
        (vec!["--snapshot", "/nonexistent.json", "--out", o], 1),
    ];
    for (args, want) in cases {
        let (code, err) = run(&args);
        assert_eq!(code, want, "{args:?}: {err}");
        assert!(err.contains("geosched sweep"), "{err}");
    }
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn committed_snapshot_sweeps() {
    // epoch-1101/ip.json is a schema 2 file with a real base schedule: the real
    // set at R=base covers every window of it exactly once.
    let snap = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../snapshots/epoch-1101/ip.json"
    );
    let d = dir("committed");
    let out = d.join("o.csv");
    let (code, err) = run(&[
        "--snapshot",
        snap,
        "--seeds",
        "2",
        "--include-real",
        "--run-length",
        "base,7",
        "--group-by",
        "validator",
        "--out",
        out.to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");
    let rows = read_csv(out.to_str().unwrap());
    let real: Vec<_> = rows
        .iter()
        .filter(|r| r["set"] == "real" && r["run_length"] == "base")
        .collect();
    assert_eq!(real.len(), 654);
    let windows: f64 = real
        .iter()
        .map(|r| r["windows_mean"].parse::<f64>().unwrap())
        .sum();
    assert_eq!(windows, 108_000.0);
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn include_real_with_inject_is_rejected_with_a_reason() {
    let d = dir("real-inject");
    let snap = write(&d, "s.json", &v2_snapshot());
    let out = d.join("o.csv");
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--include-real",
        "--inject",
        "A:5:48.85,2.35",
        "--out",
        out.to_str().unwrap(),
    ]);
    assert_eq!(code, 2, "{err}");
    assert!(
        err.contains("--inject is incompatible with --include-real"),
        "{err}"
    );
    assert!(!out.exists(), "nothing is written on a usage error");
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn hist_accepts_the_bare_injection_name() {
    let d = dir("hist-bare");
    let snap = write(&d, "s.json", &v2_snapshot());
    let hist = |names: &str| -> Vec<BTreeMap<String, String>> {
        let out = d.join("o.csv");
        let h = d.join(format!("h-{}.csv", names.replace(':', "_")));
        let (code, err) = run(&[
            "--snapshot",
            &snap,
            "--seeds",
            "4",
            "--windows",
            "400",
            "--run-length",
            "3",
            "--group-by",
            "validator",
            "--inject",
            "ADV:10:-33.87,151.21",
            "--hist",
            names,
            "--hist-grouping",
            "validator",
            "--hist-out",
            h.to_str().unwrap(),
            "--out",
            out.to_str().unwrap(),
        ]);
        assert_eq!(code, 0, "{err}");
        read_csv(h.to_str().unwrap())
    };
    let bare = hist("ADV");
    let full = hist("inject:ADV");
    assert!(!bare.is_empty());
    // Same entity, same counts; the label is the one the user typed.
    assert_eq!(bare.len(), full.len());
    for (b, f) in bare.iter().zip(&full) {
        assert_eq!(b["entity"], "ADV");
        assert_eq!(f["entity"], "inject:ADV");
        assert_eq!(b["n_runs"], f["n_runs"]);
        assert_eq!(b["pct_1"], f["pct_1"]);
    }
    assert!(bare.iter().any(|r| r["n_runs"].parse::<u64>().unwrap() > 0));
    // A name that is neither is still an error.
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--inject",
        "ADV:10:-33.87,151.21",
        "--hist",
        "NOPE",
        "--hist-grouping",
        "validator",
        "--hist-out",
        d.join("x.csv").to_str().unwrap(),
        "--out",
        d.join("y.csv").to_str().unwrap(),
    ]);
    assert_eq!(code, 1, "{err}");
    assert!(err.contains("no entity"), "{err}");
    std::fs::remove_dir_all(&d).ok();
}

#[test]
fn schedule_out_indexes_follow_the_evaluated_list_after_a_drop() {
    let d = dir("sched-drop");
    let snap = write(&d, "s.json", &v2_snapshot());
    let sched = d.join("sched.txt");
    let (code, err) = run(&[
        "--snapshot",
        &snap,
        "--seeds",
        "2",
        "--windows",
        "200",
        "--run-length",
        "3",
        "--group-by",
        "validator",
        "--inject",
        "P:5:48.8566,2.3522",
        "--drop-within-km",
        "100",
        "--schedule-out",
        sched.to_str().unwrap(),
        "--out",
        d.join("o.csv").to_str().unwrap(),
    ]);
    assert_eq!(code, 0, "{err}");
    let text = std::fs::read_to_string(&sched).unwrap();
    let mut lines = text.lines();
    let header = lines.next().unwrap();
    assert!(header.starts_with('#'));
    assert!(
        header.contains("--drop-within-km") && header.contains("injections"),
        "{header}"
    );
    assert!(
        !header.contains("validator indexes in snapshot order"),
        "stale wording: {header}"
    );
    // Paris (a, e) is dropped: 4 validators kept + 1 injection = 5 entries.
    let mut max = 0usize;
    let mut n = 0;
    for l in lines {
        let order = l.rsplit(',').next().unwrap();
        for i in order.split_whitespace() {
            max = max.max(i.parse().unwrap());
        }
        n += 1;
    }
    assert!(n > 0);
    assert!(max <= 4, "index {max} beyond kept validators + injection");
    std::fs::remove_dir_all(&d).ok();
}
