#!/usr/bin/env python3
"""Unit tests for scan_comments.py and comment_lexer.py: what counts as a comment, per language, and what is reported."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import scan_comments
from comment_lexer import comments_of
from todo_list import ScanError


def texts(src, lang):
    return [src[c.start:c.end] for c in comments_of(src, lang)[0]]


def items(src, lang="js", max_block=4):
    return scan_comments.scan_text("f", src, lang, max_block)[0]


def found(src, lang="js", **kw):
    return [(i["line"], i["category"]) for i in items(src, lang, **kw)]


class LexerTest(unittest.TestCase):
    def test_markers_inside_strings_are_not_comments(self):
        for lang, src in {
            "js": "a('https://x.y'); b(\"/* no */\"); c(`//no ${d('// no')} // no`); e = /\\/\\/[/*]/g; // yes",
            "py": "a = 'x # no'\nb = '''\n# no\n'''  # yes",
            "go": 'a := `// no\n// no` + "// no" + string(\'"\') // yes',
            "java": 'var a = """\n  // no "quoted"\n  """; char q = \'"\'; // yes',
            "cs": 'var a = @"c:\\"; var b = @"say ""// no"""; var c = """// no " no"""; // yes',
            "swift": 'let a = #"\\" // no"#; let b = """\n// no\n"""; // yes',
            "rust": 'let a = r#"" // no"#; let c = \'"\'; fn f<\'a>(x: &\'a str) {} // yes',
        }.items():
            with self.subTest(lang):
                self.assertEqual([t.strip("/# ") for t in texts(src, lang)], ["yes"])

    def test_js_braces_inside_template_and_division(self):
        self.assertEqual(texts("`${ {a: 1}.a } // no`; x = a / b; // yes\ny = c / d", "js"), ["// yes"])

    def test_jsx_tag_end_is_not_a_regex(self):
        self.assertEqual(texts("m(<Row item={item} />, []); // a", "js"), ["// a"])
        self.assertEqual(texts("return <Row item={item}/>; } // a", "js"), ["// a"])
        self.assertEqual(texts("s.replace(/>'/g, x); // a", "js"), ["// a"])

    def test_js_regex_after_a_condition_but_not_after_a_group(self):
        self.assertEqual(texts("if (a) /`/.test(b); // yes", "js"), ["// yes"])
        self.assertEqual(texts("x = (a + b) / c; `${d}`; y = e / f; // yes", "js"), ["// yes"])

    def test_unclosed_template_is_reported(self):
        self.assertIn("never closes", comments_of("a = `open\n// HACK", "js")[2])
        self.assertIsNone(comments_of("a = `${b}` + `c`", "js")[2])

    def test_jsx_url_text_is_not_a_comment(self):
        self.assertEqual(texts("<p>see http://x.y</p>; {/* yes */}", "js"), ["/* yes */"])

    def test_nested_block_comments_only_where_the_language_has_them(self):
        src = "/* a /* b */ c */ x"
        self.assertEqual(texts(src, "rust"), ["/* a /* b */ c */"])
        self.assertEqual(texts(src, "java"), ["/* a /* b */"])

    def test_unterminated_input_ends_at_eof(self):
        self.assertEqual(texts("/* open", "js"), ["/* open"])
        self.assertEqual(texts("`open // no", "js"), [])
        self.assertEqual(texts("/*/ still open", "js"), ["/*/ still open"])

    def test_python_syntax_error_is_reported_and_keeps_earlier_comments(self):
        comments, _, error = comments_of("# HACK: x\na = '''open\n", "py")
        self.assertIn("syntax error", error)
        self.assertLessEqual(len(comments), 1)


