#!/usr/bin/env python3
"""Review aid: signals that are NOT used for the operator grouping.

    python3 tools/crosscheck_signals.py --raw <raw dir> --snap snapshots/epoch-1101

For every vote account of the snapshot it reads the latest authorized voter,
blockRevenueCollector and inflationRewardsCollector (getMultipleAccounts dump)
and the /24 of the gossip address, and reports which of them are shared by
vote accounts of DIFFERENT operator entities (an entity = operator component or
single vote account). Nothing here changes a snapshot; it tells the reviewer
where the T1/T2 grouping could miss a link. IPs and /24s are never printed.
"""
import argparse
import json
import os
from collections import defaultdict


def load(d, n):
    with open(os.path.join(d, n), encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--snap", required=True)
    args = ap.parse_args()
    auth = load(args.raw, "authorities.json")
    nodes = {n["pubkey"]: n for n in load(args.raw, "nodes.json")}
    snap = load(args.snap, "ip.json")
    rep = load(args.snap, "groups.json")
    V = rep["validators"]
    tot = sum(v["stake"] for v in snap["validators"])
    entity = {v["key"]: v["groups"]["operator"] or "vote:" + v["key"] for v in snap["validators"]}

    def signals(v):
        info = auth[v["key"]]["parsed"]["info"]
        voters = sorted({a["authorizedVoter"] for a in info.get("authorizedVoters", [])})
        g = (nodes[v["identity"]].get("gossip") or "").rsplit(":", 1)[0].split(".")
        return {"authorized_voter": voters[-1] if voters else None,
                "block_revenue_collector": info.get("blockRevenueCollector"),
                "inflation_rewards_collector": info.get("inflationRewardsCollector"),
                "gossip_/24": ".".join(g[:3]) if len(g) == 4 else None}

    sig = {v["key"]: signals(v) for v in snap["validators"]}
    for field in ("authorized_voter", "block_revenue_collector", "inflation_rewards_collector", "gossip_/24"):
        by = defaultdict(list)
        for k, s in sig.items():
            if s[field]:
                by[s[field]].append(k)
        cross = [(val, ks) for val, ks in by.items() if len({entity[k] for k in ks}) > 1]
        cross.sort(key=lambda t: (-sum(V[k]["stake"] for k in t[1]), t[0]))
        print(f"{field}: {sum(1 for ks in by.values() if len(ks) > 1)} values shared by 2+ vote accounts, "
              f"{len(cross)} of them across different entities ({sum(len(ks) for _, ks in cross)} vote accounts)")
        if field != "gossip_/24":
            for val, ks in cross[:15]:
                names = ", ".join(f"{V[k]['name'] or k[:8]} {100.0 * V[k]['stake'] / tot:.2f}%" for k in ks[:5])
                print(f"    {val[:10]} -> {len(ks)} vote accounts: {names}")


if __name__ == "__main__":
    main()
