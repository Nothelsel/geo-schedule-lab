#!/usr/bin/env python3
"""Analysis of the P3 runs (stdlib only).  usage: analyze.py SNAPDIR RAWDIR RESDIR

Inputs : raw sweep outputs written by results/run_all.sh.
Outputs: results/csv/*.csv, results/analysis_log.txt (all numbers quoted in RESULTS.md).
Statistics: mean over seeds with t-based 95% CI; amplification = mean(R)/mean(base) paired by
seed (same base_s for every R), 95% percentile bootstrap CI over seeds (B=2000, fixed RNG seed).
When the base mean is below 1 the ratio is not reported, only the extra runs per epoch.
"""
import csv, json, math, random, sys, os, collections

SNAP, RAW, RES = sys.argv[1:4]
CSV = os.path.join(RES, "csv")
W = 108000
B = 2000
KS = (2, 3, 4, 5, 6, 7, 8)
T = {9: 2.262, 19: 2.093, 49: 2.010, 199: 1.972}
LOG = open(os.path.join(RES, "analysis_log.txt"), "w")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    LOG.write(s + "\n")


def tcrit(df):
    return T.get(df, 1.96)


def mean(v):
    return sum(v) / len(v)


def sd(v):
    m = mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else 0.0


def ci_mean(v):
    m = mean(v)
    h = tcrit(len(v) - 1) * sd(v) / math.sqrt(len(v))
    return m, m - h, m + h


_rng = random.Random(20261130)
_IDX = {}


def idxs(n):
    if n not in _IDX:
        _IDX[n] = [[_rng.randrange(n) for _ in range(n)] for _ in range(B)]
    return _IDX[n]


def pct(v, p):
    v = sorted(v)
    k = p * (len(v) - 1)
    lo = int(math.floor(k))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def boot(vb, vr):
    """paired by seed: returns (amp, amp_lo, amp_hi, extra, extra_lo, extra_hi); amp None if base mean < 1"""
    n = len(vb)
    mb, mr = mean(vb), mean(vr)
    ex = mr - mb
    exs, amps = [], []
    for ix in idxs(n):
        sb = sum(vb[i] for i in ix) / n
        sr = sum(vr[i] for i in ix) / n
        exs.append(sr - sb)
        if sb > 0:
            amps.append(sr / sb)
    e_lo, e_hi = pct(exs, 0.025), pct(exs, 0.975)
    if mb < 1 or len(amps) < B * 0.99:
        return None, None, None, ex, e_lo, e_hi
    return mr / mb, pct(amps, 0.025), pct(amps, 0.975), ex, e_lo, e_hi


def f(x, nd=3):
    if x is None or x == "":
        return ""
    return ("%." + str(nd) + "g") % x


