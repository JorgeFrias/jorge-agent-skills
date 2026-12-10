#!/usr/bin/env python3
"""Unit tests for scan.py parsers, fingerprints, image discovery and merging (no scanners needed)."""

import ntpath
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import scan

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ticket-create-findings" / "scripts"))
import render_tickets  # noqa: E402


def semgrep_result(path, line, rule="python.lang.security.audit.formatted-sql-query.formatted-sql-query", msg="SQLi"):
    return {"check_id": rule, "path": path, "start": {"line": line}, "end": {"line": line},
            "extra": {"message": msg, "severity": "ERROR", "metadata": {"cwe": ["CWE-89: SQL Injection"]}}}


class TestSemgrep(unittest.TestCase):
    def test_fingerprint_survives_line_shift_and_severity_maps(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root, "repo.py")
            p.write_text('cur.execute("SELECT * FROM t WHERE id=%s" % uid)\n')
            first = scan.parse_semgrep({"results": [semgrep_result("repo.py", 1)]}, root)[0]
            p.write_text('# new comment\n\ncur.execute("SELECT * FROM t WHERE id=%s"   % uid)\n')
            moved = scan.parse_semgrep({"results": [semgrep_result("repo.py", 3)]}, root)[0]
        self.assertEqual(first["fingerprint"], moved["fingerprint"])
        self.assertRegex(first["fingerprint"], r"^vulnfp[0-9a-f]{16}$")
        self.assertEqual(first["severity"], "high")
        self.assertEqual(first["location"], "repo.py:1")
        self.assertIn("CWE-89: SQL Injection", first["references"])

    def test_secret_rules_redact_snippet(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "cfg.py").write_text('PASSWORD = "hunter2-super-secret"\n')
            f = scan.parse_semgrep({"results": [semgrep_result("cfg.py", 1, rule="generic.hardcoded-password")]}, root)[0]
        self.assertNotIn("hunter2", f["snippet"])
        self.assertIn("<redacted>", f["snippet"])


