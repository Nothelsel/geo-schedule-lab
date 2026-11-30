"""Tests of the snapshot pipeline additions: identity rotation, SIMD-0357 admission, window anomalies,
second-source location check (aggregates only), DB-IP ASN as the hosting source, no IPDB2 value in any
committed output, DB-IP City/ASN lookup, provider merges with provenance, epoch re-check.

stdlib unittest, synthetic fixtures only (no network, no raw dump, no IP literal: IPv4 values are
built from integers at run time).
"""
import csv
import gzip
import ipaddress
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import build_snapshot as bs  # noqa: E402
import check_pairing as cp  # noqa: E402
import collect  # noqa: E402
import test_snapshot_v2 as t1  # noqa: E402

METROS, write = t1.METROS, t1.write


def read(d, name):
    with open(os.path.join(d, name), encoding="utf-8") as f:
        return json.load(f)


class Base(unittest.TestCase):
    """The synthetic dump of test_snapshot_v2.SyntheticBuild plus helpers to edit it."""

    A1, A2, B, C = t1.SyntheticBuild.A1, t1.SyntheticBuild.A2, t1.SyntheticBuild.B, t1.SyntheticBuild.C
    IA, IB, IC = t1.SyntheticBuild.IA, t1.SyntheticBuild.IB, t1.SyntheticBuild.IC
    make_raw = t1.SyntheticBuild.make_raw

    def raw(self, d):
        self.make_raw(d)

    def edit(self, d, name, fn):
        obj = read(d, name)
        fn(obj)
        write(d, name, obj)

    def run_build(self, d, **kw):
        return bs.build(d, METROS, [], 0, None, **kw)


class Rotation(Base):
    def test_rotated_identity_keeps_windows_and_uses_old_gossip(self):
        R, NEW, OLD = "VoteRot1", "IdentNew1", "IdentOld1"
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "votes.json", lambda o: o["current"].append({"votePubkey": R, "nodePubkey": NEW, "activatedStake": 400}))
            self.edit(d, "vat.json", lambda o: o["vat_debit"].append(R))
            self.edit(d, "nodes.json", lambda o: o.append({"pubkey": OLD, "gossip": "ip-r:8001", "clientId": "Agave"}))
            self.edit(d, "schedule.json", lambda o: o.update({OLD: [24, 28]}))
            self.edit(d, "authorities.json", lambda o: o.update({R: {"parsed": {"info": {"authorizedWithdrawer": "W9", "authorizedVoters": [
                {"epoch": 1100, "authorizedVoter": OLD}, {"epoch": 1102, "authorizedVoter": NEW}]}}}}))
            self.edit(d, "dbip.json", lambda o: o["records"].update({"ip-r": {"country": "NL", "region": "", "city": "Amsterdam", "lat": 52.37, "lon": 4.89}}))
            snaps, report, _ = self.run_build(d)
        ip = snaps["ip"]
        m = ip["meta"]
        keys = [v["key"] for v in ip["validators"]]
        self.assertIn(R, keys)
        row = ip["validators"][keys.index(R)]
        self.assertEqual(row["identity"], NEW)  # the current nodePubkey stays the identity field
        self.assertEqual(row["groups"]["country"], "NL")  # located through the schedule identity's gossip entry
        self.assertEqual(ip["base"].count(keys.index(R)), 2)
        self.assertEqual(m["windows_total"], 8)
        self.assertEqual(m["windows_dropped_by_reason"]["leader_not_admitted_or_unknown"], 0)
        self.assertEqual([(r["vote"], r["schedule_identity"], r["windows"]) for r in m["identity_rotations"]], [(R, OLD, 2)])

    def test_voter_at(self):
        data = {"parsed": {"info": {"authorizedVoters": [{"epoch": 5, "authorizedVoter": "a"}, {"epoch": 9, "authorizedVoter": "b"}]}}}
        self.assertEqual(bs.voter_at(data, 4), None)
        self.assertEqual(bs.voter_at(data, 5), "a")
        self.assertEqual(bs.voter_at(data, 8), "a")
        self.assertEqual(bs.voter_at(data, 9), "b")
        self.assertIsNone(bs.voter_at(None, 9))


