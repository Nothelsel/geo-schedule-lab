#!/usr/bin/env python3
"""Build the snapshot v2 files of one epoch from the raw dump of tools/collect.py.

    python3 tools/build_snapshot.py --raw <RAW>/epoch-1101 \
        --out snapshots/epoch-1101 [--jitter-seed 0]

Writes <out>/{ip,metro,jitter50}.json (schema 2, read by `geosched`) and
<out>/groups.json (evidence behind the groupings, no IP address in it), and
checks <out>/MANIFEST.sha256 against the raw files when it exists (see
--write-manifest). A rebuild from the same raw dump is byte-identical: no
wall-clock value, no dict-order dependence, no randomness except the seeded
jitter.

Units of the snapshot: one entry per staked vote account (getVoteAccounts
current + delinquent, activatedStake > 0) whose gossip IP has a valid
location. FD keys the schedule by vote account.

Groups (null = unknown = a singleton entity, never a catch-all):
  operator / operator_src  union-find over vote accounts, T1 same identity or
                           same authorizedWithdrawer, T2 same registrable
                           domain of the validator-info website, T3 rows of
                           tools/operator_aliases.csv. Never by name.
                           Singleton components get null.
  hosting                  ASN ("AS16276") of the gossip IP from DB-IP "IP to ASN
                           Lite" (dbip_asn.json), null when DB-IP has no row (a
                           singleton entity; no fallback to another source). One
                           provider can span several ASNs: hosting is the ASN, not
                           the provider. The provider merges (several ASNs, one
                           provider) are reported in groups.json "providers", each
                           with its provenance: same normalised DB-IP org name, or
                           a cited row of tools/provider_aliases.csv.
  family / family_src      gossip clientId through FAMILY; corroborated
                           ("gossip+list") by the BAM explorer, Kobe or the
                           Harmonic explorer, else "gossip_only". Lists never
                           create a family on their own.
  country                  ISO 3166-1 alpha-2 from the location source (DB-IP).
  metro                    code of the nearest tools/metros.csv entry within
                           150 km of the IP location, else null. The same in
                           the three modes (it is a property of the IP
                           location), the `metro` MODE additionally moves the
                           location to the metro.

Jitter: offset uniform in a disk of 50 km, from SHA-256(seed as u64 LE ||
vote pubkey as ASCII): bytes 0..8 -> radius (50 km * sqrt(u)), bytes 8..16 ->
bearing, destination point on the sphere R = 6371 km.

Identity rotation: the schedule is keyed by the identity of the epoch stakes. When
that identity is no longer the nodePubkey of a vote account but is its authorized
voter of the schedule epoch (getMultipleAccounts authorizedVoters), the windows
belong to that vote account and its location is that of the schedule identity's
gossip entry (meta.identity_rotations). Other windows without a located leader
are dropped and counted by reason (meta.windows_dropped_by_reason).

SIMD-0357 admission: only vote accounts with a VATDebit reward in the first block
of the dump epoch (vat.json, 656 on epoch 1100) are in the epoch stakes the
schedule of epoch E is drawn from; the others cannot lead and are skipped with
reason `not_vat_admitted` (they stay in the operator grouping evidence).

Data sources of the committed files (CC BY 4.0, "IP Geolocation by DB-IP",
https://db-ip.com): coordinates, city and country from DB-IP "IP to City Lite"
(--geo-source dbip, the default), ASN and AS organisation from DB-IP "IP to
ASN Lite". IPDB2 (geo.json) and stakewiz are CROSS-CHECKS ONLY: they are read
to count agreements and disputes, and what reaches a committed file is an
aggregate (counts and stake), never a per-IP or per-validator value copied from
them. `--geo-source geo2` stays available for experiments; its output carries
IPDB2 values and must not be committed.
Location check: every other source (IPDB2 / stakewiz) is compared with the
primary one; more than 150 km apart is counted in meta.location_check (reported,
never overridden: an override needs a cited source). The per-validator detail of
the cross-checks is written only where --crosscheck-out points (outside the repo).
ASN check: the DB-IP ASN is compared with IPDB2's and stakewiz's (meta.asn_check).

Validator order is the Agave epoch-stakes order: stake descending, then vote
pubkey (32 raw bytes) descending. `base` indexes into it.
"""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_snapshot import FAMILY, ecef, valid_location  # noqa: E402  (v1 logic, reused unchanged)

SCHEMA = 2
MODES = ("ip", "metro", "jitter50")
EARTH_R_KM = 6371.0
METRO_SNAP_KM = 150.0
JITTER_KM = 50.0
FLAG_STAKE_FRACTION = 0.01
FLAG_VOTE_ACCOUNTS = 5
DISPUTE_KM = 150.0
ANOMALY_Z = 4.0
RAW_FILES = ["epoch.json", "dump.json", "votes.json", "nodes.json", "schedule.json", "vinfo.json",
             "authorities.json", "geo.json", "bam.json", "kobe.json", "harmonic.html", "stakewiz.json",
             "dbip.json", "dbip_asn.json", "vat.json"]
GEO_SOURCES = ("geo2", "dbip")
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

# Hosts that say nothing about who runs a validator: social, code hosting,
# link aggregators, doc/blog platforms, shared static hosting, explorers and the
# Solana foundation sites that validators copy as a default website.
GENERIC_DOMAINS = frozenset("""
github.com github.io gitlab.com bitbucket.org twitter.com x.com t.me telegram.me telegram.org linktr.ee
linktree.com medium.com discord.com discord.gg discordapp.com gitbook.io gitbook.com notion.so notion.site
youtube.com youtu.be facebook.com linkedin.com instagram.com reddit.com keybase.io bit.ly google.com
substack.com wordpress.com blogspot.com vercel.app netlify.app pages.dev carrd.co webflow.io wixsite.com
solana.com solana.org solana.foundation solana.fm solscan.io solanabeach.io validators.app stakewiz.com
""".split())
# second-level labels that are public suffixes under a two-letter ccTLD (co.uk, com.au, ...)
CC_SLD = frozenset("co com org net gov edu ac or ne go gob nom".split())


