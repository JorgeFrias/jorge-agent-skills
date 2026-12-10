#!/usr/bin/env python3
"""
scan_project.py

Whole-project scanner for Single Responsibility Principle (SRP) and Don't Repeat Yourself (DRY)
improvement opportunities.

Analyzes Python, Swift, JavaScript and TypeScript codebases for:
- SRP Violations: Bloated functions, high cyclomatic complexity, argument overload, class bloat.
- DRY Violations: Duplicate code blocks (token/line window hashing), duplicate literal collections.
- Hotspot Ranking: Scores files and functions to prioritize refactoring candidates.

Usage:
    python scan_project.py [path] [options]

Examples:
    python scan_project.py
    python scan_project.py api/ --exclude-tests --top 10
    python scan_project.py api/ --format markdown > refactor_audit.md
    python scan_project.py api/ --format json
    python scan_project.py App/ --lang swift --exclude-tests --skip-view-builders

Swift files are parsed by swift_analyzer.py and JavaScript/TypeScript files by js_analyzer.py (dependency-free
lexers and bracket parsers), Python files by `ast`.
"""

import ast
import argparse
import fnmatch
import hashlib
import json
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from swift_analyzer import SwiftFileAnalyzer  # noqa: E402
from js_analyzer import JsFileAnalyzer  # noqa: E402

# Source file extension -> language name.
LANGUAGE_EXTENSIONS = {
    ".py": "python",
    ".swift": "swift",
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs"), "javascript"),
    **dict.fromkeys((".ts", ".tsx", ".mts", ".cts"), "typescript"),
}


# Default directories and file patterns to ignore
DEFAULT_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "venv2",
    "env",
    ".env",
    "node_modules",
    "bower_components",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "build",
    "dist",
    "playwright-report",
    "test-results",
    "doc_output",
    "output",
    ".gemini",
    ".agent",
    "versions",  # Alembic migration versions
    # Swift / Xcode
    ".build",
    ".swiftpm",
    "DerivedData",
    "Pods",
    "Carthage",
    "xcuserdata",
    # JavaScript / TypeScript
    ".next",
    ".nuxt",
    "coverage",
}

# Directories whose name ends with one of these are bundles, not source folders.
DEFAULT_IGNORED_DIR_SUFFIXES = (".xcodeproj", ".xcworkspace", ".xcassets", ".playground")

DEFAULT_IGNORED_FILE_PATTERNS = {
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*.min.js",
    "*.d.ts",
    "*.map",
}


@dataclass
class FunctionMetric:
    file_path: str
    function_name: str
    start_line: int
    end_line: int
    line_count: int
    complexity: int
    param_count: int
    is_method: bool = False
    parent_class: Optional[str] = None
    # "function" for Python; "func", "init", "deinit", "subscript" or "property" (computed) for Swift;
    # "function", "arrow" or "method" for JavaScript / TypeScript.
    kind: str = "function"
    # Swift: returns `some View` (a SwiftUI body or view builder). See `--skip-view-builders`.
    is_view_builder: bool = False

    @property
    def display_name(self) -> str:
        if self.parent_class:
            return f"{self.parent_class}.{self.function_name}"
        return self.function_name


@dataclass
class ClassMetric:
    file_path: str
    class_name: str
    start_line: int
    end_line: int
    line_count: int
    method_count: int


@dataclass
class DuplicateOccurrence:
    file_path: str
    start_line: int
    end_line: int
    line_count: int


@dataclass
class DuplicateBlock:
    hash_id: str
    line_count: int
    sample_content: str
    occurrences: List[DuplicateOccurrence] = field(default_factory=list)


@dataclass
class DuplicateLiteral:
    literal_tuple: Tuple[str, ...]
    locations: List[Tuple[str, int]]  # (file_path, line_number)


@dataclass
class FileReport:
    file_path: str
    total_lines: int
    function_metrics: List[FunctionMetric] = field(default_factory=list)
    class_metrics: List[ClassMetric] = field(default_factory=list)
    srp_line_violations: int = 0
    srp_complexity_violations: int = 0
    srp_param_violations: int = 0
    dry_duplicate_lines: int = 0
    refactor_score: float = 0.0
    # Other paths with byte-identical content (intentional copies of a shared helper), counted once here.
    identical_copies: List[str] = field(default_factory=list)


class ComplexityVisitor(ast.NodeVisitor):
    """Calculates cyclomatic complexity (McCabe) of an AST node."""

    def __init__(self):
        self.complexity = 1

    def visit_If(self, node: ast.If) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.complexity += 1
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        # Each extra operand adds 1 branching decision: len(values) - 1
        self.complexity += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        # Comprehensions can have multiple `if` clauses
        self.complexity += len(node.ifs)
        self.generic_visit(node)


def calculate_cyclomatic_complexity(node: ast.AST) -> int:
    visitor = ComplexityVisitor()
    visitor.visit(node)
    return visitor.complexity


def count_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool = False) -> int:
    args = node.args
    total = len(args.args) + len(args.posonlyargs) + len(args.kwonlyargs)
    if args.vararg:
        total += 1
    if args.kwarg:
        total += 1

    # Ignore self / cls for methods
    if is_method and args.args and args.args[0].arg in ("self", "cls"):
        total -= 1
    return total


