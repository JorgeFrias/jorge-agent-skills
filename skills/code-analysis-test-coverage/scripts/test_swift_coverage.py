#!/usr/bin/env python3
"""
test_swift_coverage.py

Unit tests for the Swift side of scan_test_coverage.py (swift_coverage.py).
Naming: test_<unit>_<condition>_<expected_outcome>, each with a one-line 'why' comment.
"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from propose_test_schema import _guess_swift_module, generate_markdown, generate_swift_code, inspect_swift_file
from scan_test_coverage import CodebaseCoverageScanner, ExecutedCoverage
from swift_coverage import analyze_production_file, analyze_test_file

CART = """
enum CartError: Error { case empty, tooMany }

struct Cart {
    var items: [Int] = []

    init(items: [Int]) { self.items = items }

    var total: Int { items.reduce(0, +) }

    func discounted(by percent: Int) throws -> Int {
        guard !items.isEmpty else { throw CartError.empty }
        if percent > 50 { throw .tooMany }
        return total
    }

    func same<T: Equatable>(_ a: T, _ b: T) -> Bool { a == b }

    func nested() -> Int {
        func local() -> Int { 1 }
        return local()
    }
}
"""

XCTEST = """
import XCTest
final class CartTests: XCTestCase {
    override func setUp() { super.setUp() }

    func testTotalSumsItems() {
        let sut = Cart(items: [1, 2])
        XCTAssertEqual(sut.total, 3)
        XCTAssertTrue(true)
    }

    func testDiscountedThrows() {
        XCTAssertThrowsError(try Cart(items: []).discounted(by: 1))
    }
}
"""

SWIFT_TESTING = """
import Testing
struct CartSuite {
    @Test("labels", arguments: [0, 1, 5])
    func labelCounts(n: Int) {
        #expect(n >= 0)
    }

