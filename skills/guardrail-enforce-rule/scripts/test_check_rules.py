#!/usr/bin/env python3
"""Unit tests for check_rules.py, install_checks.py and the shared todo_list.py: rules, globs, baseline and formats."""

import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import check_rules
import install_checks
import todo_list
from todo_list import ScanError

RULE = {"id": "no-foo", "pattern": r"\bfoo\(", "message": "use bar", "bad": ["foo()"], "good": ["bar()"]}


class RepoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def rules(self, *rules):
        self.write(".agent-checks/rules.json", json.dumps(rules))

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_rules.main([str(self.root), *args])
        return code, out.getvalue()

    def items(self, *args):
        return json.loads(self.run_main(*args)[1])["items"]


class RulesTest(RepoTest):
    def test_overlapping_globs_report_a_line_once(self):
        self.rules({**RULE, "globs": ["src/**/*.ts", "src/*.ts"], "exclude": ["src/old/**"]})
        for name in ("src/a.ts", "src/x/b.ts", "src/old/c.ts", "d.ts"):
            self.write(name, "foo()\n")
        self.assertEqual([i["file"] for i in self.items()], ["src/a.ts", "src/x/b.ts"])

    def test_exit_codes(self):
        self.rules(RULE)
        self.write("a.ts", "bar()\n")
        self.assertEqual(self.run_main("--fail-on-findings")[0], 0)
        self.write("a.ts", "foo()\n")
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main("--fail-on-findings")[0], 1)

    def test_a_check_that_cannot_find_anything_says_so(self):
        self.rules({**RULE, "globs": ["nope/**"]})
        self.assertIn("no-foo (its globs match no files)", self.run_main("--format", "text")[1])
        self.rules()
        self.assertIn("no rules yet", self.run_main("--format", "text")[1])

    def test_bad_rules_are_listed_one_per_line(self):
        self.rules({**RULE, "bad": ["bar()"]}, {**RULE, "id": "b", "good": ["foo()"]}, {**RULE, "id": "c", "glob": ["x"]},
                   {**RULE, "id": "d", "pattern": "("}, {"id": "e"}, RULE, RULE, {**RULE, "id": "g", "globs": "*.ts"},
                   {**RULE, "id": "h", "bad": ["foo(\n)"]})
        with self.assertRaises(ScanError) as e:
            self.run_main()
        for text in ("no-foo: pattern does not catch its bad example", "b: pattern catches its good example",
                     "c: unknown key(s) glob", "d: invalid pattern", "e: missing or empty 'pattern'",
                     "no-foo: duplicate id", "g: 'globs' must be", "h: bad and good examples must be single lines"):
            self.assertIn(text, str(e.exception))

    def test_missing_or_broken_rules_file(self):
        with self.assertRaisesRegex(ScanError, "not found"):
            self.run_main()
        self.write(".agent-checks/rules.json", "[")
        with self.assertRaisesRegex(ScanError, "not valid JSON"):
            self.run_main()

    def test_starter_rules_are_valid(self):
        path = Path(__file__).resolve().parent.parent / "references/rules.starter.json"
        self.assertTrue(check_rules.load_rules(path))


class BaselineTest(RepoTest):
    def setUp(self):
        super().setUp()
        self.rules(RULE)

    def test_survives_moved_lines_and_catches_new_copies(self):
        self.write("a.ts", "foo()\n")
        self.run_main("--write-baseline")
        self.write("a.ts", "\n\n  foo()\n")
        self.assertEqual(self.items(), [])
        self.write("a.ts", "foo()\nfoo()\n")
        self.assertEqual([i["line"] for i in self.items()], [2])
        self.write("a.ts", "foo(1)\n")  # editing a legacy line means fixing it
        self.assertEqual(len(self.items()), 1)

    def test_prune_only_shrinks(self):
        self.write("a.ts", "foo()\nfoo()\nfoo(2)\n")
        self.run_main("--write-baseline")
        self.write("a.ts", "foo()\nfoo(3)\n")
        self.assertEqual(json.loads(self.run_main()[1])["stale_baseline"], 2)
        self.run_main("--prune-baseline")
        self.assertEqual([i["excerpt"] for i in self.items()], ["foo(3)"])
        self.write("a.ts", "foo()\nfoo()\n")  # the fixed copy can't come back
        self.assertEqual(len(self.items()), 1)

    def test_accept_needs_a_reason_and_survives_rewrites(self):
        self.write("a.ts", "foo()\n")
        fp = self.items()[0]["fingerprint"]
        with self.assertRaisesRegex(ScanError, "--reason"):
            self.run_main("--accept", fp)
        with self.assertRaisesRegex(ScanError, "no current item"):
            self.run_main("--accept", "guardfpx", "--reason", "x")
        self.run_main("--accept", fp, "--reason", "vendor API")
        self.write("b.ts", "foo()\nfoo(1)\n")
        two = [i["fingerprint"] for i in self.items()]
        self.run_main("--accept", two[0], "--accept", two[1], "--reason", "vendor API")
        self.assertEqual(self.items(), [])
        (self.root / "b.ts").unlink()
        self.run_main("--prune-baseline")
        self.run_main("--write-baseline")
        entry = json.loads((self.root / todo_list.BASELINE).read_text(encoding="utf-8"))["entries"][0]
        self.assertEqual((entry["status"], entry["reason"]), ("won_t_fix", "vendor API"))
        self.assertEqual(self.items(), [])

    def test_other_scanners_entries_are_kept(self):
        other = {"fingerprint": "x", "generated_by": "scan_comments.py", "file": "z", "rule": "r", "excerpt": "",
                 "count": 1, "status": "pending"}
        todo_list.write_baseline(self.root / todo_list.BASELINE, [other])
        self.write("a.ts", "foo()\n")
        self.run_main("--write-baseline")
        self.run_main("--prune-baseline")
        entries = todo_list.load_baseline(self.root / todo_list.BASELINE)
        self.assertEqual([e["generated_by"] for e in entries], ["check_rules.py", "scan_comments.py"])

    def test_baseline_for_one_rule_leaves_the_others_alone(self):
        self.rules(RULE, {**RULE, "id": "no-baz", "pattern": "baz", "bad": ["baz"]})
        self.write("a.ts", "foo()\nbaz\n")
        self.run_main("--rule", "no-foo", "--write-baseline")
        self.assertEqual([i["rule"] for i in self.items()], ["no-baz"])
        self.run_main("--rule", "no-baz", "--write-baseline")
        self.assertEqual(self.items(), [])
        self.write("a.ts", "")
        self.run_main("--rule", "no-foo", "--prune-baseline")
        self.assertEqual([e["rule"] for e in todo_list.load_baseline(self.root / todo_list.BASELINE)], ["no-baz"])
        with self.assertRaisesRegex(ScanError, "no rule 'nope'"):
            self.run_main("--rule", "nope")

    def test_baseline_that_is_a_folder(self):
        with self.assertRaisesRegex(ScanError, "must be a file"):
            self.run_main("--baseline", ".agent-checks", "--write-baseline")

    def test_broken_baseline(self):
        for text in ("{", "[]", '{"entries": [{"fingerprint": "x"}]}'):
            self.write(todo_list.BASELINE, text)
            with self.assertRaisesRegex(ScanError, "not a valid baseline"):
                self.run_main()

    def test_copy_on_a_changed_line_is_the_one_reported(self):
        items = [todo_list.make_item("t", "a", n, "c", "r", "foo()", "", "low") for n in (1, 5)]
        entries = [todo_list.baseline_entry("t", items[0], 1)]
        left, hidden = todo_list.apply_baseline(items, entries, "t", {"a": {1}})
        self.assertEqual(([i["line"] for i in left], hidden), ([1], 1))


