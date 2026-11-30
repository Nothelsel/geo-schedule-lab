#!/usr/bin/env python3
"""Check that the stakes of a dump reproduce the dumped leader schedule (stdlib only).

    python3 tools/check_pairing.py --raw <RAW>/epoch-1101

Re-derives the Agave epoch leader schedule (SIMD-0180 vote-account keyed, ChaCha20
seeded with the epoch as u64 LE, rand 0.7 WeightedIndex over the stake-sorted
cumulative stakes, one draw per 4-slot window) from the dumped getVoteAccounts
and compares it with the dumped getLeaderSchedule, for three inputs:

  all       every staked vote account, leader = nodePubkey
  admitted  only the SIMD-0357 admitted accounts (VATDebit in the first block of the
            dump epoch, vat.json), leader = nodePubkey
  override  admitted + identity override: a vote account whose authorized voter of
            the schedule epoch is a schedule identity that is no longer its
            nodePubkey leads under that identity (UpdateValidatorIdentity after
            the epoch-stakes snapshot)

Reports the number of leading windows that match (prefix) and the total matches.
The residual that remains with the best input is the post-snapshot staking
rewards: Agave bank.rs `process_new_epoch` runs `update_epoch_stakes` BEFORE
`begin_partitioned_rewards`, so the live activatedStake of getVoteAccounts is the
frozen epoch stake plus the epoch rewards credited after the snapshot, which
differ per validator.
"""
import argparse
import bisect
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_snapshot import b58_int, voter_at  # noqa: E402

M32 = 0xFFFFFFFF
SLOTS_PER_EPOCH = 432000
WINDOW = 4


def rotl(v, c):
    return ((v << c) & M32) | (v >> (32 - c))


def qr(x, a, b, c, d):
    x[a] = (x[a] + x[b]) & M32; x[d] = rotl(x[d] ^ x[a], 16)
    x[c] = (x[c] + x[d]) & M32; x[b] = rotl(x[b] ^ x[c], 12)
    x[a] = (x[a] + x[b]) & M32; x[d] = rotl(x[d] ^ x[a], 8)
    x[c] = (x[c] + x[d]) & M32; x[b] = rotl(x[b] ^ x[c], 7)


def chacha_u64(key):
    """Stream of little-endian u64 from ChaCha20 (20 rounds, 64-bit block counter), like rand_chacha 0.2."""
    kw = list(struct.unpack("<8I", key))
    ctr = 0
    while True:
        st = [0x61707865, 0x3320646e, 0x79622d32, 0x6b206574] + kw + [ctr & M32, ctr >> 32, 0, 0]
        x = st[:]
        for _ in range(10):
            qr(x, 0, 4, 8, 12); qr(x, 1, 5, 9, 13); qr(x, 2, 6, 10, 14); qr(x, 3, 7, 11, 15)
            qr(x, 0, 5, 10, 15); qr(x, 1, 6, 11, 12); qr(x, 2, 7, 8, 13); qr(x, 3, 4, 9, 14)
        out = [(x[i] + st[i]) & M32 for i in range(16)]
        for i in range(0, 16, 2):
            yield out[i] | (out[i + 1] << 32)
        ctr += 1


def self_test():
    """RFC 7539 / zero-key ChaCha20 block 0 starts with 76b8e0ada0f13d90."""
    first = next(chacha_u64(bytes(32)))
    assert first.to_bytes(8, "little").hex() == "76b8e0ada0f13d90", first


def derive(entries, epoch, n_windows):
    """entries: [(vote, stake, leader_identity)]; returns the leader identity of each window."""
    entries = sorted(entries, key=lambda e: (e[1], b58_int(e[0])), reverse=True)  # Agave order: stake desc, key desc
    cum, acc = [], 0
    for _, st, _ in entries:
        acc += st
        cum.append(acc)
    n = acc
    zone = (2 ** 64 - 1) - ((2 ** 64 - n) % n)
    rng = chacha_u64(epoch.to_bytes(8, "little") + bytes(24))
    out = []
    for _ in range(n_windows):
        while True:
            p = next(rng) * n
            if (p & (2 ** 64 - 1)) <= zone:
                break
        out.append(entries[bisect.bisect_right(cum, p >> 64)][2])
    return out


def compare(got, want):
    prefix = 0
    while prefix < len(want) and got[prefix] == want[prefix]:
        prefix += 1
    return prefix, sum(1 for a, b in zip(got, want) if a == b)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", required=True)
    args = ap.parse_args()
    self_test()

    def load(n):
        with open(os.path.join(args.raw, n), encoding="utf-8") as f:
            return json.load(f)

    votes, sched, dump, auth, vat = load("votes.json"), load("schedule.json"), load("dump.json"), load("authorities.json"), load("vat.json")
    E = dump["snapshot_epoch"]
    n_windows = SLOTS_PER_EPOCH // WINDOW
    want = [None] * n_windows
    for ident, slots in sched.items():
        for s in slots:
            if s % WINDOW == 0:
                want[s // WINDOW] = ident
    staked = [v for v in votes["current"] + votes["delinquent"] if v["activatedStake"] > 0]
    idents = {v["nodePubkey"] for v in staked}
    admitted = set(vat["vat_debit"])

    def override(v):
        sid = voter_at(auth.get(v["votePubkey"]), E)
        return sid if sid and sid != v["nodePubkey"] and sid in sched and sid not in idents else v["nodePubkey"]

    variants = {
        "all": [(v["votePubkey"], v["activatedStake"], v["nodePubkey"]) for v in staked],
        "admitted": [(v["votePubkey"], v["activatedStake"], v["nodePubkey"]) for v in staked if v["votePubkey"] in admitted],
        "override": [(v["votePubkey"], v["activatedStake"], override(v)) for v in staked if v["votePubkey"] in admitted],
    }
    print(f"epoch {E}: {len(staked)} staked vote accounts, {len(admitted)} admitted (VATDebit), {n_windows} windows")
    result = {}
    for name, entries in variants.items():
        got = derive(entries, E, n_windows)
        prefix, total = compare(got, want)
        result[name] = {"accounts": len(entries), "prefix_match": prefix, "matches": total, "windows": n_windows}
        print(f"{name:9s} accounts {len(entries):4d}  prefix match {prefix:6d}  total matches {total:6d}/{n_windows}")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
