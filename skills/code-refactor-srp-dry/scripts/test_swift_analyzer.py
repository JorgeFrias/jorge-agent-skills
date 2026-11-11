#!/usr/bin/env python3
"""
test_swift_analyzer.py

Unit tests for the Swift support in swift_analyzer.py and scan_project.py.
"""

import tempfile
import unittest
from pathlib import Path

from swift_analyzer import SwiftFileAnalyzer, mask_source
from scan_project import ProjectScanner


def analyze(code: str) -> SwiftFileAnalyzer:
    return SwiftFileAnalyzer(code).analyze()


def function(analyzer: SwiftFileAnalyzer, name: str):
    return next(fn for fn in analyzer.functions if fn.name == name)


class TestMasking(unittest.TestCase):
    def test_comments_and_strings_are_blanked_with_offsets_kept(self):
        src = 'let a = "if { }" // if {\n/* if /* nested */ { */ let b = 1'
        masked = mask_source(src)
        self.assertEqual(len(masked.code), len(src))
        self.assertNotIn("if", masked.code)
        self.assertNotIn("{", masked.code)
        self.assertIn("let b = 1", masked.code)
        self.assertIn('"if { }"', masked.no_comments)

    def test_interpolation_stays_code(self):
        masked = mask_source('let s = "x \\(a ?? b) y"')
        self.assertIn("a ?? b", masked.code)
        self.assertEqual(list(masked.strings.values()), [None])

    def test_multiline_and_raw_strings(self):
        src = 'let a = """\n{ if\n"""\nlet b = #"say "hi" {"#\nlet c = 1'
        masked = mask_source(src)
        self.assertNotIn("{", masked.code)
        self.assertIn("let c = 1", masked.code)
        self.assertEqual(masked.code.count("\n"), src.count("\n"))


class TestDeclarations(unittest.TestCase):
    CODE = '''
protocol Store {
    func load() -> Int
    var name: String { get set }
}

final class Manager: ObservableObject {
    @Published var items: [String] = []
    var count: Int {
        items.count
    }

    init(store: Store, now: @escaping () -> Date = { Date() }, map: [String: Int] = [:]) {
        self.store = store
    }

    class func make() -> Manager { Manager(store: S()) }

    func run(_ a: Int, b: Result<Int, Error>) throws -> Int {
        func helper() -> Int { 1 }
        if a > 0 && b != nil {
            return helper()
        }
        return a > 1 ? 1 : 2
    }
}

struct Screen: View {
    var body: some View {
        Text("Hi")
    }
}
'''

    def setUp(self):
        self.analyzer = analyze(self.CODE)

    def test_finds_functions_and_computed_properties_only(self):
        names = sorted(fn.name for fn in self.analyzer.functions)
        # Protocol requirements, stored properties and the `{ Date() }` default value aren't functions.
        self.assertEqual(names, ["body", "count", "helper", "init", "make", "run"])

    def test_parameter_counts(self):
        self.assertEqual(function(self.analyzer, "init").param_count, 3)
        self.assertEqual(function(self.analyzer, "run").param_count, 2)
        self.assertEqual(function(self.analyzer, "make").param_count, 0)

    def test_line_ranges_and_parents(self):
        run = function(self.analyzer, "run")
        self.assertEqual(run.line_count, 7)
        self.assertEqual(run.parent, "Manager")
        self.assertTrue(run.is_method)
        helper = function(self.analyzer, "helper")
        self.assertEqual(helper.parent, "Manager.run")
        self.assertFalse(helper.is_method)

    def test_complexity(self):
        # 1 + if + && + ternary
        self.assertEqual(function(self.analyzer, "run").complexity, 4)
        self.assertEqual(function(self.analyzer, "count").complexity, 1)

    def test_view_builders_are_marked(self):
        self.assertTrue(function(self.analyzer, "body").returns_some_view)
        self.assertFalse(function(self.analyzer, "run").returns_some_view)

    def test_types_and_method_counts(self):
        types = {t.name: t for t in self.analyzer.types}
        self.assertEqual(set(types), {"Store", "Manager", "Screen"})
        self.assertEqual(types["Manager"].method_count, 3)  # init, make, run

    def test_calls_are_not_declarations(self):
        analyzer = analyze("struct A { init(x: Int) { self.init(); _ = B.init(y: 1) } }")
        self.assertEqual([fn.name for fn in analyzer.functions], ["init"])


class TestSwitchAndCatchComplexity(unittest.TestCase):
    def test_cases_catch_and_nil_coalescing(self):
        code = '''
func f(x: E) -> Int {
    switch x {
    case .a: return 1
    case .b, .c: return 2
    default: break
    }
    if case .a = x { return 3 }
    do { try g() } catch { return 4 }
    #if DEBUG
    #endif
    return y ?? 0
}
'''
        # 1 + case a + case b + if (the `case` after `if` isn't counted again) + catch + ?? = 6
        self.assertEqual(function(analyze(code), "f").complexity, 6)


class TestLiteralsAndDuplicates(unittest.TestCase):
    def test_string_array_literals(self):
        analyzer = analyze('let a = ["x", "y", "z"]\nlet b = ["x", "\\(v)", "z"]\nlet c = ["x": "y"]')
        self.assertEqual(analyzer.literal_tuples, [(("x", "y", "z"), 1)])

    def test_normalized_lines_skip_comments_and_closers(self):
        analyzer = analyze("import Foo\n// note\nlet a = 1\n    }\n})\nlet b = 2")
        self.assertEqual(analyzer.normalized_lines(), [(3, "let a = 1"), (6, "let b = 2")])


class TestProjectScannerSwift(unittest.TestCase):
    def test_scans_swift_and_skips_view_builders_and_tests(self):
        body = "\n".join(f'        Text("{i}")' for i in range(30))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "App").mkdir()
            (root / "AppTests").mkdir()
            (root / "App" / "Screen.swift").write_text(f"struct Screen: View {{\n    var body: some View {{\n{body}\n    }}\n}}\n")
            (root / "AppTests" / "ScreenTests.swift").write_text("func testA() {}\n")
            (root / "tool.py").write_text("def f():\n    return 1\n")

            scanner = ProjectScanner(root, exclude_tests=True, languages=["swift"])
            scanner.scan()
            self.assertEqual(list(scanner.file_reports), ["App/Screen.swift"])
            self.assertEqual(scanner.get_summary()["srp_line_violations"], 1)

            skipping = ProjectScanner(root, exclude_tests=True, languages=["swift"], skip_view_builders=True)
            skipping.scan()
            self.assertEqual(skipping.get_summary()["srp_line_violations"], 0)


if __name__ == "__main__":
    unittest.main()
