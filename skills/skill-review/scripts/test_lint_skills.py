#!/usr/bin/env python3
"""Unit tests for lint_skills.py: each rule, discovery across repo layouts, and the CLI."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from lint_skills import MAX_BODY_LINES, check_script_tests, check_shared_copies, lint, main

GOOD = ("---\nname: demo\ndescription: Does one job.\n---\n# Demo\n## Step 1: Run\n`make`\n"
        "## Error recovery\n| Failure | Fix |\n|---|---|\n| make fails | install make |\n")


def messages(text, folder="demo", severity=None):
    return [m for s, _, m in lint(folder, text) if severity in (None, s)]


def has(text, fragment, **kw):
    return any(fragment in m for m in messages(text, **kw))


class TestRules(unittest.TestCase):
    def test_good_skill_is_clean(self):
        self.assertEqual(lint("demo", GOOD), [])
        self.assertEqual(lint("demo", GOOD.replace("\n", "\r\n")), [], "CRLF must lint like LF")

    def test_frontmatter_problems_are_high(self):
        self.assertEqual(lint("demo", "# no meta"), [("high", "frontmatter", "missing YAML frontmatter")])
        self.assertTrue(has(GOOD, "does not match", folder="other", severity="high"))

    def test_description_length(self):
        self.assertTrue(has(GOOD.replace("Does one job.", "x" * 500), "description is 500", severity="low"))
        self.assertTrue(has(GOOD.replace("Does one job.", "x" * 1100), "max 1024", severity="high"))
        folded = GOOD.replace("description: Does one job.", "description: >\n  Does one\n  job well.")
        self.assertEqual(lint("demo", folded), [])
        literal_long = GOOD.replace("description: Does one job.", "description: |\n  " + "y" * 500)
        self.assertTrue(has(literal_long, "description is 500", severity="low"))

    def test_client_only_frontmatter_is_low(self):
        self.assertTrue(has(GOOD.replace("name: demo", "name: demo\nmodel: haiku"), "client-only", severity="low"))

    def test_load_time_command_syntax(self):
        self.assertTrue(has(GOOD + "Example: `` !`cmd` ``\n", "runs as a shell command", severity="medium"))
        self.assertTrue(has(GOOD + "!`git status`\n", "runs as a shell command"))
        self.assertFalse(has(GOOD + "Done!`x` is fine and so is `!important`.\n", "runs as a shell command"))

    def test_numbered_steps(self):
        self.assertTrue(has(GOOD.replace("## Step 1: Run", "## Run"), "numbered steps", severity="medium"))
        self.assertTrue(has(GOOD.replace("## Step 1: Run", "## Run\n1. only item"), "numbered steps"))
        self.assertFalse(has(GOOD.replace("## Step 1: Run", "## Run\n1. first\n2. second"), "numbered steps"))
        for fenced in ("```\n1. a\n```\n  2. b", "  ```\n1. a\n2. b\n  ```", "~~~\n1. a\n2. b\n~~~"):
            self.assertTrue(has(GOOD.replace("## Step 1: Run", "## Run\n" + fenced), "numbered steps"), fenced)

    def test_error_recovery(self):
        self.assertTrue(has(GOOD.split("| Failure")[0] + "Try again.\n", "no table"))
        self.assertTrue(has(GOOD.replace("## Error recovery", "## Error Handling"), "no error-recovery"))

    def test_machine_specific_paths(self):
        for path in ("/Users/someone/bin/x.sh", "/home/ana/x.sh", "C:\\Users\\ana\\x.ps1"):
            self.assertTrue(has(GOOD + f"Run `{path}`.\n", "absolute path", severity="medium"), path)
        for ok in ("~/.claude/skills/x", "./scripts/x.py", "<skill-dir>/scripts/x.py", "/usr/bin/env"):
            self.assertFalse(has(GOOD + f"Run `{ok}`.\n", "absolute path"), ok)

    def test_long_body(self):
        self.assertTrue(has(GOOD + "line\n" * MAX_BODY_LINES, "body is", severity="medium"))


class TestRepoChecks(unittest.TestCase):
    def test_shared_copies_and_script_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = [Path(tmp, s) for s in ("a", "b")]
            for d in dirs:
                (d / "scripts").mkdir(parents=True)
                (d / "scripts" / "shared.py").write_text("x = 1\n")
            self.assertEqual(check_shared_copies(dirs), [])
            (dirs[1] / "scripts" / "shared.py").write_text("x = 2\n")
            self.assertEqual(check_shared_copies(dirs), [("medium", "shared-copies", "shared.py differs between copies in: a, b")])
            self.assertEqual(len(check_script_tests(dirs)), 2)
            (dirs[0] / "scripts" / "test_shared.py").write_text("")
            self.assertEqual(check_script_tests(dirs), [("medium", "script-tests", "b: scripts/ has no test_*.py")])


class TestCli(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_finds_skills_in_any_layout_and_skips_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in (".claude/skills/demo", "skills/demo2", ".git/skills/hidden"):
                Path(tmp, rel).mkdir(parents=True)
            Path(tmp, ".claude/skills/demo/SKILL.md").write_text(GOOD)
            Path(tmp, "skills/demo2/SKILL.md").write_text(GOOD.replace("name: demo", "name: demo2"))
            Path(tmp, ".git/skills/hidden/SKILL.md").write_text("# no meta")
            code, out, _ = self.run_cli(tmp, "--format", "json")
            data = json.loads(out)
            self.assertEqual((code, data["skills"], data["findings"]), (0, ["demo", "demo2"], []))
            code, out, _ = self.run_cli(str(Path(tmp, ".claude/skills/demo")))  # one skill folder
            self.assertEqual(code, 0)
            self.assertIn("1/1 skills pass", out)

    def test_medium_fails_low_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "demo").mkdir()
            Path(tmp, "demo/SKILL.md").write_text(GOOD.replace("Does one job.", "x" * 500))
            self.assertEqual(self.run_cli(tmp)[0], 0)
            Path(tmp, "demo/SKILL.md").write_text(GOOD.replace("## Step 1: Run", "## Run"))
            code, out, _ = self.run_cli(tmp)
            self.assertEqual(code, 1)
            self.assertIn("medium [steps]: no numbered steps", out)

    def test_skip_drops_opted_out_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "demo").mkdir()
            Path(tmp, "demo/SKILL.md").write_text(GOOD.replace("name: demo", "name: demo\nmodel: haiku")
                                                   .replace("## Step 1: Run", "## Run"))
            code, out, _ = self.run_cli(tmp, "--format", "json")
            self.assertEqual(sorted(f["rule"] for f in json.loads(out)["findings"]), ["client-only", "steps"])
            code, out, _ = self.run_cli(tmp, "--format", "json", "--skip", "client-only,steps")
            self.assertEqual((code, json.loads(out)["findings"]), (0, []))
            code, _, err = self.run_cli(tmp, "--skip", "agent-agnostic")
            self.assertEqual(code, 2)
            self.assertIn("unknown rule(s) in --skip: agent-agnostic", err)

    def test_empty_or_missing_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_cli(tmp)[0], 2)
            self.assertEqual(self.run_cli(str(Path(tmp, "nope")))[0], 2)


if __name__ == "__main__":
    unittest.main()