# ---------------------------------------------------------------- small utils
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def b58_int(s):
    n = 0
    for c in s:
        n = n * 58 + B58.index(c)
    return n


def load_json(d, name):
    with open(os.path.join(d, name), encoding="utf-8") as f:
        return json.load(f)


def dumps(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_R_KM * math.asin(min(1.0, math.sqrt(a)))


# ------------------------------------------------------------------ locations
def load_metros(path):
    metros = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            m = {"code": r["code"], "name": r["name"], "lat": float(r["lat"]), "lon": float(r["lon"]), "source": r["source"]}
            if not valid_location(ecef(m["lat"], m["lon"])):
                raise ValueError(f"metro {m['code']} has an invalid location")
            metros.append(m)
    codes = [m["code"] for m in metros]
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate metro code")
    return metros


def nearest_metro(lat, lon, metros, max_km=METRO_SNAP_KM):
    """(metro, distance_km) of the nearest metro within max_km, else (None, distance)."""
    best, best_d = None, float("inf")
    for m in metros:  # strict < keeps the first row on a tie: deterministic
        d = haversine_km(lat, lon, m["lat"], m["lon"])
        if d < best_d:
            best, best_d = m, d
    return (best if best_d <= max_km else None), best_d


def jitter_latlon(lat, lon, vote_key, seed=0, radius_km=JITTER_KM):
    """Deterministic uniform point in the disk of radius_km around (lat, lon)."""
    h = hashlib.sha256(int(seed).to_bytes(8, "little") + vote_key.encode("ascii")).digest()
    u_r = int.from_bytes(h[0:8], "little") / 2.0 ** 64
    u_t = int.from_bytes(h[8:16], "little") / 2.0 ** 64
    dist = radius_km * math.sqrt(u_r)  # uniform over the disk area
    brg = 2.0 * math.pi * u_t
    delta = dist / EARTH_R_KM
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(delta) + math.cos(p1) * math.sin(delta) * math.cos(brg))
    l2 = l1 + math.atan2(math.sin(brg) * math.sin(delta) * math.cos(p1), math.cos(delta) - math.sin(p1) * math.sin(p2))
    lon2 = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return math.degrees(p2), lon2


# ------------------------------------------------------------------- operator
def website_domain(website, exclude=frozenset()):
    """(registrable domain or None, status): status in ok, empty, unparsable, generic, excluded."""
    if not website or not isinstance(website, str) or not website.strip():
        return None, "empty"
    s = website.strip().lower()
    if "://" not in s:
        s = "http://" + s.lstrip("/")
    try:
        host = urlsplit(s).hostname
    except ValueError:
        return None, "unparsable"
    if not host:
        return None, "unparsable"
    host = host.strip(".")
    labels = host.split(".")
    if len(labels) < 2 or not all(re.fullmatch(r"[a-z0-9-]+", x) for x in labels) or labels[-1].isdigit():
        return None, "unparsable"
    if len(labels[-1]) == 2 and labels[-2] in CC_SLD and len(labels) >= 3:
        dom = ".".join(labels[-3:])
    else:
        dom = ".".join(labels[-2:])
    if dom in GENERIC_DOMAINS:
        return None, "generic"
    if dom in exclude:
        return None, "excluded"
    return dom, "ok"


def registrable_domain(website, exclude=frozenset()):
    """Registrable domain of a validator-info website, or None.

    Normalises scheme, userinfo, port, www, path, query and case. None when the
    value is not a hostname with a dot, is an IP literal, or is a generic host
    (GENERIC_DOMAINS). No substring matching: the exact registrable domain is
    compared. Heuristic public suffix handling: a two-letter ccTLD with a
    well-known second level (co.uk, com.au, ...) keeps three labels.
    `exclude` adds reviewed brand/distributor domains (tools/domain_exclusions.csv).
    """
    return website_domain(website, exclude)[0]


def website_domain_raw(website):
    """Registrable domain ignoring the generic/exclusion lists (for statistics)."""
    s = (website or "").strip().lower()
    if not s:
        return None
    if "://" not in s:
        s = "http://" + s.lstrip("/")
    try:
        host = (urlsplit(s).hostname or "").strip(".")
    except ValueError:
        return None
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in CC_SLD:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else None


class UnionFind:
    def __init__(self, items):
        self.p = {x: x for x in items}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)  # smallest key is the root: deterministic


def group_operators(votes, identity, withdrawer, website_domain, aliases=(), stake=None):
    """Union-find over vote accounts.

    votes: iterable of vote pubkeys; identity/withdrawer/website_domain: dicts
    vote -> value (missing or None = no evidence); aliases: iterable of
    (operator, [vote,...], source_url) already resolved to vote accounts.
    Returns (comp, links): comp vote -> root vote; links = list of
    {"type", "value", "votes", "source"?}, one per piece of evidence that
    linked two or more vote accounts. Two vote accounts are merged only by
    those links: never by name, never by substring.
    """
    votes = sorted(votes)
    uf = UnionFind(votes)
    links = []
    for kind, mapping in (("identity", identity), ("withdrawer", withdrawer), ("web", website_domain)):
        by_val = defaultdict(list)
        for v in votes:
            val = mapping.get(v)
            if val:
                by_val[val].append(v)
        for val in sorted(by_val):
            vs = by_val[val]
            if len(vs) >= 2:
                links.append({"type": kind, "value": val, "votes": vs})
                for v in vs[1:]:
                    uf.union(vs[0], v)
    for op, vs, src in sorted(aliases, key=lambda a: (a[0], a[2])):
        vs = sorted(set(vs))
        if len(vs) >= 2:
            links.append({"type": "alias", "value": op, "votes": vs, "source": src})
            for v in vs[1:]:
                uf.union(vs[0], v)
    return {v: uf.find(v) for v in votes}, links


