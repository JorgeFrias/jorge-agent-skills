#!/usr/bin/env python3
"""
test_swift_coverage.py

Unit tests for the Swift side of scan_test_coverage.py (swift_coverage.py).
Naming: test_<unit>_<condition>_<expected_outcome>, each with a one-line 'why' comment.
"""

import os
import tempfile
import unittest
from pathlib import Path

from propose_test_schema import generate_markdown, generate_swift_code, inspect_swift_file
from scan_test_coverage import CodebaseCoverageScanner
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
        self.assertIn("(input: Cart, expected: Int)", total_code)

    def test_markdown_reports_void_for_swift_functions_without_return(self):
        # Why: `Any` is a Python-ism; Swift readers expect `Void`.
        md = generate_markdown([self._inspect("init")], "App/Cart.swift")
        self.assertIn("- **Returns**: `Void`", md)


if __name__ == "__main__":
    unittest.main()
