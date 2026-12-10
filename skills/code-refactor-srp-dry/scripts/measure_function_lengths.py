#!/usr/bin/env python3
"""
measure_function_lengths.py

Utility to measure function, method, and class line counts in Python (`ast`), Swift (swift_analyzer.py)
and JavaScript / TypeScript (js_analyzer.py) files.
Flags functions exceeding a configurable threshold (default: 25 lines) to assist in
identifying Single Responsibility Principle (SRP) violations.

Usage:
    python measure_function_lengths.py path/to/file.py [--max-lines 25]
    python measure_function_lengths.py path/to/File.swift [--max-lines 25]
    python measure_function_lengths.py path/to/Component.tsx [--max-lines 25]
"""

import ast
import argparse
import sys
from pathlib import Path


def _python_functions(content: str, file_path: Path) -> list:
    tree = ast.parse(content, filename=str(file_path))
    return [
        (node.name, node.lineno, node.end_lineno, (node.end_lineno - node.lineno) + 1)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def _brace_functions(content: str, file_path: Path) -> list:
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from js_analyzer import JsFileAnalyzer
    from swift_analyzer import SwiftFileAnalyzer

    analyzer_class = SwiftFileAnalyzer if file_path.suffix == ".swift" else JsFileAnalyzer
    analyzer = analyzer_class(content).analyze()
    return [
        (f"{fn.parent}.{fn.name}" if fn.parent else fn.name, fn.start_line, fn.end_line, fn.line_count)
        for fn in analyzer.functions
    ]


def analyze_file(file_path: Path, max_lines: int = 25) -> int:
    try:
        content = file_path.read_text(encoding="utf-8")
        if file_path.suffix in (".swift", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"):
            functions = _brace_functions(content, file_path)
        else:
            functions = _python_functions(content, file_path)
    except Exception as e:
        print(f"Error parsing {file_path}: {e}", file=sys.stderr)
        return 1

    # Sort by start line number
    functions.sort(key=lambda x: x[1])

    print(f"\nFunction Length Analysis: {file_path}")
    print(f"{'Function Name':<42} {'Lines':<8} {'Range':<15} {'Status'}")
    print("-" * 75)

    violations = 0
    for name, start, end, length in functions:
        status = "OK"
        if length > max_lines:
            status = f"EXCEEDS ({length} > {max_lines})"
            violations += 1
        print(f"{name[:41]:<42} {length:<8} {f'L{start}-L{end}':<15} {status}")

    print("-" * 75)
    print(f"Total Functions: {len(functions)} | Functions Exceeding {max_lines} Lines: {violations}\n")
    return violations


def analyze_directory(dir_path: Path, max_lines: int = 25) -> int:
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from scan_project import ProjectScanner, format_text_output
    scanner = ProjectScanner(root_path=dir_path, max_lines=max_lines)
    scanner.scan()
    print(format_text_output(scanner, top_n=10))
    summary = scanner.get_summary()
    return summary["srp_line_violations"]


def main():
    parser = argparse.ArgumentParser(
        description="Analyze function line counts for SRP compliance across files or directories."
    )
    parser.add_argument("path", type=Path, help="Path to a Python, Swift, JavaScript or TypeScript file, or a directory to analyze")
    parser.add_argument("--max-lines", type=int, default=25, help="Line count threshold (default: 25)")
    args = parser.parse_args()

    if not args.path.exists():
        print(f"Path not found: {args.path}", file=sys.stderr)
        sys.exit(1)

    if args.path.is_dir():
        violations = analyze_directory(args.path, max_lines=args.max_lines)
    else:
        violations = analyze_file(args.path, max_lines=args.max_lines)

    sys.exit(0 if violations == 0 else 1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    main()
