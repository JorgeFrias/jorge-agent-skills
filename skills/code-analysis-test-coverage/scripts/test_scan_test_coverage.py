#!/usr/bin/env python3
"""
test_scan_test_coverage.py

Unit test suite for scan_test_coverage.py and propose_test_schema.py.
Strictly adheres to:
- Descriptive test naming: test_<unit_or_action>_<condition_or_input>_<expected_outcome>
- Concise single-line 'why' comments explaining the rationale for each test
"""

import ast
import json
import tempfile
import unittest
from pathlib import Path

from scan_test_coverage import (
    ASTComplexityAndBranchVisitor,
    TestSuiteAnalyzer,
    CodebaseCoverageScanner,
    FileCoverage,
    FunctionCoverage,
    format_markdown_output,
    format_json_output,
)
from propose_test_schema import (
    TargetFunctionVisitor,
    generate_python_code,
    generate_markdown,
)


class TestASTBranchAndGuardDetection(unittest.TestCase):

    def test_visitor_counts_single_branch_for_simple_if_statement(self):
        # Why: Invariant - a single 'if' condition represents exactly one execution branch.
        code = "def fn(x):\n    if x:\n        return True\n    return False"
        tree = ast.parse(code)
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(tree)
        self.assertEqual(visitor.branches_count, 1)
        self.assertEqual(visitor.complexity, 2)

    def test_visitor_detects_boundary_comparison_operators_lt_and_gte(self):
        # Why: Boundary check - operators like '<' and '>=' must be tracked for boundary testing.
        code = "def check_range(val):\n    if val < 0 or val >= 100:\n        return False\n    return True"
        tree = ast.parse(code)
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(tree)
        self.assertEqual(visitor.guard_boundary_count, 2)
        self.assertGreaterEqual(visitor.branches_count, 2)

    def test_visitor_identifies_is_none_comparison_as_null_guard(self):
        # Why: Boundary check - explicit 'is None' guards indicate nullability handling requirements.
        code = "def normalize(val):\n    if val is None:\n        return ''\n    return val.strip()"
        tree = ast.parse(code)
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(tree)
        self.assertEqual(visitor.guard_null_count, 1)

    def test_visitor_catalogs_explicit_exception_names_from_raise_statements(self):
        # Why: Contract verification - raised exception classes must be cataloged for pytest.raises checks.
        code = "def validate(user):\n    if not user:\n        raise ValueError('Missing user')\n    return True"
        tree = ast.parse(code)
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(tree)
        self.assertEqual(visitor.raises_count, 1)
        self.assertIn("ValueError", visitor.raised_exceptions)

    def test_visitor_counts_try_except_blocks_as_decision_branches(self):
        # Why: Control flow - exception handlers create independent branching paths that require test coverage.
        code = "def safe_parse(raw):\n    try:\n        return int(raw)\n    except ValueError:\n        return 0\n    except TypeError:\n        return -1"
        tree = ast.parse(code)
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(tree)
        self.assertEqual(visitor.branches_count, 2)
        self.assertEqual(visitor.complexity, 3)