class VatAdmission(Base):
    def test_not_admitted_is_skipped_and_counted(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "vat.json", lambda o: o.update({"vat_debit": [self.A1, self.A2, self.C]}))  # B not admitted
            snaps, report, _ = self.run_build(d)
        m = snaps["ip"]["meta"]
        self.assertNotIn(self.B, [v["key"] for v in snaps["ip"]["validators"]])
        self.assertEqual(m["skipped"]["not_vat_admitted"], {"vote_accounts": 1, "stake_lamports": 200})
        self.assertEqual(m["vat_admission"]["staked_not_admitted_accounts"], 1)
        self.assertEqual(m["windows_dropped_by_reason"]["leader_not_admitted_or_unknown"], 2)
        self.assertEqual([r["key"] for r in report["not_admitted"]], [self.B])

    def test_contract_has_no_extra_validator_field(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            snaps, _, _ = self.run_build(d)
        for v in snaps["ip"]["validators"]:
            self.assertEqual(sorted(v), ["groups", "identity", "key", "location", "stake"])
            self.assertEqual(sorted(v["groups"]), ["country", "family", "family_src", "hosting", "metro", "operator", "operator_src"])


class Anomalies(unittest.TestCase):
    def test_zero_window_account_is_listed(self):
        stakes = {f"v{i:03d}": 1000 for i in range(100)}
        wins = {k: 100 for k in stakes}
        wins["v007"] = 0
        wins["v008"] = 200  # keeps the total at 10000
        rows, rest = bs.window_anomalies(stakes, wins, 10000)
        self.assertEqual([r["key"] for r in rows], ["v007", "v008"])
        self.assertLess(rows[0]["z"], -9)
        self.assertEqual(rest, 0.0)

    def test_nothing_listed_when_exact(self):
        stakes = {f"v{i}": 5 for i in range(20)}
        rows, rest = bs.window_anomalies(stakes, {k: 50 for k in stakes}, 1000)
        self.assertEqual(rows, [])


class LocationCheck(Base):
    def test_far_stakewiz_point_is_counted_not_listed(self):
        sw = lambda k, lat, lon: {"vote_identity": k, "ip_latitude": str(lat), "ip_longitude": str(lon), "ip_city": "SW-CITY", "ip_asn": "AS9"}  # noqa: E731
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            write(d, "stakewiz.json", [sw(self.A1, 35.68, 139.69), sw(self.A2, 50.12, 8.70)])
            snaps, _, cc = self.run_build(d)
        lc = snaps["ip"]["meta"]["location_check"]
        self.assertEqual(lc["primary"], "dbip")
        self.assertEqual(lc["overrides_applied"], 0)
        st = lc["secondary"]["stakewiz"]
        self.assertEqual((st["covered_vote_accounts"], st["agree_vote_accounts"], st["disputed_vote_accounts"]), (2, 1, 1))
        self.assertEqual(st["disputed_stake_lamports"], 100)  # A1
        self.assertNotIn("disputed", st)  # aggregates only: no per-validator list in a committed file
        self.assertNotIn("disputed_any_keys", lc)
        # the per-validator detail exists only in the crosscheck object (written outside the repo on request)
        self.assertEqual([r["key"] for r in cc["location_disputes"]["stakewiz"]], [self.A1])
        self.assertGreater(cc["location_disputes"]["stakewiz"][0]["km"], 9000)

    def test_geo2_far_point_is_counted(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "geo.json", lambda o: o["ip-a"].update({"lat": 35.68, "lon": 139.69}))
            snaps, _, cc = self.run_build(d)
        st = snaps["ip"]["meta"]["location_check"]["secondary"]["geo2"]
        self.assertEqual((st["covered_vote_accounts"], st["disputed_vote_accounts"], st["disputed_stake_lamports"]), (3, 2, 400))  # A1 and A2 share the gossip ip
        self.assertEqual([r["key"] for r in cc["location_disputes"]["geo2"]], [self.A2, self.A1])

    def test_junk_stakewiz_point_is_ignored(self):
        self.assertIsNone(bs.stakewiz_point({"ip_latitude": "0", "ip_longitude": "0"}))
        self.assertIsNone(bs.stakewiz_point({"ip_latitude": None, "ip_longitude": "3"}))
        self.assertIsNone(bs.stakewiz_point({"ip_latitude": "95", "ip_longitude": "3"}))
        self.assertEqual(bs.stakewiz_point({"ip_latitude": "50.1", "ip_longitude": "8.6"}), (50.1, 8.6))


class HostingSource(Base):
    """hosting = the DB-IP ASN. IPDB2 / stakewiz ASNs are compared, never used, never a fallback."""

    def run_with(self, dbip_asn, sw_asn="AS777", geo2_as="AS1 Foo"):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "geo.json", lambda o: o["ip-a"].update({"as": geo2_as}))
            self.edit(d, "dbip_asn.json", lambda o: o["records"].clear() or o["records"].update(
                {"ip-a": {"asn": dbip_asn, "org": "Foo"}} if dbip_asn else {}))
            write(d, "stakewiz.json", [{"vote_identity": self.A1, "ip_latitude": "50.11", "ip_longitude": "8.68", "ip_asn": sw_asn, "ip_city": "F"}])
            snaps, report, cc = self.run_build(d)
        return {v["key"]: v["groups"]["hosting"] for v in snaps["ip"]["validators"]}, snaps["ip"]["meta"]["asn_check"], cc

    def test_dbip_asn_is_the_hosting(self):
        h, ac, _ = self.run_with("AS42")
        self.assertEqual(h[self.A1], "AS42")
        self.assertEqual(ac["geo2"]["disputed_vote_accounts"], 2)  # A1 and A2 (same gossip ip) disagree with IPDB2's AS1
        self.assertEqual(ac["stakewiz"]["compared_vote_accounts"], 1)

    def test_no_dbip_asn_means_null_even_when_others_have_one(self):
        h, ac, cc = self.run_with(None)
        self.assertIsNone(h[self.A1])  # no stakewiz or IPDB2 fallback
        self.assertEqual(ac["no_asn_vote_accounts"], 3)  # A1, A2, B
        self.assertEqual(ac["stakewiz"]["other_has_asn_dbip_has_none_vote_accounts"], 1)
        self.assertEqual(ac["geo2"]["other_has_asn_dbip_has_none_vote_accounts"], 2)
        self.assertNotIn("from_stakewiz_vote_accounts", ac)
        self.assertEqual(len(cc["no_asn"]), 3)

    def test_agreement_is_counted(self):
        _, ac, _ = self.run_with("AS1", sw_asn="AS1")
        self.assertEqual((ac["geo2"]["agree_vote_accounts"], ac["geo2"]["disputed_vote_accounts"]), (2, 0))
        self.assertEqual((ac["stakewiz"]["agree_vote_accounts"], ac["stakewiz"]["disputed_vote_accounts"]), (1, 0))


