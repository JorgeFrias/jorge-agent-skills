#!/usr/bin/env python3
"""Unit tests for measure_function_lengths.py: long and short functions, brace languages, and a missing path."""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import measure_function_lengths as mfl

SHORT = "def short():\n    return 1\n"
LONG = "def long():\n" + "".join(f"    x{i} = {i}\n" for i in range(30)) + "    return 0\n"


def run(func, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        result = func(*args)
    return result, out.getvalue(), err.getvalue()


class TestAnalyzeFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_long_python_function_is_a_violation_short_is_not(self):
        path = self.dir / "m.py"
        path.write_text(SHORT + "\n" + LONG, encoding="utf-8")
        violations, out, _ = run(mfl.analyze_file, path, 25)
        self.assertEqual(violations, 1)
        self.assertRegex(out, r"short\s+2\s+L1-L2\s+OK")
        self.assertIn("EXCEEDS (32 > 25)", out)

    def test_short_only_has_no_violations(self):
        path = self.dir / "m.py"
        path.write_text(SHORT, encoding="utf-8")
        self.assertEqual(run(mfl.analyze_file, path, 25)[0], 0)

    def test_brace_language_uses_analyzer(self):
        path = self.dir / "a.js"
        path.write_text("function big() {\n" + "  x();\n" * 30 + "}\nfunction tiny() { return 1; }\n", encoding="utf-8")
        violations, out, _ = run(mfl.analyze_file, path, 25)
        self.assertEqual(violations, 1)
        self.assertIn("tiny", out)

    def test_parse_error_reports_and_returns_1(self):
        path = self.dir / "bad.py"
        path.write_text("def broken(:\n", encoding="utf-8")
        violations, _, err = run(mfl.analyze_file, path, 25)
        self.assertEqual(violations, 1)
        self.assertIn("Error parsing", err)


class TestMain(unittest.TestCase):
    def run_main(self, *argv):
        with mock.patch.object(sys, "argv", ["measure_function_lengths.py", *argv]):
            err = io.StringIO()
            with self.assertRaises(SystemExit) as ctx, redirect_stdout(io.StringIO()), redirect_stderr(err):
                mfl.main()
        self.last_err = err.getvalue()
        return ctx.exception.code

    def test_missing_path_exits_1(self):
        self.assertEqual(self.run_main("/no/such/path.py"), 1)
        self.assertIn("Path not found", self.last_err)

    def test_exit_code_follows_violations(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "m.py")
            path.write_text(SHORT, encoding="utf-8")
            self.assertEqual(self.run_main(str(path)), 0)
            path.write_text(LONG, encoding="utf-8")
            self.assertEqual(self.run_main(str(path), "--max-lines", "25"), 1)
            self.assertEqual(self.run_main(str(path), "--max-lines", "40"), 0)


if __name__ == "__main__":
    unittest.main()