def read_csv(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(name, header, rows):
    with open(os.path.join(CSV, name), "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    log("wrote csv/%s (%d rows)" % (name, len(rows)))


# ---------------------------------------------------------------- names
groups = json.load(open(os.path.join(SNAP, "groups.json")))
vname = {k: (v.get("name") or "") for k, v in groups["validators"].items()}
asn_org = {}
for k, v in groups["validators"].items():
    # AS organisation = DB-IP IP to ASN Lite org field (groups.json asn / asn_org); no other source
    if v.get("asn"):
        asn_org.setdefault(v["asn"], v.get("asn_org") or "")


def label(grouping, ent):
    if ent.startswith("solo:"):
        k = ent[5:]
        return "%s (%s)" % (vname.get(k) or "no name", k[:8])
    if grouping == "validator":
        return "%s (%s)" % (vname.get(ent) or "no name", ent[:8])
    if grouping == "hosting":
        return "%s %s" % (ent, asn_org.get(ent, ""))
    return ent


# ---------------------------------------------------------------- 1. C4
SIMD = {
    "1": [94.7, 5.0, 0.3, 0.0],
    "2": [55.2, 44.0, 0.4, 0.3, 0.0],
    "3": [53.5, 24.0, 22.3, 0.1, 0.0],
}


def hist_rows(path):
    out = {}
    for r in read_csv(path):
        out[r["run_length"]] = [float(r["pct_%d" % k]) for k in range(1, 10) if ("pct_%d" % k) in r] + [float(r["pct_9plus"])]
        out[r["run_length"] + "_n"] = int(r["n_runs"])
    return out


def c4_table(tag, path, rows, strict):
    h = hist_rows(path)
    allok = True
    for R in ("base", "1", "2", "3"):
        if R not in h:
            continue
        simd = SIMD.get("1" if R == "base" else R)
        vals = h[R]
        for b in range(1, 6):
            ours = vals[b - 1]
            ref = simd[b - 1] if (simd and b <= len(simd)) else None
            if ref is None:
                rows.append([tag, R, b, f(ours, 4), "", "", "", h[R + "_n"]])
                continue
            diff = ours - ref
            ok = abs(diff) <= 6.0
            if R != "base":
                allok = allok and ok
            rows.append([tag, R, b, f(ours, 4), ref, f(diff, 3), "PASS" if ok else "FAIL", h[R + "_n"]])
    return allok


crow = []
ok_main = c4_table("C4 pre-registered (ip, ADV 5% Sydney, D=5000 km, floor 1/10, 200 seeds)", os.path.join(CSV, "c4_hist.csv"), crow, True)
ok_b = {}
for D2 in (9000, 11000):
    ok_b[D2] = c4_table("C4b post hoc (also drop all validators within %d km of Sydney)" % D2, os.path.join(CSV, "c4b_hist_D%d.csv" % D2), crow, False)
write_csv("c4_table.csv", ["setup", "R", "bucket_run_length", "ours_pct", "simd_pct", "diff_pp", "verdict_6pp", "n_runs_pooled"], crow)
log("C4 pre-registered all buckets within 6 pp (R=1,2,3):", ok_main, " C4b:", ok_b)
srow = []
for tag in ("s3_f1_10", "s5_f1_20", "s5_f3_20", "s8_f1_10", "s10_f1_10"):
    h = hist_rows(os.path.join(CSV, "c4s_hist_%s.csv" % tag))
    for R in ("1", "2", "3"):
        srow.append([tag, R] + [f(x, 4) for x in h[R][:5]] + [h[R + "_n"]])
write_csv("c4_sensitivity.csv", ["stake_floor_tag", "R", "pct1", "pct2", "pct3", "pct4", "pct5", "n_runs"], srow)

# ---------------------------------------------------------------- 2. main grid
MODES = ("ip", "metro", "jitter50")
FLOORS = ("1/20", "1/10", "3/20")
RS = ("1", "3", "5", "7")
GR = ("validator", "operator", "hosting", "family", "country")

summ = {}   # (mode, set, R, floor, grouping, entity) -> dict
for mode in MODES:
    for r in read_csv(os.path.join(RAW, "main_%s.csv" % mode)):
        summ[(mode, r["set"], r["run_length"], r["stake_floor"], r["grouping"], r["entity"])] = r

stake = {}
for (mode, st, R, fl, g, e), r in summ.items():
    if mode == "ip" and st == "synthetic" and R == "base" and fl == "1/10":
        stake[(g, e)] = float(r["stake_share"])


def mu(mode, R, fl, g, e, k, st="synthetic"):
    return float(summ[(mode, st, R, fl, g, e)]["runs_ge%d_mean" % k])


def rule(mode, fl, R, k, grouping):
    """pre-registered rule on groups with < 10% stake; returns (verdict, [(amp, extra, entity, stake, base)])"""
    ents = [e for (g, e), s in stake.items() if g == grouping and s < 0.10]
    qual, alive = [], 0
    allrows = []
    for e in ents:
        b = mu(mode, "base", fl, grouping, e, k)
        gv = mu(mode, R, fl, grouping, e, k)
        ex = gv - b
        amp = (gv / b) if b > 0 else (math.inf if gv > 0 else 0.0)
        allrows.append((ex, amp, e, stake[(grouping, e)], b, gv))
        if amp >= 3 and ex >= 50:
            qual.append((ex, amp, e, stake[(grouping, e)], b, gv))
        if not (amp < 1.5 or ex < 10):
            alive += 1
    if qual:
        v = "GO"
    elif alive == 0:
        v = "NO-GO"
    else:
        v = "weak"
    qual.sort(reverse=True)
    allrows.sort(reverse=True)
    return v, qual, allrows, alive


rrows = []
for mode in MODES:
    for fl in FLOORS:
        for R in ("3", "5", "7"):
            for k in (3, 5, 7):
                for g in ("operator", "hosting", "validator"):
                    v, q, allr, alive = rule(mode, fl, R, k, g)
                    top = allr[0]
                    rrows.append([mode, fl, R, k, g, v, len(q), alive, label(g, top[2]), f(top[3], 4), f(top[4], 4), f(top[5], 4), f(top[0], 4), f(top[1], 4)])
write_csv("rule_eval.csv", ["mode", "floor", "R", "k", "grouping", "verdict", "n_qualifying_GO", "n_not_dead", "top_entity_by_extra", "top_stake", "top_base_mean", "top_R_mean", "top_extra", "top_amp"], rrows)
for r in rrows:
    if r[0] == "ip" and r[1] == "1/10" and r[4] in ("operator", "hosting"):
        log("RULE", r[:8], "top:", r[8:])

# candidate entities for CIs
cand = collections.defaultdict(set)   # (mode, fl, grouping) -> entities
for mode in MODES:
    for fl in FLOORS:
        for g in GR:
            lst = [(e, s) for (gg, e), s in stake.items() if gg == g]
            ents = set(e for e, s in lst if s >= 0.05)
            for R, k in (("3", 3), ("7", 3), ("7", 5), ("7", 7), ("5", 5)):
                lo = sorted(((mu(mode, R, fl, g, e, k) - mu(mode, "base", fl, g, e, k)), e) for e, s in lst if s < 0.10)
                ents |= set(e for _, e in lo[-12:])
            cand[(mode, fl, g)] = ents
need = collections.defaultdict(set)
for (mode, fl, g), es in cand.items():
    for e in es:
        need[mode].add((fl, g, e))

# per-seed vectors for candidates
vec = {}   # (mode, R, fl, g, e) -> {k: [per seed]} and windows
agg_ops = {}  # sums over operators <10% stake: (mode, R, fl) -> {k: [per seed]}
small_ops = set(e for (g, e), s in stake.items() if g == "operator" and s < 0.10)
for mode in MODES:
    nd = need[mode]
    cols = {}
    with open(os.path.join(RAW, "main_%s_perseed.csv" % mode), newline="") as fh:
        rd = csv.reader(fh)
        hdr = next(rd)
        ix = {h: i for i, h in enumerate(hdr)}
        for row in rd:
            if row[ix["set"]] != "synthetic":
                continue
            R, fl, g, e = row[ix["run_length"]], row[ix["stake_floor"]], row[ix["grouping"]], row[ix["entity"]]
            seed = int(row[ix["seed"]]) - 1000000
            if g == "operator" and e in small_ops and R in ("3", "7") and fl == "1/10":
                a = agg_ops.setdefault((mode, R, fl), {k: collections.defaultdict(int) for k in (3, 5, 7)})
                for k in (3, 5, 7):
                    a[k][seed] += int(row[ix["runs_ge%d" % k]])
            if (fl, g, e) in nd:
                d = vec.setdefault((mode, R, fl, g, e), {k: {} for k in KS})
                for k in KS:
                    d[k][seed] = int(row[ix["runs_ge%d" % k]])
            if (fl, g, e) in nd and R == "base":
                pass
    log("per-seed read", mode)


def seedvec(d, k):
    return [d[k][s] for s in sorted(d[k])]


# base for R=1 equals "base" rows; verify R=1 == base on candidates
mism = 0
for (mode, R, fl, g, e), d in vec.items():
    if R == "1":
        b = vec.get((mode, "base", fl, g, e))
        if b is not None and any(seedvec(b, k) != seedvec(d, k) for k in KS):
            mism += 1
log("R=1 vs base mismatching candidate series:", mism)

hdr = ["mode", "floor", "grouping", "entity", "label", "stake_share", "R", "k", "n_seeds", "base_mean", "base_ci_lo", "base_ci_hi",
       "R_mean", "R_ci_lo", "R_ci_hi", "amp", "amp_ci_lo", "amp_ci_hi", "extra", "extra_ci_lo", "extra_ci_hi", "max_run_mean"]
erows = []
lookup = {}
for (mode, fl, g), es in sorted(cand.items()):
    for e in sorted(es, key=lambda x: -stake[(g, x)]):
        vb = vec.get((mode, "base", fl, g, e))
        if vb is None:
            continue
        for R in ("3", "5", "7"):
            vr = vec[(mode, R, fl, g, e)]
            for k in (3, 5, 7):
                b = seedvec(vb, k)
                r = seedvec(vr, k)
                mb = ci_mean(b)
                mr = ci_mean(r)
                bt = boot(b, r)
                mrun = summ[(mode, "synthetic", R, fl, g, e)]["max_run_mean"]
                row = [mode, fl, g, e, label(g, e), f(stake[(g, e)], 4), R, k, len(b), f(mb[0], 5), f(mb[1], 5), f(mb[2], 5), f(mr[0], 5), f(mr[1], 5), f(mr[2], 5)] + [f(x, 4) for x in bt] + [mrun]
                erows.append(row)
                lookup[(mode, fl, g, e, R, k)] = (mb, mr, bt)
write_csv("main_entities.csv", hdr, erows)


def show(mode, fl, g, e, tag=""):
    out = []
    for R in ("3", "5", "7"):
        for k in (3, 5, 7):
            mb, mr, bt = lookup[(mode, fl, g, e, R, k)]
            out.append("R%s>=%d %.1f->%.1f [%.1f,%.1f] amp %s [%s,%s] extra %.1f [%.1f,%.1f]" % (R, k, mb[0], mr[0], mr[1], mr[2], f(bt[0], 3), f(bt[1], 3), f(bt[2], 3), bt[3], bt[4], bt[5]))
    log("ENTITY", g, label(g, e), "stake %.2f%%" % (100 * stake[(g, e)]), mode, fl)
    for o in out:
        log("    ", o)


# headline-ish entities (ip, 1/10)
for g, e in (("operator", "alias:Figment"), ("operator", "web:kraken.com"), ("operator", "solo:he1iusunGwqrNtafDtLdhsUQDFvo13z9sUa36PauBtk"),
             ("validator", "CcaHc2L43ZWjwCHART3oZoJvHLAe9hzT2DJNUpBzoTN1"), ("hosting", "AS16276"), ("hosting", "AS7979"), ("hosting", "AS14618"),
             ("family", "BAM"), ("family", "Harmonic"), ("family", "Jito"), ("hosting", "AS20326")):
    if (g, e) in stake and ("ip", "1/10", g, e, "3", 3) in lookup:
        show("ip", "1/10", g, e)

# top lists for the log
for g in ("operator", "hosting"):
    for R, k in (("3", 3), ("7", 3), ("7", 5)):
        v, q, allr, alive = rule("ip", "1/10", R, k, g)
        log("TOP", g, "R=%s k>=%d verdict %s (qualifying %d, not dead %d)" % (R, k, v, len(q), alive))
        for ex, amp, e, s, b, gv in allr[:8]:
            log("    %-60s stake %.2f%%  base %.1f -> %.1f  extra %.1f amp %s" % (label(g, e)[:60], 100 * s, b, gv, ex, f(amp, 3)))

# sensitivity table: verdicts across modes x floors
srows = []
for g in ("operator", "hosting"):
    for R, k in (("3", 3), ("7", 3), ("3", 5), ("7", 5), ("7", 7)):
        vs = []
        for mode in MODES:
            for fl in FLOORS:
                v, q, allr, alive = rule(mode, fl, R, k, g)
                vs.append((mode, fl, v))
        flip = len(set(v for _, _, v in vs)) > 1
        srows.append([g, R, k, "FLIPS" if flip else "stable"] + ["%s/%s=%s" % x for x in vs])
write_csv("rule_sensitivity.csv", ["grouping", "R", "k", "flip"] + ["%s/%s" % (m, fl) for m in MODES for fl in FLOORS], srows)
for r in srows:
    log("SENS", r[:4], [x.split("=")[1] for x in r[4:]])

# ---------------------------------------------------------------- 3. R=3 -> R=7 (umbnat92 claim)
prow = []
for g in ("operator", "hosting"):
    ents = [e for (gg, e), s in stake.items() if gg == g and s < 0.10]
    sel = sorted(ents, key=lambda e: -(mu("ip", "7", "1/10", g, e, 3) - mu("ip", "3", "1/10", g, e, 3)))
    # all small groups: aggregate stats from summary means
    for e in sel[:10]:
        vv = {}
        for R in ("3", "7"):
            for k in (3, 5, 7):
                vv[(R, k)] = mu("ip", R, "1/10", g, e, k)
        prow.append([g, label(g, e), f(100 * stake[(g, e)], 3),
                     f(100 * vv[("3", 3)] / W, 4), f(100 * vv[("7", 3)] / W, 4), f(100 * (vv[("7", 3)] - vv[("3", 3)]) / W, 4),
                     f(vv[("3", 3)], 4), f(vv[("7", 3)], 4), f(vv[("3", 5)], 4), f(vv[("7", 5)], 4), f(vv[("3", 7)], 4), f(vv[("7", 7)], 4)])
write_csv("r3_vs_r7_top.csv", ["grouping", "entity", "stake_pct", "P3start_R3_pct", "P3start_R7_pct", "delta_pp", "ge3_R3", "ge3_R7", "ge5_R3", "ge5_R7", "ge7_R3", "ge7_R7"], prow)
for r in prow[:10]:
    log("R3vR7", r)
# aggregate over all operators < 10%
arow = []
for mode in MODES:
    a3, a7 = agg_ops[(mode, "3", "1/10")], agg_ops[(mode, "7", "1/10")]
    for k in (3, 5, 7):
        v3 = [a3[k][s] for s in sorted(a3[k])]
        v7 = [a7[k][s] for s in sorted(a7[k])]
        bt = boot(v3, v7)
        arow.append([mode, k, f(mean(v3), 6), f(mean(v7), 6), f(100 * mean(v3) / W, 4), f(100 * mean(v7) / W, 4), f(bt[3], 5), f(bt[4], 5), f(bt[5], 5), f(100 * bt[3] / W, 4)])
        log("AGG operators<10%% %s k>=%d: R3 %.1f R7 %.1f  delta %.1f [%.1f,%.1f] = %.3f pp of windows" % (mode, k, mean(v3), mean(v7), bt[3], bt[4], bt[5], 100 * bt[3] / W))
write_csv("r3_vs_r7_aggregate_operators_lt10.csv", ["mode", "k", "R3_total_runs", "R7_total_runs", "R3_pct_windows_start", "R7_pct_windows_start", "delta_runs", "delta_lo", "delta_hi", "delta_pp"], arow)

# ---------------------------------------------------------------- 4. adversary grid
metro_name = {}
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "metros.csv"), newline="") as fh:
    for r in csv.DictReader(fh):
        metro_name[r["code"]] = r["name"]
