#!/usr/bin/env python3
"""
test_scan_project.py

Unit tests for scan_project.py and SRP/DRY analysis utilities.
"""

import ast
import json
import tempfile
import unittest
from pathlib import Path
from scan_project import (
    ComplexityVisitor,
    calculate_cyclomatic_complexity,
    count_parameters,
    CodeASTAnalyzer,
    DuplicateCodeScanner,
    ProjectScanner,
    format_text_output,
    format_markdown_output,
    format_json_output,
)


class TestComplexityCalculation(unittest.TestCase):
    def test_simple_function_complexity(self):
        code = "def simple(): return 1"
        tree = ast.parse(code)
        func = tree.body[0]
        # Base complexity is 1
        self.assertEqual(calculate_cyclomatic_complexity(func), 1)

    def test_branching_complexity(self):
        code = """
def complex_branching(a, b, c):
    if a and b:
        for i in range(10):
            if c:
                pass
    elif b or c:
        while True:
            break
    else:
        try:
            assert True
        except Exception:
            pass
    return [x for x in range(5) if x % 2 == 0]
"""
        tree = ast.parse(code)
        func = tree.body[0]
        # Base 1 + if(1) + 'and'(1) + for(1) + if(1) + elif(1) + 'or'(1) + while(1) + assert(1) + except(1) + comp_if(1) = 11
        cc = calculate_cyclomatic_complexity(func)
        self.assertGreaterEqual(cc, 10)


class TestParameterCounting(unittest.TestCase):
    def test_count_parameters_function(self):
        code = "def fn(a, b, c=1, *args, d=2, **kwargs): pass"
        tree = ast.parse(code)
        func = tree.body[0]
        self.assertEqual(count_parameters(func, is_method=False), 6)

    def test_count_parameters_method_skips_self(self):
        code = "def meth(self, a, b): pass"
        tree = ast.parse(code)
        func = tree.body[0]
        self.assertEqual(count_parameters(func, is_method=True), 2)


class TestDuplicateCodeScanner(unittest.TestCase):
    def test_duplicate_block_detection(self):
        scanner = DuplicateCodeScanner(min_lines=5)
        # 6 identical non-empty, non-comment lines
        code_a = """
def func_a():
    x = 10
    y = 20
    total = x + y
    formatted = f"Result: {total}"
    print(formatted)
    return formatted
"""
        code_b = """
def func_b():
    x = 10
    y = 20
    total = x + y
    formatted = f"Result: {total}"
    print(formatted)
    return formatted
"""
        scanner.add_file("file_a.py", code_a)
        scanner.add_file("file_b.py", code_b)

        duplicates = scanner.get_duplicates()
        self.assertGreaterEqual(len(duplicates), 1)
        first_dup = duplicates[0]
        self.assertEqual(len(first_dup.occurrences), 2)
        paths = {occ.file_path for occ in first_dup.occurrences}
        self.assertEqual(paths, {"file_a.py", "file_b.py"})