    @Test(arguments: Mode.allCases)
    func modes(m: Mode) { #expect(m.isValid) }

    @Test func throwsWhenEmpty() throws {
        #expect(throws: CartError.self) { try Cart(items: []).discounted(by: 1) }
    }

    func helper() {}
}
"""


def _by_name(metrics):
    return {m.function.name: m for m in metrics}


class TestSwiftProductionMetrics(unittest.TestCase):

    def test_throw_statements_counted_with_error_type_names(self):
        # Why: MISSING_ERROR_PATH depends on every `throw` being seen, including implicit-member `.tooMany`.
        m = _by_name(analyze_production_file(CART))["discounted"]
        self.assertEqual(m.raises_count, 2)
        self.assertEqual(m.raised_exceptions, ["CartError", "Error"])

    def test_isempty_and_spaced_comparison_counted_as_guards(self):
        # Why: Edge-case detection needs both the emptiness check and the `>` boundary.
        m = _by_name(analyze_production_file(CART))["discounted"]
        self.assertEqual(m.guard_null_count, 1)
        self.assertEqual(m.guard_boundary_count, 1)

    def test_generic_angle_brackets_not_counted_as_boundaries(self):
        # Why: `<T: Equatable>` is a generic parameter list, not a comparison.
        m = _by_name(analyze_production_file(CART))["same"]
        self.assertEqual(m.guard_boundary_count, 0)

    def test_local_functions_and_stored_properties_excluded(self):
        # Why: Only API-level members are coverage targets, like top-level Python defs and methods.
        names = set(_by_name(analyze_production_file(CART)))
        self.assertEqual(names, {"init", "total", "discounted", "same", "nested"})


class TestSwiftTestDiscovery(unittest.TestCase):

    def test_xctest_methods_found_and_setup_ignored(self):
        # Why: Only `test*` methods are tests; lifecycle hooks must not inflate the inventory.
        tests = {t.test_name: t for t in analyze_test_file(XCTEST)}
        self.assertEqual(set(tests), {"testTotalSumsItems", "testDiscountedThrows"})
        self.assertEqual(tests["testTotalSumsItems"].assertion_count, 2)
        self.assertIn("total", tests["testTotalSumsItems"].called_identifiers)
        self.assertIn("sut.total", tests["testTotalSumsItems"].called_identifiers)
        self.assertTrue(tests["testDiscountedThrows"].has_error_test)

    def test_swift_testing_attributes_parsed_for_arguments_and_throws(self):
        # Why: `@Test(arguments:)` is Swift's parametrize, `#expect(throws:)` its pytest.raises.
        tests = {t.test_name: t for t in analyze_test_file(SWIFT_TESTING)}
        self.assertEqual(set(tests), {"labelCounts", "modes", "throwsWhenEmpty"})
        self.assertTrue(tests["labelCounts"].is_parametrized)
        self.assertEqual(tests["labelCounts"].parametrized_cases, 3)
        self.assertTrue(tests["modes"].is_parametrized)
        self.assertEqual(tests["modes"].parametrized_cases, 0)
        self.assertTrue(tests["throwsWhenEmpty"].has_error_test)
        self.assertEqual(tests["throwsWhenEmpty"].assertion_count, 1)


class TestSwiftScannerIntegration(unittest.TestCase):

    def test_xcode_layout_maps_sibling_test_target_to_production(self):
        # Why: Regression - the scanner used to read only .py files and report 0 scanned files for Swift apps.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "App").mkdir()
            (root / "AppTests").mkdir()
            (root / "App.xcodeproj").mkdir()
            (root / "App" / "Cart.swift").write_text(CART)
            (root / "App.xcodeproj" / "Ignored.swift").write_text("func ignored() {}")
            (root / "AppTests" / "CartTests.swift").write_text(XCTEST)
            cwd = os.getcwd()
            os.chdir(root)
            try:
                results = CodebaseCoverageScanner("App", lang="swift").scan()
            finally:
                os.chdir(cwd)
        self.assertEqual([Path(fc.file_path).name for fc in results], ["Cart.swift"])
        functions = {f.function_name: f for f in results[0].functions}
        self.assertIn("testTotalSumsItems", functions["init"].associated_tests)
        self.assertEqual(functions["total"].status, "TESTED")
        self.assertIn("testDiscountedThrows", functions["discounted"].associated_tests)
        self.assertNotIn("MISSING_ERROR_PATH", functions["discounted"].flags)
        self.assertEqual(functions["same"].status, "UNTESTED")



class TestSwiftSchemaProposal(unittest.TestCase):

    def _inspect(self, name):
        return inspect_swift_file(CART, "App/Cart.swift", name)[0]

    def test_signature_keeps_argument_labels_and_throws(self):
        # Why: Generated calls must use Swift's call-site labels (`by:`), not internal names.
        insp = self._inspect("Cart.discounted")
        self.assertEqual([(p.label, p.name, p.annotation) for p in insp.params], [("by", "percent", "Int")])
        self.assertEqual(insp.returns_annotation, "Int")
        self.assertTrue(insp.throws)

    def test_blueprints_use_camel_case_and_thrown_error_type(self):
        # Why: XCTest only runs `test...` methods, and tier 2 must target the real error type.
        names = [bp.test_name for bp in self._inspect("discounted").blueprints]
        self.assertIn("testDiscountedThrowsCartErrorWhenInputViolatesPrecondition", names)
        self.assertTrue(all(n.startswith("test") and "_" not in n for n in names))

    def test_swift_testing_code_uses_expect_throws_and_arguments(self):
        # Why: Default output targets Swift Testing idioms.
        code = generate_swift_code(self._inspect("discounted"), "App")
        self.assertIn("import Testing", code)
        self.assertIn("@testable import App", code)
        self.assertIn("#expect(throws: CartError.self) { try sut.discounted(by: <#Int#>) }", code)
        self.assertIn("@Test(arguments: [", code)
        self.assertIn("func discountedParameterizedEquivalenceMatrix(input: Int, expected: Int) throws {", code)

    def test_xctest_code_uses_assert_throws_and_case_table(self):
        # Why: XCTest has no parametrize, so the matrix becomes a loop over a case table.
        code = generate_swift_code(self._inspect("discounted"), "App", xctest=True)
        self.assertIn("final class CartDiscountedTests: XCTestCase {", code)
        self.assertIn("XCTAssertThrowsError(try sut.discounted(by: <#Int#>))", code)
        self.assertIn("for (input, expected) in cases {", code)

    def test_init_and_property_calls_have_no_sut_member_call(self):
        # Why: `init` is exercised by constructing the type; a computed property is read without parentheses.
        init_code = generate_swift_code(self._inspect("init"), "App")
        self.assertIn("let result = Cart(items: <#[Int]#>)", init_code)
        self.assertIn("expected: Cart)", init_code)
        total_code = generate_swift_code(self._inspect("total"), "App")
        self.assertIn("let result = sut.total", total_code)
        self.assertIn("(makeSUT: @Sendable () -> Cart, expected: Int)", total_code)

    def test_markdown_reports_void_for_swift_functions_without_return(self):
        # Why: `Any` is a Python-ism; Swift readers expect `Void`.
        md = generate_markdown([self._inspect("init")], "App/Cart.swift")
        self.assertIn("- **Returns**: `Void`", md)



DATABASE = """
public enum DatabaseError: Error { case unreadable }

public final class Database {
    private var rows: [[String: String]] = []