class TestTestSuiteAnalyzer(unittest.TestCase):

    def test_analyzer_counts_standard_assert_statements_in_test_functions(self):
        # Why: Quality metric - assertion volume measures how thoroughly a test validates execution.
        code = """
def test_addition():
    assert 1 + 1 == 2
    assert 2 + 2 == 4
"""
        tree = ast.parse(code)
        analyzer = TestSuiteAnalyzer("tests/test_math.py")
        analyzer.visit(tree)
        self.assertEqual(len(analyzer.tests), 1)
        self.assertEqual(analyzer.tests[0].assertion_count, 2)

    def test_analyzer_detects_pytest_raises_in_with_context_managers(self):
        # Why: Error contracts - verifies test files are credited for checking negative exception paths.
        code = """
import pytest
def test_invalid_input_raises_exception():
    with pytest.raises(ValueError):
        int("invalid")
"""
        tree = ast.parse(code)
        analyzer = TestSuiteAnalyzer("tests/test_errors.py")
        analyzer.visit(tree)
        self.assertEqual(len(analyzer.tests), 1)
        self.assertTrue(analyzer.tests[0].has_pytest_raises)

    def test_analyzer_detects_pytest_parametrize_decorator_and_counts_cases(self):
        # Why: Matrix tests - parameterized tests multiply effective test coverage across partitions.
        code = """
import pytest
@pytest.mark.parametrize("val, expected", [(1, 2), (2, 4), (3, 6)])
def test_doubling(val, expected):
    assert val * 2 == expected
"""
        tree = ast.parse(code)
        analyzer = TestSuiteAnalyzer("tests/test_params.py")
        analyzer.visit(tree)
        self.assertEqual(len(analyzer.tests), 1)
        self.assertTrue(analyzer.tests[0].is_parametrized)
        self.assertEqual(analyzer.tests[0].parametrized_cases, 3)

    def test_analyzer_records_called_identifiers_to_correlate_targets(self):
        # Why: Heuristic mapping - calls made inside tests connect tests to production targets.
        code = """
def test_user_creation():
    user = create_user("test@example.com")
    assert user.is_active is True
"""
        tree = ast.parse(code)
        analyzer = TestSuiteAnalyzer("tests/test_user.py")
        analyzer.visit(tree)
        self.assertIn("create_user", analyzer.tests[0].called_identifiers)


class TestCodebaseCoverageCorrelation(unittest.TestCase):

    def test_scanner_assigns_untested_status_and_high_tds_to_uncovered_function(self):
        # Why: Risk ranking - untested functions with branches must receive UNTESTED status and positive TDS.
        with tempfile.TemporaryDirectory() as tmpdir:
            prod_dir = Path(tmpdir) / "app"
            prod_dir.mkdir()
            test_dir = Path(tmpdir) / "tests"
            test_dir.mkdir()

            prod_file = prod_dir / "service.py"
            prod_file.write_text("""
def process_order(order):
    if order.is_valid:
        return order.calculate_total()
    raise ValueError("Invalid order")
""")
            test_file = test_dir / "test_unrelated.py"
            test_file.write_text("def test_dummy(): assert True")

            scanner = CodebaseCoverageScanner(target_path=str(prod_dir), tests_dir=str(test_dir))
            results = scanner.scan()

            self.assertEqual(len(results), 1)
            fn = results[0].functions[0]
            self.assertEqual(fn.status, "UNTESTED")
            self.assertIn("UNTESTED", fn.flags)
            self.assertGreater(fn.deficit_score, 0)

    def test_scanner_assigns_missing_error_path_flag_when_raises_are_not_asserted(self):
        # Why: Deficit flag - functions that raise exceptions must be flagged if tests never check them.
        with tempfile.TemporaryDirectory() as tmpdir:
            prod_dir = Path(tmpdir) / "app"
            prod_dir.mkdir()
            test_dir = Path(tmpdir) / "tests"
            test_dir.mkdir()

            prod_file = prod_dir / "validator.py"
            prod_file.write_text("""
def validate_token(token):
    if not token:
        raise ValueError("Missing token")
    return True
""")
            test_file = test_dir / "test_validator.py"
            test_file.write_text("""
from app.validator import validate_token
def test_validate_token_valid():
    assert validate_token("abc") is True
""")

            scanner = CodebaseCoverageScanner(target_path=str(prod_dir), tests_dir=str(test_dir))
            results = scanner.scan()

            fn = results[0].functions[0]
            self.assertIn("MISSING_ERROR_PATH", fn.flags)
            self.assertEqual(fn.status, "PARTIALLY_TESTED")


