#!/usr/bin/env python3
"""
test_js_analyzer.py

Unit tests for the JavaScript / TypeScript support in js_analyzer.py and scan_project.py.
"""

import tempfile
import unittest
from pathlib import Path

from js_analyzer import JsFileAnalyzer, mask_source
from scan_project import ProjectScanner


def analyze(code: str) -> JsFileAnalyzer:
    return JsFileAnalyzer(code).analyze()


def function(analyzer: JsFileAnalyzer, name: str):
    return next(fn for fn in analyzer.functions if fn.name == name)


class TestMasking(unittest.TestCase):
    def test_comments_strings_and_regexes_are_blanked(self):
        src = "const a = 'if {'; // if {\n/* if { */ const r = /[{(]/g; const b = a / 2;"
        masked = mask_source(src)
        self.assertEqual(len(masked.code), len(src))
        self.assertNotIn("if", masked.code)
        self.assertNotIn("{", masked.code)
        self.assertIn("a / 2", masked.code)

    def test_template_interpolation_stays_code(self):
        masked = mask_source("const s = `x ${a ?? '}'} y`;")
        self.assertIn("a ??", masked.code)
        self.assertNotIn("}", masked.code.replace("${", ""))
        self.assertEqual(list(masked.strings.values())[-1], None)

    def test_jsx_closing_tag_and_apostrophe_dont_break_brackets(self):
        analyzer = analyze("const A = () => (\n  <p>Don't</p>\n);\nfunction b() {\n  return 1;\n}\n")
        self.assertEqual((function(analyzer, "A").start_line, function(analyzer, "A").end_line), (1, 3))
        self.assertEqual(function(analyzer, "b").end_line, 6)


class TestFunctions(unittest.TestCase):
    def test_declarations_arrows_and_methods(self):
        analyzer = analyze(
            "export function add(a: number, b: number): number { return a + b; }\n"
            "const sq = x => { return x * x; };\n"
            "const C = ({ title }: Props) => (<div>{title}</div>);\n"
            "class Store<T> extends Base {\n"
            "  constructor(private api: Api) { super(); }\n"
            "  async load<K>(id: K): Promise<T[]> { return []; }\n"
            "  handle = (e: Event) => { this.load(e); };\n"
            "}\n"
            "items.map((i) => { return i; });\n"
        )
        names = {fn.name: fn for fn in analyzer.functions}
        self.assertEqual(set(names), {"add", "sq", "C", "constructor", "load", "handle"})
        self.assertEqual(names["add"].param_count, 2)
        self.assertEqual(names["C"].param_count, 1)
        self.assertTrue(names["load"].is_method)
        self.assertEqual(names["load"].parent, "Store")
        self.assertEqual(analyzer.types[0].name, "Store")
        self.assertEqual(analyzer.types[0].method_count, 3)

    def test_signatures_without_body_and_control_flow_are_not_functions(self):
        analyzer = analyze(
            "function f(a: string): void;\n"
            "interface I { m(a: number): void; }\n"
            "if (x) { y(); }\n"
            "switch (x) { case (1): { break; } }\n"
        )
        self.assertEqual(analyzer.functions, [])

    def test_complexity(self):
        analyzer = analyze(
            "function f(a) {\n"
            "  if (a && b || c ?? d) {}\n"
            "  for (const x of y) { try {} catch (e) {} }\n"
            "  switch (a) { case 1: break; default: break; }\n"
            "  return a ? b : c?.d;\n"
            "}\n"
        )
        # 1 + if + && + || + ?? + for + catch + case + ternary
        self.assertEqual(function(analyzer, "f").complexity, 9)

    def test_literal_tuples(self):
        analyzer = analyze("const COLS = ['name', \"email\", `phone`];")
        self.assertEqual(analyzer.literal_tuples, [(("email", "name", "phone"), 1)])


class TestScanner(unittest.TestCase):
    def test_scans_js_and_ts_and_skips_tests_and_declarations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = "".join(f"  const v{i} = a + {i};\n" for i in range(30))
            (root / "big.ts").write_text(f"export function big(a: number) {{\n{body}}}\n")
            (root / "small.jsx").write_text("const S = () => (<div />);\n")
            (root / "big.test.ts").write_text(f"function t() {{\n{body}}}\n")
            (root / "types.d.ts").write_text("declare function x(): void;\n")
            scanner = ProjectScanner(root, exclude_tests=True, languages=["javascript", "typescript"])
            scanner.scan()
            self.assertEqual({fn.function_name for fn in scanner.all_functions}, {"big", "S"})
            self.assertEqual(next(fn for fn in scanner.all_functions if fn.function_name == "big").line_count, 32)


if __name__ == "__main__":
    unittest.main()
