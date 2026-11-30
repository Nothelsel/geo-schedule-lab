#!/usr/bin/env python3
"""Markdown IPDB2 vs DB-IP sensitivity table. usage: sensitivity_table.py results > sensitivity_table.md

IPDB2 is a second IP geolocation database, used for an internal sensitivity check. Its per-validator
results are NOT published: only the aggregate table `sensitivity_table.md` is. The baseline CSVs
(same layout as results/csv/, plus the old snapshot as ip.json) are read from the directory in $IPDB2_BASELINE. When it is unset or
missing, the script prints a message on stderr, writes nothing to stdout and exits 0: the committed
sensitivity_table.md is then the record and nothing is regenerated."""
import csv, io, json, subprocess, sys, os

new_dir = sys.argv[1]
repo = os.path.dirname(os.path.abspath(new_dir.rstrip("/")))
BASELINE = os.environ.get("IPDB2_BASELINE", "")


def baseline_file(fname):
    path = os.path.join(BASELINE, fname) if BASELINE else ""
    if not path or not os.path.isfile(path):
        print("IPDB2 baseline not available (set IPDB2_BASELINE to a directory of baseline CSVs): "
              "the IPDB2 results are internal and only the aggregate table is published; the "
              "committed sensitivity_table.md is the record, nothing regenerated", file=sys.stderr)
        sys.exit(0)
    with open(path, newline="") as fh:
        return fh.read()


def rd(d, f):
    if d == "old":
        return list(csv.DictReader(io.StringIO(baseline_file(f + ".csv"))))
    with open(f"{d}/csv/{f}.csv", newline="") as fh:
        return list(csv.DictReader(fh))


def num(x):
    return None if x in ("", None) else float(x)


def fmt(x, nd=1, pct=False):
    if x is None:
        return "n/a"
    return f"{x:.{nd}f}" + ("%" if pct else "")


def dl(a, b, nd=1, unit=""):
    if a is None or b is None:
        return "n/a"
    return f"{b - a:+.{nd}f}{unit}"


ROWS = []


def add(name, a, b, nd=1, unit="", raw=False):
    if raw:
        ROWS.append((name, a, b, "flip" if a != b else "same"))
    else:
        ROWS.append((name, fmt(a, nd) + unit, fmt(b, nd) + unit, dl(a, b, nd, unit)))


D = {}
for tag, d in (("o", "old"), ("n", new_dir)):
    D[tag] = dict(c4=rd(d, "c4_table"), me=rd(d, "main_entities"), re=rd(d, "rule_eval"),
                  h2=rd(d, "r3_vs_r7_aggregate_operators_lt10"), adv=rd(d, "adv_grid"), syb=rd(d, "sybil"))

# C4
def c4(tag, setup_prefix, R, bucket):
    for r in D[tag]["c4"]:
        if r["setup"].startswith(setup_prefix) and r["R"] == str(R) and r["bucket_run_length"] == str(bucket):
            return num(r["diff_pp"]), r["verdict_6pp"]
    return None, None

for R, bks in ((1, (1, 2, 3)), (2, (1, 2)), (3, (1, 2, 3))):
    for b in bks:
        a, va = c4("o", "C4 pre", R, b)
        n, vn = c4("n", "C4 pre", R, b)
        ROWS.append((f"C4 R={R} bucket {b} diff vs SIMD (pp) [verdict]", f"{a:+.2f} [{va}]", f"{n:+.2f} [{vn}]", f"{n - a:+.2f}"))
for R, bks in ((2, (1, 2)), (3, (1, 2, 3))):
    for b in bks:
        a, va = c4("o", "C4b post hoc (also drop all validators within 9000", R, b)
        n, vn = c4("n", "C4b post hoc (also drop all validators within 9000", R, b)
        ROWS.append((f"C4b 9,000 km (post hoc) R={R} bucket {b} diff (pp)", f"{a:+.2f} [{va}]", f"{n:+.2f} [{vn}]", f"{n - a:+.2f}"))


def ent(tag, mode, grouping, pred, R=3, k=3, floor="1/10"):
    for r in D[tag]["me"]:
        if (r["mode"], r["floor"], r["grouping"], r["R"], r["k"]) == (mode, floor, grouping, str(R), str(k)) and pred(r):
            return r
    raise KeyError((mode, grouping))


