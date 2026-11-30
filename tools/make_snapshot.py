#!/usr/bin/env python3
"""Build a geosched snapshot from raw Solana RPC/geo dumps.

Inputs (same directory, produced by the collector):
  schedule.json  validator identity -> slot indexes inside the epoch, from getLeaderSchedule
  votes.json     getVoteAccounts {"current": [...], "delinquent": [...]}
  nodes.json     getClusterNodes
  geo.json       ip -> IPDB2 response
  vinfo.json     getProgramAccounts on the validator-info program

Output: snapshot JSON for `geosched reorder`.

Locations are derived with the SIMD-0674 WGS84 formula (semi-major axis
6,378,137 m, first eccentricity squared 6.69437999014e-3, height 0), then
rounded to integers, and are checked with the SIMD's validity test before
being written.
"""
import argparse
import json
import math
import re
from collections import Counter

WGS84_A = 6_378_137.0
WGS84_E2 = 6.694_379_990_14e-3
MAX_COORD = 6_378_138
A2 = 40_680_631_590_769
K = 442
TOL = 12_756_274_000

FAMILY = {
    "JitoLabs": "Jito",
    "AgaveBam": "BAM",
    "FireBAM": "BAM",
    "HarmonicAgave": "Harmonic",
    "HarmonicFiredancer": "Harmonic",
    "HarmonicFrankendancer": "Harmonic",
    "Frankendancer": "Firedancer",
    "Firedancer": "Firedancer",
    "Agave": "Agave",
    "Rakurai": "Rakurai",
    "Raiku": "Raiku",
}


def load(path, name):
    with open(path / name, encoding="utf-8") as f:
        return json.load(f)


def ecef(lat, lon):
    """WGS84 geodetic -> ECEF at height 0, rounded, per SIMD-0674."""
    phi, lam = math.radians(lat), math.radians(lon)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * math.sin(phi) ** 2)
    return [
        int(round(n * math.cos(phi) * math.cos(lam))),
        int(round(n * math.cos(phi) * math.sin(lam))),
        int(round(n * (1.0 - WGS84_E2) * math.sin(phi))),
    ]


def valid_location(xyz):
    """SIMD-0674 validity check, exact integer arithmetic."""
    if any(abs(c) > MAX_COORD for c in xyz):
        return False
    x, y, z = xyz
    z2 = z * z
    q = x * x + y * y + z2 + ((K * z2) >> 16)
    return abs(q - A2) <= TOL


def validator_info_names(vinfo):
    out = {}
    for acc in vinfo:
        try:
            p = acc["account"]["data"]["parsed"]
            if p.get("type") != "validatorInfo":
                continue
            keys = p["info"]["keys"]
            ident = [k["pubkey"] for k in keys if k.get("signer")]
            if ident:
                out[ident[0]] = p["info"].get("configData", {})
        except (KeyError, TypeError):
            continue
    return out