ps = collections.defaultdict(dict)
with open(os.path.join(RAW, "adv_perseed.csv"), newline="") as fh:
    for r in csv.DictReader(fh):
        key = (r["entity"], r["run_length"])
        ps[key][int(r["seed"])] = r
sm = {}
for r in read_csv(os.path.join(CSV, "adv_summary.csv")):
    sm[(r["entity"], r["run_length"])] = r
arows = []
names = sorted(set(k[0] for k in ps))
for ent in names:
    code, st = ent[len("inject:"):].rsplit("_", 1)
    for R in ("3", "7"):
        base = ps[(ent, "base")]
        geo = ps[(ent, R)]
        seeds = sorted(base)
        row = [code, metro_name.get(code, code), st, R, len(seeds)]
        for k in (3, 5, 7):
            vb = [int(base[s]["runs_ge%d" % k]) for s in seeds]
            vr = [int(geo[s]["runs_ge%d" % k]) for s in seeds]
            m = ci_mean(vr)
            bt = boot(vb, vr)
            row += [f(mean(vb), 4), f(m[0], 5), f(m[1], 5), f(m[2], 5), f(bt[0], 4), f(bt[1], 4), f(bt[2], 4), f(bt[3], 5)]
        mx = [int(geo[s]["max_run"]) for s in seeds]
        row += [f(mean(mx), 3), max(mx)]
        arows.append(row)
