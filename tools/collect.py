#!/usr/bin/env python3
"""Collect the raw inputs of a snapshot v2 (stdlib only, public endpoints only).

Run it DURING epoch N: the stakes read from getVoteAccounts then are the stakes
the leader schedule of epoch N+1 is drawn from (Agave computes it from the epoch
stakes frozen one epoch ahead; stakes only move at epoch boundaries), and
getLeaderSchedule(slot = (N+1) * slotsInEpoch) returns that schedule. The
snapshot is therefore labelled epoch E = N+1. This is the same-epoch pair, not a
bit-exact claim: an independent re-derivation of the sampler from these stakes
matches the schedule up to a few listed anomalies and a residual of about 1e-6
relative share (docs/data.md section 0, meta.window_anomalies). To be valid the
whole dump must sit inside epoch N: getEpochInfo is read again after the last
step and the run aborts (no dump.json) if the epoch changed.

    python3 -I tools/collect.py --out ./raw

Output directory: <out>/epoch-<E>/ (outside the repository on purpose: the
files contain gossip IPs and third-party records).

  epoch.json      getEpochInfo, taken first; dump_slot = absoluteSlot
  votes.json      getVoteAccounts (current + delinquent)
  nodes.json      getClusterNodes
  schedule.json   getLeaderSchedule for epoch E: identity -> slot indexes
  vinfo.json      getProgramAccounts(Config1111...) jsonParsed (validator-info)
  authorities.json  vote pubkey -> getMultipleAccounts jsonParsed `data`
  geo.json        ip -> IPDB2 record, optional (gossip IP of every staked identity
                  and of every identity that leads a window of the schedule)
  stakewiz.json   https://api.stakewiz.com/validators, second-source geolocation
                  and ASN (cross-check only, see docs/data.md)
  bam.json        https://explorer.bam.dev/api/v1/validators
  kobe.json       https://kobe.mainnet.jito.network/api/v1/validators
  harmonic.html   https://harmonic.gg/explorer (HTML table, parsed at build)
  vat.json        SIMD-0357 admission: the vote accounts with a VATDebit reward in the
                  first produced block of epoch N (getBlock rewards, no transactions).
                  Only those are in the epoch stakes of the schedule of epoch N+1.
  dbip.json       DB-IP "IP to City Lite" (CC BY 4.0) record of every gossip IP, cut
                  out of the monthly CSV (kept in <out>/dbip/, sha256 in dbip.json)
  dbip_asn.json   DB-IP "IP to ASN Lite" (CC BY 4.0) record (ASN + AS organisation) of
                  every gossip IP, cut out of the monthly CSV of the SAME month as the
                  City file (kept in <out>/dbip/, sha256 in dbip_asn.json). This is the
                  committed ASN source; IPDB2 and stakewiz are cross-checks only.
  dump.json       epoch N, epoch E, UTC time, end slot, endpoints

Each step is skipped when its file exists (resume after a failure, or add a
newer source to an old dump with --resume-epoch); --force redoes everything. Rate limits: api.mainnet-beta ~1 call/s for heavy calls,
IPDB2 (optional, GEO2_BATCH_URL): at most 100 IPs per request, GEO2_GAP_S between requests.
"""
import argparse
import bisect
import csv
import datetime
import gzip
import hashlib
import ipaddress
import json
import os
import re
import sys
import time
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"
# Second IP database (IPDB2), used only for an internal cross-check. Its batch endpoint is not
# hardcoded: set GEO2_BATCH_URL to a service that takes a JSON list of IPs (POST, 100 per request)
# and returns one record per IP with the fields of GEO2_FIELDS. Unset: the step is skipped and
# geo.json is written empty (the snapshot is then built without the cross-check counts).
GEO2 = os.environ.get("GEO2_BATCH_URL", "")
GEO2_FIELDS = "status,message,country,countryCode,regionName,city,lat,lon,isp,org,as,hosting,query"
BAM_URL = "https://explorer.bam.dev/api/v1/validators"
KOBE_URL = "https://kobe.mainnet.jito.network/api/v1/validators"
HARMONIC_URL = "https://harmonic.gg/explorer"
STAKEWIZ_URL = "https://api.stakewiz.com/validators"
DBIP_URL = "https://download.db-ip.com/free/dbip-city-lite-{ym}.csv.gz"
DBIP_ASN_URL = "https://download.db-ip.com/free/dbip-asn-lite-{ym}.csv.gz"
CONFIG_PROGRAM = "Config1111111111111111111111111111111111111"
UA = "geo-schedule-lab/0.2 (research; read-only)"
RPC_GAP_S = 1.0  # between heavy RPC calls
GEO2_GAP_S = 4.5  # pause between IPDB2 requests: stay under typical free-tier rate limits


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http(url, data=None, headers=None, timeout=120):
    h = {"User-Agent": UA}
    if data is not None:
        h["content-type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def retry(fn, what, tries=6):
    for attempt in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - network errors are heterogeneous
            wait = 4 * (attempt + 1)
            print(f"  {what}: attempt {attempt + 1} failed ({e}); sleeping {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"{what} failed after {tries} attempts")


def rpc(method, params=None, timeout=300):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()

    def call():
        r = json.loads(http(RPC, body, timeout=timeout))
        if "error" in r:
            raise RuntimeError(r["error"])
        return r["result"]

    out = retry(call, method)
    time.sleep(RPC_GAP_S)
    return out


def save(d, name, text):
    tmp = os.path.join(d, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, os.path.join(d, name))
    print("saved", name, len(text), "bytes")


def save_json(d, name, obj):
    save(d, name, json.dumps(obj, sort_keys=True, separators=(",", ":")))


def load_json(d, name):
    with open(os.path.join(d, name), encoding="utf-8") as f:
        return json.load(f)


def check_epoch_unchanged(epoch_n, ep_after):
    """Abort when the epoch moved while the dump was running (stakes would not match)."""
    if ep_after["epoch"] != epoch_n:
        raise RuntimeError(f"epoch changed during the dump: {epoch_n} -> {ep_after['epoch']}; "
                           "discard this directory and start a new dump")
    return ep_after


def gossip_ip(node):
    return ((node or {}).get("gossip") or "").rsplit(":", 1)[0]


def ips_to_locate(votes, nodes, sched):
    """Gossip IPs of every staked identity and of every identity that leads a window.

    The second set matters after an identity rotation: the schedule is keyed by
    the identity of the epoch stakes, which can differ from the vote account's
    current nodePubkey."""
    idents = {v["nodePubkey"] for v in votes["current"] + votes["delinquent"] if v["activatedStake"] > 0}
    idents |= set(sched)
    return sorted({gossip_ip(nodes.get(i)) for i in idents} - {""})


def first_block_vat(epoch, slots_in_epoch):
    """{first_block_slot, vat_debit: sorted pubkeys, ...} from the first produced block of `epoch`."""
    start = epoch * slots_in_epoch
    produced = rpc("getBlocks", [start, start + 64])
    if not produced:
        raise RuntimeError(f"no block produced in the first 64 slots of epoch {epoch}")
    slot = produced[0]
    blk = rpc("getBlock", [slot, {"transactionDetails": "none", "rewards": True, "maxSupportedTransactionVersion": 1}], timeout=300)
    rewards = blk.get("rewards") or []
    return {"epoch": epoch, "epoch_start_slot": start, "first_block_slot": slot,
            "reward_types": {t: sum(1 for r in rewards if r.get("rewardType") == t) for t in sorted({str(r.get("rewardType")) for r in rewards})},
            "vat_debit": sorted(r["pubkey"] for r in rewards if r.get("rewardType") == "VATDebit")}


def ip_int(ip):
    return int(ipaddress.IPv4Address(ip))


def dbip_lookup(csv_gz_path, ips):
    """{ip: {country, region, city, lat, lon}} for IPv4 `ips` from a DB-IP city-lite csv.gz.

    The file is sorted by range start: one streaming pass with bisect over the
    sorted targets, no need to hold the 7.8 M rows."""
    targets = sorted((ip_int(ip), ip) for ip in ips)
    keys = [t[0] for t in targets]
    out = {}
    with gzip.open(csv_gz_path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            if len(row) < 8 or ":" in row[0]:
                continue
            lo, hi = ip_int(row[0]), ip_int(row[1])
            i = bisect.bisect_left(keys, lo)
            while i < len(keys) and keys[i] <= hi:
                out[targets[i][1]] = {"country": row[3], "region": row[4], "city": row[5],
                                      "lat": float(row[6]), "lon": float(row[7])}
                i += 1
    return out


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dbip_asn_lookup(csv_gz_path, ips):
    """{ip: {asn: "AS13335", org}} for IPv4 `ips` from a DB-IP asn-lite csv.gz.

    Rows: range start, range end, ASN (integer), AS organisation. Same streaming
    pass as dbip_lookup. ASN 0 (unrouted) is kept out: it carries no provider."""
    targets = sorted((ip_int(ip), ip) for ip in ips)
    keys = [t[0] for t in targets]
    out = {}
    with gzip.open(csv_gz_path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            if len(row) < 4 or ":" in row[0]:
                continue
            lo, hi = ip_int(row[0]), ip_int(row[1])
            i = bisect.bisect_left(keys, lo)
            while i < len(keys) and keys[i] <= hi:
                if row[2].isdigit() and int(row[2]) > 0:
                    out[targets[i][1]] = {"asn": "AS" + row[2], "org": row[3]}
                i += 1
    return out


def dbip_months(now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return [now.strftime("%Y-%m"), (now.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")]


def dbip_file(cache_dir, kind="city", ym=None):
    """Path of the monthly DB-IP `kind` ("city" or "asn") file in cache_dir.

    ym given: exactly that month (downloaded when missing). Else the newest of this month and
    last month already in cache_dir, else downloaded."""
    os.makedirs(cache_dir, exist_ok=True)
    url = {"city": DBIP_URL, "asn": DBIP_ASN_URL}[kind]
    months = [ym] if ym else dbip_months()
    for m in months:
        path = os.path.join(cache_dir, f"dbip-{kind}-lite-{m}.csv.gz")
        if os.path.exists(path):
            return path
    for m in months:
        path = os.path.join(cache_dir, f"dbip-{kind}-lite-{m}.csv.gz")
        try:
            data = http(url.format(ym=m), timeout=900)
        except Exception as e:  # noqa: BLE001
            print(f"  dbip {kind} {m}: {e}", file=sys.stderr)
            continue
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
        return path
    raise RuntimeError(f"no DB-IP {kind}-lite file available")


def month_of(path):
    """'2026-11' out of dbip-city-lite-2026-11.csv.gz."""
    m = re.search(r"-(\d{4}-\d{2})\.csv\.gz$", os.path.basename(path))
    if not m:
        raise ValueError(f"no month in {path}")
    return m.group(1)


def have(d, name, force):
    return (not force) and os.path.exists(os.path.join(d, name))


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="parent of epoch-<E>/ (keep it outside the repo)")
    ap.add_argument("--force", action="store_true", help="refetch files that already exist")
    ap.add_argument("--resume-epoch", type=int, help="resume into epoch-<E>/ (else derived from getEpochInfo)")
    return ap.parse_args(argv)


def main():
    args = parse_args()
    t0 = datetime.datetime.now(datetime.timezone.utc)
    fetched = {}
    if args.resume_epoch is not None:
        E = args.resume_epoch
        d = os.path.join(args.out, f"epoch-{E}")
        os.makedirs(d, exist_ok=True)
        ep = load_json(d, "epoch.json")
    else:
        ep = rpc("getEpochInfo")
        E = ep["epoch"] + 1
        d = os.path.join(args.out, f"epoch-{E}")
        os.makedirs(d, exist_ok=True)
        if have(d, "epoch.json", args.force):
            ep = load_json(d, "epoch.json")
            E = ep["epoch"] + 1
        else:
            save_json(d, "epoch.json", ep)
    N = ep["epoch"]
    assert E == N + 1
    print(f"dump epoch N={N} (slot {ep['absoluteSlot']}, index {ep['slotIndex']}/{ep['slotsInEpoch']}); snapshot epoch E={E}")

    if not have(d, "votes.json", args.force):
        save_json(d, "votes.json", rpc("getVoteAccounts"))
    if not have(d, "nodes.json", args.force):
        save_json(d, "nodes.json", rpc("getClusterNodes"))
    if not have(d, "schedule.json", args.force):
        # mainnet: epoch E starts at slot E * slotsInEpoch (no warmup epochs left)
        first = E * ep["slotsInEpoch"]
        sched = rpc("getLeaderSchedule", [first])
        if not sched:
            raise RuntimeError(f"no leader schedule for epoch {E} yet")
        save_json(d, "schedule.json", sched)
    if not have(d, "vinfo.json", args.force):
        save_json(d, "vinfo.json", rpc("getProgramAccounts", [CONFIG_PROGRAM, {"encoding": "jsonParsed"}], 600))

    votes = load_json(d, "votes.json")
    staked = sorted(v["votePubkey"] for v in votes["current"] + votes["delinquent"] if v["activatedStake"] > 0)
    if not have(d, "authorities.json", args.force):
        auth = {}
        for i in range(0, len(staked), 100):
            batch = staked[i:i + 100]
            r = rpc("getMultipleAccounts", [batch, {"encoding": "jsonParsed"}])
            for k, acc in zip(batch, r["value"]):
                auth[k] = (acc or {}).get("data")
            print(f"  authorities {min(i + 100, len(staked))}/{len(staked)}")
        save_json(d, "authorities.json", auth)

    nodes = {n["pubkey"]: n for n in load_json(d, "nodes.json")}
    ips = ips_to_locate(votes, nodes, load_json(d, "schedule.json"))
    geo = load_json(d, "geo.json") if os.path.exists(os.path.join(d, "geo.json")) and not args.force else {}
    todo = [ip for ip in ips if ip not in geo]
    print(f"ips {len(ips)}, to geolocate {len(todo)}")
    if not GEO2 and todo:
        print("GEO2_BATCH_URL unset: IPDB2 cross-check skipped, geo.json written empty")
        save_json(d, "geo.json", geo)
        todo = []
    for i in range(0, len(todo), 100):
        batch = todo[i:i + 100]

        def call(batch=batch):
            return json.loads(http(f"{GEO2}?fields={GEO2_FIELDS}", json.dumps(batch).encode(), timeout=60))

        for r in retry(call, "IPDB2"):
            geo[r["query"]] = r
        save_json(d, "geo.json", geo)  # checkpoint: a resume only fetches what is missing
        if args.resume_epoch is not None:
            fetched["geo.json"] = utc_now()
        time.sleep(GEO2_GAP_S)

    if not have(d, "dbip.json", args.force):
        path = dbip_file(os.path.join(args.out, "dbip"))
        save_json(d, "dbip.json", {"source_file": os.path.basename(path), "sha256": sha256_of(path),
                                   "records": dbip_lookup(path, ips)})
        if args.resume_epoch is not None:
            fetched["dbip.json"] = utc_now()
    if not have(d, "dbip_asn.json", args.force):
        # same month as the City file this dump used (dbip.json names it), never "latest"
        city = load_json(d, "dbip.json")["source_file"]
        path = dbip_file(os.path.join(args.out, "dbip"), "asn", month_of(city))
        save_json(d, "dbip_asn.json", {"source_file": os.path.basename(path), "sha256": sha256_of(path),
                                       "records": dbip_asn_lookup(path, ips)})
        if args.resume_epoch is not None:
            fetched["dbip_asn.json"] = utc_now()
    if not have(d, "vat.json", args.force):
        save_json(d, "vat.json", first_block_vat(N, ep["slotsInEpoch"]))
        if args.resume_epoch is not None:
            fetched["vat.json"] = utc_now()

    if not have(d, "bam.json", args.force):
        save(d, "bam.json", retry(lambda: http(BAM_URL).decode("utf-8"), "bam"))
    if not have(d, "kobe.json", args.force):
        save(d, "kobe.json", retry(lambda: http(KOBE_URL, b"{}").decode("utf-8"), "kobe"))
    if not have(d, "harmonic.html", args.force):
        save(d, "harmonic.html", retry(lambda: http(HARMONIC_URL).decode("utf-8"), "harmonic"))
    if not have(d, "stakewiz.json", args.force):
        save(d, "stakewiz.json", retry(lambda: http(STAKEWIZ_URL).decode("utf-8"), "stakewiz"))
        if args.resume_epoch is not None:
            fetched["stakewiz.json"] = utc_now()

    prev = load_json(d, "dump.json") if os.path.exists(os.path.join(d, "dump.json")) else {}
    # the whole dump must belong to epoch N. A resume that only adds files to a dump that already
    # passed this check (days later, the chain has moved on) keeps the recorded end of that dump.
    if args.resume_epoch is not None and prev.get("dump_end_epoch") == N:
        ep_end = {"epoch": prev["dump_end_epoch"], "absoluteSlot": prev["dump_end_slot"]}
    else:
        ep_end = check_epoch_unchanged(N, rpc("getEpochInfo"))
    fetched = dict(prev.get("fetched_later_utc", {}), **fetched)
    save_json(d, "dump.json", {
        "dump_epoch": N,
        "snapshot_epoch": E,
        "dump_slot": ep["absoluteSlot"],
        "dump_end_slot": ep_end["absoluteSlot"],
        "dump_end_epoch": ep_end["epoch"],
        "collect_started_utc": prev.get("collect_started_utc") or t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "collect_finished_utc": utc_now(),
        "fetched_later_utc": fetched,  # files added by a resumed run, with the time they were fetched
        "rpc": RPC,
        "geo2": GEO2,
        "lists": [BAM_URL, KOBE_URL, HARMONIC_URL, STAKEWIZ_URL, DBIP_URL, DBIP_ASN_URL],
        "staked_vote_accounts": len(staked),
        "ips": len(ips),
    })
    print("done ->", d)


if __name__ == "__main__":
    main()