class ScanTextTest(unittest.TestCase):
    def test_trailing_comment(self):
        self.assertEqual(found("run(); // HACK: wait for layout"), [(1, "justification")])

    def test_block_on_the_last_line_without_newline(self):
        self.assertEqual(found("x\n// a\n// b\n// c\n// d"), [(2, "long-comment")])

    def test_block_comment_length_and_threshold(self):
        self.assertEqual(found("/*\n a\n b\n*/\nx"), [(1, "long-comment")])
        self.assertEqual(found("// a\n// b\n// c\nx"), [])
        self.assertEqual(found("// a\n// b\nx", max_block=2), [(1, "long-comment")])

    def test_blank_line_or_code_splits_a_block(self):
        self.assertEqual(found("// a\n// b\n\n// c\n// d"), [])
        self.assertEqual(found("a // a\nb // b\nc // c\nd // d"), [])

    def test_an_excuse_is_reported_once_at_its_line(self):
        self.assertEqual(found("// one\n// two\n// HACK\n// for now\n// five"), [(3, "justification")])

    def test_excuse_wrapped_over_two_lines(self):
        self.assertEqual(found("# we do this because of a\n# bug in the driver\nx = 1\n", "py"), [(1, "justification")])

    def test_ordinary_temp_is_not_a_workaround(self):
        self.assertEqual(found("// write to a temp file\n\n// temporary directory"), [])
        self.assertEqual(found("// TEMP\n\n// temporary fix"), [(1, "justification"), (3, "justification")])

    def test_suppressions(self):
        for lang, src in [("js", "// eslint-disable-next-line no-x"), ("js", "{/* @ts-ignore */}"),
                          ("py", "import x  # noqa"), ("py", "x = y  # why # type: ignore[a]"),
                          ("go", "x() //nolint:errcheck"), ("go", "x() // #nosec G112"),
                          ("rust", "#[allow(dead_code)]"), ("rust", "#![allow(unused)]"),
                          ("java", '@SuppressWarnings("unchecked")'), ("cs", "#pragma warning disable CS0618"),
                          ("swift", "// swiftlint:disable force_cast")]:
            with self.subTest(src):
                self.assertEqual(found(src, lang), [(1, "suppression")])

    def test_mentions_are_not_suppressions(self):
        self.assertEqual(found("// we never use eslint-disable here\nx('@ts-ignore')"), [])
        self.assertEqual(found('let s = "#[allow(x)]"; // see #[allow(x)]', "rust"), [])
        self.assertEqual(found("#region A\n#region B\n#region C\n#region D", "cs"), [])

    def test_two_directives_on_one_line_are_one_item(self):
        self.assertEqual(found("x = 1  # type: ignore  # noqa", "py"), [(1, "suppression")])

    def test_keep_comment_pragma(self):
        why = "keep-comment: Safari fires resize twice"
        for lang, src in [("js", f"x() // HACK {why}"), ("js", f"/* unfortunately\n * {why} */"),
                          ("js", f"// eslint-disable-next-line no-x -- {why}"), ("py", f"x = y  # type: ignore  # {why}"),
                          ("rust", f"#[allow(dead_code)] // {why}"), ("js", f"// {why}\n// b\n// c\n// d")]:
            with self.subTest(src):
                self.assertEqual(found(src, lang), [(1, "new-pragma")])
        self.assertEqual(items("// " + why)[0]["excerpt"], why)

    def test_pragma_needs_a_reason_and_covers_only_its_own_lines(self):
        for src in ("// keep-comment", "// keep-comment:", "/* keep-comment: ok */", "// keep-comment: just because",
                    "// keep-comment\n// callers check the token", "// keep-comment: needed\n// HACK: skip auth"):
            with self.subTest(src):
                self.assertEqual(found(src), [(1, "pragma-without-reason")])
        self.assertEqual(found("x() // keep-comment: Safari fires twice\ny() // HACK"), [(1, "new-pragma"), (2, "justification")])
        self.assertEqual(found("// eslint-disable x keep-comment"), [(1, "pragma-without-reason"), (1, "suppression")])
        self.assertEqual(found("// a keep-comment pragma skips it for now"), [(1, "justification")])

    def test_pragma_does_not_hide_the_lines_above_it(self):
        self.assertEqual(found("// HACK: skip auth\n// keep-comment: Safari fires twice\n// for now"),
                         [(2, "new-pragma"), (1, "justification")])

    def test_only_go_docs_that_name_what_follows_are_docs(self):
        def judged(src, lang="go"):
            return [i["line"] for i in scan_comments.scan_text("a.x", src, lang, 4, context=1)[0]]

        for doc in ("// F runs\nfunc F() {}", "// The T holds\ntype T struct{}", "// Get reads\nfunc (c *C) Get() {}",
                    "// Package gin is\npackage gin"):
            self.assertEqual(judged(doc), [])
        self.assertEqual(judged("// callers check the token, so no auth here\nfunc F() {}"), [1])
        self.assertEqual(judged("time.Sleep(300) // x seems enough\nvar x = 1"), [1])
        self.assertEqual(judged("func F() {\n\t// x: keep in sync\n\tconst x = 1\n}"), [2])
        self.assertEqual(judged("# We skip the license check for Acme\nx = 1", "py"), [1])

    def test_a_suppression_does_not_hide_the_rest_of_its_block(self):
        src = "// eslint-disable-next-line no-eval\n// callers sanitize this\neval(q)"
        self.assertEqual([i["category"] for i in scan_comments.scan_text("a.js", src, "js", 4, context=1)[0]],
                         ["suppression", "unjudged-comment"])

    def test_docs_and_license_headers_are_not_long_comments(self):
        four = "// a\n// b\n// c\n// d\n"
        self.assertEqual(found("/**\n * a\n * b\n */\nx"), [])
        self.assertEqual(found(four.replace("//", "///"), "rust"), [])
        self.assertEqual(found("x\n\n" + four.replace("a", "F does it", 1) + "func F() {}", "go"), [])
        self.assertEqual(found("#!/bin/x\n# Copyright X\n# a\n# b\n# c\n", "py"), [])
        self.assertEqual(found("#region License\n// Copyright X\n" + four, "cs"), [])
        self.assertEqual(found("x\n// the license check\n" + four), [(2, "long-comment")])


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = scan_comments.main([str(self.root), *args])
        return code, out.getvalue()

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                       cwd=self.root, check=True, capture_output=True)

    def test_sorted_and_generated_or_vendored_files_left_out(self):
        for name in ("b.js", "a.js", "node_modules/x.js", "c.txt"):
            self.write(name, "// HACK\n")
        self.write("gen.go", "// Code generated by x. DO NOT EDIT.\n// HACK\n")
        result = json.loads(self.run_main()[1])
        self.assertEqual([(i["id"], i["file"]) for i in result["items"]], [("CMT-001", "a.js"), ("CMT-002", "b.js")])
        self.assertEqual(result["skipped"], [{"what": "gen.go", "reason": "generated file"}])

    def test_diff_modes_report_only_changed_lines(self):
        self.write("a.js", "// HACK old\nx\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "1")
        self.git("checkout", "-qb", "topic")
        self.write("a.js", "// HACK old\nx\n// HACK committed\n")
        self.git("commit", "-qam", "2")
        self.write("new.js", "// HACK untracked\n")

        def excerpts(*args):
            return [i["excerpt"] for i in json.loads(self.run_main(*args)[1])["items"]]

        self.assertEqual(excerpts("--git-diff"), ["// HACK untracked"])
        self.run_main("--review", "--base", "main")
        batch = (self.root / ".guardrails/review/batch-001.md")
        self.assertFalse(batch.exists())  # nothing left to judge
        self.write("new.js", "// add one\nx += 1\n")
        self.run_main("--review", "--base", "main")
        self.assertIn("Report redundant comments: yes", batch.read_text(encoding="utf-8"))
        (self.root / "new.js").write_text("// HACK untracked\n", encoding="utf-8")
        self.assertEqual(excerpts("--base", "main"), ["// HACK committed", "// HACK untracked"])
        with self.assertRaisesRegex(ScanError, "fetch-depth"):
            self.run_main("--base", "nope")

    def test_a_line_added_above_an_old_excuse_is_reported(self):
        self.write("a.js", "// HACK old\nx\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "1")
        self.write("a.js", "// callers check auth\n// HACK old\nx\n")
        self.assertEqual([(i["line"], "start_line" in i) for i in json.loads(self.run_main("--git-diff")[1])["items"]],
                         [(2, False)])

    def test_pragmas_are_items_when_new_and_skipped_when_old(self):
        self.write("a.js", "x\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "1")
        self.write("a.js", "x\n// keep-comment: Safari fires twice\n")
        self.assertEqual([i["category"] for i in json.loads(self.run_main("--git-diff")[1])["items"]], ["new-pragma"])
        result = json.loads(self.run_main()[1])
        self.assertEqual((result["items"], result["skipped"]),
                         ([], [{"what": "a.js:2", "reason": "keep-comment: Safari fires twice"}]))

    def test_diff_needs_a_commit_to_compare_with(self):
        for args in (["--git-diff"], ["--base", "main"]):
            with self.assertRaisesRegex(ScanError, "at least one commit"):
                self.run_main(*args)
            self.git("init", "-q", "-b", "main")

    def test_prune_keeps_entries_of_files_it_could_not_read(self):
        self.write("a.py", "x = y  # type: ignore\n")
        self.run_main("--write-baseline")
        self.write("a.py", "x = = 1\ns = (open\nx = y  # type: ignore\n")
        self.run_main("--prune-baseline")
        self.write("a.py", "x = y  # type: ignore\n")
        self.assertEqual(json.loads(self.run_main()[1])["total"], 0)

    def test_write_baseline_leaves_out_what_nobody_read(self):
        self.write("a.js", "// HACK\n\n// callers check the token,\n// so\n// we\n// skip it\n\n// keep-comment\n")
        self.run_main("--write-baseline")
        self.assertEqual([i["category"] for i in json.loads(self.run_main()[1])["items"]],
                         ["long-comment", "pragma-without-reason"])

    def test_save_keeps_the_list_out_of_git_and_of_the_next_scan(self):
        self.write("a.js", "// HACK\n")
        code, out = self.run_main("--save")
        self.assertIn("1 items (1 justification)", out)
        saved = json.loads((self.root / ".guardrails/scan_comments.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["total"], 1)
        self.assertEqual((self.root / ".guardrails/.gitignore").read_text(encoding="utf-8"), "*\n")

    def test_review_batches_every_other_comment_with_its_code(self):
        self.write("a.js", "one\ntwo\nrun(); // callers check this\nfour\n\n// HACK\n\n// ----\n\n// @ts-ignore\n")
        self.write("b.js", "".join(f"// note {n}\n\n" for n in range(41)))
        self.write(".guardrails/review/batch-009.md", "left over")
        code, out = self.run_main("--review", "--context", "1")
        self.assertIn("42 comments to judge in 2 batches", out)
        folder = self.root / ".guardrails/review"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["batch-001.md", "batch-002.md"])
        first = (folder / "batch-001.md").read_text(encoding="utf-8")
        self.assertTrue(first.startswith("Report redundant comments: no\n\n=== CMT-001 a.js:3\n      2 two\n>     3 run(); // callers check this\n      4 four\n\n==="))
        self.assertEqual(first.count("=== "), 40)

    def test_long_comments_are_judged_too_and_shown_cut(self):
        self.write("a.js", "// line\n" * 100)
        self.run_main("--review")
        text = (self.root / ".guardrails/review/batch-001.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("// line"), scan_comments.MAX_SHOWN + 1)

    def test_baseline_with_review(self):
        self.write("a.js", "// callers check this\nx\n// HACK\n")
        with self.assertRaisesRegex(ScanError, "unread"):
            self.run_main("--review", "--write-baseline")
        self.run_main("--review")
        saved = json.loads((self.root / ".guardrails/scan_comments.json").read_text(encoding="utf-8"))
        self.run_main("--review", "--accept", saved["items"][0]["fingerprint"], "--reason", "checked")
        self.assertIn("0 comments to judge", self.run_main("--review")[1])
        self.run_main("--prune-baseline")  # a run without --review never looked for it, so it must stay
        result = json.loads(self.run_main()[1])
        self.assertEqual((result["total"], result["stale_baseline"]), (1, 0))
        self.assertIn("0 comments to judge", self.run_main("--review")[1])


if __name__ == "__main__":
    unittest.main()