ah = ["metro", "name", "stake_pct", "R", "n_seeds"]
for k in (3, 5, 7):
    ah += ["base_ge%d" % k, "R_ge%d" % k, "R_ge%d_lo" % k, "R_ge%d_hi" % k, "amp%d" % k, "amp%d_lo" % k, "amp%d_hi" % k, "extra%d" % k]
ah += ["max_run_mean", "max_run_max"]
write_csv("adv_grid.csv", ah, arows)
for r in arows:
    if r[2] == "5" and r[0] in ("SYD", "FRA", "IAD", "TYO", "LON", "AMS"):
        log("ADV", r[0], r[1], r[2], "R", r[3], "ge3 %s->%s [%s,%s]" % (r[5], r[6], r[7], r[8]), "ge5 %s->%s" % (r[13], r[14]), "ge7 %s->%s" % (r[21], r[22]), "maxrun", r[-2], r[-1])

# post hoc Sydney 5% with Asia-Pacific stake removed
psd = collections.defaultdict(dict)
with open(os.path.join(RAW, "syd5_drop9000_ps.csv"), newline="") as fh:
    for r in csv.DictReader(fh):
        if r["entity"].startswith("inject:"):
            psd[r["run_length"]][int(r["seed"])] = r
for R in ("3", "7"):
    seeds = sorted(psd["base"])
    for k in (3, 5, 7):
        vb = [int(psd["base"][s]["runs_ge%d" % k]) for s in seeds]
        vr = [int(psd[R][s]["runs_ge%d" % k]) for s in seeds]
        log("SYD5 drop9000 R=%s ge%d base %.1f R %.1f" % (R, k, mean(vb), mean(vr)))

