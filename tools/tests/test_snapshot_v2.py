"""Unit tests of tools/build_snapshot.py (snapshot v2). stdlib unittest only.

    python3 -m unittest discover -v -s tools/tests

Fixtures are synthetic: no network, no raw dump, no IP address.
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import build_snapshot as bs  # noqa: E402

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
METROS = bs.load_metros(os.path.join(TOOLS, "metros.csv"))


class Ecef(unittest.TestCase):
    def test_firedancer_example_frankfurt(self):
        # SIMD-0674 / fd_validator_location.h example: (50.11N, 8.68E)
        xyz = bs.ecef(50.11, 8.68)
        self.assertTrue(bs.valid_location(xyz))
        self.assertTrue(all(abs(a - b) < 1500 for a, b in zip(xyz, (4051542, 618526, 4870645))))

    def test_validity_rejects(self):
        self.assertFalse(bs.valid_location([0, 0, 0]))
        self.assertFalse(bs.valid_location([6_378_139, 0, 0]))  # beyond COORD_MAX
        self.assertFalse(bs.valid_location([6_378_137 + 2000, 0, 0]))
        x, y, z = bs.ecef(10.0, 20.0)
        self.assertFalse(bs.valid_location([x + 1500, y, z]))  # ~1.5 km off the surface

    def test_validity_accepts_whole_globe_grid(self):
        for lat in range(-90, 91, 15):
            for lon in range(-180, 181, 30):
                self.assertTrue(bs.valid_location(bs.ecef(lat, lon)), (lat, lon))

    def test_all_metros_valid(self):
        self.assertGreaterEqual(len(METROS), 35)
        for m in METROS:
            self.assertTrue(bs.valid_location(bs.ecef(m["lat"], m["lon"])), m["code"])


class MetroSnap(unittest.TestCase):
    def test_snaps_within_150km(self):
        m, d = bs.nearest_metro(50.3986, 8.07958, METROS)  # Limburg an der Lahn, ~55 km from Frankfurt
        self.assertEqual(m["code"], "FRA")
        self.assertLess(d, 100)

    def test_exact_metro_is_distance_zero(self):
        for code in ("AMS", "TYO", "SQQ"):
            mm = next(x for x in METROS if x["code"] == code)
            m, d = bs.nearest_metro(mm["lat"], mm["lon"], METROS)
            self.assertEqual(m["code"], code)
            self.assertLess(d, 1e-6)

    def test_far_point_is_not_snapped(self):
        m, d = bs.nearest_metro(-22.9, -144.7, METROS)  # South Pacific
        self.assertIsNone(m)
        self.assertGreater(d, 150)

    def test_threshold_is_inclusive_and_exact(self):
        a = {"code": "AAA", "name": "a", "lat": 0.0, "lon": 0.0, "source": ""}
        d_deg = 150.0 / bs.EARTH_R_KM * 180.0 / 3.141592653589793
        self.assertEqual(bs.nearest_metro(0.0, d_deg * 0.999, [a])[0], a)
        self.assertIsNone(bs.nearest_metro(0.0, d_deg * 1.001, [a])[0])

    def test_tie_keeps_first_row(self):
        a = {"code": "AAA", "name": "a", "lat": 0.0, "lon": 1.0, "source": ""}
        b = {"code": "BBB", "name": "b", "lat": 0.0, "lon": -1.0, "source": ""}
        self.assertEqual(bs.nearest_metro(0.0, 0.0, [a, b])[0]["code"], "AAA")
        self.assertEqual(bs.nearest_metro(0.0, 0.0, [b, a])[0]["code"], "BBB")


class Jitter(unittest.TestCase):
    KEYS = [hashlib.sha256(str(i).encode()).hexdigest()[:32].replace("0", "a").replace("l", "b") for i in range(3000)]

    def test_deterministic_and_seed_sensitive(self):
        a = bs.jitter_latlon(50.1, 8.7, "VoteKeyAaaa", 0)
        self.assertEqual(a, bs.jitter_latlon(50.1, 8.7, "VoteKeyAaaa", 0))
        self.assertNotEqual(a, bs.jitter_latlon(50.1, 8.7, "VoteKeyAaaa", 1))
        self.assertNotEqual(a, bs.jitter_latlon(50.1, 8.7, "VoteKeyBbbb", 0))

    def test_within_50km_everywhere(self):
        for lat, lon in [(50.1, 8.7), (0.0, 0.0), (-33.9, 151.2), (64.0, -21.9), (89.5, 10.0), (-89.9, 0.0), (35.7, 179.99), (35.7, -179.99)]:
            for k in self.KEYS[:400]:
                la, lo = bs.jitter_latlon(lat, lon, k, 7)
                self.assertLessEqual(bs.haversine_km(lat, lon, la, lo), 50.0 + 1e-6, (lat, lon, k))
                self.assertTrue(-90 <= la <= 90 and -180 <= lo <= 180)
                self.assertTrue(bs.valid_location(bs.ecef(la, lo)))

    def test_uniform_in_disk(self):
        d = [bs.haversine_km(50.1, 8.7, *bs.jitter_latlon(50.1, 8.7, k, 0)) for k in self.KEYS]
        mean = sum(d) / len(d)
        self.assertTrue(32.0 < mean < 34.7, mean)  # uniform disk: E[r] = 2R/3 = 33.3 km
        inner = sum(1 for x in d if x <= 25.0) / len(d)
        self.assertTrue(0.22 < inner < 0.28, inner)  # area fraction (25/50)^2 = 0.25


class UnionFindOperators(unittest.TestCase):
    def test_links_and_transitivity(self):
        votes = ["v1", "v2", "v3", "v4", "v5", "v6"]
        ident = {"v1": "i1", "v2": "i1", "v3": "i3", "v4": "i4", "v5": "i5", "v6": "i6"}
        wd = {"v2": "w", "v3": "w", "v5": "w5"}
        web = {"v3": "x.io", "v4": "x.io", "v6": "y.io"}
        comp, links = bs.group_operators(votes, ident, wd, web)
        self.assertEqual({comp[v] for v in ("v1", "v2", "v3", "v4")}, {"v1"})  # identity + withdrawer + web chain
        self.assertEqual(comp["v5"], "v5")
        self.assertEqual(comp["v6"], "v6")
        self.assertEqual(sorted((lk["type"], lk["value"]) for lk in links),
                         [("identity", "i1"), ("web", "x.io"), ("withdrawer", "w")])

    def test_no_evidence_no_merge(self):
        votes = ["a", "b", "c"]
        comp, links = bs.group_operators(votes, {v: "i" + v for v in votes}, {}, {})
        self.assertEqual(len(set(comp.values())), 3)
        self.assertEqual(links, [])

    def test_alias_needs_two_accounts(self):
        comp, links = bs.group_operators(["a", "b", "c"], {}, {}, {}, aliases=[("Op", ["a", "c"], "https://example.org/x"), ("Solo", ["b"], "https://example.org/y")])
        self.assertEqual(comp["a"], comp["c"])
        self.assertNotEqual(comp["a"], comp["b"])
        self.assertEqual(links[0]["source"], "https://example.org/x")

    def test_root_is_smallest_key(self):
        comp, _ = bs.group_operators(["z", "m", "a"], {}, {"z": "w", "m": "w", "a": "w"}, {})
        self.assertEqual(set(comp.values()), {"a"})


class CapitalRegression(unittest.TestCase):
    """v1 merged 'Stake Capital', 'Sol Capital Validator' and 'Solana Capital' into name:capital."""

    NAMES = ["Stake Capital", "Sol Capital Validator", "Solana Capital"]

    def test_three_names_never_merge(self):
        votes = ["va", "vb", "vc"]
        ident = {"va": "ia", "vb": "ib", "vc": "ic"}
        wd = {"va": "wa", "vb": "wb", "vc": "wc"}
        # names are not an input of the grouping at all; websites differ
        web = {"va": bs.registrable_domain("https://stakecapital.io"), "vb": bs.registrable_domain("solcapital.xyz"),
               "vc": bs.registrable_domain("https://www.solanacapital.com/")}
        comp, links = bs.group_operators(votes, ident, wd, web)
        self.assertEqual(len(set(comp.values())), 3)
        self.assertEqual(links, [])

    def test_three_names_without_website(self):
        comp, links = bs.group_operators(["va", "vb", "vc"], {"va": "ia", "vb": "ib", "vc": "ic"}, {}, {})
        self.assertEqual(len(set(comp.values())), 3)

    def test_group_operators_signature_takes_no_names(self):
        import inspect
        self.assertEqual(list(inspect.signature(bs.group_operators).parameters)[:4], ["votes", "identity", "withdrawer", "website_domain"])

    def test_substring_host_filter_fixed(self):
        # v1 dropped any host containing 'x.com', 'medium.', 'github.', ...
        self.assertEqual(bs.registrable_domain("https://www.maxx.com/about"), "maxx.com")
        self.assertEqual(bs.registrable_domain("https://hyperx.com"), "hyperx.com")
        self.assertEqual(bs.registrable_domain("https://mediumstake.io"), "mediumstake.io")
        self.assertEqual(bs.registrable_domain("https://githubber.net"), "githubber.net")


class Domains(unittest.TestCase):
    def test_normalisation(self):
        for w in ("https://www.Coinbase.com/staking", "coinbase.com", "HTTP://coinbase.com:443/x?y=1#z", "  https://coinbase.com  "):
            self.assertEqual(bs.registrable_domain(w), "coinbase.com", w)
        self.assertEqual(bs.registrable_domain("https://onchain.bitwiseinvestments.com/"), "bitwiseinvestments.com")
        self.assertEqual(bs.registrable_domain("https://foo.bar.co.uk/x"), "bar.co.uk")

    def test_generic_and_junk_are_none(self):
        for w in ("https://github.com/foo", "https://twitter.com/foo", "https://x.com/foo", "https://t.me/foo", "https://linktr.ee/foo",
                  "https://medium.com/@foo", "https://discord.gg/abc", "https://foo.gitbook.io", "https://foo.notion.site/a", "https://foo.github.io",
                  "https://site-et7.pages.dev", "", None, "not a url", "localhost", "https://" + ".".join(["10", "1", "2", "3"]) + "/x", "https://"):
            self.assertIsNone(bs.registrable_domain(w), w)

    def test_exclusion_list(self):
        self.assertEqual(bs.registrable_domain("https://www.ledger.com/staking"), "ledger.com")
        self.assertIsNone(bs.registrable_domain("https://www.ledger.com/staking", frozenset({"ledger.com"})))


class Family(unittest.TestCase):
    def test_unknown_is_none_never_other(self):
        for cid in ("Unknown", None, "", "SolanaLabs", "Sig", "AgavePaladin", "Something new"):
            self.assertIsNone(bs.family_of(cid), cid)
        self.assertEqual(bs.family_of("AgaveBam"), "BAM")
        self.assertEqual(bs.family_of("HarmonicFiredancer"), "Harmonic")
        self.assertEqual(bs.family_of("Frankendancer"), "Firedancer")

    def test_corroboration(self):
        kobe = {"i1": {"running_bam": True, "running_jito": True}, "i2": {"running_bam": False, "running_jito": True}}
        self.assertTrue(bs.family_corroborated("BAM", "i1", set(), kobe, set()))
        self.assertTrue(bs.family_corroborated("BAM", "i9", {"i9"}, kobe, set()))
        self.assertFalse(bs.family_corroborated("BAM", "i2", set(), kobe, set()))
        self.assertTrue(bs.family_corroborated("Jito", "i2", set(), kobe, set()))
        self.assertTrue(bs.family_corroborated("Harmonic", "h", set(), kobe, {"h"}))
        self.assertFalse(bs.family_corroborated("Firedancer", "i1", {"i1"}, kobe, {"i1"}))

    def test_harmonic_parse(self):
        k = "F" * 44
        html = 'x \\"identity\\":\\"%s\\",\\"icon\\":null,\\"vote\\":\\"abc\\",\\"client\\":\\"Samba (Firedancer)\\",\\"v\\":1' % k
        self.assertEqual(bs.parse_harmonic(html), {k: "Samba (Firedancer)"})

    def test_asn(self):
        self.assertEqual(bs.asn_of("AS16276 OVH SAS"), "AS16276")
        self.assertIsNone(bs.asn_of(""))
        self.assertIsNone(bs.asn_of(None))


def write(d, name, obj):
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f)


class SyntheticBuild(unittest.TestCase):
    """End to end on a hand-made dump: 4 staked vote accounts, one identity with two of them."""

    A1, A2, B, C = "VoteAa1", "VoteAa2", "VoteBb1", "VoteCc1"
    IA, IB, IC = "IdentAa1", "IdentBb1", "IdentCc1"

    def make_raw(self, d):
        write(d, "epoch.json", {"epoch": 1100, "absoluteSlot": 1})
        write(d, "dump.json", {"snapshot_epoch": 1101, "dump_epoch": 1100, "dump_slot": 1,
                               "collect_started_utc": "2026-01-01T00:00:00Z", "rpc": "test"})
        vote = lambda v, i, s: {"votePubkey": v, "nodePubkey": i, "activatedStake": s}  # noqa: E731
        write(d, "votes.json", {"current": [vote(self.A1, self.IA, 100), vote(self.A2, self.IA, 300), vote(self.B, self.IB, 200),
                                            vote(self.C, self.IC, 50), vote("VoteZero", "IdentZz1", 0)],
                                "delinquent": []})
        write(d, "nodes.json", [
            {"pubkey": self.IA, "gossip": "ip-a:8001", "clientId": "AgaveBam"},
            {"pubkey": self.IB, "gossip": "ip-b:8001", "clientId": "Mystery"},
            {"pubkey": self.IC, "gossip": None, "clientId": "Agave"},
        ])
        write(d, "schedule.json", {self.IA: [0, 1, 2, 3, 4, 8], self.IB: [12, 16], self.IC: [20]})
        write(d, "vinfo.json", [])
        auth = lambda w: {"parsed": {"info": {"authorizedWithdrawer": w, "authorizedVoters": []}}}  # noqa: E731
        write(d, "authorities.json", {self.A1: auth("W1"), self.A2: auth("W2"), self.B: auth("W3"), self.C: auth("W4")})
        # IPDB2 is a cross-check only: its synthetic values differ from DB-IP's on purpose (sentinel strings)
        write(d, "geo.json", {"ip-a": {"status": "success", "lat": 50.1109, "lon": 8.6821, "as": "AS9 GEO2-ORG", "isp": "GEO2-ISP", "countryCode": "DE", "city": "GEO2-CITY"},
                              "ip-b": {"status": "success", "lat": -22.9, "lon": -144.7, "as": "", "countryCode": "", "city": ""}})
        write(d, "bam.json", [])
        write(d, "kobe.json", {"validators": [{"identity_account": self.IA, "running_bam": True, "running_jito": True}]})
        write(d, "harmonic.html", "")
        write(d, "stakewiz.json", [])
        write(d, "dbip.json", {"source_file": "t.csv.gz", "sha256": "0", "records": {
            "ip-a": {"country": "DE", "region": "", "city": "Frankfurt", "lat": 50.1109, "lon": 8.6821},
            "ip-b": {"country": "", "region": "", "city": "", "lat": -22.9, "lon": -144.7}}})
        write(d, "dbip_asn.json", {"source_file": "a.csv.gz", "sha256": "0", "records": {"ip-a": {"asn": "AS1", "org": "Foo Ltd"}}})
        write(d, "vat.json", {"vat_debit": [self.A1, self.A2, self.B, self.C]})

    def build(self, d, seed=0):
        return bs.build(d, METROS, [], seed)

    def test_build(self):
        with tempfile.TemporaryDirectory() as d:
            self.make_raw(d)
            snaps, report, _ = self.build(d)
        ip = snaps["ip"]
        self.assertEqual(ip["schema"], 2)
        self.assertEqual(ip["meta"]["geo_source"], "dbip")  # the default source
        self.assertEqual([v["key"] for v in ip["validators"]], [self.A2, self.B, self.A1])  # stake desc
        self.assertEqual(ip["base"], [0, 0, 0, 1, 1])  # identity A -> largest-stake vote account A2
        m = ip["meta"]
        self.assertEqual((m["windows_total"], m["windows"], m["windows_without_leader"], m["windows_ambiguous_identity"]), (6, 5, 1, 3))
        self.assertEqual(m["skipped"]["no_gossip"], {"vote_accounts": 1, "stake_lamports": 50})
        self.assertEqual(m["staked_vote_accounts"], 4)  # zero stake excluded
        g = {v["key"]: v["groups"] for v in ip["validators"]}
        self.assertEqual(g[self.A2]["operator"], g[self.A1]["operator"])  # same identity
        self.assertIsNotNone(g[self.A1]["operator"])
        self.assertEqual(g[self.A1]["operator_src"], "identity")
        self.assertIsNone(g[self.B]["operator"])
        self.assertIsNone(g[self.B]["operator_src"])
        self.assertEqual(g[self.A1]["family"], "BAM")
        self.assertEqual(g[self.A1]["family_src"], "gossip+list")
        self.assertEqual(g[self.A1]["hosting"], "AS1")
        self.assertEqual(g[self.A1]["metro"], "FRA")
        # unknown family / hosting / country / metro are null, never a catch-all
        self.assertEqual(g[self.B], {"operator": None, "operator_src": None, "hosting": None, "family": None,
                                     "family_src": None, "country": None, "metro": None})
        for snap in snaps.values():
            for v in snap["validators"]:
                self.assertTrue(bs.valid_location(v["location"]))
                self.assertGreater(v["stake"], 0)
        fra = bs.ecef(*[next(x for x in METROS if x["code"] == "FRA")[k] for k in ("lat", "lon")])
        by = lambda mode: {v["key"]: v["location"] for v in snaps[mode]["validators"]}  # noqa: E731
        self.assertEqual(by("metro")[self.A1], fra)
        self.assertEqual(by("metro")[self.B], by("ip")[self.B])  # too far from any metro: IP location kept
        self.assertEqual(snaps["metro"]["meta"]["metro_snap"]["snapped_vote_accounts"], 2)
        self.assertNotEqual(by("jitter50")[self.A1], by("ip")[self.A1])
        self.assertEqual(snaps["jitter50"]["meta"]["jitter"]["seed"], 0)

    def test_rebuild_is_byte_identical_and_seed_changes_only_jitter(self):
        with tempfile.TemporaryDirectory() as d:
            self.make_raw(d)
            a, _, _ = self.build(d)
            b, _, _ = self.build(d)
            c, _, _ = self.build(d, seed=5)
        for mode in bs.MODES:
            self.assertEqual(bs.dumps(a[mode]), bs.dumps(b[mode]))
        self.assertEqual(bs.dumps(a["ip"]), bs.dumps(c["ip"]))
        self.assertEqual(bs.dumps(a["metro"]), bs.dumps(c["metro"]))
        self.assertNotEqual(bs.dumps(a["jitter50"]), bs.dumps(c["jitter50"]))


if __name__ == "__main__":
    unittest.main()
