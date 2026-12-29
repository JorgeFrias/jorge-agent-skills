#!/usr/bin/env python3
"""Unit tests for scan.py: parsers, fingerprints, image discovery, merging, run_all and main (no scanners needed)."""

import io
import json
import ntpath
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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

    def test_error_reported_only_in_the_json_is_shown(self):
        code = "import sys; print('{\"errors\": [{\"message\": \"HTTP 404\"}]}'); sys.exit(7)"
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(RuntimeError, "exit 7: HTTP 404"):
                scan.run_json([sys.executable, "-c", code], root)

    def test_empty_stdout_returns_empty_dict(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(scan.run_json([sys.executable, "-c", "pass"], root), {})


OSV_DATA = {"results": [{"source": {"path": "/r/requirements.txt"}, "packages": [{
    "package": {"name": "jinja2", "version": "2.0", "ecosystem": "PyPI"},
    "vulnerabilities": [{"id": "GHSA-x", "summary": "xss", "database_specific": {"severity": "HIGH"}}]}]}]}
TRIVY_CONFIG = {"Results": [{"Target": "Dockerfile", "Misconfigurations": [
    {"ID": "DS002", "Title": "Root user", "Message": "root", "Severity": "HIGH", "Status": "FAIL"}]}]}


def fake_run_json(cmd, cwd, ok_codes=(0, 1), on_stderr=None):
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


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


def fake_gitleaks(root, *args):
    """Reports each line starting with SECRET in the files, or in every commit for `git`, redacted like the real one."""
    def leak(path, n, commit=""):
        return {"RuleID": "r", "File": path, "StartLine": n, "EndLine": n, "Match": "REDACTED", "Commit": commit}
    leaks = []
    if args[0] == "dir":
        for p in sorted(Path(root).rglob("*.env")):
            leaks += [leak(p.relative_to(root).as_posix(), n)
                      for n, line in enumerate(p.read_text().splitlines(), 1) if line.startswith("SECRET")]
    else:
        for commit in git(root, "rev-list", "HEAD").split():
            for path in git(root, "diff-tree", "--root", "--no-commit-id", "--name-only", "--diff-filter=AM", "-r", commit).split():
                leaks += [leak(path, n, commit) for n, line in
                          enumerate(git(root, "show", f"{commit}:{path}").splitlines(), 1) if line.startswith("SECRET")]
    return scan.parse_gitleaks(leaks, root)


@unittest.skipUnless(shutil.which("git"), "needs git")
class TestGitRepository(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = str(Path(tmp.name).resolve())
        git(self.root, "init", "-q", "-b", "main")
        self.commit("old", {"kept.env": "SECRET 1\n", "deleted.env": "SECRET 2\n", ".gitignore": "local.env\nnode_modules\n"})
        git(self.root, "rm", "-q", "deleted.env")
        self.commit("remove", {})
        for patch in (mock.patch.object(scan, "run_gitleaks", fake_gitleaks),
                      mock.patch.object(scan, "run_json", lambda *a, **k: {}),
                      mock.patch.object(scan.shutil, "which", lambda name: name)):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, files):
        for name, text in files.items():
            Path(self.root, name).parent.mkdir(parents=True, exist_ok=True)
            Path(self.root, name).write_text(text)

    def commit(self, message, files):
        self.write(files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)

    def test_history_finds_deleted_secrets_and_merges_with_the_file(self):
        findings, status = scan.run_all(self.root, scan_images=False)
        by_file = {scan.file_of(f).split(":")[0]: f for f in findings}
        self.assertEqual(sorted(by_file), ["deleted.env", "kept.env"])
        self.assertIn("(commit ", by_file["deleted.env"]["location"])
        self.assertEqual(by_file["kept.env"]["location"], "kept.env:1")
        self.assertEqual(len(by_file["kept.env"]["other_locations"]), 1)  # the same secret in history
        self.assertEqual(status["gitleaks:history"], "ok")

    def test_base_separates_branch_existing_and_ignored(self):
        git(self.root, "switch", "-q", "-c", "feature")
        self.commit("new", {"new.env": "SECRET 3\n"})
        self.commit("gone again", {"brief.env": "SECRET 4\n"})
        git(self.root, "rm", "-q", "brief.env")
        self.commit("remove", {})
        self.write({"local.env": "SECRET 5\n"})
        findings, status = scan.run_all(self.root, scan_images=False, base="main")
        origins = {scan.file_of(f).split(":")[0]: f["origin"] for f in findings}
        self.assertEqual(origins, {"kept.env": "existing", "deleted.env": "existing", "new.env": "branch",
                                   "brief.env": "branch", "local.env": "ignored-file"})
        self.assertEqual(len(git(self.root, "worktree", "list").splitlines()), 1)  # the base checkout is cleaned up

    def test_partial_base_scan_is_reported(self):
        def osv_partial_on_base(cmd, cwd, ok_codes=(0, 1), on_stderr=None):
            if on_stderr and cwd != self.root:
                on_stderr("failed resolution for requirements.txt")
            return {}
        with mock.patch.object(scan, "run_json", osv_partial_on_base):
            status = scan.run_all(self.root, scan_images=False, base="main")[1]
        self.assertEqual(status["osv-scanner"], "ok")
        self.assertTrue(status["osv-scanner (base)"].startswith("partial: "))

    def test_failed_base_scan_is_unknown_not_added_by_the_branch(self):
        real = scan.run_gitleaks

        def broken_on_base(root, *args):
            if root != self.root:
                raise RuntimeError("boom")
            return real(root, *args)
        self.write({"new.env": "SECRET 3\n"})
        with mock.patch.object(scan, "run_gitleaks", broken_on_base):
            findings, status = scan.run_all(self.root, scan_images=False, base="main")
        self.assertEqual({f["origin"] for f in findings if f["location"] == "new.env:1"}, {"unknown"})
        self.assertEqual(status["gitleaks (base)"], "error: boom")

    def test_dependency_folders_and_nested_worktrees_are_left_out_but_tracked_files_are_not(self):
        self.commit("tracked build", {"build/deploy.env": "SECRET 6\n"})
        self.write({"node_modules/x/a.env": "SECRET 7\n"})
        git(self.root, "worktree", "add", "-q", "--detach", "wt")
        findings, status = scan.run_all(self.root, scan_images=False)
        self.assertEqual(sorted({scan.file_of(f).split(":")[0] for f in findings}),
                         ["build/deploy.env", "deleted.env", "kept.env"])
        self.assertTrue(status["skipped folders"].startswith("3 results"))  # node_modules, wt/kept, wt/build

    def test_unknown_base_stops_with_one_line(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(scan.main([self.root, "--base", "nope"]), 1)
        self.assertIn("--base nope: no common commit", err.getvalue())


class TestGitleaksRun(unittest.TestCase):
    def test_two_redacted_secrets_in_one_file_stay_apart(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "a.env").write_text("A=one\nB=two\n")
            a, b = scan.parse_gitleaks([{"RuleID": "r", "File": "a.env", "StartLine": n, "EndLine": n, "Match": "REDACTED"}
                                        for n in (1, 2)], root)
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])

    def test_git_failure_with_exit_0_is_an_error(self):
        proc = mock.Mock(returncode=0, stderr="3:09PM ERR [git] fatal: bad object")
        with mock.patch.object(scan.subprocess, "run", return_value=proc):
            with self.assertRaisesRegex(RuntimeError, "bad object"):
                scan.run_gitleaks("/r", "git", ".")


