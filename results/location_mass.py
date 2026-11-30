#!/usr/bin/env python3
"""Stake share held by the heaviest exact locations (identical ECEF point) per mode. usage: location_mass.py SNAPDIR"""
import collections, json, sys, os
snap = sys.argv[1]
for mode in ("ip", "metro", "jitter50"):
    d = json.load(open(os.path.join(snap, mode + ".json")))
    tot = sum(v["stake"] for v in d["validators"])
    by = collections.defaultdict(int)
    n = collections.defaultdict(int)
    for v in d["validators"]:
        k = tuple(v["location"])
        by[k] += v["stake"]
        n[k] += 1
    top = sorted(by.items(), key=lambda kv: -kv[1])[:4]
    print("%-8s distinct points %3d ; top points stake%%: %s ; validators there: %s" % (
        mode, len(by), ", ".join("%.1f" % (100 * s / tot) for _, s in top), ", ".join(str(n[k]) for k, _ in top)))
