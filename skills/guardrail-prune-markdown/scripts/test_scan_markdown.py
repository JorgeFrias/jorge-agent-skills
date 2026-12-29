#!/usr/bin/env python3
"""Unit tests for scan_markdown.py: what is read as a rule, missing references, repeated rules and the line budget."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import scan_markdown


class ScanMarkdownTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def scan(self, files, max_lines=150, globs=None):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        items, self.count, self.skipped = scan_markdown.scan(self.root, globs, max_lines)
        return [(i["file"], i["line"], i["category"]) for i in items]

    def lines(self, text, category="enforceable-candidate"):
        return [line for _, line, c in self.scan({"AGENTS.md": text}) if c == category]

    def test_fences_frontmatter_and_headings_are_not_rules(self):
        self.assertEqual(self.lines("---\n- never: x\n---\n# Never\n```\n- never a\n```\n- never b\n"), [8])
        self.assertEqual(self.lines("````md\n```\n- never a\n```\n- never b\n````\n~~~\n```\n- never c\n~~~\n- never d"), [11])
        self.assertEqual(self.lines("- step:\n  ```sh\n  # never a\n  ```\n- never b"), [5])

    def test_wrapped_bullets_and_paragraphs(self):
        self.assertEqual(self.lines("- call the API through the client and\n  never directly\n- ok\n\nYou must\nlint.\n"), [1, 5])
        self.assertEqual(self.lines("1. Don\u2019t mock the clock\n* It is mustard\n"), [1])

    def test_missing_paths(self):
        (self.root / "src").mkdir()
        (self.root / "src/a.py").write_text("")
        text = ("`src/a.py` `src/a.py:12` `src/gone` `docs/gone.md` `origin/main` `application/json` `src/*.py` "
                "[ok](src/a.py#top) [web](https://x.y/z.md) [gone](gone.md) `[no](code.md)` @gone2.md @org/pkg")
        self.scan({"AGENTS.md": text})
        items = scan_markdown.scan(self.root, None, 150)[0]
        self.assertEqual(sorted(i["excerpt"].split(" not found")[0] for i in items),
                         ["docs/gone.md", "gone.md", "gone2.md", "src/gone"])

    def test_paths_resolve_from_the_files_own_folder(self):
        self.assertEqual(self.scan({"pkg/AGENTS.md": "see `lib/x.py` and `../pkg/lib/x.py`\n", "pkg/lib/x.py": ""}), [])

    def test_repeated_rules_across_files(self):
        result = self.scan({"AGENTS.md": "- Use the shared http client for every outgoing request\n",
                            "CLAUDE.md": "- Use the shared http client for all outgoing requests, every request\n- Run the linter\n"})
        self.assertEqual(result, [("CLAUDE.md", 1, "duplicate")])

    def test_line_budget(self):
        self.assertEqual(self.scan({"CLAUDE.md": "a\n" * 5}, max_lines=5), [])
        self.assertEqual(self.scan({"CLAUDE.md": "a\n" * 6}, max_lines=5), [("CLAUDE.md", 1, "bloat")])

    def test_which_files_are_read(self):
        rule = "- never x\n"
        names = {".cursor/rules/a.mdc", ".cursor/rules/sub/b.md", ".github/copilot-instructions.md", "pkg/CLAUDE.md"}
        result = self.scan({**dict.fromkeys(names, rule), "README.md": rule})
        self.assertEqual({f for f, _, _ in result}, names)
        self.assertEqual({f for f, _, _ in self.scan({}, globs=["README.md"])}, {"README.md"})

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scan_markdown.main([str(self.root), *args])
        return out.getvalue()

    def test_no_rule_files_is_said_out_loud(self):
        self.scan({"README.md": "x"})
        self.assertIn("skipped: all checks (no agent rule files found)", self.run_main("--save"))

    def test_rule_kept_in_an_extra_file_survives_a_default_prune(self):
        self.scan({"docs/style.md": "- never x\n", "AGENTS.md": "- never y\n"})
        extra = ("--glob", "docs/*.md")
        fingerprint = json.loads(self.run_main(*extra))["items"][0]["fingerprint"]
        self.run_main(*extra, "--accept", fingerprint, "--reason", "judgment")
        self.run_main("--prune-baseline")
        self.assertEqual(json.loads(self.run_main(*extra))["total"], 0)


if __name__ == "__main__":
    unittest.main()