class TestSemgrepPartial(unittest.TestCase):
    def test_files_semgrep_could_not_analyze_are_named(self):
        data = {"results": [], "errors": [{"path": "big.js", "message": "Timeout"}]}
        with mock.patch.object(scan.shutil, "which", lambda name: name if name == "semgrep" else None), \
                mock.patch.object(scan, "run_json", return_value=data):
            self.assertEqual(scan.scan_files("/r")[1]["semgrep"], "partial: 1 files not fully analyzed: big.js")


class TestOsvPartial(unittest.TestCase):
    def test_failed_lookup_of_indirect_dependencies_is_partial(self):
        proc = mock.Mock(returncode=1, stdout="{}", stderr="Scanning dir .\nfailed resolution for requirements.txt: 403\n")
        with mock.patch.object(scan.shutil, "which", lambda name: name if name == "osv-scanner" else None), \
                mock.patch.object(scan.subprocess, "run", return_value=proc):
            status = scan.scan_files("/r")[1]["osv-scanner"]
        self.assertTrue(status.startswith("partial: "), status)
        self.assertIn("failed resolution for requirements.txt", status)


class TestReview(unittest.TestCase):
    def setUp(self):
        self.review = {"answers": {q: "ok: checked app.py" for q in scan.REVIEW_QUESTIONS},
                       "findings": [{"question": "data-ownership", "file": "app.py", "line": 7, "symbol": "get_invoice",
                                     "severity": "high", "title": "Any user can read any invoice",
                                     "description": "d", "fix": "Filter by owner"}]}

    def add(self, *reviews):
        """findings.json after adding each review in turn, with the last exit code and stderr."""
        scanned = scan.finding(fingerprint="vulnfp1", severity="low", category="code", location="b.py:1")
        scanned["triage"] = "false_positive"
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, ".security-scan")
            out.mkdir()
            (out / "findings.json").write_text(json.dumps({"findings": [scanned]}))
            for review in reviews:
                (out / "review.json").write_text(review if isinstance(review, str) else json.dumps(review))
                with redirect_stdout(io.StringIO()), redirect_stderr(err):
                    code = scan.main([root, "--add-review"])
            return json.loads((out / "findings.json").read_text()), code, err.getvalue()

    def test_adds_once_and_keeps_scanner_triage(self):
        moved = json.loads(json.dumps(self.review))
        moved["findings"][0]["line"] = 70
        data, code, _ = self.add(self.review, moved)
        self.assertEqual(code, 0)
        self.assertEqual([(f["category"], f["triage"], f["location"]) for f in data["findings"]],
                         [("manual", "confirmed", "app.py:70"), ("code", "false_positive", "b.py:1")])
        self.assertEqual(data["findings"][0]["fingerprint"], scan.parse_review(self.review)[0]["fingerprint"])
        self.assertEqual(set(data["manual_review"]), set(scan.REVIEW_QUESTIONS))

    def test_incomplete_review_is_reported_and_changes_nothing(self):
        del self.review["answers"]["rate-limits"]
        self.review["findings"] += [dict(self.review["findings"][0]), {"question": "nope", "severity": "urgent", "origin": "main"}, "x"]
        data, code, err = self.add(self.review)
        self.assertEqual((code, len(data["findings"])), (1, 1))
        for text in ("rate-limits has no answer", "finding 1: same question, file and symbol",
                     "finding 2: missing file, symbol, title, description, fix", "finding 2: question 'nope'",
                     "finding 2: severity 'urgent'", "finding 2: origin 'main'", "finding 3: not an object"):
            self.assertIn(text, err)
        self.assertIn("cannot read", self.add("{not json")[2])

    def test_findings_damaged_in_triage_are_reported_not_crashed(self):
        self.assertEqual(scan.triage_problems({}), ['top level must be {"findings": [...]}'])
        ok = scan.finding(fingerprint="vulnfp1", severity="low", category="code", location="b.py:1")
        self.assertEqual(scan.triage_problems({"findings": [ok]}), [])
        with tempfile.TemporaryDirectory() as root:
            Path(root, "review.json").write_text(json.dumps(self.review))
            Path(root, "findings.json").write_text(json.dumps({"findings": [{"severity": "High"}, "x"]}))
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(scan.main([root, "--out", root, "--add-review"]), 1)
        for text in ("findings.json is damaged", "finding 0: missing fingerprint, category, location, other_locations",
                     "finding 0: severity 'High'", "finding 1: not an object"):
            self.assertIn(text, err.getvalue())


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