fig = lambda r: r["entity"] == "alias:Figment"
for nm, grouping, pred in (("Figment alias (operator)", "operator", fig),
                           ("AS395201 (hosting; DB-IP org Allnodes Inc)", "hosting", lambda r: r["entity"].strip() == "AS395201")):
    # Groups only: values of the second source for single vote accounts are not published.
    o, n = ent("o", "ip", grouping, pred), ent("n", "ip", grouping, pred)
    add(f"H1 {nm}: stake %", num(o["stake_share"]) * 100, num(n["stake_share"]) * 100, 2)
    ROWS.append((f"H1 {nm}: runs>=3 base -> R=3", f"{o['base_mean']} -> {o['R_mean']}", f"{n['base_mean']} -> {n['R_mean']}", ""))
    ROWS.append((f"H1 {nm}: A3 [95% CI]", f"{num(o['amp']):.1f}x [{num(o['amp_ci_lo']):.1f},{num(o['amp_ci_hi']):.1f}]",
                 f"{num(n['amp']):.1f}x [{num(n['amp_ci_lo']):.1f},{num(n['amp_ci_hi']):.1f}]", f"{num(n['amp']) - num(o['amp']):+.1f}x"))
    ROWS.append((f"H1 {nm}: extra runs/epoch [95% CI]", f"+{num(o['extra']):.0f} [{num(o['extra_ci_lo']):.0f},{num(o['extra_ci_hi']):.0f}]",
                 f"+{num(n['extra']):.0f} [{num(n['extra_ci_lo']):.0f},{num(n['extra_ci_hi']):.0f}]", f"{num(n['extra']) - num(o['extra']):+.0f}"))

# verdicts per mode (floor 1/10, R3, k3): operator / hosting, with n_qualifying
for mode in ("ip", "metro", "jitter50"):
    def v(tag):
        out = []
        for g in ("operator", "hosting"):
            for r in D[tag]["re"]:
                if (r["mode"], r["floor"], r["R"], r["k"], r["grouping"]) == (mode, "1/10", "3", "3", g):
                    out.append(f"{g} {r['verdict']} ({r['n_qualifying_GO']})")
        return "; ".join(out)
    a, b = v("o"), v("n")
    ROWS.append((f"H1 verdict {mode} (floor 1/10, R=3, runs>=3; n GO)", a, b, "flip" if a.split(" (")[0:1] != b.split(" (")[0:1] or [x.split()[1] for x in a.split("; ")] != [x.split()[1] for x in b.split("; ")] else "same"))
for mode in ("metro", "jitter50"):
    o, n = ent("o", mode, "operator", fig), ent("n", mode, "operator", fig)
    ROWS.append((f"Figment alias R=3 runs>=3, {mode} mode (base {o['base_mean']})", f"{o['R_mean']} (A3 {num(o['amp']):.1f}x)", f"{n['R_mean']} (A3 {num(n['amp']):.1f}x)", f"{num(n['R_mean']) - num(o['R_mean']):+.1f}"))
o, n = ent("o", "ip", "operator", fig), ent("n", "ip", "operator", fig)
ROWS.append(("Figment alias R=3 runs>=3, ip mode", f"{o['R_mean']} (A3 {num(o['amp']):.1f}x)", f"{n['R_mean']} (A3 {num(n['amp']):.1f}x)", f"{num(n['R_mean']) - num(o['R_mean']):+.1f}"))

# H2
for k in (3, 5, 7):
    o = [r for r in D["o"]["h2"] if r["mode"] == "ip" and r["k"] == str(k)][0]
    n = [r for r in D["n"]["h2"] if r["mode"] == "ip" and r["k"] == str(k)][0]
    ROWS.append((f"H2 602 ops <10%, runs>={k}: R3 -> R7 runs/epoch", f"{o['R3_total_runs']} -> {o['R7_total_runs']}",
                 f"{n['R3_total_runs']} -> {n['R7_total_runs']}", f"R7-R3 {num(o['delta_runs']):+.1f} -> {num(n['delta_runs']):+.1f}"))
    ROWS.append((f"H2 runs>={k}: delta P(window starts run) (pp), R7-R3", f"{num(o['delta_pp']):+.3f}", f"{num(n['delta_pp']):+.3f}", f"{num(n['delta_pp']) - num(o['delta_pp']):+.3f}"))

# BAM
def bam(tag, R):
    for r in D[tag]["me"]:
        if r["mode"] == "ip" and r["floor"] == "1/10" and r["grouping"] == "family" and r["entity"] == "BAM" and r["R"] == str(R) and r["k"] == "7":
            return num(r["base_mean"]), num(r["R_mean"])
bo3, bn3, bo7, bn7 = bam("o", 3), bam("n", 3), bam("o", 7), bam("n", 7)
add("BAM runs>=7: base", bo3[0], bn3[0], 1)
add("BAM runs>=7: R=3", bo3[1], bn3[1], 1)
add("BAM runs>=7: R=7", bo7[1], bn7[1], 1)

# adversary
def adv(tag, R=3, st="5"):
    return {r["metro"]: r for r in D[tag]["adv"] if r["stake_pct"] == st and r["R"] == str(R)}
ao, an = adv("o"), adv("n")
for code, nm in (("BOM", "Mumbai"), ("SYD", "Sydney"), ("FRA", "Frankfurt"), ("IAD", "Ashburn")):
    key = code if code in ao else [k for k, r in ao.items() if r["name"].startswith(nm)][0]
    o, n = ao[key], an[key]
    ROWS.append((f"Adv 5% R=3 runs>=3 {nm} (A3)", f"{num(o['R_ge3']):.1f} ({num(o['amp3']):.1f}x)", f"{num(n['R_ge3']):.1f} ({num(n['amp3']):.1f}x)", f"{num(n['R_ge3']) - num(o['R_ge3']):+.1f}"))