class SharedTest(RepoTest):
    def test_globs(self):
        for glob, path, want in [("**/*.ts", "a.ts", True), ("**/*.ts", "x/y/a.ts", True), ("src/*.ts", "src/x/a.ts", False),
                                 ("src/**", "src/x/a.ts", True), ("*.{ts,tsx}", "a.tsx", True), ("a.ts", "aXts", False),
                                 ("**/a/**/b.ts", "a/b.ts", True)]:
            self.assertEqual(todo_list.matcher([glob])(path), want, (glob, path))
        with self.assertRaisesRegex(ScanError, "unclosed"):
            todo_list.matcher(["*.{ts"])

    def test_diff_parser_is_not_fooled_by_content(self):
        diff = ("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1,2 @@\n--- a/y\n+++ b/y\n+@@ -1 +9 @@\n"
                "\\ No newline at end of file\n@@ -9,0 +12 @@\n+z\n--- a/gone\n+++ /dev/null\n@@ -1 +0,0 @@\n-q\n")
        self.assertEqual(todo_list.parse_diff(diff), {"x": {1, 2, 12}})

    def test_git_ignored_files_are_not_read(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write(".gitignore", "out/\n")
        self.write("out/a.ts", "")
        self.write("b c.ts", "")
        self.write("src/build/c.ts", "")  # real code, unlike an untracked build folder
        self.write("vendor/d.ts", "")
        self.assertEqual(todo_list.list_files(self.root), [".gitignore", "b c.ts", "src/build/c.ts"])

    def test_save_refuses_another_format(self):
        self.rules(RULE)
        with self.assertRaisesRegex(ScanError, "always writes JSON"):
            self.run_main("--save", "--format", "md")

    def test_warns_below_the_repository_root(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write("pkg/a.ts", "")

        def warning(folder):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                todo_list.root_of(argparse.Namespace(root=str(folder)))
            return err.getvalue()

        self.assertEqual(warning(self.root), "")
        self.assertIn("pkg/ is not the repository root", warning(self.root / "pkg"))
        self.write("pkg/.agent-checks/rules.json", "[]")
        self.assertEqual(warning(self.root / "pkg"), "")

    def test_formats(self):
        self.rules(RULE)
        self.write("a.ts", "foo() // `x`\nfoo() // `x`\n")
        self.assertIn("CHK-001 medium a.ts:1 [no-foo] foo()", self.run_main("--format", "text")[1])
        self.assertIn("- [ ] **CHK-002** medium `a.ts:2`", self.run_main("--format", "md")[1])
        (finding,) = json.loads(self.run_main("--format", "findings")[1])["findings"]
        self.assertEqual((finding["location"], finding["other_locations"]), ("a.ts:1", ["a.ts:2"]))
        for key in ("fingerprint", "severity", "title", "location", "description", "fix", "tool", "rule_id"):
            self.assertTrue(finding[key], key)


class InstallTest(RepoTest):
    def test_installed_copy_runs_on_its_own_and_keeps_rules(self):
        def install():
            with contextlib.redirect_stdout(io.StringIO()):
                install_checks.main([str(self.root)])
        install()
        self.rules(RULE)
        install()
        self.write("a.ts", "foo('\u00e9')\n")
        p = subprocess.run([sys.executable, ".agent-checks/check_rules.py", "--format", "text", "--fail-on-findings"],
                           cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("a.ts:1 [no-foo] foo('\u00e9')", p.stdout)
        self.assertFalse((self.root / ".agent-checks/__pycache__").exists())
        self.write(".agent-checks/rules.json", "{}")
        p = subprocess.run([sys.executable, ".agent-checks/check_rules.py"], cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual((p.returncode, p.stderr.startswith("error: ")), (2, True))


if __name__ == "__main__":
    unittest.main()