# ---------------------------------------------------------------- 5. sybil
def read_sched(path, wanted_R):
    """yields (R, seed, list_of_ints)"""
    with open(path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            a = line.rstrip("\n").split(",", 4)
            if a[1] in wanted_R:
                yield a[1], int(a[3]), array_of(a[4])


def array_of(s):
    return [int(x) for x in s.split()]


def triples(order, ids, L):
    """number of windows w with w..w+L-1 all led by a vote account in ids"""
    c = 0
    run = 0
    for x in order:
        if x in ids:
            run += 1
            if run >= L:
                c += 1
        else:
            run = 0
    return c


sy = []
for city in ("FRA", "SYD"):
    for variant, nA in (("1x10", 1), ("2x5", 2)):
        path = os.path.join(RAW, "sybil_%s_%s_sched.csv" % (city, variant))
        # evaluated list: 654 validators then the injections
        ids = set(range(654, 654 + nA))
        data = collections.defaultdict(lambda: collections.defaultdict(list))
        for R, seed, order in read_sched(path, ("3", "7")):
            data[R][("t3", seed)] = triples(order, ids, 3) / (len(order) - 2)
            data[R][("t5", seed)] = triples(order, ids, 5) / (len(order) - 4)
            data[R][("t7", seed)] = triples(order, ids, 7) / (len(order) - 6)
        sums = read_csv(os.path.join(RAW, "sybil_%s_%s.csv" % (city, variant)))
        for R in ("3", "7"):
            for tkey, L in (("t3", 3), ("t5", 5), ("t7", 7)):
                vec_ = [v for (kk, s), v in sorted(data[R].items()) if kk == tkey]
                m, lo, hi = ci_mean(vec_)
                sy.append([city, variant, R, "P(%d consecutive windows led by A) in %%" % L, len(vec_), f(100 * m, 6), f(100 * lo, 6), f(100 * hi, 6)])
            for grp in ("operator", "validator"):
                for r in sums:
                    if r["run_length"] == R and r["grouping"] == grp and r["entity"] == "inject:A":
                        for k in (3, 5, 7):
                            sy.append([city, variant, R, "runs_ge%d per epoch (%s grouping)" % (k, grp), r["n_seeds"], r["runs_ge%d_mean" % k], "", ""])
                    if r["run_length"] == R and r["grouping"] == grp and r["entity"].startswith("inject:A") and grp == "validator":
                        pass
write_csv("sybil.csv", ["city", "variant", "R", "metric", "n_seeds", "mean", "ci95_lo", "ci95_hi"], sy)
for r in sy:
    if r[3].startswith("P("):
        log("SYBIL", r)
# difference 10% single vs 2x5 for P(3)

# ---------------------------------------------------------------- 6. comparison with the Python prototype
adv_idx = {}
for r in arows:
    adv_idx[(r[0], r[2], r[3])] = r   # (metro, stake, R)


def advval(code, R, k):
    r = adv_idx[(code, "5", R)]
    base = {3: 5, 5: 13, 7: 21}[k]
    return float(r[base - 0 + 1]) if False else float(r[{3: 6, 5: 14, 7: 22}[k] - 0])


def advbase(code, k):
    return float(adv_idx[(code, "5", "3")][{3: 5, 5: 13, 7: 21}[k]])


def synth(g, e, R, k, fl="1/10", mode="ip"):
    return mu(mode, R, fl, g, e, k)


CMP = []
def add(label_, metric, proto, ours, note=""):
    d = (ours - proto) / proto if proto else None
    CMP.append([label_, metric, proto, f(ours, 4), f(100 * d, 3) if d is not None else "", "YES" if (d is not None and abs(d) > 0.25) else "no", note])

add("AS16276 (DB-IP org: " + asn_org['AS16276'] + ") " + "(5.94%)", "runs>=3 random", 24, synth("hosting", "AS16276", "base", 3))
add("AS16276 (DB-IP org: " + asn_org['AS16276'] + ") " + "(5.94%)", "runs>=3 R=3", 326, synth("hosting", "AS16276", "3", 3))
add("AS7979 (DB-IP org: " + asn_org['AS7979'] + ") " + "(5.06%)", "runs>=3 random", 15, synth("hosting", "AS7979", "base", 3))
add("AS7979 (DB-IP org: " + asn_org['AS7979'] + ") " + "(5.06%)", "runs>=3 R=3", 210, synth("hosting", "AS7979", "3", 3))
add("Amazon AS14618 only (2.93%; prototype 4.6% = AS14618+AS16509)", "runs>=3 random", 9, synth("hosting", "AS14618", "base", 3), "ASNs not merged here")
add("Amazon AS14618 only (2.93%; prototype 4.6% = AS14618+AS16509)", "runs>=3 R=3", 178, synth("hosting", "AS14618", "3", 3), "ASNs not merged here")
add("Kraken web:kraken.com (3.22%)", "extra runs>=3 R=3", 39, synth("operator", "web:kraken.com", "3", 3) - synth("operator", "web:kraken.com", "base", 3))
add("Kraken web:kraken.com (3.22%)", "extra runs>=3 R=7", 66, synth("operator", "web:kraken.com", "7", 3) - synth("operator", "web:kraken.com", "base", 3))
for code, nm, p3, p7, p5_3, p5_7, p7_7 in (("SYD", "Sydney", 735, 757, 2.8, 236, 57), ("FRA", "Frankfurt", 386, 542, 1.6, 95, 14), ("IAD", "Ashburn", 78, 207, None, 5.9, None)):
    add("%s 5%% adversary (no drop)" % nm, "runs>=3 random", 12.6, advbase(code, 3))
    add("%s 5%% adversary (no drop)" % nm, "runs>=3 R=3", p3, advval(code, "3", 3))
    add("%s 5%% adversary (no drop)" % nm, "runs>=3 R=7", p7, advval(code, "7", 3))
    if p5_3 is not None:
        add("%s 5%% adversary (no drop)" % nm, "runs>=5 R=3", p5_3, advval(code, "3", 5))
    add("%s 5%% adversary (no drop)" % nm, "runs>=5 R=7", p5_7, advval(code, "7", 5))
    if p7_7 is not None:
        add("%s 5%% adversary (no drop)" % nm, "runs>=7 R=7", p7_7, advval(code, "7", 7))
SY9 = {}
for R in ("3", "7"):
    for k in (3, 5, 7):
        SY9[(R, k)] = mean([int(psd[R][s]["runs_ge%d" % k]) for s in sorted(psd[R])])
for (R, k), p in ((("3", 3), 735), (("7", 3), 757), (("7", 5), 236), (("7", 7), 57)):
    add("Sydney 5% adversary, validators within 9000 km dropped (post hoc)", "runs>=%d R=%s" % (k, R), p, SY9[(R, k)])
for fam, a, b, c in (("BAM", 647, 1361, 2085), ("Harmonic", 289, 600, 973), ("Jito", 24, 79, 207)):
    add("family %s" % fam, "runs>=5 random", a, synth("family", fam, "base", 5))
    add("family %s" % fam, "runs>=5 R=3", b, synth("family", fam, "3", 5))
    add("family %s" % fam, "runs>=5 R=7", c, synth("family", fam, "7", 5))
write_csv("prototype_compare.csv", ["entity", "metric", "prototype", "this_work", "diff_pct", "above_25pct", "note"], CMP)
for r in CMP:
    log("CMP", r)

# per-mode headline numbers
for g, e in (("operator", "alias:Figment"), ("hosting", "AS16276"), ("operator", "web:kraken.com")):
    for mode in MODES:
        for fl in FLOORS:
            log("MODE", g, e, mode, fl, "R3>=3 %.1f -> %.1f ; R7>=3 -> %.1f" % (mu(mode, "base", fl, g, e, 3), mu(mode, "3", fl, g, e, 3), mu(mode, "7", fl, g, e, 3)))

log("analysis done")