def load_exclusions(path):
    """Rows: domain,reason,source_url. A domain that names a brand or distributor, not one operator."""
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if not (r.get("source_url") or "").startswith("http") and not (r.get("evidence") or ""):
                    raise ValueError(f"exclusion row without evidence: {r}")
                out[r["domain"].strip().lower()] = r
    return out


def load_aliases(path):
    """Rows: operator,member,source_url. member = vote pubkey, identity pubkey or registrable domain.

    All rows of one operator are one alias group; every row must cite the URL
    that supports that member being run by that operator."""
    rows = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if not (r.get("source_url") or "").startswith("http"):
                    raise ValueError(f"alias row without a source URL: {r}")
                rows.append((r["operator"].strip(), r["member"].strip(), r["source_url"].strip()))
    return rows


# --------------------------------------------------------------------- family
def family_of(client_id):
    """Family of a gossip clientId; unknown or unmapped ids are None (never 'other')."""
    return FAMILY.get(client_id)


def family_corroborated(family, identity, bam_ids, kobe, harmonic_ids):
    """True when a list names the same family for this identity."""
    if family == "BAM":
        return identity in bam_ids or kobe.get(identity, {}).get("running_bam") is True
    if family == "Jito":
        return kobe.get(identity, {}).get("running_jito") is True
    if family == "Harmonic":
        return identity in harmonic_ids
    return False  # no list covers Agave, Firedancer, Rakurai, Raiku


def parse_harmonic(html):
    """{identity: client} from the Next.js payload embedded in harmonic.gg/explorer."""
    text = html.replace('\\"', '"')
    out = {}
    for m in re.finditer(r'"identity":"([1-9A-HJ-NP-Za-km-z]{32,44})".{0,600}?"client":"([^"]*)"', text):
        out.setdefault(m.group(1), m.group(2))
    return out


def asn_of(as_field):
    """"AS16276 OVH SAS" -> "AS16276" (IPDB2 `as` and stakewiz `ip_asn` strings: cross-checks only)."""
    m = re.match(r"(AS\d+)\b", as_field or "")
    return m.group(1) if m else None


# legal-form words that say nothing about who the provider is
ORG_STOP = frozenset("inc llc ltd ltda limited gmbh uab sia sas sa as ag bv co corp corporation company lp llp pte plc srl sro "
                     "sp zoo ab oy oyj nv spa".split())


def org_key(org):
    """Normalised AS organisation name: lower case, punctuation and legal-form words removed.

    'UAB "Cherry Servers"' and 'UAB Cherry Servers' give 'cherry servers'. None for an empty result."""
    toks = [t for t in re.findall(r"[a-z0-9]+", (org or "").lower()) if t not in ORG_STOP]
    return " ".join(toks) or None


def load_provider_aliases(path):
    """Rows: provider,asn,source_url. ASNs that one provider runs under different organisation names
    (a rebrand, a subsidiary): the name normalisation cannot see it, a cited source can."""
    rows = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if not (r.get("source_url") or "").startswith("http"):
                    raise ValueError(f"provider alias row without a source URL: {r}")
                if not re.fullmatch(r"AS\d+", r["asn"].strip()):
                    raise ValueError(f"provider alias row with a bad ASN: {r}")
                rows.append((r["provider"].strip(), r["asn"].strip(), r["source_url"].strip()))
    return rows


def group_providers(asn_rows, aliases=()):
    """Providers that span several ASNs of the snapshot, each with the provenance of the merge.

    asn_rows: iterable of (asn, org, stake). Merge evidence, nothing else: (1) the same normalised DB-IP
    organisation name on two ASNs ("dbip_org"), (2) rows of provider_aliases.csv ("alias", with their
    source URLs). Returns a list sorted by stake desc: {provider, merged_by, sources, stake, asns:[{asn, org,
    stake, vote_accounts}]}."""
    per = {}
    for asn, org, stake in asn_rows:
        if asn is None:
            continue
        e = per.setdefault(asn, {"asn": asn, "org": org, "stake": 0, "vote_accounts": 0})
        e["stake"] += stake
        e["vote_accounts"] += 1
    p = {a: a for a in per}

    def find(x):
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            p[max(ra, rb)] = min(ra, rb)

    by_key = defaultdict(list)
    for a, e in sorted(per.items()):
        k = org_key(e["org"])
        if k:
            by_key[k].append(a)
    ev = defaultdict(lambda: {"by": set(), "sources": [], "names": set()})
    for k, asns in by_key.items():
        if len(asns) >= 2:
            for a in asns[1:]:
                union(asns[0], a)
            e = ev[asns[0]]
            e["by"].add("dbip_org")
            e["names"].add(k)
    by_prov = defaultdict(list)
    for prov, asn, src in aliases:
        by_prov[prov].append((asn, src))
    alias_hits = []
    for prov, items in sorted(by_prov.items()):
        present = [(a, s) for a, s in items if a in per]
        if len(present) >= 2:
            for a, _ in present[1:]:
                union(present[0][0], a)
            alias_hits.append((prov, present))
    comps = defaultdict(list)
    for a in per:
        comps[find(a)].append(a)
    out = []
    for root, asns in comps.items():
        if len(asns) < 2:
            continue
        by, sources, names = set(), [], set()
        for a in asns:
            if a in ev:
                by |= ev[a]["by"]
                names |= ev[a]["names"]
        prov_names = []
        for prov, present in alias_hits:
            if present[0][0] in asns:
                by.add("alias")
                prov_names.append(prov)
                sources += [{"asn": a, "source_url": s} for a, s in present]
        members = sorted((per[a] for a in asns), key=lambda e: (-e["stake"], e["asn"]))
        out.append({"provider": prov_names[0] if prov_names else members[0]["org"],
                    "merged_by": sorted(by), "org_keys": sorted(names), "sources": sources,
                    "stake": sum(e["stake"] for e in members), "asns": members})
    out.sort(key=lambda o: (-o["stake"], o["provider"]))
    return out