class TestLiteralTupleExtraction(unittest.TestCase):
    def test_extracts_repeated_string_tuples(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            f1 = tmp_path / "mod1.py"
            f2 = tmp_path / "mod2.py"

            f1.write_text("FIELDS = ('first_name', 'last_name', 'email_address')\n")
            f2.write_text("def check():\n    return ['email_address', 'first_name', 'last_name']\n")

            scanner = ProjectScanner(root_path=tmp_path)
            scanner.scan()

            summary = scanner.get_summary()
            self.assertEqual(summary["duplicate_literals_count"], 1)
            literals = scanner.get_duplicate_literals()
            self.assertEqual(len(literals), 1)
            self.assertIn("email_address", literals[0].literal_tuple)


class TestProjectScannerIntegration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

        # File 1: Long function violating SRP
        long_func_lines = ["def massive_function():"]
        for i in range(35):
            long_func_lines.append(f"    val_{i} = {i}")
        long_func_lines.append("    return val_0")
        (self.root / "long_file.py").write_text("\n".join(long_func_lines))

        # File 2: Complex function
        complex_lines = [
            "def complex_function(a, b, c, d, e, f, g):",
            "    if a: pass",
            "    elif b: pass",
            "    elif c: pass",
            "    elif d: pass",
            "    elif e: pass",
            "    elif f: pass",
            "    elif g: pass",
            "    return True",
        ]
        (self.root / "complex_file.py").write_text("\n".join(complex_lines))

        # File 3: In ignored directory (venv)
        venv_dir = self.root / "venv"
        venv_dir.mkdir()
        (venv_dir / "ignored.py").write_text("def bad(): pass")

        # File 4: In test directory
        test_dir = self.root / "tests"
        test_dir.mkdir()
        (test_dir / "test_something.py").write_text("def test_one(): assert True")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_scanner_flags_srp_violations(self):
        scanner = ProjectScanner(
            root_path=self.root,
            max_lines=25,
            max_complexity=5,
            max_params=6,
            exclude_tests=True,
        )
        scanner.scan()
        summary = scanner.get_summary()

        # venv and tests should be ignored
        self.assertEqual(summary["total_files"], 2)
        self.assertEqual(summary["srp_line_violations"], 1)
        self.assertEqual(summary["srp_complexity_violations"], 1)
        self.assertEqual(summary["srp_param_violations"], 1)

        hotspots = scanner.get_top_hotspots()
        self.assertEqual(len(hotspots), 2)

    def test_class_and_nested_function_metrics(self):
        code = """
class DataProcessor:
    def process(self, a, b):
        def helper(x):
            return x * 2
        return helper(a) + helper(b)
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "proc.py"
            f.write_text(code)
            scanner = ProjectScanner(root_path=Path(tmpdir))
            scanner.scan()

            self.assertEqual(len(scanner.all_classes), 1)
            self.assertEqual(scanner.all_classes[0].class_name, "DataProcessor")
            self.assertEqual(scanner.all_classes[0].method_count, 1)

            func_names = [fn.display_name for fn in scanner.all_functions]
            self.assertIn("DataProcessor.process", func_names)
            self.assertIn("DataProcessor.process.helper", func_names)

    def test_duplicate_code_ignores_comments_and_whitespace(self):
        scanner = DuplicateCodeScanner(min_lines=4)
        snippet_1 = """
def step_one():
    # Comment line
    a = 1
    b = 2

    c = a + b
    return c
"""
        snippet_2 = """
def step_two():
    a = 1
    # Different comment
    b = 2
    c = a + b
    # Trailing note
    return c
"""
        scanner.add_file("step1.py", snippet_1)
        scanner.add_file("step2.py", snippet_2)
        duplicates = scanner.get_duplicates()
        self.assertGreaterEqual(len(duplicates), 1)

    def test_output_formats(self):
        scanner = ProjectScanner(root_path=self.root, max_lines=25)
        scanner.scan()

        text_out = format_text_output(scanner, top_n=5)
        self.assertIn("PROJECT REFACTORING OPPORTUNITY SCAN", text_out)

        text_summary = format_text_output(scanner, top_n=5, summary_only=True)
        self.assertIn("--summary-only", text_summary)

        md_out = format_markdown_output(scanner, top_n=5)
        self.assertIn("# Codebase Refactoring Opportunity Report", md_out)

        json_out = format_json_output(scanner, top_n=5)
        parsed = json.loads(json_out)
        self.assertIn("summary", parsed)
        self.assertIn("hotspot_files", parsed)


    def test_identical_files_are_folded_into_one_entry(self):
        # Intentional copies of a shared helper must count once in totals, hotspots and duplicates.
        helper = (self.root / "long_file.py").read_text()
        for folder in ("a", "b"):
            (self.root / folder).mkdir()
            (self.root / folder / "long_file.py").write_text(helper)
        scanner = ProjectScanner(root_path=self.root, max_lines=25)
        scanner.scan()
        summary = scanner.get_summary()
        self.assertEqual(summary["total_files"], 3)  # long_file.py, complex_file.py, tests/test_something.py
        self.assertEqual(summary["identical_copies_folded"], 2)
        self.assertEqual(summary["duplicate_blocks_count"], 0)
        self.assertEqual(scanner.identical_files, {"long_file.py": ["a/long_file.py", "b/long_file.py"]})
        report = scanner.file_reports["long_file.py"]
        self.assertEqual(report.identical_copies, ["a/long_file.py", "b/long_file.py"])
        self.assertIn("(+2 identical copies)", format_text_output(scanner, top_n=5))
        self.assertEqual(json.loads(format_json_output(scanner, top_n=5))["summary"]["identical_copies_folded"], 2)

    def test_empty_files_are_not_folded(self):
        # Every package has an empty `__init__.py`; listing them as copies would bury the real ones.
        for folder in ("a", "b"):
            (self.root / folder).mkdir()
            (self.root / folder / "__init__.py").write_text("\n")
        scanner = ProjectScanner(root_path=self.root, max_lines=25)
        scanner.scan()
        self.assertEqual(scanner.identical_files, {})
        self.assertEqual(scanner.get_summary()["identical_copies_folded"], 0)

if __name__ == "__main__":
    unittest.main()