class CodeASTAnalyzer:
    """Parses a Python file AST to extract function, class, and literal metrics."""

    def __init__(self, file_path: Path, relative_path: str):
        self.file_path = file_path
        self.relative_path = relative_path
        self.functions: List[FunctionMetric] = []
        self.classes: List[ClassMetric] = []
        self.literal_tuples: List[Tuple[Tuple[str, ...], int]] = []
        self.error: Optional[str] = None
        self.content: str = ""

    def analyze(self) -> bool:
        try:
            self.content = self.file_path.read_text(encoding="utf-8")
            tree = ast.parse(self.content, filename=str(self.file_path))
        except Exception as e:
            self.error = str(e)
            return False

        self._extract_metrics(tree)
        return True

    def _extract_metrics(self, tree: ast.AST) -> None:
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                self._process_class(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._process_function(node, parent_class=None)

        self._extract_literal_tuples(tree)

    def _process_class(self, class_node: ast.ClassDef) -> None:
        start_line = class_node.lineno
        end_line = getattr(class_node, "end_lineno", start_line)
        line_count = (end_line - start_line) + 1

        methods = 0
        for item in class_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                methods += 1
                self._process_function(item, parent_class=class_node.name)

        self.classes.append(
            ClassMetric(
                file_path=self.relative_path,
                class_name=class_node.name,
                start_line=start_line,
                end_line=end_line,
                line_count=line_count,
                method_count=methods,
            )
        )

    def _process_function(
        self,
        func_node: ast.FunctionDef | ast.AsyncFunctionDef,
        parent_class: Optional[str] = None,
    ) -> None:
        start_line = func_node.lineno
        end_line = getattr(func_node, "end_lineno", start_line)
        line_count = (end_line - start_line) + 1
        is_method = parent_class is not None

        complexity = calculate_cyclomatic_complexity(func_node)
        param_count = count_parameters(func_node, is_method=is_method)

        self.functions.append(
            FunctionMetric(
                file_path=self.relative_path,
                function_name=func_node.name,
                start_line=start_line,
                end_line=end_line,
                line_count=line_count,
                complexity=complexity,
                param_count=param_count,
                is_method=is_method,
                parent_class=parent_class,
            )
        )

        # Look for nested functions inside this function
        for child in ast.walk(func_node):
            if child is not func_node and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                child_start = child.lineno
                child_end = getattr(child, "end_lineno", child_start)
                child_lines = (child_end - child_start) + 1
                child_complexity = calculate_cyclomatic_complexity(child)
                child_params = count_parameters(child, is_method=False)
                nested_parent = f"{parent_class}.{func_node.name}" if parent_class else func_node.name
                self.functions.append(
                    FunctionMetric(
                        file_path=self.relative_path,
                        function_name=child.name,
                        start_line=child_start,
                        end_line=child_end,
                        line_count=child_lines,
                        complexity=child_complexity,
                        param_count=child_params,
                        is_method=False,
                        parent_class=nested_parent,
                    )
                )

    def _extract_literal_tuples(self, tree: ast.AST) -> None:
        """Finds lists, tuples, or sets containing 3 or more string literals."""
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                literals: List[str] = []
                all_strings = True
                for elem in node.elts:
                    if isinstance(elem, ast.Constant) and isinstance(elem.value, str):
                        literals.append(elem.value)
                    else:
                        all_strings = False
                        break

                if all_strings and len(literals) >= 3:
                    # Sort strings to identify identical sets regardless of permutation
                    canon = tuple(sorted(s.strip() for s in literals if s.strip()))
                    if len(canon) >= 3:
                        self.literal_tuples.append((canon, node.lineno))

    def normalized_lines(self) -> List[Tuple[int, str]]:
        """Stripped lines for duplicate detection, without blank lines, comments and docstring markers."""
        result: List[Tuple[int, str]] = []
        for lineno, raw_line in enumerate(self.content.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or stripped in ('"""', "'''"):
                continue
            result.append((lineno, stripped))
        return result


class SwiftCodeAnalyzer:
    """Same interface as `CodeASTAnalyzer`, for a `.swift` file (see swift_analyzer.py)."""

    file_analyzer = SwiftFileAnalyzer

    def __init__(self, file_path: Path, relative_path: str):
        self.file_path = file_path
        self.relative_path = relative_path
        self.functions: List[FunctionMetric] = []
        self.classes: List[ClassMetric] = []
        self.literal_tuples: List[Tuple[Tuple[str, ...], int]] = []
        self.error: Optional[str] = None
        self.content: str = ""
        self._analyzer: Optional[SwiftFileAnalyzer] = None

    def analyze(self) -> bool:
        try:
            self.content = self.file_path.read_text(encoding="utf-8")
            self._analyzer = self.file_analyzer(self.content).analyze()
        except Exception as e:
            self.error = str(e)
            return False

        self.functions = [
            FunctionMetric(
                file_path=self.relative_path,
                function_name=fn.name,
                start_line=fn.start_line,
                end_line=fn.end_line,
                line_count=fn.line_count,
                complexity=fn.complexity,
                param_count=fn.param_count,
                is_method=fn.is_method,
                parent_class=fn.parent,
                kind=fn.kind,
                is_view_builder=fn.returns_some_view,
            )
            for fn in self._analyzer.functions
        ]
        self.classes = [
            ClassMetric(
                file_path=self.relative_path,
                class_name=t.name,
                start_line=t.start_line,
                end_line=t.end_line,
                line_count=t.line_count,
                method_count=t.method_count,
            )
            for t in self._analyzer.types
        ]
        self.literal_tuples = list(self._analyzer.literal_tuples)
        return True

    def normalized_lines(self) -> List[Tuple[int, str]]:
        return self._analyzer.normalized_lines() if self._analyzer else []


class JsCodeAnalyzer(SwiftCodeAnalyzer):
    """Same interface as `CodeASTAnalyzer`, for a JavaScript or TypeScript file (see js_analyzer.py)."""

    file_analyzer = JsFileAnalyzer


ANALYZERS = {"python": CodeASTAnalyzer, "swift": SwiftCodeAnalyzer, "javascript": JsCodeAnalyzer, "typescript": JsCodeAnalyzer}


class DuplicateCodeScanner:
    """Detects duplicated code blocks using normalized line-window hashing."""

    def __init__(self, min_lines: int = 6):
        self.min_lines = min_lines
        # Map: window_hash -> list of (file_path, start_line, end_line, lines_snippet)
        self.window_map: Dict[str, List[Tuple[str, int, int, str]]] = defaultdict(list)
        # Processed file normalized lines: file_path -> list of (original_line_num, normalized_text)
        self.file_normalized_lines: Dict[str, List[Tuple[int, str]]] = {}

    def add_file(
        self,
        relative_path: str,
        content: str,
        normalized_lines: Optional[List[Tuple[int, str]]] = None,
    ) -> None:
        """`normalized_lines` are the (line number, stripped text) pairs to compare, without comments. When omitted,
        Python rules are used."""
        lines = content.splitlines()
        if normalized_lines is None:
            normalized_lines = []
            for lineno, raw_line in enumerate(lines, start=1):
                stripped = raw_line.strip()
                # Ignore empty lines, docstring markers, and comments
                if not stripped or stripped.startswith("#") or stripped in ('"""', "'''"):
                    continue
                normalized_lines.append((lineno, stripped))

        self.file_normalized_lines[relative_path] = normalized_lines

        if len(normalized_lines) < self.min_lines:
            return

        # Slide a window of min_lines over the normalized lines
        for i in range(len(normalized_lines) - self.min_lines + 1):
            window = normalized_lines[i : i + self.min_lines]
            combined_text = "\n".join(item[1] for item in window)
            h = hashlib.md5(combined_text.encode("utf-8")).hexdigest()

            start_lineno = window[0][0]
            end_lineno = window[-1][0]
            snippet = "\n".join(lines[start_lineno - 1 : end_lineno])
            self.window_map[h].append((relative_path, start_lineno, end_lineno, snippet))

    def get_duplicates(self) -> List[DuplicateBlock]:
        duplicates: List[DuplicateBlock] = []

        for h, occurrences in self.window_map.items():
            # Filter occurrences to unique files or distinct non-overlapping line ranges
            unique_occ: List[DuplicateOccurrence] = []
            seen_spans: Set[Tuple[str, int]] = set()

            for fpath, s_line, e_line, _ in occurrences:
                span_key = (fpath, s_line)
                if span_key not in seen_spans:
                    seen_spans.add(span_key)
                    unique_occ.append(
                        DuplicateOccurrence(
                            file_path=fpath,
                            start_line=s_line,
                            end_line=e_line,
                            line_count=(e_line - s_line) + 1,
                        )
                    )

            if len(unique_occ) > 1:
                sample = occurrences[0][3]
                duplicates.append(
                    DuplicateBlock(
                        hash_id=h,
                        line_count=self.min_lines,
                        sample_content=sample,
                        occurrences=unique_occ,
                    )
                )

        # Merge overlapping/adjacent duplicate blocks for cleaner reporting
        return self._merge_consecutive_duplicates(duplicates)

    def _merge_consecutive_duplicates(self, duplicates: List[DuplicateBlock]) -> List[DuplicateBlock]:
        """Merges consecutive window matches that describe the same extended clone."""
        if not duplicates:
            return []

        # Sort duplicates by first occurrence file and line
        duplicates.sort(key=lambda d: (d.occurrences[0].file_path, d.occurrences[0].start_line))
        merged: List[DuplicateBlock] = []

        for block in duplicates:
            if not merged:
                merged.append(block)
                continue

            last = merged[-1]
            # Check if current block is an extension of the last block across all occurrences
            can_merge = (
                len(last.occurrences) == len(block.occurrences)
                and all(
                    l_occ.file_path == b_occ.file_path
                    and (b_occ.start_line <= l_occ.end_line + 2)
                    for l_occ, b_occ in zip(last.occurrences, block.occurrences)
                )
            )

            if can_merge:
                # Extend end lines
                for l_occ, b_occ in zip(last.occurrences, block.occurrences):
                    l_occ.end_line = max(l_occ.end_line, b_occ.end_line)
                    l_occ.line_count = (l_occ.end_line - l_occ.start_line) + 1
                last.line_count = last.occurrences[0].line_count
            else:
                merged.append(block)

        # Sort by total impact: line_count * occurrences
        merged.sort(key=lambda d: (d.line_count * len(d.occurrences)), reverse=True)
        return merged


class ProjectScanner:
    """Coordinates full codebase traversal, SRP metrics, and DRY detection."""

    def __init__(
        self,
        root_path: Path,
        max_lines: int = 25,
        max_complexity: int = 8,
        max_params: int = 6,
        min_duplicate_lines: int = 6,
        exclude_patterns: Optional[List[str]] = None,
        exclude_tests: bool = False,
        only_tests: bool = False,
        languages: Optional[List[str]] = None,
        skip_view_builders: bool = False,
    ):
        self.root_path = root_path.resolve()
        self.max_lines = max_lines
        self.max_complexity = max_complexity
        self.max_params = max_params
        self.min_duplicate_lines = min_duplicate_lines
        self.exclude_patterns = exclude_patterns or []
        self.exclude_tests = exclude_tests
        self.only_tests = only_tests
        # Languages to scan; all supported ones by default.
        self.languages = set(languages or LANGUAGE_EXTENSIONS.values())
        # Leave SwiftUI bodies and view builders out of the SRP metrics (they still count for duplicates).
        self.skip_view_builders = skip_view_builders

        self.file_reports: Dict[str, FileReport] = {}
        self.all_functions: List[FunctionMetric] = []
        self.all_classes: List[ClassMetric] = []
        self.duplicate_scanner = DuplicateCodeScanner(min_lines=min_duplicate_lines)
        self.literal_map: Dict[Tuple[str, ...], List[Tuple[str, int]]] = defaultdict(list)
        self.parse_errors: List[Tuple[str, str]] = []
        self.identical_files: Dict[str, List[str]] = {}  # first path -> later paths with the same bytes

    def should_ignore_path(self, path: Path) -> bool:
        rel_str = path.relative_to(self.root_path).as_posix() if path != self.root_path else "."
        parts = set(path.parts)

        # Check default ignored directories
        if any(ignored in parts for ignored in DEFAULT_IGNORED_DIRS):
            return True
        if any(part.endswith(DEFAULT_IGNORED_DIR_SUFFIXES) for part in path.parts):
            return True

        # Check filename patterns
        for pat in DEFAULT_IGNORED_FILE_PATTERNS:
            if fnmatch.fnmatch(path.name, pat):
                return True

        # Custom excludes
        for pattern in self.exclude_patterns:
            if fnmatch.fnmatch(rel_str, pattern) or fnmatch.fnmatch(path.name, pattern):
                return True

        # Test filtering
        is_test = (
            path.name.startswith("test_")
            or path.name.endswith("_test.py")
            or "tests" in parts
            or "test" in parts
            # Swift / Xcode: `FooTests.swift`, `MyAppTests/`, `MyAppUITests/`
            or path.name.endswith(("Tests.swift", "Test.swift"))
            or any(part.endswith("Tests") for part in path.parts)
            # JavaScript / TypeScript: `foo.test.ts`, `foo.spec.jsx`, `__tests__/`
            or ".test." in path.name
            or ".spec." in path.name
            or "__tests__" in parts
        )
        if self.exclude_tests and is_test:
            return True
        if self.only_tests and not is_test:
            return True

        return False

    def language_of(self, path: Path) -> Optional[str]:
        language = LANGUAGE_EXTENSIONS.get(path.suffix)
        return language if language in self.languages else None

    def collect_source_files(self) -> List[Path]:
        if self.root_path.is_file():
            return [self.root_path] if self.language_of(self.root_path) else []
        source_files: List[Path] = []
        for root, dirs, files in os.walk(self.root_path):
            # Prune ignored directories in-place for fast traversal
            dirs[:] = sorted(d for d in dirs if not self.should_ignore_path(Path(root) / d))  # stable order: the first copy is kept
            for file_name in sorted(files):
                file_path = Path(root) / file_name
                if self.language_of(file_path) and not self.should_ignore_path(file_path):
                    source_files.append(file_path)
        return source_files

    def scan(self) -> None:
        first_by_digest: Dict[str, str] = {}
        for fpath in self.collect_source_files():
            try:
                rel_path = fpath.relative_to(self.root_path).as_posix()
            except ValueError:
                rel_path = str(fpath)
            if rel_path == ".":
                rel_path = fpath.name

            # Fold byte-identical files into one entry, so N copies of a helper don't count N times.
            try:
                data = fpath.read_bytes()
            except OSError:
                data = b""  # the analyzer reports the read error
            # empty or whitespace-only files (empty `__init__.py`) aren't copies of anything
            digest = hashlib.sha256(data).hexdigest() if data.strip() else None
            if digest in first_by_digest:
                self.identical_files.setdefault(first_by_digest[digest], []).append(rel_path)
                continue
            if digest:
                first_by_digest[digest] = rel_path

            analyzer = ANALYZERS[self.language_of(fpath)](fpath, rel_path)
            if not analyzer.analyze():
                self.parse_errors.append((rel_path, analyzer.error or "Unknown error"))
                continue

            # Pass content to duplicate code scanner
            self.duplicate_scanner.add_file(rel_path, analyzer.content, analyzer.normalized_lines())

            # Collect literal tuples
            for lit_tuple, lineno in analyzer.literal_tuples:
                self.literal_map[lit_tuple].append((rel_path, lineno))

            # Store metrics
            functions = analyzer.functions
            if self.skip_view_builders:
                functions = [fn for fn in functions if not fn.is_view_builder]
            self.all_functions.extend(functions)
            self.all_classes.extend(analyzer.classes)

            # Build file report
            total_lines = len(analyzer.content.splitlines())
            srp_lines = sum(1 for fn in functions if fn.line_count > self.max_lines)
            srp_comp = sum(1 for fn in functions if fn.complexity > self.max_complexity)
            srp_params = sum(1 for fn in functions if fn.param_count > self.max_params)

            self.file_reports[rel_path] = FileReport(
                file_path=rel_path,
                total_lines=total_lines,
                function_metrics=functions,
                class_metrics=analyzer.classes,
                srp_line_violations=srp_lines,
                srp_complexity_violations=srp_comp,
                srp_param_violations=srp_params,
            )

        for first, copies in self.identical_files.items():
            if first in self.file_reports:
                self.file_reports[first].identical_copies = copies

        # Process duplicates and assign to file reports
        duplicates = self.duplicate_scanner.get_duplicates()
        file_dup_lines: Dict[str, int] = defaultdict(int)
        for dup in duplicates:
            for occ in dup.occurrences:
                file_dup_lines[occ.file_path] += occ.line_count

        # Compute Refactoring Priority Scores for each file
        for rel_path, report in self.file_reports.items():
            report.dry_duplicate_lines = file_dup_lines.get(rel_path, 0)
            # Weighted formula: line violations + complexity violations + duplicate lines + param violations
            excess_lines = sum(
                max(0, fn.line_count - self.max_lines) for fn in report.function_metrics
            )
            excess_comp = sum(
                max(0, fn.complexity - self.max_complexity) for fn in report.function_metrics
            )

            report.refactor_score = round(
                (report.srp_line_violations * 3.0)
                + (excess_lines * 0.2)
                + (report.srp_complexity_violations * 4.0)
                + (excess_comp * 0.5)
                + (report.srp_param_violations * 2.0)
                + (report.dry_duplicate_lines * 0.4),
                1,
            )

    def get_summary(self) -> Dict[str, Any]:
        total_files = len(self.file_reports)
        total_functions = len(self.all_functions)
        srp_line_viol = sum(1 for fn in self.all_functions if fn.line_count > self.max_lines)
        srp_comp_viol = sum(1 for fn in self.all_functions if fn.complexity > self.max_complexity)
        srp_param_viol = sum(1 for fn in self.all_functions if fn.param_count > self.max_params)
        duplicates = self.duplicate_scanner.get_duplicates()
        total_dup_occurrences = sum(len(d.occurrences) for d in duplicates)

        duplicate_literals = [
            DuplicateLiteral(literal_tuple=tup, locations=locs)
            for tup, locs in self.literal_map.items()
            if len(set(f for f, _ in locs)) > 1 or len(locs) >= 3
        ]

        clean_functions = total_functions - sum(
            1
            for fn in self.all_functions
            if fn.line_count > self.max_lines
            or fn.complexity > self.max_complexity
            or fn.param_count > self.max_params
        )
        health_score = round((clean_functions / total_functions * 100), 1) if total_functions else 100.0

        return {
            "total_files": total_files,
            "total_functions": total_functions,
            "clean_functions": clean_functions,
            "health_score": health_score,
            "srp_line_violations": srp_line_viol,
            "srp_complexity_violations": srp_comp_viol,
            "srp_param_violations": srp_param_viol,
            "duplicate_blocks_count": len(duplicates),
            "duplicate_block_occurrences": total_dup_occurrences,
            "duplicate_literals_count": len(duplicate_literals),
            "parse_errors_count": len(self.parse_errors),
            "identical_copies_folded": sum(len(c) for c in self.identical_files.values()),
        }

    def get_top_hotspots(self, top_n: int = 10) -> List[FileReport]:
        sorted_files = sorted(
            self.file_reports.values(), key=lambda r: r.refactor_score, reverse=True
        )
        return [r for r in sorted_files if r.refactor_score > 0][:top_n]

    def get_top_srp_offenders(self, top_n: int = 10) -> List[FunctionMetric]:
        sorted_fns = sorted(
            self.all_functions,
            key=lambda fn: (fn.line_count > self.max_lines, fn.line_count, fn.complexity),
            reverse=True,
        )
        return [fn for fn in sorted_fns if fn.line_count > self.max_lines][:top_n]

    def get_top_complexity_offenders(self, top_n: int = 10) -> List[FunctionMetric]:
        sorted_fns = sorted(
            self.all_functions,
            key=lambda fn: (fn.complexity > self.max_complexity, fn.complexity, fn.line_count),
            reverse=True,
        )
        return [fn for fn in sorted_fns if fn.complexity > self.max_complexity][:top_n]

    def get_top_duplicates(self, top_n: int = 10) -> List[DuplicateBlock]:
        duplicates = self.duplicate_scanner.get_duplicates()
        return duplicates[:top_n]

    def get_duplicate_literals(self, top_n: int = 10) -> List[DuplicateLiteral]:
        items = [
            DuplicateLiteral(literal_tuple=tup, locations=locs)
            for tup, locs in self.literal_map.items()
            if len(set(f for f, _ in locs)) > 1 or len(locs) >= 3
        ]
        items.sort(key=lambda d: len(d.locations) * len(d.literal_tuple), reverse=True)
        return items[:top_n]


# ----------------------------------------------------------------------
# Output Formatters
# ----------------------------------------------------------------------

def _copies_note(report: FileReport) -> str:
    n = len(report.identical_copies)
    return f" (+{n} identical {'copy' if n == 1 else 'copies'})" if n else ""


def format_text_output(scanner: ProjectScanner, top_n: int, summary_only: bool = False) -> str:
    summary = scanner.get_summary()
    hotspots = scanner.get_top_hotspots(top_n)
    srp_offenders = scanner.get_top_srp_offenders(top_n)
    complex_offenders = scanner.get_top_complexity_offenders(top_n)
    duplicates = scanner.get_top_duplicates(top_n)
    dup_literals = scanner.get_duplicate_literals(top_n)

    lines: List[str] = []
    lines.append("\n" + "=" * 80)
    lines.append("  PROJECT REFACTORING OPPORTUNITY SCAN (SRP & DRY)")
    lines.append("=" * 80)
    lines.append(f"Root Scanned: {scanner.root_path}")
    lines.append(f"Thresholds: Max Lines={scanner.max_lines} | Max Complexity={scanner.max_complexity} | Min Dup Lines={scanner.min_duplicate_lines}")
    lines.append("-" * 80)
    lines.append(f"Total Source Files:       {summary['total_files']:<6} | Project Health Score: {summary['health_score']}%")
    lines.append(f"Total Functions Analyzed: {summary['total_functions']:<6} | Clean Functions:      {summary['clean_functions']}")
    lines.append(f"SRP Line Count Violations: {summary['srp_line_violations']:<5} (>{scanner.max_lines} lines)")
    lines.append(f"SRP Complexity Violations: {summary['srp_complexity_violations']:<5} (CC > {scanner.max_complexity})")
    lines.append(f"DRY Duplicate Code Blocks: {summary['duplicate_blocks_count']:<5} ({summary['duplicate_block_occurrences']} occurrences)")
    lines.append(f"DRY Duplicate Literals:    {summary['duplicate_literals_count']:<5} (repeated schema tuples)")
    if summary["parse_errors_count"] > 0:
        lines.append(f"Parse Errors (Skipped):    {summary['parse_errors_count']}")
    if summary["identical_copies_folded"]:
        lines.append(f"Identical Copies Folded:   {summary['identical_copies_folded']:<5} (byte-identical files counted once)")
        for first, copies in sorted(scanner.identical_files.items()):
            lines.append(f"   {first} == {', '.join(copies)}")
    lines.append("-" * 80)

    # 1. Hotspot Files
    lines.append("\n TOP HOTSPOT FILES (Ranked by Refactoring Priority Score)")
    lines.append(f"{'Priority':<10} {'Score':<8} {'Lines':<8} {'Long Fns':<10} {'Complex':<9} {'Dup Lines':<10} {'File Path'}")
    lines.append("-" * 80)
    if not hotspots:
        lines.append("  No hotspot files found exceeding thresholds. Great job!")
    for idx, report in enumerate(hotspots, start=1):
        lines.append(
            f"#{idx:<9} {report.refactor_score:<8.1f} {report.total_lines:<8} "
            f"{report.srp_line_violations:<10} {report.srp_complexity_violations:<9} "
            f"{report.dry_duplicate_lines:<10} {report.file_path}{_copies_note(report)}"
        )

    if summary_only:
        lines.append("\n(Ran with --summary-only. Omitted detailed function and duplicate block breakdowns.)\n")
        return "\n".join(lines)

    # 2. Top Longest Functions (SRP Line Count)
    lines.append(f"\n TOP {len(srp_offenders)} LONGEST FUNCTIONS (SRP Candidates > {scanner.max_lines} lines)")
    lines.append(f"{'Function':<42} {'Lines':<8} {'CC':<5} {'Range':<15} {'File'}")
    lines.append("-" * 80)
    if not srp_offenders:
        lines.append("  All functions within line threshold.")
    for fn in srp_offenders:
        r_str = f"L{fn.start_line}-L{fn.end_line}"
        lines.append(f"{fn.display_name[:40]:<42} {fn.line_count:<8} {fn.complexity:<5} {r_str:<15} {fn.file_path}")

    # 3. Top Most Complex Functions (SRP Cyclomatic Complexity)
    lines.append(f"\n TOP {len(complex_offenders)} MOST COMPLEX FUNCTIONS (SRP Cyclomatic Complexity > {scanner.max_complexity})")
    lines.append(f"{'Function':<42} {'CC':<6} {'Lines':<7} {'Range':<15} {'File'}")
    lines.append("-" * 80)
    if not complex_offenders:
        lines.append("  All functions within complexity threshold.")
    for fn in complex_offenders:
        r_str = f"L{fn.start_line}-L{fn.end_line}"
        lines.append(f"{fn.display_name[:40]:<42} {fn.complexity:<6} {fn.line_count:<7} {r_str:<15} {fn.file_path}")

    # 4. Top Duplicate Code Blocks (DRY Candidates)
    lines.append(f"\n TOP {len(duplicates)} DUPLICATE CODE BLOCKS (DRY Candidates >= {scanner.min_duplicate_lines} lines)")
    lines.append("-" * 80)
    if not duplicates:
        lines.append("  No duplicated code blocks detected across scanned files.")
    for idx, dup in enumerate(duplicates, start=1):
        lines.append(f"\n[Duplicate Block #{idx}] ~{dup.line_count} lines across {len(dup.occurrences)} locations:")
        for occ in dup.occurrences:
            lines.append(f"   --> {occ.file_path}:L{occ.start_line}-L{occ.end_line} ({occ.line_count} lines)")
        # Show first 2 lines of snippet
        snippet_preview = "\n".join(dup.sample_content.splitlines()[:2])
        lines.append("   Snippet:")
        for s_line in snippet_preview.splitlines():
            lines.append(f"     | {s_line}")

    # 5. Repeated Literal Collections
    if dup_literals:
        lines.append(f"\n REPEATED SCHEMA / LITERAL COLLECTIONS (DRY Constants)")
        lines.append("-" * 80)
        for idx, lit in enumerate(dup_literals, start=1):
            sample = ", ".join(repr(s) for s in lit.literal_tuple[:4])
            if len(lit.literal_tuple) > 4:
                sample += f", ... (+{len(lit.literal_tuple)-4} more)"
            lines.append(f"#{idx} ({len(lit.literal_tuple)} items): ({sample})")
            for fpath, lno in lit.locations[:4]:
                lines.append(f"   --> {fpath}:L{lno}")
            if len(lit.locations) > 4:
                lines.append(f"   ... and {len(lit.locations)-4} more occurrences")

    lines.append("\n" + "=" * 80 + "\n")
    return "\n".join(lines)


def format_markdown_output(scanner: ProjectScanner, top_n: int, summary_only: bool = False) -> str:
    summary = scanner.get_summary()
    hotspots = scanner.get_top_hotspots(top_n)
    srp_offenders = scanner.get_top_srp_offenders(top_n)
    complex_offenders = scanner.get_top_complexity_offenders(top_n)
    duplicates = scanner.get_top_duplicates(top_n)
    dup_literals = scanner.get_duplicate_literals(top_n)

    lines: List[str] = []
    lines.append("# Codebase Refactoring Opportunity Report (SRP & DRY)")
    lines.append(f"\n> Scanned Directory: `{scanner.root_path}`  \n> Config: Max Lines = `{scanner.max_lines}`, Max Complexity = `{scanner.max_complexity}`, Min Duplicate Lines = `{scanner.min_duplicate_lines}`\n")

    lines.append("## Executive Summary\n")
    lines.append("| Metric | Value | Status / Note |")
    lines.append("|---|---|---|")
    lines.append(f"| **Project Health Score** | **{summary['health_score']}%** | Clean functions ratio |")
    lines.append(f"| Total Source Files | `{summary['total_files']}` | Analyzed |")
    lines.append(f"| Total Functions | `{summary['total_functions']}` | Parsed |")
    lines.append(f"| SRP Line Violations | `{summary['srp_line_violations']}` | Functions > {scanner.max_lines} lines |")
    lines.append(f"| SRP Complexity Violations | `{summary['srp_complexity_violations']}` | Cyclomatic Complexity > {scanner.max_complexity} |")
    lines.append(f"| DRY Duplicate Blocks | `{summary['duplicate_blocks_count']}` | Blocks with {summary['duplicate_block_occurrences']} total locations |")
    lines.append(f"| DRY Repeated Literals | `{summary['duplicate_literals_count']}` | Shared schema candidate tuples |")
    lines.append(f"| Identical Copies Folded | `{summary['identical_copies_folded']}` | Byte-identical files counted once |\n")

    lines.append("## Top Hotspot Files\n")
    lines.append("| Rank | File | Score | Total Lines | SRP Violations | High CC | Dup Lines |")
    lines.append("|---|---|---|---|---|---|---|")
    if not hotspots:
        lines.append("| - | *No hotspot files detected* | - | - | - | - | - |")
    for idx, report in enumerate(hotspots, start=1):
        lines.append(
            f"| #{idx} | [`{report.file_path}`](file://{scanner.root_path / report.file_path}){_copies_note(report)} | **{report.refactor_score}** | {report.total_lines} | {report.srp_line_violations} | {report.srp_complexity_violations} | {report.dry_duplicate_lines} |"
        )
    lines.append("")

    if not summary_only:
        lines.append(f"## Top {len(srp_offenders)} Longest Functions (SRP Candidates)\n")
        lines.append("| Function | Lines | CC | Location |")
        lines.append("|---|---|---|---|")
        for fn in srp_offenders:
            full_link = f"file://{scanner.root_path / fn.file_path}#L{fn.start_line}-L{fn.end_line}"
            lines.append(f"| `{fn.display_name}` | **{fn.line_count}** | {fn.complexity} | [`{fn.file_path}:L{fn.start_line}-L{fn.end_line}`]({full_link}) |")
        lines.append("")

        lines.append(f"## Top {len(complex_offenders)} Most Complex Functions (High Cyclomatic Complexity)\n")
        lines.append("| Function | CC | Lines | Location |")
        lines.append("|---|---|---|---|")
        for fn in complex_offenders:
            full_link = f"file://{scanner.root_path / fn.file_path}#L{fn.start_line}-L{fn.end_line}"
            lines.append(f"| `{fn.display_name}` | **{fn.complexity}** | {fn.line_count} | [`{fn.file_path}:L{fn.start_line}-L{fn.end_line}`]({full_link}) |")
        lines.append("")

        lines.append(f"## Top {len(duplicates)} Duplicate Code Clones (DRY Candidates)\n")
        if not duplicates:
            lines.append("*No duplicate code blocks detected.*\n")
        for idx, dup in enumerate(duplicates, start=1):
            lines.append(f"### Duplicate #{idx} (~{dup.line_count} lines across {len(dup.occurrences)} locations)\n")
            lines.append("**Locations:**")
            for occ in dup.occurrences:
                full_link = f"file://{scanner.root_path / occ.file_path}#L{occ.start_line}-L{occ.end_line}"
                lines.append(f"- [`{occ.file_path}:L{occ.start_line}-L{occ.end_line}`]({full_link}) ({occ.line_count} lines)")
            lines.append(f"\n```{LANGUAGE_EXTENSIONS.get(Path(dup.occurrences[0].file_path).suffix, '')}")
            lines.append(dup.sample_content.strip())
            lines.append("```\n")

        if dup_literals:
            lines.append("## Repeated Schema & Literal Collections\n")
            for idx, lit in enumerate(dup_literals, start=1):
                sample = ", ".join(repr(s) for s in lit.literal_tuple[:5])
                if len(lit.literal_tuple) > 5:
                    sample += f", ... (+{len(lit.literal_tuple)-5} more)"
                lines.append(f"- **Schema Collection #{idx}** ({len(lit.literal_tuple)} items): `({sample})`")
                for fpath, lno in lit.locations[:4]:
                    full_link = f"file://{scanner.root_path / fpath}#L{lno}"
                    lines.append(f"  - [`{fpath}:L{lno}`]({full_link})")
            lines.append("")

    return "\n".join(lines)


def format_json_output(scanner: ProjectScanner, top_n: int) -> str:
    summary = scanner.get_summary()
    hotspots = [asdict(r) for r in scanner.get_top_hotspots(top_n)]
    srp_offenders = [asdict(fn) for fn in scanner.get_top_srp_offenders(top_n)]
    complex_offenders = [asdict(fn) for fn in scanner.get_top_complexity_offenders(top_n)]
    duplicates = [asdict(d) for d in scanner.get_top_duplicates(top_n)]
    dup_literals = [
        {"tuple": lit.literal_tuple, "locations": lit.locations}
        for lit in scanner.get_duplicate_literals(top_n)
    ]

    payload = {
        "root_path": str(scanner.root_path),
        "config": {
            "max_lines": scanner.max_lines,
            "max_complexity": scanner.max_complexity,
            "max_params": scanner.max_params,
            "min_duplicate_lines": scanner.min_duplicate_lines,
            "exclude_tests": scanner.exclude_tests,
            "languages": sorted(scanner.languages),
            "skip_view_builders": scanner.skip_view_builders,
        },
        "summary": summary,
        "hotspot_files": hotspots,
        "top_srp_line_offenders": srp_offenders,
        "top_srp_complexity_offenders": complex_offenders,
        "top_dry_duplicates": duplicates,
        "top_dry_literals": dup_literals,
        "identical_files": scanner.identical_files,
    }
    return json.dumps(payload, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="Scan a Python, Swift, JavaScript or TypeScript project for SRP & DRY refactoring opportunities."
    )
    parser.add_argument(
        "path",
        type=Path,
        nargs="?",
        default=Path("."),
        help="Path to project root or directory to scan (default: current directory)",
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=25,
        help="Max allowed lines per function before SRP flag (default: 25)",
    )
    parser.add_argument(
        "--max-complexity",
        type=int,
        default=8,
        help="Max allowed cyclomatic complexity before SRP flag (default: 8)",
    )
    parser.add_argument(
        "--max-params",
        type=int,
        default=6,
        help="Max allowed parameters per function (default: 6)",
    )
    parser.add_argument(
        "--min-duplicate-lines",
        type=int,
        default=6,
        help="Min matching lines to flag a DRY duplicate block (default: 6)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Number of top hotspot items to display in reports (default: 10)",
    )
    parser.add_argument(
        "--exclude-tests",
        action="store_true",
        help="Exclude test files and directories from scan",
    )
    parser.add_argument(
        "--only-tests",
        action="store_true",
        help="Scan only test files and directories",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Glob pattern or folder name to exclude (can be specified multiple times)",
    )
    parser.add_argument(
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="Output format: text (terminal tables), markdown, or json (default: text)",
    )
    parser.add_argument(
        "--lang",
        choices=["auto", "python", "swift", "javascript", "typescript", "js"],
        default="auto",
        help="Language to scan: auto (every supported file), python, swift, javascript, typescript, "
        "or js (JavaScript and TypeScript) (default: auto)",
    )
    parser.add_argument(
        "--skip-view-builders",
        action="store_true",
        help="Swift: leave SwiftUI bodies and other `some View` builders out of the SRP metrics "
        "(they're still checked for duplicates)",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Show only executive summary and hotspot files",
    )

    args = parser.parse_args()

    if not args.path.exists():
        print(f"Error: Path '{args.path}' does not exist.", file=sys.stderr)
        sys.exit(1)

    scanner = ProjectScanner(
        root_path=args.path,
        max_lines=args.max_lines,
        max_complexity=args.max_complexity,
        max_params=args.max_params,
        min_duplicate_lines=args.min_duplicate_lines,
        exclude_patterns=args.exclude,
        exclude_tests=args.exclude_tests,
        only_tests=args.only_tests,
        languages={"auto": None, "js": ["javascript", "typescript"]}.get(args.lang, [args.lang]),
        skip_view_builders=args.skip_view_builders,
    )

    scanner.scan()

    if args.format == "json":
        print(format_json_output(scanner, top_n=args.top))
    elif args.format == "markdown":
        print(format_markdown_output(scanner, top_n=args.top, summary_only=args.summary_only))
    else:
        print(format_text_output(scanner, top_n=args.top, summary_only=args.summary_only))

    # Exit code: 0 if no severe violations or if scanner finished successfully
    sys.exit(0)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    main()