class GeoSource(Base):
    def test_dbip_is_the_default_and_moves_location_and_country(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "dbip.json", lambda o: o["records"].update(
                {"ip-a": {"country": "FR", "region": "", "city": "Paris", "lat": 48.85, "lon": 2.35}}))
            a, _, _ = self.run_build(d)
            b, _, _ = self.run_build(d, geo_source="geo2")
        ga = {v["key"]: v for v in a["ip"]["validators"]}
        gb = {v["key"]: v for v in b["ip"]["validators"]}
        self.assertEqual(a["ip"]["meta"]["geo_source"], "dbip")
        self.assertEqual(ga[self.A1]["groups"]["country"], "FR")
        self.assertEqual(ga[self.A1]["groups"]["metro"], "PAR")
        self.assertEqual(gb[self.A1]["groups"]["country"], "DE")  # the opt-in geo2 mode
        self.assertNotEqual(ga[self.A1]["location"], gb[self.A1]["location"])
        self.assertEqual(ga[self.A1]["groups"]["hosting"], gb[self.A1]["groups"]["hosting"])  # ASN: DB-IP in both
        self.assertEqual(a["ip"]["meta"]["location_check"]["primary"], "dbip")
        self.assertEqual(b["ip"]["meta"]["location_check"]["primary"], "geo2")

    def test_no_dbip_record_is_skipped_not_located(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "dbip.json", lambda o: o["records"].pop("ip-b"))
            a, _, _ = self.run_build(d)
        self.assertNotIn(self.B, [v["key"] for v in a["ip"]["validators"]])
        self.assertEqual(a["ip"]["meta"]["skipped"]["no_lookup"]["vote_accounts"], 1)

    def test_bad_source_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            with self.assertRaises(ValueError):
                self.run_build(d, geo_source="nope")

    def test_committed_outputs_carry_no_geo2_value(self):
        """Sentinel strings and coordinates only IPDB2 (geo.json) holds must not reach the snapshots or the report."""
        with tempfile.TemporaryDirectory() as d:
            self.raw(d)
            self.edit(d, "geo.json", lambda o: o["ip-a"].update({"lat": 11.1111, "lon": 22.2222}))
            snaps, report, cc = self.run_build(d)
            committed = "".join(bs.dumps(x) for x in list(snaps.values()) + [report])
            leaked = [t for t in ("GEO2-CITY", "GEO2-ISP", "GEO2-ORG", "AS9", "11.1111", "22.2222") if t in committed]
            self.assertEqual(leaked, [])
            self.assertIn("GEO2-CITY", bs.dumps(cc))  # it is only in the local cross-check detail
            for v in report["validators"].values():
                self.assertEqual(sorted(set(v) & {"isp", "as", "alt", "stakewiz_asn"}), [])