    public static func create() -> Database { Database() }

    public func returnAllCards() throws -> [String] {
        try rows.map { row in
            guard let card = credentialsFromDict(row) else { throw DatabaseError.unreadable }
            return card
        }
    }

    public func exportAll() -> Int { returnAllCards2() }

    func returnAllCards2() -> Int { rows.count }

    private func credentialsFromDict(_ dict: [String: String]) -> String? {
        guard let name = dict["name"], !name.isEmpty else { return nil }
        return name
    }

    public func neverCalled(_ x: Int) -> Int { x > 0 ? x : 0 }
}
"""

DATABASE_TESTS = """
import XCTest
final class DatabaseTests: XCTestCase {
    func testReturnAllCardsThrowsOnUnreadableRow() {
        let db = Database.create()
        XCTAssertThrowsError(try db.returnAllCards())
        XCTAssertEqual(db.exportAll(), 0)
    }
}
"""


@contextmanager
def _project(files):
    """Temporary project laid out from {relative path: content}; the working directory is its root."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        cwd = os.getcwd()
        os.chdir(root)
        try:
            yield root
        finally:
            os.chdir(cwd)


def _functions(results):
    return {f.function_name: f for fc in results for f in fc.functions}


class TestDuplicateTestDiscovery(unittest.TestCase):

    def test_agent_worktrees_and_nested_repositories_not_indexed(self):
        # Why: Regression - copies in .claude/worktrees/ multiplied every test count (52 matches for 6 real tests).
        files = {
            "App/Database.swift": DATABASE,
            "AppTests/DatabaseTests.swift": DATABASE_TESTS,
            ".claude/worktrees/wt1/AppTests/DatabaseTests.swift": DATABASE_TESTS,
            "other-checkout/.git": "gitdir: /elsewhere",
            "other-checkout/AppTests/DatabaseTests.swift": DATABASE_TESTS,
        }
        with _project(files):
            scanner = CodebaseCoverageScanner("App", lang="swift")
            results = scanner.scan()
        self.assertEqual(len(scanner.test_inventory), 1)
        self.assertEqual(_functions(results)["returnAllCards"].test_count, 1)

    def test_target_inside_a_worktree_is_still_scanned(self):
        # Why: Pruning applies below the walk root, so scanning a worktree's own sources must still work.
        with _project({".claude/worktrees/wt1/App/Database.swift": DATABASE}):
            results = CodebaseCoverageScanner(".claude/worktrees/wt1/App", lang="swift").scan()
        self.assertEqual(len(results), 1)


class TestCreditThroughCallers(unittest.TestCase):

    def _scan(self, report=None):
        with _project({"App/Database.swift": DATABASE, "AppTests/DatabaseTests.swift": DATABASE_TESTS}) as root:
            executed = None
            if report is not None:
                (root / "cov.json").write_text(json.dumps(report))
                executed = ExecutedCoverage.load(str(root / "cov.json"))
            return _functions(CodebaseCoverageScanner("App", lang="swift", executed_coverage=executed).scan())

    def test_private_helper_inherits_callers_tests(self):
        # Why: Private helpers can only be tested through callers; Xcode showed them 93-100% covered.
        helper = self._scan()["credentialsFromDict"]
        self.assertEqual(helper.covered_via, ["Database.returnAllCards"])
        self.assertIn("testReturnAllCardsThrowsOnUnreadableRow", helper.associated_tests)
        self.assertIn("COVERED_VIA_CALLERS", helper.flags)
        self.assertNotIn("NO_DIRECT_TEST", helper.flags)
        self.assertNotEqual(helper.status, "UNTESTED")

    def test_internal_function_reached_only_through_caller_flagged_no_direct_test(self):
        # Why: A non-private API reached only indirectly should still get its own test.
        reached = self._scan()["returnAllCards2"]
        self.assertEqual(reached.covered_via, ["Database.exportAll"])
        self.assertIn("NO_DIRECT_TEST", reached.flags)
        self.assertEqual(reached.status, "PARTIALLY_TESTED")

