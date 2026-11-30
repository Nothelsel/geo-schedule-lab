#!/usr/bin/env python3
"""Re-derive the C1 conformance fixture from a public Solana RPC.

Dumps getVoteAccounts (current + delinquent) during epoch N and the epoch N+1
leader schedule (getLeaderSchedule), and writes, under
crates/geo-core/tests/fixtures/:

  c1-stakes-<N+1>.tsv    header lines '# key: value', then one line per staked
                         vote account: vote<TAB>identity<TAB>activatedStake<TAB>vat
                         (base58, base58, decimal lamports, 0|1), sorted by vote key.
                         vat = 1 when the account is in the SIMD-0357 admitted set
                         of epoch N+1: it received a VATDebit reward in the first
                         block of epoch N (Agave bank.rs maybe_burn_vat_from_staked_accounts
                         burns exactly the accounts of the new epoch stakes).
  c1-schedule-<N+1>.bin  one u16 little-endian per 4-slot window: the index of
                         the window's leader identity in the sorted list of
                         distinct identities of the TSV.

The expected hash is SHA-256 over the 32-byte raw identity of every window, in
window order (window w = slots 4w..4w+3 of the epoch), stored in the TSV
header as schedule_sha256.

Stdlib only. Public RPC only; heavy calls are spaced by >= 1 s.
usage: fetch.py [--rpc URL] [--out-dir DIR] [--epoch N]   (N = stakes epoch)
"""
import argparse, hashlib, json, os, struct, sys, time, urllib.request

ALPHA = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SLOTS_PER_EPOCH = 432000
# Vote accounts that changed identity (UpdateValidatorIdentity) after the epoch
# boundary: getVoteAccounts shows the new node key, the schedule the old one.
# Keyed by SCHEDULE epoch, then vote -> (identity at the boundary, evidence): an
# override is valid for that epoch only and is never applied to another one.
# The old key is not recoverable from live RPC state; it is the only scheduled
# identity that matches no vote account, and the C1 test confirms it window by
# window (the sampler is keyed by vote account, the identity is only a label).
IDENTITY_AT_BOUNDARY = {
    1101: {
        "2NXwP6K1ityVnvK575SY7KdoEkvPHrfcRLY7BJRBk4ht": (
            "9AW87WqARQonyJYhx1G25fKfvjURFYVmHs79z1NUXDPD",
            "UpdateValidatorIdentity to DHbQA53X..., slot 475276565, tx 7hVr2EGoSDcmiUW2DDFDjAMQQyzkCJ1vgjdcDqWjhu13W31TvVybQ3vXiBjhH63Zbc46h1SMvnT4r5QdMKzWbbz",
        ),
    },
}
LEADER_REPEAT = 4


def b58d(s):
    n = 0
    for c in s:
        n = n * 58 + ALPHA.index(c)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    pad = len(s) - len(s.lstrip("1"))
    out = b"\0" * pad + raw
    assert len(out) == 32, (s, len(out))
    return out


