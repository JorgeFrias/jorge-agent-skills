#!/usr/bin/env python3
"""Unit tests for scan.py: parsers, fingerprints, image discovery, merging, run_all and main (no scanners needed)."""

import io
import json
import ntpath
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import scan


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

    def test_windows_path_gives_the_same_fingerprint(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "app").mkdir()
            Path(root, "app", "repo.py").write_text('cur.execute("SELECT %s" % uid)\n')
            posix = scan.parse_semgrep({"results": [semgrep_result("app/repo.py", 1)]}, root)[0]
            windows = scan.parse_semgrep({"results": [semgrep_result("app\\repo.py", 1)]}, root)[0]
        self.assertEqual(windows["fingerprint"], posix["fingerprint"])
        self.assertEqual(windows["location"], "app/repo.py:1")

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

    def test_windows_path_gives_the_same_fingerprint(self):
        leak = {"RuleID": "aws-access-token", "StartLine": 3, "Match": "AKIAREALKEY"}
        [posix] = scan.parse_gitleaks([dict(leak, File="config/a.env")], "/r")
        [windows] = scan.parse_gitleaks([dict(leak, File="config\\a.env")], "/r")
        self.assertEqual(windows["fingerprint"], posix["fingerprint"])
        self.assertEqual(windows["location"], "config/a.env:3")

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


class TestTrivyConfig(unittest.TestCase):
    def test_pass_entries_dropped_and_location_with_or_without_line(self):
        data = {"Results": [{"Target": "Dockerfile", "Misconfigurations": [
            {"AVDID": "AVD-DS-0002", "Title": "Root user", "Message": "runs as root", "Severity": "HIGH",
             "Status": "FAIL", "CauseMetadata": {"StartLine": 4}},
            {"AVDID": "AVD-DS-0026", "Title": "No healthcheck", "Message": "add HEALTHCHECK", "Severity": "LOW",
             "Status": "FAIL"},
            {"AVDID": "AVD-DS-0001", "Title": "Latest tag", "Message": "ok", "Severity": "MEDIUM", "Status": "PASS"},
        ]}]}
        fs = scan.parse_trivy_config(data, "/r")
        self.assertEqual([f["rule_id"] for f in fs], ["AVD-DS-0002", "AVD-DS-0026"])
        self.assertEqual([f["location"] for f in fs], ["Dockerfile:4", "Dockerfile"])
        self.assertEqual(fs[0]["severity"], "high")


class TestRunJson(unittest.TestCase):
    def test_unexpected_exit_code_raises(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(RuntimeError, "exit 3: boom"):
                scan.run_json([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"], root)

    def test_empty_stdout_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(scan.run_json([sys.executable, "-c", "pass"], root), {})


OSV_DATA = {"results": [{"source": {"path": "/r/requirements.txt"}, "packages": [{
    "package": {"name": "jinja2", "version": "2.0", "ecosystem": "PyPI"},
    "vulnerabilities": [{"id": "GHSA-x", "summary": "xss", "database_specific": {"severity": "HIGH"}}]}]}]}
TRIVY_CONFIG = {"Results": [{"Target": "Dockerfile", "Misconfigurations": [
    {"ID": "DS002", "Title": "Root user", "Message": "root", "Severity": "HIGH", "Status": "FAIL"}]}]}


def fake_run_json(cmd, cwd, ok_codes=(0, 1)):
    if cmd[0] == "semgrep":
        raise RuntimeError("exit 2: semgrep crashed")
    return OSV_DATA if cmd[0] == "osv-scanner" else TRIVY_CONFIG


class TestRunAll(unittest.TestCase):
    def test_one_scanner_failing_keeps_the_others(self):
        installed = {"semgrep", "osv-scanner", "trivy"}  # gitleaks missing
        with mock.patch.object(scan.shutil, "which", lambda name: name if name in installed else None), \
                mock.patch.object(scan, "run_json", fake_run_json):
            findings, status = scan.run_all("/r", scan_images=False)
        self.assertEqual(sorted(f["tool"] for f in findings), ["osv-scanner", "trivy"])
        self.assertEqual(status["semgrep"], "error: exit 2: semgrep crashed")
        self.assertTrue(status["gitleaks"].startswith("skipped: not installed"))
        self.assertEqual((status["osv-scanner"], status["trivy:config"]), ("ok", "ok"))


class TestMain(unittest.TestCase):
    def run_main(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = scan.main(list(args))
        return code, buf.getvalue()

    def test_writes_gitignore_findings_and_report(self):
        f = scan.finding(fingerprint="vulnfp1", severity="high", category="code", title="t", location="a.py:1",
                         description="d", fix="f", tool="semgrep", rule_id="r")
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(scan, "run_all", return_value=([f], {"semgrep": "ok", "gitleaks": "error: x"})):
            code, out = self.run_main(root)
            folder = Path(root).resolve() / ".security-scan"
            self.assertEqual(code, 0)
            self.assertEqual((folder / ".gitignore").read_text(), "*\n")
            data = json.loads((folder / "findings.json").read_text())
            self.assertEqual([x["fingerprint"] for x in data["findings"]], ["vulnfp1"])
            self.assertIn("### [HIGH] t", (folder / "report.md").read_text())
        self.assertIn("1 findings (0 critical, 1 high", out)
        self.assertIn("gitleaks: error: x", out)

    def test_check_returns_1_when_a_tool_is_missing(self):
        with mock.patch.object(scan.shutil, "which", lambda name: None if name == "trivy" else name):
            code, out = self.run_main(".", "--check")
        self.assertEqual(code, 1)
        self.assertIn("MISSING trivy", out)
        with mock.patch.object(scan.shutil, "which", lambda name: name):
            self.assertEqual(self.run_main(".", "--check")[0], 0)


if __name__ == "__main__":
    unittest.main()