class TestMatchingByImportAndProximity(unittest.TestCase):

    def _scan(self, files):
        tmp = tempfile.mkdtemp()
        for rel, text in files.items():
            path = Path(tmp) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        results = CodebaseCoverageScanner(target_path=tmp).scan()
        return {(Path(f.file_path).parent.name, fn.function_name): fn for f in results for fn in f.functions}

    def test_tests_beside_the_sources_are_found(self):
        # Why: skills keep test_*.py next to the scripts; a scan that only looks in tests/ finds none.
        fns = self._scan({
            "a/calc.py": "def add(x, y):\n    return x + y\n",
            "a/test_calc.py": "from calc import add\ndef test_add():\n    assert add(1, 2) == 3\n",
        })
        self.assertEqual(fns[("a", "add")].associated_tests, ["test_add"])

    def test_a_test_name_credits_only_the_module_it_imports(self):
        # Why: one test_main_* used to credit every main() in the repository.
        fns = self._scan({
            "a/one.py": "def main():\n    return 1\n",
            "a/test_one.py": "import one\ndef test_main_runs():\n    assert one.main() == 1\n",
            "b/two.py": "def main():\n    return 2\n",
        })
        self.assertEqual(fns[("a", "main")].associated_tests, ["test_main_runs"])
        self.assertEqual(fns[("b", "main")].associated_tests, [])

    def test_a_stdlib_module_call_never_resolves_to_a_local_function(self):
        # Why: os.walk() in a test and ast.walk() in a tested caller both credited a local walk().
        fns = self._scan({
            "a/tree.py": "import ast\ndef walk(n):\n    return n\ndef parse(s):\n    return list(ast.walk(ast.parse(s)))\n",
            "a/test_tree.py": "import os\nfrom tree import parse\ndef test_parse():\n    list(os.walk('.'))\n    assert parse('x')\n",
        })
        self.assertEqual(fns[("a", "parse")].associated_tests, ["test_parse"])
        self.assertEqual(fns[("a", "walk")].status, "UNTESTED")
        self.assertEqual(fns[("a", "walk")].covered_via, [])

    def test_a_local_module_call_resolves_to_that_module(self):
        # Why: helpers.walk() is a real call into the local helpers.py and must still pass coverage through.
        fns = self._scan({
            "a/helpers.py": "def walk(n):\n    return n\n",
            "a/runner.py": "import helpers\ndef run(n):\n    return helpers.walk(n)\n",
            "a/test_runner.py": "from runner import run\ndef test_run():\n    assert run(1) == 1\n",
        })
        self.assertEqual(fns[("a", "walk")].covered_via, ["run"])

    def test_unittest_methods_are_matched_by_qualified_call(self):
        # Why: unittest suites call module.func() from TestCase methods; those must count as direct tests.
        fns = self._scan({
            "a/calc.py": "def add(x, y):\n    return x + y\n",
            "a/test_calc.py": "import unittest\nimport calc\nclass T(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(calc.add(1, 2), 3)\n",
        })
        self.assertEqual(fns[("a", "add")].associated_tests, ["test_sum"])


    def test_unittest_assert_raises_and_subtest_count_as_error_and_matrix_tests(self):
        # Why: unittest suites have no pytest.raises or parametrize; their equivalents must clear the same flags.
        tree = ast.parse(
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
            "        for v in (0, 1):\n            with self.subTest(v=v):\n                pass\n"
            "        with self.assertRaises(ValueError):\n            int('x')\n"
        )
        analyzer = TestSuiteAnalyzer("test_t.py")
        analyzer.visit(tree)
        self.assertTrue(analyzer.tests[0].has_pytest_raises)
        self.assertTrue(analyzer.tests[0].is_parametrized)