# ---------------------------------------------------------------------- build
def validator_info(vinfo):
    """identity -> configData (name, website, ...) from the validator-info accounts."""
    out = {}
    for acc in vinfo:
        try:
            p = acc["account"]["data"]["parsed"]
            if p.get("type") != "validatorInfo":
                continue
            signers = [k["pubkey"] for k in p["info"]["keys"] if k.get("signer")]
            if signers:
                out[signers[0]] = p["info"].get("configData", {}) or {}
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def authorities(auth):
    """vote -> (withdrawer, [authorized voters]) from getMultipleAccounts jsonParsed data."""
    out = {}
    for vote, data in auth.items():
        try:
            info = data["parsed"]["info"]
            out[vote] = (info.get("authorizedWithdrawer"),
                         sorted({a["authorizedVoter"] for a in info.get("authorizedVoters", [])}))
        except (KeyError, TypeError):
            out[vote] = (None, [])
    return out


def voter_at(auth_data, epoch):
    """Authorized voter in force at `epoch` (latest entry with entry.epoch <= epoch), or None."""
    try:
        entries = auth_data["parsed"]["info"]["authorizedVoters"]
        best = max((e for e in entries if e["epoch"] <= epoch), key=lambda e: e["epoch"], default=None)
        return best["authorizedVoter"] if best else None
    except (KeyError, TypeError):
        return None