class Providers(unittest.TestCase):
    def test_org_key(self):
        self.assertEqual(bs.org_key('UAB "Cherry Servers"'), bs.org_key("UAB Cherry Servers"))
        self.assertEqual(bs.org_key("Amazon.com, Inc."), "amazon com")
        self.assertIsNone(bs.org_key("Inc."))
        self.assertNotEqual(bs.org_key("Amazon.com, Inc."), bs.org_key("Amazon Data Services European Sovereign Cloud GmbH"))

    def test_same_org_name_merges_with_provenance(self):
        rows = [("AS1", 'UAB "Cherry Servers"', 5), ("AS2", "UAB Cherry Servers", 3), ("AS2", "UAB Cherry Servers", 2), ("AS3", "Other Ltd", 9)]
        out = bs.group_providers(rows)
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertEqual((p["merged_by"], p["org_keys"], p["stake"]), (["dbip_org"], ["cherry servers"], 10))
        self.assertEqual([(a["asn"], a["stake"], a["vote_accounts"]) for a in p["asns"]], [("AS1", 5, 1), ("AS2", 5, 2)])  # stake tie: ASN order

    def test_alias_merges_only_with_a_source_and_both_asns_present(self):
        rows = [("AS1", "Latitude.sh", 5), ("AS2", "Maxihost LTDA", 3), ("AS3", "Third", 1)]
        al = [("Latitude.sh", "AS1", "https://a"), ("Latitude.sh", "AS2", "https://b")]
        out = bs.group_providers(rows, al)
        self.assertEqual([(p["provider"], p["merged_by"], [s["source_url"] for s in p["sources"]]) for p in out],
                         [("Latitude.sh", ["alias"], ["https://a", "https://b"])])
        self.assertEqual(bs.group_providers(rows[:1], al), [])  # one member absent: nothing to merge

    def test_alias_row_without_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.csv")
            with open(p, "w", encoding="utf-8") as f:
                f.write("provider,asn,source_url\nX,AS1,\n")
            with self.assertRaises(ValueError):
                bs.load_provider_aliases(p)

    def test_repo_alias_file_is_valid_and_cited(self):
        rows = bs.load_provider_aliases(os.path.join(HERE, "..", "provider_aliases.csv"))
        self.assertGreaterEqual(len(rows), 2)
        self.assertTrue(all(src.startswith("https://") for _, _, src in rows))