class TestOsv(unittest.TestCase):
    def test_groups_per_package_and_picks_fix_covering_all(self):
        data = {"results": [{"source": {"path": "/r/package-lock.json"}, "packages": [{
            "package": {"name": "lodash", "version": "4.17.15", "ecosystem": "npm"},
            "groups": [{"ids": ["GHSA-a"], "max_severity": "9.8"}, {"ids": ["GHSA-b"], "max_severity": "5.3"}],
            "vulnerabilities": [
                {"id": "GHSA-a", "aliases": ["CVE-2020-1"], "summary": "proto pollution",
                 "affected": [{"package": {"name": "lodash"}, "ranges": [{"events": [{"introduced": "0"}, {"fixed": "4.17.19"}]}]}]},
                {"id": "GHSA-b", "aliases": [], "summary": "redos",
                 "affected": [{"package": {"name": "lodash"}, "ranges": [{"events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}]},
            ]}]}]}
        [f] = scan.parse_osv(data, "/r")
        self.assertEqual(f["severity"], "critical")
        self.assertEqual(f["location"], "package-lock.json")
        self.assertIn("4.17.21", f["fix"])
        self.assertIn("CVE-2020-1", f["description"])
        self.assertIn("2 advisories", f["title"])


    def test_windows_paths_give_the_same_fingerprint(self):
        def data(path):
            return {"results": [{"source": {"path": path}, "packages": [{
                "package": {"name": "lodash", "version": "4.17.15", "ecosystem": "npm"},
                "vulnerabilities": [{"id": "GHSA-a", "summary": "x"}]}]}]}
        [posix] = scan.parse_osv(data("/r/app/package-lock.json"), "/r")
        with mock.patch.object(scan.os, "path", ntpath):
            [windows] = scan.parse_osv(data("C:\\r\\app\\package-lock.json"), "C:\\r")
        self.assertEqual(windows["location"], "app/package-lock.json")
        self.assertEqual(windows["fingerprint"], posix["fingerprint"])

class TestDocker(unittest.TestCase):
    def test_dockerfile_skips_stages_scratch_and_vars(self):
        text = "FROM --platform=linux/amd64 python:3.12-slim AS build\nFROM build\nFROM scratch\n" \
               "FROM ${BASE}\nfrom nginx:1.25\n"
        self.assertEqual(scan.images_in(text, False), ["python:3.12-slim", "nginx:1.25"])

    def test_compose_images(self):
        text = "services:\n  db:\n    image: postgres:15  # pinned\n  app:\n    build: .\n  c:\n    image: \"redis:7\"\n"
        self.assertEqual(scan.images_in(text, True), ["postgres:15", "redis:7"])

    def test_discovery_and_file_names(self):
        self.assertTrue(scan.is_docker_file("Dockerfile.prod"))
        self.assertTrue(scan.is_docker_file("docker-compose.override.yml"))
        self.assertTrue(scan.is_docker_file("compose.yaml"))
        self.assertFalse(scan.is_docker_file("config.yml"))
        with tempfile.TemporaryDirectory() as root:
            Path(root, "svc").mkdir()
            Path(root, "svc/Dockerfile").write_text("FROM node:20\n")
            Path(root, "node_modules/x").mkdir(parents=True)
            Path(root, "node_modules/x/Dockerfile").write_text("FROM ignored:1\n")
            self.assertEqual(scan.referenced_images(root), {"node:20": ["svc/Dockerfile"]})

    def test_image_finding_is_one_per_image(self):
        data = {"Results": [{"Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "openssl", "InstalledVersion": "1", "FixedVersion": "2", "Severity": "HIGH"},
            {"VulnerabilityID": "CVE-2", "PkgName": "zlib", "InstalledVersion": "1", "Severity": "LOW"}]}]}
        [f] = scan.parse_trivy_image(data, "nginx:1.25", ["Dockerfile"])
        self.assertEqual(f["severity"], "high")
        self.assertIn("1 have a fixed", f["description"])
        self.assertEqual(scan.parse_trivy_image({"Results": []}, "x", []), [])


class TestGitleaksAndMerge(unittest.TestCase):
    def test_secret_value_never_in_finding(self):
        [f] = scan.parse_gitleaks([{"RuleID": "aws-access-token", "File": "a.env", "StartLine": 3,
                                    "Match": "AKIAREALKEY", "Secret": "AKIAREALKEY"}], "/r")
        self.assertNotIn("AKIAREALKEY", str(f))
        self.assertEqual(f["severity"], "high")

    def test_merge_keeps_extra_locations_and_sorts(self):
        a = scan.finding(fingerprint="vulnfp1", severity="low", category="code", location="a:1")
        b = scan.finding(fingerprint="vulnfp1", severity="low", category="code", location="a:9")
        c = scan.finding(fingerprint="vulnfp2", severity="critical", category="code", location="b:1")
        merged = scan.merge([a, b, c])
        self.assertEqual([m["fingerprint"] for m in merged], ["vulnfp2", "vulnfp1"])
        self.assertEqual(merged[1]["other_locations"], ["a:9"])

    def test_norm_severity(self):
        self.assertEqual([scan.norm_severity(v) for v in ["9.1", "7.0", "MODERATE", "WARNING", None, "weird"]],
                         ["critical", "high", "medium", "medium", "medium", "medium"])


class TestRenderTickets(unittest.TestCase):
    def test_filters_false_positives_and_low_severity(self):
        fs = [scan.finding(fingerprint=f"vulnfp{i}", severity=s, category="code", title=f"t{i}", location="x:1",
                           description="d", fix="f", tool="semgrep", rule_id="r") for i, s in
              enumerate(["low", "high", "critical", "high"])]
        fs[3]["triage"] = "false_positive"
        tickets = render_tickets.render(fs, "high")
        self.assertEqual([t["fingerprint"] for t in tickets], ["vulnfp2", "vulnfp1"])
        self.assertTrue(tickets[0]["title"].startswith("[Security][Critical] "))
        self.assertTrue(tickets[0]["body"].endswith("Fingerprint: vulnfp2"))


if __name__ == "__main__":
    unittest.main()