def mm(a):
    rs = sorted(a.values(), key=lambda r: num(r["R_ge3"]))
    return rs[0], rs[-1]
(lo_o, hi_o), (lo_n, hi_n) = mm(ao), mm(an)
ROWS.append(("Adv 5% R=3 runs>=3 min over metros (metro)", f"{num(lo_o['R_ge3']):.1f} ({lo_o['name']}, n={len(ao)})", f"{num(lo_n['R_ge3']):.1f} ({lo_n['name']}, n={len(an)})", f"{num(lo_n['R_ge3']) - num(lo_o['R_ge3']):+.1f}"))
ROWS.append(("Adv 5% R=3 runs>=3 max over metros (metro)", f"{num(hi_o['R_ge3']):.1f} ({hi_o['name']})", f"{num(hi_n['R_ge3']):.1f} ({hi_n['name']})", f"{num(hi_n['R_ge3']) - num(hi_o['R_ge3']):+.1f}"))

# adversary distribution over the 39 metros (stake_pct=5, R=3, runs>=3)
chg = {k: (num(an[k]["R_ge3"]) - num(ao[k]["R_ge3"])) / num(ao[k]["R_ge3"]) * 100 for k in ao if k in an and num(ao[k]["R_ge3"]) > 0}
down = sum(1 for v in chg.values() if v < 0)
up = sum(1 for v in chg.values() if v > 0)
kmin, kmax = min(chg, key=chg.get), max(chg, key=chg.get)
ROWS.append(("Adv 5% R=3 runs>=3: metros down / up (of those with IPDB2 value > 0)", f"n={len(chg)}", f"{down} down / {up} up", ""))
ROWS.append(("Adv 5% R=3 runs>=3: largest drop (% change)", "", f"{ao[kmin]['name']} ({kmin}) {chg[kmin]:+.1f}%", ""))
ROWS.append(("Adv 5% R=3 runs>=3: largest rise (% change)", "", f"{an[kmax]['name']} ({kmax}) {chg[kmax]:+.1f}%", ""))

# sybil
def syb(tag, city, var, R):
    for r in D[tag]["syb"]:
        if (r["city"], r["variant"], r["R"]) == (city, var, str(R)) and r["metric"].startswith("P(3"):
            return num(r["mean"]), num(r["ci95_lo"]), num(r["ci95_hi"])
for var in ("1x10", "2x5"):
    o, n = syb("o", "FRA", var, 7), syb("n", "FRA", var, 7)
    ROWS.append((f"Sybil Frankfurt R=7 P(3 consecutive) {var} (%)", f"{o[0]:.3f} [{o[1]:.3f},{o[2]:.3f}]", f"{n[0]:.3f} [{n[1]:.3f},{n[2]:.3f}]", f"{n[0] - o[0]:+.3f} pp"))
vals = {}
for tag in ("o", "n"):
    vs = [num(r["mean"]) for r in D[tag]["syb"] if r["metric"].startswith("P(3") and r["R"] == "7"]
    vals[tag] = (min(vs), max(vs), len(vs))
ROWS.append(("Sybil P(3 consec.) range over cities x variants at R=7 (%)", f"{vals['o'][0]:.3f}-{vals['o'][1]:.3f} (n={vals['o'][2]})", f"{vals['n'][0]:.3f}-{vals['n'][1]:.3f} (n={vals['n'][2]})", ""))
for city in ("FRA", "SYD"):
    for R in (7,):
        o = (syb("o", city, "1x10", R)[0] - syb("o", city, "2x5", R)[0])
        n = (syb("n", city, "1x10", R)[0] - syb("n", city, "2x5", R)[0])
        ROWS.append((f"Sybil {city} R={R}: 1x10 minus 2x5 (pp)", f"{o:+.4f}", f"{n:+.4f}", ""))

# co-location: stake on ip points shared by >= 2 validators, and Figment's points
def points(txt):
    vs = json.loads(txt)["validators"]
    tot = sum(v["stake"] for v in vs)
    P = {}
    for v in vs:
        P.setdefault(tuple(v["location"]), []).append(v)
    return vs, tot, P


def colo(txt):
    vs, tot, P = points(txt)
    shared = sum(v["stake"] for g in P.values() if len(g) >= 2 for v in g) / tot * 100
    # Aggregate only: per-point values of the second source are not published.
    return {"shared": shared, "npts": len(P)}


co, cn = colo(baseline_file("ip.json")), colo(open(f"{repo}/snapshots/epoch-1101/ip.json").read())
ROWS.append(("Co-location (E): stake on ip points shared by >=2 validators (%)", f"{co['shared']:.1f}", f"{cn['shared']:.1f}", f"{cn['shared'] - co['shared']:+.1f}"))

print("| Headline | IPDB2 | DB-IP | delta |\n|---|---|---|---|")
for r in ROWS:
    print("| " + " | ".join(str(x) for x in r) + " |")