class DbipLookup(unittest.TestCase):
    def test_ranges_bisect_and_ipv6_skip(self):
        ip = lambda n: str(ipaddress.IPv4Address(n))  # noqa: E731
        base = int(ipaddress.IPv4Address("198.18.0.0"))  # RFC 2544 benchmarking range (reserved for testing)
        rows = [
            [ip(base), ip(base + 255), "EU", "DE", "Hesse", "Frankfurt", "50.1", "8.7"],
            ["2001:db8::", "2001:db8::ffff", "EU", "DE", "", "V6", "1", "2"],
            [ip(base + 256), ip(base + 511), "AS", "JP", "", "Tokyo", "35.7", "139.7"],
        ]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.csv.gz")
            with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(rows)
            targets = [ip(base), ip(base + 255), ip(base + 256), ip(base + 511), ip(base + 512), ip(base - 1)]
            out = collect.dbip_lookup(path, targets)
        self.assertEqual({k: v["city"] for k, v in out.items()},
                         {targets[0]: "Frankfurt", targets[1]: "Frankfurt", targets[2]: "Tokyo", targets[3]: "Tokyo"})
        self.assertEqual(out[targets[2]]["lat"], 35.7)


class DbipAsnLookup(unittest.TestCase):
    def test_ranges_ipv6_skip_and_asn_zero(self):
        ip = lambda n: str(ipaddress.IPv4Address(n))  # noqa: E731
        base = int(ipaddress.IPv4Address("198.18.0.0"))  # RFC 2544 benchmarking range (reserved for testing)
        rows = [
            [ip(base), ip(base + 255), "13335", "Cloudflare, Inc."],
            ["2001:db8::", "2001:db8::ffff", "1", "V6"],
            [ip(base + 256), ip(base + 511), "0", "Unrouted"],
            [ip(base + 512), ip(base + 767), "64496", "Example Net"],
        ]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dbip-asn-lite-2026-11.csv.gz")
            with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows(rows)
            targets = [ip(base + 1), ip(base + 255), ip(base + 300), ip(base + 600), ip(base + 900)]
            out = collect.dbip_asn_lookup(path, targets)
            self.assertEqual(collect.month_of(path), "2026-11")
        self.assertEqual(out, {targets[0]: {"asn": "AS13335", "org": "Cloudflare, Inc."},
                               targets[1]: {"asn": "AS13335", "org": "Cloudflare, Inc."},
                               targets[3]: {"asn": "AS64496", "org": "Example Net"}})

    def test_asn_file_follows_the_month_of_the_city_file_and_is_resumable(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("dbip-asn-lite-2026-10.csv.gz", "dbip-asn-lite-2026-11.csv.gz"):
                open(os.path.join(d, name), "wb").close()
            # an explicit month never falls back to another one that happens to be in the cache
            self.assertTrue(collect.dbip_file(d, "asn", "2026-10").endswith("2026-10.csv.gz"))
            self.assertTrue(collect.dbip_file(d, "asn", "2026-11").endswith("2026-11.csv.gz"))
        with self.assertRaises(ValueError):
            collect.month_of("dbip-city-lite-latest.csv.gz")


class EpochRecheck(unittest.TestCase):
    def test_same_epoch_passes(self):
        self.assertEqual(collect.check_epoch_unchanged(1100, {"epoch": 1100, "absoluteSlot": 5})["absoluteSlot"], 5)

    def test_changed_epoch_aborts(self):
        with self.assertRaises(RuntimeError):
            collect.check_epoch_unchanged(1100, {"epoch": 1101, "absoluteSlot": 5})

    def test_ips_to_locate_includes_schedule_identities(self):
        votes = {"current": [{"nodePubkey": "A", "activatedStake": 1}, {"nodePubkey": "Z", "activatedStake": 0}], "delinquent": []}
        nodes = {"A": {"gossip": "ip-a:1"}, "Z": {"gossip": "ip-z:1"}, "OLD": {"gossip": "ip-o:1"}}
        self.assertEqual(collect.ips_to_locate(votes, nodes, {"OLD": [0], "A": [4]}), ["ip-a", "ip-o"])


class Pairing(unittest.TestCase):
    def test_chacha_vector(self):
        cp.self_test()

    def test_derive_is_deterministic_and_stake_weighted(self):
        entries = [("1" * 32, 900, "big"), ("2" * 32, 100, "small")]
        a = cp.derive(entries, 7, 2000)
        self.assertEqual(a, cp.derive(entries, 7, 2000))
        self.assertGreater(a.count("big"), 1600)
        self.assertEqual(cp.compare(["x", "y", "z"], ["x", "y", "q"]), (2, 2))


if __name__ == "__main__":
    unittest.main()