def stakewiz_point(rec):
    """(lat, lon) floats of a stakewiz record, or None."""
    try:
        lat, lon = float(rec["ip_latitude"]), float(rec["ip_longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def window_anomalies(stakes, windows_by_vote, total_windows, z_max=ANOMALY_Z):
    """Binomial z of the windows each vote account led against its stake share.

    stakes: vote -> stake; windows_by_vote: vote -> windows led. Returns
    (rows with |z| > z_max sorted by |z| desc, max |z| of the others)."""
    total = sum(stakes.values())
    out, rest = [], 0.0
    for v in sorted(stakes):
        p = stakes[v] / total
        exp = total_windows * p
        sd = math.sqrt(total_windows * p * (1 - p))
        obs = windows_by_vote.get(v, 0)
        z = (obs - exp) / sd if sd > 0 else 0.0
        if abs(z) > z_max:
            out.append({"key": v, "stake_lamports": stakes[v], "stake_share": round(p, 8), "expected": round(exp, 2),
                        "observed": obs, "z": round(z, 2)})
        else:
            rest = max(rest, abs(z))
    out.sort(key=lambda r: (-abs(r["z"]), r["key"]))
    return out, round(rest, 2)


def build(raw_dir, metros, aliases, jitter_seed=0, exclusions=None, geo_source="dbip", provider_aliases=()):
    """Return ({mode: snapshot}, groups_report, crosscheck). Pure function of the raw files.

    groups_report and the snapshots are committed; `crosscheck` holds per-validator values of
    IPDB2 / stakewiz and is never to be committed."""
    if geo_source not in GEO_SOURCES:
        raise ValueError(f"geo_source must be one of {GEO_SOURCES}")
    raw = {n: os.path.join(raw_dir, n) for n in RAW_FILES}
    epoch_info = load_json(raw_dir, "epoch.json")
    dump = load_json(raw_dir, "dump.json")
    votes = load_json(raw_dir, "votes.json")
    nodes = {n["pubkey"]: n for n in load_json(raw_dir, "nodes.json")}
    sched = load_json(raw_dir, "schedule.json")
    vinfo = validator_info(load_json(raw_dir, "vinfo.json"))
    auth = authorities(load_json(raw_dir, "authorities.json"))
    geo = load_json(raw_dir, "geo.json")
    bam_ids = {r["validator_pubkey"] for r in load_json(raw_dir, "bam.json")}
    kobe = {r["identity_account"]: r for r in load_json(raw_dir, "kobe.json")["validators"]}
    with open(raw["harmonic.html"], encoding="utf-8") as f:
        harmonic = parse_harmonic(f.read())
    sw = {r["vote_identity"]: r for r in load_json(raw_dir, "stakewiz.json") if r.get("vote_identity")}
    dbip = load_json(raw_dir, "dbip.json")
    dbip_asn = load_json(raw_dir, "dbip_asn.json")
    vat = load_json(raw_dir, "vat.json")
    admitted = set(vat["vat_debit"]) if vat.get("vat_debit") else None  # None: epoch without SIMD-0357 filter
    auth_raw = load_json(raw_dir, "authorities.json")
    E = dump["snapshot_epoch"]

    # ---- universe: staked vote accounts
    staked = {}
    for v in votes["current"] + votes["delinquent"]:
        if v["activatedStake"] > 0:
            staked[v["votePubkey"]] = {"identity": v["nodePubkey"], "stake": int(v["activatedStake"]),
                                       "delinquent": v in votes["delinquent"]}
    total_stake = sum(s["stake"] for s in staked.values())

    # ---- operator grouping over ALL staked vote accounts (evidence does not need a location)
    ident = {v: s["identity"] for v, s in staked.items()}
    ident_ = ident
    wd = {v: auth.get(v, (None, []))[0] for v in staked}
    exclusions = exclusions or {}
    wstat = {v: website_domain(vinfo.get(s["identity"], {}).get("website"), frozenset(exclusions)) for v, s in staked.items()}
    dom = {v: d for v, (d, _) in wstat.items()}
    website_stats = {"status": dict(sorted(Counter(st for _, st in wstat.values()).items())),
                     "generic_hosts": dict(sorted(Counter(
                         website_domain_raw(vinfo.get(s["identity"], {}).get("website")) for v, s in staked.items()
                         if wstat[v][1] == "generic").items())),
                     "excluded_domains": {d: sum(1 for v in staked if wstat[v][1] == "excluded" and
                                                 website_domain_raw(vinfo.get(ident_[v], {}).get("website")) == d)
                                          for d in sorted(exclusions)}}
    alias_rows = []
    by_op, srcs = defaultdict(list), defaultdict(list)
    for op, member, src in aliases:  # one operator = all its rows; each row carries its own source
        by_op[op].append(member)
        if src not in srcs[op]:
            srcs[op].append(src)
    for op, members in sorted(by_op.items()):
        vs = {v for v in staked if v in members or ident[v] in members or dom[v] in members}
        alias_rows.append((op, sorted(vs), " ".join(srcs[op])))
    comp, links = group_operators(staked, ident, wd, dom, alias_rows)
    members = defaultdict(list)
    for v, r in comp.items():
        members[r].append(v)
    comp_links = defaultdict(list)
    for lk in links:
        comp_links[comp[lk["votes"][0]]].append(lk)

    def label(root):
        vs = sorted(members[root])
        webs = [lk for lk in comp_links[root] if lk["type"] == "web"]
        if webs:  # the domain shared by the most stake
            best = max(webs, key=lambda lk: (sum(staked[v]["stake"] for v in lk["votes"]), lk["value"]))
            return "web:" + best["value"]
        aliases_ = [lk for lk in comp_links[root] if lk["type"] == "alias"]
        if aliases_:
            return "alias:" + sorted(lk["value"] for lk in aliases_)[0]
        wds = [lk for lk in comp_links[root] if lk["type"] == "withdrawer"]
        if wds:
            return "wd:" + max(wds, key=lambda lk: (len(lk["votes"]), lk["value"]))["value"][:10]
        return "id:" + ident[vs[0]][:10]

    op_label, op_src = {}, {}
    operators = []
    for root in sorted(members):
        vs = sorted(members[root])
        if len(vs) < 2:
            continue
        lab = label(root)
        srcs = "+".join(sorted({lk["type"] for lk in comp_links[root]}))
        st = sum(staked[v]["stake"] for v in vs)
        reasons = []
        if st > FLAG_STAKE_FRACTION * total_stake:
            reasons.append("stake>1%")
        if len(vs) > FLAG_VOTE_ACCOUNTS:
            reasons.append("vote_accounts>5")
        operators.append({"label": lab, "src": srcs, "votes": vs, "stake": st, "links": comp_links[root], "flag": reasons})
        for v in vs:
            op_label[v], op_src[v] = lab, srcs
    labs = Counter(o["label"] for o in operators)
    for o in operators:  # make labels unique (two components could share a 10-char prefix)
        if labs[o["label"]] > 1:
            o["label"] += "#" + o["votes"][0][:6]
            for v in o["votes"]:
                op_label[v] = o["label"]
    operators.sort(key=lambda o: (-o["stake"], o["label"]))

    # ---- identity rotation: schedule identity that is not a current nodePubkey
    staked_idents = {s_["identity"] for s_ in staked.values()}
    in_schedule = {v for v in staked if admitted is None or v in admitted}  # vote accounts that can lead
    rotated = {}
    for v, s_ in sorted(staked.items()):
        sid = voter_at(auth_raw.get(v), E)
        if v in in_schedule and sid and sid != s_["identity"] and sid in sched and sid not in staked_idents:
            rotated[v] = sid
    leader_id = {v: rotated.get(v, s_["identity"]) for v, s_ in staked.items()}
    win_by_ident = {i: len([x for x in sl if x % 4 == 0]) for i, sl in sched.items()}

    # ---- locations and per-validator rows
    skipped = {k: {"vote_accounts": 0, "stake_lamports": 0}
               for k in ("not_vat_admitted", "no_gossip", "no_lookup", "lookup_failed", "invalid_location")}

    def skip(reason, st):
        skipped[reason]["vote_accounts"] += 1
        skipped[reason]["stake_lamports"] += st

    def points(ip, vote):
        """source -> (lat, lon, country, city) or None, for the three sources."""
        g = geo.get(ip) or {}
        out = {"geo2": (g["lat"], g["lon"], g.get("countryCode") or None, g.get("city")) if g.get("status") == "success" else None}
        d = dbip["records"].get(ip)
        out["dbip"] = (d["lat"], d["lon"], d.get("country") or None, d.get("city")) if d and not (d["lat"] == 0 and d["lon"] == 0) else None
        swr = sw.get(vote, {})
        swp = stakewiz_point(swr)
        out["stakewiz"] = (swp[0], swp[1], swr.get("ip_country"), swr.get("ip_city")) if swp else None
        return out

    others = [x for x in ("geo2", "dbip", "stakewiz") if x != geo_source]
    rows = []
    for v in sorted(staked, key=lambda k: (-staked[k]["stake"], -b58_int(k))):
        s = staked[v]
        if v not in in_schedule:
            skip("not_vat_admitted", s["stake"])
            continue
        lid = leader_id[v]
        n = nodes.get(lid, {})
        ip = (n.get("gossip") or "").rsplit(":", 1)[0]
        if not ip:
            skip("no_gossip", s["stake"])
            continue
        pts = points(ip, v)
        prim = pts[geo_source]
        if prim is None:
            known = (ip in geo) if geo_source == "geo2" else (ip in dbip["records"])
            skip("lookup_failed" if known else "no_lookup", s["stake"])
            continue
        lat, lon, country, city = prim
        xyz = ecef(lat, lon)
        if not valid_location(xyz):
            skip("invalid_location", s["stake"])
            continue
        metro, metro_km = nearest_metro(lat, lon, metros)
        fam = family_of(n.get("clientId"))
        fam_src = None
        if fam is not None:
            ok = family_corroborated(fam, lid, bam_ids, kobe, harmonic)
            fam_src = "gossip+list" if ok else "gossip_only"
        dist = {x: haversine_km(lat, lon, pts[x][0], pts[x][1]) for x in others if pts[x]}
        da = dbip_asn["records"].get(ip) or {}
        asn, asn_org = da.get("asn"), da.get("org")  # committed ASN source: DB-IP IP to ASN Lite
        asn_ia, asn_sw = asn_of((geo.get(ip) or {}).get("as")), asn_of(sw.get(v, {}).get("ip_asn"))  # cross-checks only
        rows.append({
            "key": v, "identity": s["identity"], "leader_identity": lid, "ip": ip, "stake": s["stake"],
            "lat": lat, "lon": lon, "xyz": xyz, "metro": metro, "metro_km": metro_km, "city": city,
            "dist": dist, "alt": {x: pts[x][3] for x in others if pts[x]},
            "asn": asn, "asn_org": asn_org, "asn_geo2": asn_ia, "asn_stakewiz": asn_sw,
            "groups": {"operator": op_label.get(v), "operator_src": op_src.get(v),
                       "hosting": asn,
                       "family": fam, "family_src": fam_src, "country": country,
                       "metro": metro["code"] if metro else None},
        })
    index_of = {r["key"]: i for i, r in enumerate(rows)}

    # ---- base schedule: leader identity -> vote account, largest stake wins
    by_ident = defaultdict(list)
    for r in rows:
        by_ident[r["leader_identity"]].append(r["key"])
    pick = {i: min(vs, key=lambda k: (-staked[k]["stake"], k)) for i, vs in by_ident.items()}
    all_by_leader = defaultdict(list)
    for v in in_schedule:
        all_by_leader[leader_id[v]].append(v)
    windows, ambiguous, ambiguous_idents = [], 0, sorted(i for i, vs in by_ident.items() if len(vs) > 1)
    dropped_by_reason = {"leader_without_location": 0, "leader_not_admitted_or_unknown": 0}
    total_windows = 0
    for i, slots in sched.items():
        ws = [x for x in slots if x % 4 == 0]
        total_windows += len(ws)
        if i not in pick:
            dropped_by_reason["leader_without_location" if i in all_by_leader else "leader_not_admitted_or_unknown"] += len(ws)
            continue
        if len(by_ident[i]) > 1:
            ambiguous += len(ws)
        windows.extend((x, index_of[pick[i]]) for x in ws)
    dropped = sum(dropped_by_reason.values())
    windows.sort()
    if len({x for x, _ in windows}) != len(windows):
        raise ValueError("a window is led by two identities")
    base = [i for _, i in windows]
    rotations = [{"vote": v, "current_identity": staked[v]["identity"], "schedule_identity": sid,
                  "windows": win_by_ident.get(sid, 0), "stake_lamports": staked[v]["stake"],
                  "located": v in index_of} for v, sid in sorted(rotated.items())]

    # ---- windows led vs stake share, over the vote accounts that can lead
    win_by_vote = {}
    for i, vs in all_by_leader.items():
        win_by_vote[min(vs, key=lambda k: (-staked[k]["stake"], k))] = win_by_ident.get(i, 0)
    anomalies, z_rest = window_anomalies({v: staked[v]["stake"] for v in in_schedule}, win_by_vote, total_windows)

    # ---- cross-checks against IPDB2 / stakewiz: aggregates only (no key, no city, no distance per validator)
    secondary, detail = {}, {}
    for x in others:
        cov = [r for r in rows if x in r["dist"]]
        dis = sorted((r for r in cov if r["dist"][x] > DISPUTE_KM), key=lambda r: (-r["stake"], r["key"]))
        secondary[x] = {"covered_vote_accounts": len(cov), "covered_stake_lamports": sum(r["stake"] for r in cov),
                        "agree_vote_accounts": len(cov) - len(dis),
                        "disputed_vote_accounts": len(dis), "disputed_stake_lamports": sum(r["stake"] for r in dis)}
        detail[x] = [{"key": r["key"], "km": round(r["dist"][x]), "stake_lamports": r["stake"],
                      "primary_city": r["city"], "other_city": r["alt"].get(x)} for r in dis]
    any_dis = [r for r in rows if any(d > DISPUTE_KM for d in r["dist"].values())]
    location_check = {"primary": geo_source, "threshold_km": DISPUTE_KM, "overrides_applied": 0, "secondary": secondary,
                      "disputed_any_vote_accounts": len(any_dis), "disputed_any_stake_lamports": sum(r["stake"] for r in any_dis)}

    def asn_cmp(field):
        both = [r for r in rows if r["asn"] and r[field]]
        dis = [r for r in both if r["asn"] != r[field]]
        return {"compared_vote_accounts": len(both), "agree_vote_accounts": len(both) - len(dis),
                "disputed_vote_accounts": len(dis), "disputed_stake_lamports": sum(r["stake"] for r in dis),
                "other_has_asn_dbip_has_none_vote_accounts": sum(1 for r in rows if not r["asn"] and r[field]),
                "other_has_asn_dbip_has_none_stake_lamports": sum(r["stake"] for r in rows if not r["asn"] and r[field])}

    no_asn = [r for r in rows if not r["asn"]]
    asn_check = {"source": "dbip_asn", "covered_vote_accounts": len(rows) - len(no_asn),
                 "covered_stake_lamports": sum(r["stake"] for r in rows if r["asn"]),
                 "no_asn_vote_accounts": len(no_asn), "no_asn_stake_lamports": sum(r["stake"] for r in no_asn),
                 "fallback": "none (stakewiz/IPDB2 are cross-checks only; vote accounts without a DB-IP ASN get hosting null)",
                 "geo2": asn_cmp("asn_geo2"), "stakewiz": asn_cmp("asn_stakewiz")}
    providers = group_providers([(r["asn"], r["asn_org"], r["stake"]) for r in rows], provider_aliases)
    crosscheck = {"geo_source": geo_source, "threshold_km": DISPUTE_KM, "location_disputes": detail,
                  "asn_disputes": [{"key": r["key"], "dbip": r["asn"], "dbip_org": r["asn_org"], "geo2": r["asn_geo2"],
                                    "stakewiz": r["asn_stakewiz"], "stake_lamports": r["stake"]}
                                   for r in rows if (r["asn_geo2"] and r["asn"] != r["asn_geo2"]) or
                                   (r["asn_stakewiz"] and r["asn"] != r["asn_stakewiz"])],
                  "no_asn": [{"key": r["key"], "ip": r["ip"], "stake_lamports": r["stake"], "asn_geo2": r["asn_geo2"],
                              "asn_stakewiz": r["asn_stakewiz"]} for r in no_asn]}

    # ---- per-mode snapshots
    snaps, stats = {}, {}
    for mode in MODES:
        vals, snapped, moved_km = [], 0, []
        for r in rows:
            lat, lon = r["lat"], r["lon"]
            if mode == "metro" and r["metro"]:
                lat, lon = r["metro"]["lat"], r["metro"]["lon"]
                snapped += 1
            elif mode == "jitter50":
                lat, lon = jitter_latlon(lat, lon, r["key"], jitter_seed)
            xyz = ecef(lat, lon)
            if not valid_location(xyz):
                raise ValueError(f"{mode}: invalid location for {r['key']}")
            moved_km.append(haversine_km(r["lat"], r["lon"], lat, lon))
            vals.append({"key": r["key"], "identity": r["identity"], "stake": r["stake"], "location": xyz, "groups": r["groups"]})
        distinct = len({tuple(x["location"]) for x in vals})
        stats[mode] = {"distinct_locations": distinct, "max_move_km": round(max(moved_km), 3),
                       "mean_move_km": round(sum(moved_km) / len(moved_km), 3)}
        meta = {
            "mode_stats": stats[mode],
            "location_mode": mode,
        }
        if mode == "metro":
            meta["metro_snap"] = {"threshold_km": METRO_SNAP_KM, "metros": len(metros), "snapped_vote_accounts": snapped,
                                  "snapped_stake_lamports": sum(r["stake"] for r in rows if r["metro"]),
                                  "kept_ip_location_vote_accounts": len(rows) - snapped,
                                  "kept_ip_location_stake_lamports": sum(r["stake"] for r in rows if not r["metro"])}
        if mode == "jitter50":
            meta["jitter"] = {"seed": jitter_seed, "radius_km": JITTER_KM,
                              "derivation": "SHA-256(seed u64 LE || vote pubkey ascii): bytes 0..8 radius, 8..16 bearing"}
        snaps[mode] = {"schema": SCHEMA, "epoch": E, "location_mode": mode, "validators": vals, "base": base, "meta": meta}

    located_stake = sum(r["stake"] for r in rows)
    fam_counts = Counter(r["groups"]["family"] for r in rows)
    common = {
        "rpc": dump["rpc"],
        "dump_slot": dump["dump_slot"],
        "dump_epoch": dump["dump_epoch"],
        "dump_utc": dump["collect_started_utc"],
        "schedule_epoch": E,
        "dump_end_slot": dump.get("dump_end_slot"),
        "dump_end_epoch": dump.get("dump_end_epoch"),
        "fetched_later_utc": dump.get("fetched_later_utc", {}),
        "stake_note": ("stakes read from getVoteAccounts during epoch N = dump_epoch are the stakes the schedule of epoch "
                       "N+1 = schedule_epoch is drawn from (same-epoch pair); an independent re-derivation of the sampler "
                       "reproduces the schedule only up to the listed window_anomalies and a residual of about 1e-6 "
                       "relative share, so the pair is not claimed bit-exact"),
        "raw_sha256": {n: sha256_file(raw[n]) for n in RAW_FILES},
        "staked_vote_accounts": len(staked),
        "staked_stake_lamports": total_stake,
        "validators": len(rows),
        "geolocated_stake_lamports": located_stake,
        "skipped": skipped,
        "skipped_stake_lamports": sum(x["stake_lamports"] for x in skipped.values()),
        "windows_total": total_windows,
        "windows": len(base),
        "windows_without_leader": dropped,
        "windows_dropped_by_reason": dropped_by_reason,
        "geo_source": geo_source,
        "dbip": {"source_file": dbip.get("source_file"), "sha256": dbip.get("sha256"),
                 "license": "CC BY 4.0, IP Geolocation by DB-IP (https://db-ip.com)"},
        "dbip_asn": {"source_file": dbip_asn.get("source_file"), "sha256": dbip_asn.get("sha256"),
                     "license": "CC BY 4.0, IP Geolocation by DB-IP (https://db-ip.com)"},
        "vat_admission": {"first_block_slot": vat.get("first_block_slot"), "admitted_accounts": None if admitted is None else len(admitted),
                          "staked_not_admitted_accounts": len(staked) - len(in_schedule),
                          "staked_not_admitted_stake_lamports": sum(staked[v]["stake"] for v in staked if v not in in_schedule),
                          "admitted_without_staked_entry": 0 if admitted is None else len(admitted - set(staked))},
        "identity_rotations": rotations,
        "window_anomalies": {"accounts_checked": len(in_schedule), "z_threshold": ANOMALY_Z, "windows_total": total_windows,
                             "max_abs_z_of_others": z_rest, "listed": anomalies},
        "location_check": location_check,
        "asn_check": asn_check,
        "windows_ambiguous_identity": ambiguous,
        "ambiguous_identities": len(ambiguous_idents),
        "groupings": {
            "operator_multi_account_components": len(operators),
            "operator_vote_accounts_in_components": sum(len(o["votes"]) for o in operators),
            "operator_flagged_components": sum(1 for o in operators if o["flag"]),
            "operator_by_src": dict(sorted(Counter(o["src"] for o in operators).items())),
            "operator_null_singletons": sum(1 for r in rows if r["groups"]["operator"] is None),
            "hosting_distinct": len({r["groups"]["hosting"] for r in rows} - {None}),
            "hosting_null": sum(1 for r in rows if r["groups"]["hosting"] is None),
            "family_counts": {str(k): v for k, v in sorted(fam_counts.items(), key=lambda kv: str(kv[0]))},
            "family_src_counts": dict(sorted(Counter(str(r["groups"]["family_src"]) for r in rows).items())),
            "country_distinct": len({r["groups"]["country"] for r in rows} - {None}),
            "metro_distinct": len({r["groups"]["metro"] for r in rows} - {None}),
            "metro_null": sum(1 for r in rows if r["groups"]["metro"] is None),
        },
        "lists": {"bam_explorer_identities": len(bam_ids), "kobe_identities": len(kobe),
                  "harmonic_identities": len(harmonic)},
    }
    for mode in MODES:
        snaps[mode]["meta"].update(common)

    # ---- evidence report (no IPs): consumed by tools/make_report.py
    report = {
        "schema": 1, "epoch": E, "stats": stats, "total_stake_lamports": total_stake, "located_stake_lamports": located_stake,
        "operators": operators, "providers": providers, "website_stats": website_stats,
        "not_admitted": [{"key": v, "stake": staked[v]["stake"], "name": vinfo.get(staked[v]["identity"], {}).get("name") or None}
                         for v in sorted((v for v in staked if v not in in_schedule), key=lambda k: (-staked[k]["stake"], k))],
        "exclusions": {d: {"reason": r.get("reason"), "source_url": r.get("source_url")} for d, r in sorted(exclusions.items())},
        "validators": {
            r["key"]: {
                "identity": r["identity"], "stake": r["stake"],
                "name": (vinfo.get(r["identity"], {}).get("name") or None),
                "website": (vinfo.get(r["identity"], {}).get("website") or None),
                "website_domain": dom[r["key"]], "withdrawer": wd[r["key"]],
                "city": r["city"], "asn": r["asn"], "asn_org": r["asn_org"],
                "leader_identity": r["leader_identity"],
                "client_id": nodes[r["leader_identity"]].get("clientId"),
                "lists": {"bam": r["leader_identity"] in bam_ids, "kobe_bam": kobe.get(r["leader_identity"], {}).get("running_bam"),
                          "kobe_jito": kobe.get(r["leader_identity"], {}).get("running_jito"), "harmonic": r["leader_identity"] in harmonic},
                "groups": r["groups"],
            } for r in rows},
        "family_disagreements": family_disagreements(rows, nodes, bam_ids, kobe, harmonic),
    }
    return snaps, report, crosscheck


def family_disagreements(rows, nodes, bam_ids, kobe, harmonic):
    """Counts where a list contradicts or adds to the gossip clientId (informational)."""
    c = Counter()
    for r in rows:
        i, fam = r["leader_identity"], r["groups"]["family"]
        in_bam = i in bam_ids or kobe.get(i, {}).get("running_bam") is True
        in_jito = kobe.get(i, {}).get("running_jito") is True
        c[f"gossip={fam}|bam_list={in_bam}|jito_list={in_jito}|harmonic_list={i in harmonic}"] += 1
    return dict(sorted(c.items()))


def write_manifest(raw_dir, path):
    lines = [f"{sha256_file(os.path.join(raw_dir, n))}  {n}\n" for n in RAW_FILES]
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def check_manifest(raw_dir, path):
    bad = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            h, n = line.rstrip("\n").split("  ", 1)
            if sha256_file(os.path.join(raw_dir, n)) != h:
                bad.append(n)
    return bad


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", required=True, help="raw dump directory (collect.py output)")
    ap.add_argument("--out", required=True, help="snapshots/epoch-<E>")
    ap.add_argument("--metros", default=os.path.join(here, "metros.csv"))
    ap.add_argument("--aliases", default=os.path.join(here, "operator_aliases.csv"))
    ap.add_argument("--exclusions", default=os.path.join(here, "domain_exclusions.csv"))
    ap.add_argument("--jitter-seed", type=int, default=0)
    ap.add_argument("--provider-aliases", default=os.path.join(here, "provider_aliases.csv"))
    ap.add_argument("--geo-source", choices=GEO_SOURCES, default="dbip",
                    help="source of the committed coordinates/country/city (ASN always DB-IP ASN Lite). "
                         "geo2: experiments only, its output must not be committed")
    ap.add_argument("--crosscheck-out", help="write the per-validator IPDB2/stakewiz cross-check detail here "
                                              "(JSON, outside the repo: it holds values copied from those sources)")
    ap.add_argument("--write-manifest", action="store_true", help="(re)write MANIFEST.sha256 from the raw files")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    manifest = os.path.join(args.out, "MANIFEST.sha256")
    if args.write_manifest:
        write_manifest(args.raw, manifest)
    elif os.path.exists(manifest):
        bad = check_manifest(args.raw, manifest)
        if bad:
            sys.exit(f"raw files differ from MANIFEST.sha256: {bad}")
    metros = load_metros(args.metros)
    if args.geo_source == "geo2":
        print("WARNING: --geo-source geo2 writes IPDB2 values: do not commit this output", file=sys.stderr)
    snaps, report, crosscheck = build(args.raw, metros, load_aliases(args.aliases), args.jitter_seed,
                                      load_exclusions(args.exclusions), args.geo_source,
                                      load_provider_aliases(args.provider_aliases))
    if args.crosscheck_out:
        with open(args.crosscheck_out, "w", encoding="utf-8") as f:
            f.write(dumps(crosscheck) + "\n")
    for mode, snap in snaps.items():
        with open(os.path.join(args.out, mode + ".json"), "w", encoding="utf-8") as f:
            f.write(dumps(snap) + "\n")
        print(f"{mode}: {len(snap['validators'])} validators, {len(snap['base'])} windows, "
              f"{snap['meta']['mode_stats']['distinct_locations']} distinct locations")
    with open(os.path.join(args.out, "groups.json"), "w", encoding="utf-8") as f:
        f.write(dumps(report) + "\n")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