class TestProposeTestSchemaGenerator(unittest.TestCase):

    def test_schema_generator_produces_descriptive_test_names_across_all_tiers(self):
        # Why: Naming standard - generated test names must follow test_<unit>_<scenario>_<result>.
        code = """
def calculate_discount(price: float, is_vip: bool) -> float:
    if price < 0:
        raise ValueError("Price cannot be negative")
    if is_vip:
        return price * 0.8
    return price
"""
        tree = ast.parse(code)
        visitor = TargetFunctionVisitor()
        visitor.visit(tree)

        self.assertEqual(len(visitor.inspections), 1)
        insp = visitor.inspections[0]
        self.assertGreaterEqual(len(insp.blueprints), 4)

        for bp in insp.blueprints:
            self.assertTrue(
                bp.test_name.startswith("test_calculate_discount_"),
                f"Test name '{bp.test_name}' must begin with 'test_calculate_discount_'",
            )

    def test_schema_generator_includes_concise_rationale_comments_for_every_blueprint(self):
        # Why: Documentation standard - every proposed test blueprint must provide a concise 'why' comment.
        code = """
def sanitize_name(name: str) -> str:
    if name is None:
        return ""
    return name.strip()
"""
        tree = ast.parse(code)
        visitor = TargetFunctionVisitor()
        visitor.visit(tree)

        insp = visitor.inspections[0]
        for bp in insp.blueprints:
            self.assertTrue(bool(bp.rationale_comment))
            self.assertLess(len(bp.rationale_comment.splitlines()), 3, "Rationale comment must be concise")

    def test_generated_python_code_includes_why_comments_in_code_body(self):
        # Why: Code generation - generated Python test templates must contain inline '# Why:' comments.
        code = "def parse_item(item): pass"
        tree = ast.parse(code)
        visitor = TargetFunctionVisitor()
        visitor.visit(tree)

        generated_code = generate_python_code(visitor.inspections[0], "module_under_test")
        self.assertIn("# Why:", generated_code)
        self.assertIn("@pytest.mark.parametrize", generated_code)


class TestFormattingOutputs(unittest.TestCase):

    def test_markdown_formatter_generates_valid_table_structure(self):
        # Why: Reporting - markdown output must produce table headers and rows for artifacts/PRs.
        fn = FunctionCoverage(
            file_path="api/sample.py",
            function_name="sample_fn",
            start_line=1,
            end_line=10,
            line_count=10,
            complexity=3,
            param_count=2,
            branches_count=2,
            assertion_count=0,
            deficit_score=25.0,
            status="UNTESTED",
            flags=["UNTESTED"],
        )
        fc = FileCoverage(
            file_path="api/sample.py",
            total_lines=10,
            function_count=1,
            tested_function_count=0,
            partially_tested_count=0,
            untested_function_count=1,
            total_branches=2,
            total_assertions=0,
            deficit_score=25.0,
            functions=[fn],
        )
        md = format_markdown_output([fc], top=5)
        self.assertIn("# 🧪 Test Coverage & Quality Audit Report", md)
        self.assertIn("sample_fn", md)
        self.assertIn("25.0", md)

    def test_json_formatter_produces_parseable_json_array(self):
        # Why: Interoperability - json output must parse cleanly for automated agent tooling.
        fc = FileCoverage(
            file_path="api/sample.py",
            total_lines=10,
            function_count=0,
            tested_function_count=0,
            partially_tested_count=0,
            untested_function_count=0,
            total_branches=0,
            total_assertions=0,
            deficit_score=0.0,
            functions=[],
        )
        json_str = format_json_output([fc])
        data = json.loads(json_str)
        self.assertIsInstance(data, list)
        self.assertEqual(data[0]["file_path"], "api/sample.py")



class TestWindowsPipeEncoding(unittest.TestCase):
    def test_markdown_survives_a_cp1252_pipe(self):
        """Windows pipes default to cp1252; the report's emoji must not crash the script."""
        import os, subprocess, sys
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "mod.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
            env = dict(os.environ, PYTHONIOENCODING="cp1252")
            proc = subprocess.run([sys.executable, str(Path(__file__).with_name("scan_test_coverage.py")), tmp,
                                   "--format", "markdown"], capture_output=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertIn("🧪", proc.stdout.decode("utf-8"))

if __name__ == "__main__":
    unittest.main()