def norm_operator(cfg):
    """Operator key: website domain, else normalised name."""
    web = (cfg.get("website") or "").lower()
    m = re.search(r"(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z.]+)", web)
    if m:
        dom = m.group(1).strip(".")
        if not any(x in dom for x in ("github.", "twitter.", "x.com", "t.me", "linktr", "medium.", "discord")):
            return "web:" + dom
    name = (cfg.get("name") or "").lower()
    name = re.sub(r"[^a-z ]", " ", name)
    name = re.sub(r"\b(validator|validators|staking|stake|node|nodes|solana|sol|labs|io|mainnet|by|the)\b", " ", name)
    name = " ".join(name.split())
    return "name:" + name if len(name) >= 3 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="directory with the raw dumps")
    ap.add_argument("--out", required=True)
    ap.add_argument("--epoch", type=int, required=True)
    ap.add_argument(
        "--group",
        default="none",
        choices=["none", "operator", "family", "asn"],
        help="entity used for run statistics; 'none' means one entity per validator",
    )
    args = ap.parse_args()

    from pathlib import Path

    data = Path(args.data)
    sched = load(data, "schedule.json")
    nodes = {n["pubkey"]: n for n in load(data, "nodes.json")}
    geo = load(data, "geo.json")
    votes = load(data, "votes.json")
    vinfo = validator_info_names(load(data, "vinfo.json"))
    # getEpochInfo taken with the dump: it dates the getVoteAccounts read.
    dump = load(data, "epoch.json")

    stake = Counter()
    for v in votes["current"] + votes["delinquent"]:
        stake[v["nodePubkey"]] += v["activatedStake"]

    # The stake universe is every identity with activated stake: SIMD-0675
    # defines the radius over all active validators with a location, not over
    # the ones that happen to lead this epoch.
    rows, index = [], {}
    skipped = {"no_lookup": 0, "lookup_failed": 0, "invalid_location": 0}
    skipped_stake = {"no_lookup": 0, "lookup_failed": 0, "invalid_location": 0}
    for ident, lamports in stake.items():
        if lamports <= 0:
            continue
        n = nodes.get(ident, {})
        ip = (n.get("gossip") or "").rsplit(":", 1)[0]
        g = geo.get(ip, {})
        if not g:
            skipped["no_lookup"] += 1
            skipped_stake["no_lookup"] += lamports
            continue
        if g.get("status") != "success":
            skipped["lookup_failed"] += 1
            skipped_stake["lookup_failed"] += lamports
            continue
        xyz = ecef(g["lat"], g["lon"])
        if not valid_location(xyz):
            skipped["invalid_location"] += 1
            skipped_stake["invalid_location"] += lamports
            continue
        cfg = vinfo.get(ident, {})
        group = None
        if args.group == "operator":
            group = norm_operator(cfg)
        elif args.group == "family":
            group = FAMILY.get(n.get("clientId"), "other")
        elif args.group == "asn":
            group = (g.get("as") or "unknown").split(" ")[0]
        index[ident] = len(rows)
        rows.append({"key": ident, "group": group, "stake": int(lamports), "location": xyz})

    base, dropped_windows, total_windows = [], 0, 0
    for ident, slots in sched.items():
        windows = [s for s in slots if s % 4 == 0]
        total_windows += len(windows)
        i = index.get(ident)
        if i is None:
            dropped_windows += len(windows)
            continue
        base.extend((s, i) for s in windows)
    base.sort()
    base = [i for _, i in base]

    total = sum(r["stake"] for r in rows)
    snapshot = {
        "epoch": args.epoch,
        "validators": rows,
        "base": base,
        "meta": {
            "source": "getLeaderSchedule + getVoteAccounts + getClusterNodes + IPDB2",
            "leader_schedule_epoch": args.epoch,
            # SIMD-0675 asks for stakes and locations from the same snapshot as
            # the base schedule. The epoch-N leader schedule is computed from
            # the stakes captured at the start of epoch N-1 (leader-schedule
            # slot offset = one epoch), while getVoteAccounts returns the stake
            # effective at the dump. Dumped inside epoch N, the gap is one epoch
            # of activations and deactivations, N-1 -> N.
            "stake_source": "getVoteAccounts current+delinquent activatedStake at dump time",
            "stake_dump_slot": dump["absoluteSlot"],
            "stake_dump_epoch": dump["epoch"],
            "group": args.group,
            "validators": len(rows),
            "skipped": skipped,
            "skipped_stake_lamports": sum(skipped_stake.values()),
            "skipped_stake_by_reason": skipped_stake,
            "geolocated_stake_lamports": sum(r["stake"] for r in rows),
            "windows_without_leader": dropped_windows,
            "windows_total": total_windows,
            "windows": len(base),
            "stake_lamports": total,
        },
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(snapshot, f)
    print(f"{len(rows)} validators, {len(base)} windows, group={args.group}, wrote {args.out}")


if __name__ == "__main__":
    main()