def rpc(url, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
    for attempt in range(8):
        req = urllib.request.Request(url, body, {"content-type": "application/json", "user-agent": "geo-schedule-lab-c1"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                j = json.load(r)
            if "error" in j:
                raise RuntimeError(j["error"])
            return j["result"]
        except Exception as e:  # 429 and transient errors
            print(f"{method}: {e}; retry {attempt}", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    raise SystemExit(f"{method} failed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default="https://api.mainnet-beta.solana.com")
    ap.add_argument("--out-dir", default=os.path.join(os.path.dirname(__file__), "..", "..", "crates", "geo-core", "tests", "fixtures"))
    ap.add_argument("--epoch", type=int, default=None, help="stakes epoch N (default: the current epoch)")
    a = ap.parse_args()

    e0 = rpc(a.rpc, "getEpochInfo", [{"commitment": "finalized"}])
    n = a.epoch if a.epoch is not None else e0["epoch"]
    if n != e0["epoch"]:
        raise SystemExit(f"epoch {n} is not the current epoch {e0['epoch']}: stakes can only be dumped live")
    time.sleep(1.2)
    va = rpc(a.rpc, "getVoteAccounts", [{"commitment": "finalized"}])
    e1 = rpc(a.rpc, "getEpochInfo", [{"commitment": "finalized"}])
    time.sleep(1.2)
    # first produced block of epoch N: its rewards list the VAT debits
    start = n * SLOTS_PER_EPOCH
    bs = rpc(a.rpc, "getBlocksWithLimit", [start, 1, {"commitment": "finalized"}])
    time.sleep(1.2)
    blk = rpc(a.rpc, "getBlock", [bs[0], {"transactionDetails": "none", "rewards": True, "maxSupportedTransactionVersion": 0, "commitment": "finalized"}])
    vat = {r["pubkey"] for r in blk["rewards"] if r["rewardType"] == "VATDebit"}
    time.sleep(1.2)
    first = (n + 1) * SLOTS_PER_EPOCH
    sched = rpc(a.rpc, "getLeaderSchedule", [first, {"commitment": "finalized"}])
    e2 = rpc(a.rpc, "getEpochInfo", [{"commitment": "finalized"}])
    if not (e0["epoch"] == e1["epoch"] == e2["epoch"] == n):
        raise SystemExit("the epoch rolled over during the dump: rerun")

    rows = {}
    for kind in ("current", "delinquent"):
        for v in va[kind]:
            st = int(v["activatedStake"])
            if st > 0:
                assert v["votePubkey"] not in rows
                rows[v["votePubkey"]] = (v["nodePubkey"], st, kind)
    overrides = IDENTITY_AT_BOUNDARY.get(n + 1, {})
    for k, (old, _why) in overrides.items():
        if k in rows:
            rows[k] = (old, rows[k][1], rows[k][2])
    votes = sorted(rows, key=b58d)
    unknown = vat - set(rows)
    if unknown:
        raise SystemExit(f"VAT set holds vote accounts absent from getVoteAccounts: {sorted(unknown)}")
    idents = sorted({rows[k][0] for k in votes}, key=b58d)
    iidx = {k: i for i, k in enumerate(idents)}

    nwin = SLOTS_PER_EPOCH // LEADER_REPEAT
    win = [None] * nwin
    for ident, slots in sched.items():
        for s in slots:
            w, r = divmod(s, LEADER_REPEAT)
            if r == 0:
                assert win[w] is None
                win[w] = ident
    for ident, slots in sched.items():
        for s in slots:
            assert win[s // LEADER_REPEAT] == ident, "window not 4 consecutive slots of one leader"
    assert all(x is not None for x in win), "schedule does not cover every window"
    assert sum(len(v) for v in sched.values()) == SLOTS_PER_EPOCH
    missing = sorted(set(win) - set(iidx))
    if missing:
        print(f"WARNING: {len(missing)} scheduled identities have no staked vote account: {missing}", file=sys.stderr)
        raise SystemExit("cannot build the fixture")

    h = hashlib.sha256()
    for ident in win:
        h.update(b58d(ident))
    os.makedirs(a.out_dir, exist_ok=True)
    tsv = os.path.join(a.out_dir, f"c1-stakes-{n + 1}.tsv")
    with open(tsv, "w") as f:
        f.write(f"# C1 conformance fixture, generated by tools/c1/fetch.py from {a.rpc}\n")
        f.write(f"# schedule_epoch: {n + 1}\n# stakes_epoch: {n}\n")
        f.write(f"# stakes_source: getVoteAccounts activatedStake (current+delinquent, stake>0), finalized, dumped in epoch {n}\n")
        f.write(f"# stakes_dump_slot_range: {e0['absoluteSlot']}..{e1['absoluteSlot']}\n")
        f.write(f"# schedule_fetched_slot_range: {e1['absoluteSlot']}..{e2['absoluteSlot']}\n")
        f.write(f"# vat_block_slot: {bs[0]}  (VATDebit rewards: {len(vat)})\n")
        for k, (old, why) in overrides.items():
            if k in rows:
                f.write(f"# identity_override: {k} -> {old}  ({why})\n")
        f.write(f"# windows: {nwin}\n# distinct_identities: {len(idents)}\n")
        f.write("# schedule_hash_encoding: SHA-256 over the 32-byte raw leader identity of each 4-slot window, in window order\n")
        f.write(f"# schedule_sha256: {h.hexdigest()}\n")
        f.write("# columns: vote\tidentity\tactivated_stake\tvat\n")
        for k in votes:
            f.write(f"{k}\t{rows[k][0]}\t{rows[k][1]}\t{int(k in vat)}\n")
    with open(os.path.join(a.out_dir, f"c1-schedule-{n + 1}.bin"), "wb") as f:
        f.write(b"".join(struct.pack("<H", iidx[x]) for x in win))
    print(f"wrote {tsv}: {len(votes)} vote accounts, {len(idents)} identities, {nwin} windows, sha256 {h.hexdigest()}")


if __name__ == "__main__":
    main()