    def test_function_nobody_calls_stays_untested(self):
        # Why: Credit flows only from tested callers, never by name alone.
        self.assertEqual(self._scan()["neverCalled"].status, "UNTESTED")

    def test_executed_coverage_overrides_static_guesses(self):
        # Why: --xcresult is ground truth: executed-but-unmatched code is not untested, matched-but-unrun code is.
        line = {name: i for i, text in enumerate(DATABASE.splitlines(), start=1)
                for name in ("neverCalled", "exportAll") if f"func {name}(" in text}
        report = {"targets": [{"name": "App", "files": [{
            "path": "App/Database.swift", "name": "Database.swift",
            "functions": [
                {"name": "Database.neverCalled(_:)", "lineNumber": line["neverCalled"], "lineCoverage": 0.5},
                {"name": "closure #1 in Database.neverCalled(_:)", "lineNumber": line["neverCalled"], "lineCoverage": 0.0},
                {"name": "Database.exportAll()", "lineNumber": line["exportAll"], "lineCoverage": 0.0},
            ],
        }]}]}
        functions = self._scan(report)
        never = functions["neverCalled"]
        self.assertEqual(never.executed_coverage, 0.5)
        self.assertEqual(never.status, "PARTIALLY_TESTED")
        self.assertIn("EXECUTED_ONLY", never.flags)
        export = functions["exportAll"]
        self.assertEqual(export.status, "UNTESTED")
        self.assertIn("NOT_EXECUTED", export.flags)
        self.assertIsNone(functions["create"].executed_coverage)


class TestPythonCreditThroughCallers(unittest.TestCase):

    def test_python_private_helper_credited_through_tested_caller(self):
        # Why: The caller-credit pass is language-independent; `_helper` is Python's private convention.
        files = {
            "pkg/slug.py": "def slugify(text):\n    return _clean(text).replace(' ', '-')\n\n"
                           "def _clean(text):\n    if not text:\n        return ''\n    return text.strip().lower()\n",
            "tests/test_slug.py": "from pkg.slug import slugify\n\ndef test_slugify_spaces():\n"
                                  "    assert slugify(' A b ') == 'a-b'\n",
        }
        with _project(files):
            functions = _functions(CodebaseCoverageScanner("pkg", lang="python").scan())
        self.assertEqual(functions["_clean"].covered_via, ["slugify"])
        self.assertNotEqual(functions["_clean"].status, "UNTESTED")


class TestSchemaForSwiftProjects(unittest.TestCase):

    def test_module_guess_uses_folder_next_to_xcodeproj(self):
        # Why: Regression - `App/PasswordManager/...` guessed `App`; the module is the folder named like the project.
        with _project({"App/PasswordManager.xcodeproj/project.pbxproj": "", "App/PasswordManager/Storage/Database.swift": ""}):
            self.assertEqual(_guess_swift_module(Path("App/PasswordManager/Storage/Database.swift")), "PasswordManager")
        self.assertEqual(_guess_swift_module(Path("Pkg/Sources/Kit/Cart.swift")), "Kit")

    def test_zero_argument_function_gets_state_based_plan(self):
        # Why: Regression - with no input, bad-input/empty-input/matrix tests all generated identical code.
        insp = inspect_swift_file(DATABASE, "App/Database.swift", "returnAllCards")[0]
        names = [bp.test_name for bp in insp.blueprints]
        self.assertEqual(names, [
            "testReturnAllCardsReturnsExpectedResultWhenStateIsPopulated",
            "testReturnAllCardsThrowsDatabaseErrorWhenStoredStateIsInvalid",
            "testReturnAllCardsReturnsEmptyResultWhenStateIsEmpty",
            "testReturnAllCardsParameterizedStateMatrix",
        ])
        code = generate_swift_code(insp, "App")
        for state in ("with populated state", "with an unreadable entry", "with empty state"):
            self.assertIn(f"<#Database {state}#>", code)
        self.assertIn("makeSUT: @Sendable () -> Database, expected: [String]", code)
        self.assertNotIn("unreadable entry#> }", code)  # throwing unit: that row lives in the tier-2 test

    def test_private_functions_not_proposed(self):
        # Why: @testable import can't reach private symbols, so generated tests would not compile.
        names = {i.function_name for i in inspect_swift_file(DATABASE, "App/Database.swift")}
        self.assertNotIn("credentialsFromDict", names)
        self.assertIn("returnAllCards", names)


if __name__ == "__main__":
    unittest.main()
