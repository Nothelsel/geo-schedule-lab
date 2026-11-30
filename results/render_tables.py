#!/usr/bin/env python3
"""Markdown tables from results/csv (adversary grid, R3 vs R7, prototype comparison). usage: render_tables.py RESDIR"""
import csv, os, sys
RES = sys.argv[1]
rd = lambda n: list(csv.DictReader(open(os.path.join(RES, "csv", n), newline="")))
out = []
adv = rd("adv_grid.csv")
for st in ("1", "3", "5"):
    out.append("### Adversary at %s%% stake, ip, floor 1/10, 20 seeds (runs per epoch, mean [95%% CI]; base = random schedule)\n" % st)
    out.append("| Metro | R | runs>=3 base | runs>=3 | A3 [CI] | runs>=5 | runs>=7 | max run mean / max |")
    out.append("|---|---|---|---|---|---|---|---|")
    rows = [r for r in adv if r["stake_pct"] == st]
    rows.sort(key=lambda r: (-float(r["R_ge3"]) if r["R"] == "3" else 0, r["metro"], r["R"]))
    order = [r["metro"] for r in rows if r["R"] == "3"]
    for m in order:
        for R in ("3", "7"):
            r = [x for x in rows if x["metro"] == m and x["R"] == R][0]
            amp = ("%s [%s,%s]" % (r["amp3"], r["amp3_lo"], r["amp3_hi"])) if r["amp3"] else "n/a"
            out.append("| %s | %s | %s | %s [%s,%s] | %s | %s [%s,%s] | %s [%s,%s] | %s / %s |" % (
                r["name"], R, r["base_ge3"], r["R_ge3"], r["R_ge3_lo"], r["R_ge3_hi"], amp,
                r["R_ge5"], r["R_ge5_lo"], r["R_ge5_hi"], r["R_ge7"], r["R_ge7_lo"], r["R_ge7_hi"], r["max_run_mean"], r["max_run_max"]))
    out.append("")
out.append("### Prototype comparison (differences above 25% flagged)\n")
out.append("| Entity | Metric | Prototype | This work | Diff % | >25% | Note |")
out.append("|---|---|---|---|---|---|---|")
for r in rd("prototype_compare.csv"):
    out.append("| %s | %s | %s | %s | %s | %s | %s |" % (r["entity"], r["metric"], r["prototype"], r["this_work"], r["diff_pct"], r["above_25pct"], r["note"]))
open(os.path.join(RES, "tables.md"), "w").write("\n".join(out) + "\n")
print("wrote tables.md")
