#!/usr/bin/env python3
"""
scan_test_coverage.py

AST-based Test Coverage & Quality Scanner.
Analyzes production Python and Swift code against test suites without requiring third-party plugins.
Python is parsed with `ast`; Swift with swift_coverage.py / swift_analyzer.py (XCTest and Swift Testing).

Features:
- Discovers production code and associated test suites.
- Maps functions, methods, classes, and HTTP endpoints to tests via AST analysis.
- Measures branch points, exception raises, boundary guards, and assertion density.
- Calculates Test Deficit Score (TDS) to rank untested hotspots.
- Detects blindspots: [UNTESTED], [LOW_ASSERTION], [MISSING_ERROR_PATH], [MISSING_EDGE_CASES], [MONO_FIXTURE].
- Generates formatted terminal reports, GitHub-flavored Markdown, or JSON.

Usage:
    python scan_test_coverage.py [target_dir] [options]

Examples:
    python scan_test_coverage.py api/
    python scan_test_coverage.py api/ --tests-dir api/tests --top 10
    python scan_test_coverage.py api/ --format markdown > test_coverage_audit.md
    python scan_test_coverage.py api/ --format json
    python scan_test_coverage.py MyApp/ --lang swift --skip-view-builders
"""

import ast
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swift_coverage  # noqa: E402

LANGUAGE_EXTENSIONS = {".py": "python", ".swift": "swift"}


# Default directories to ignore during scan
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
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "build",
    "dist",
    ".gemini",
    ".agent",
    ".claude",  # agent worktrees live in .claude/worktrees/ and duplicate the whole project
    "versions",  # Alembic migrations
    "docker-volume-db",
    "test-results",
    "playwright-report",
    # Swift / Xcode
    ".build",
    ".swiftpm",
    "DerivedData",
    "Pods",
    "Carthage",
}

# Xcode bundles are directories; any path part with one of these suffixes is skipped.
IGNORED_DIR_SUFFIXES = (".xcodeproj", ".xcworkspace", ".xcassets", ".xcframework")

DEFAULT_IGNORED_FILE_PATTERNS = {
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "conftest.py",
    "__init__.py",
    "Package.swift",
}


@dataclass
class TestFunctionInfo:
    """Metadata for an individual test function found in the test suite."""
    file_path: str
    test_name: str
    start_line: int
    end_line: int
    assertion_count: int
    has_pytest_raises: bool
    is_parametrized: bool
    parametrized_cases: int
    called_identifiers: Set[str] = field(default_factory=set)
    route_paths_called: Set[str] = field(default_factory=set)
    import_tokens: Set[str] = field(default_factory=set)  # dotted parts and names of the file's imports


@dataclass
class FunctionCoverage:
    """Detailed coverage and complexity metrics for a production function or method."""
    file_path: str
    function_name: str
    start_line: int
    end_line: int
    line_count: int
    complexity: int
    param_count: int
    is_method: bool = False
    parent_class: Optional[str] = None
    is_endpoint: bool = False
    endpoint_path: Optional[str] = None
    endpoint_method: Optional[str] = None
    branches_count: int = 0
    guard_null_count: int = 0
    guard_boundary_count: int = 0
    raises_count: int = 0
    raised_exceptions: List[str] = field(default_factory=list)
    associated_tests: List[str] = field(default_factory=list)
    test_count: int = 0
    assertion_count: int = 0
    has_error_test: bool = False
    has_boundary_test: bool = False
    deficit_score: float = 0.0
    status: str = "UNTESTED"  # UNTESTED, PARTIALLY_TESTED, TESTED
    flags: List[str] = field(default_factory=list)
    is_private: bool = False
    covered_via: List[str] = field(default_factory=list)  # tested callers that reach this function
    executed_coverage: Optional[float] = None  # line coverage from --xcresult, 0.0-1.0

    @property
    def display_name(self) -> str:
        if self.parent_class:
            return f"{self.parent_class}.{self.function_name}"
        return self.function_name


@dataclass
class FileCoverage:
    """Aggregate coverage metrics for a single production file."""
    file_path: str
    total_lines: int
    function_count: int
    tested_function_count: int
    partially_tested_count: int
    untested_function_count: int
    total_branches: int
    total_assertions: int
    deficit_score: float
    functions: List[FunctionCoverage] = field(default_factory=list)

    @property
    def coverage_ratio(self) -> float:
        if self.function_count == 0:
            return 1.0
        return self.tested_function_count / self.function_count


class ASTComplexityAndBranchVisitor(ast.NodeVisitor):
    """AST Visitor that measures cyclomatic complexity, branches, guards, and raises."""

    def __init__(self):
        self.complexity = 1
        self.branches_count = 0
        self.guard_null_count = 0
        self.guard_boundary_count = 0
        self.raises_count = 0
        self.raised_exceptions: List[str] = []

    def visit_If(self, node: ast.If) -> None:
        self.complexity += 1
        self.branches_count += 1
        self._inspect_condition(node.test)
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.complexity += 1
        self.branches_count += 1
        self._inspect_condition(node.test)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.complexity += 1
        self.branches_count += 1
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.complexity += 1
        self.branches_count += 1
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.complexity += 1
        self.branches_count += 1
        self._inspect_condition(node.test)
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        self.complexity += len(node.handlers)
        self.branches_count += len(node.handlers)
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self.raises_count += 1
        exc_name = "Exception"
        if node.exc:
            if isinstance(node.exc, ast.Name):
                exc_name = node.exc.id
            elif isinstance(node.exc, ast.Call):
                if isinstance(node.exc.func, ast.Name):
                    exc_name = node.exc.func.id
                elif isinstance(node.exc.func, ast.Attribute):
                    exc_name = node.exc.func.attr
        self.raised_exceptions.append(exc_name)
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.complexity += 1
        self.branches_count += 1
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        # Each extra operand in a boolean operation adds a decision branch
        self.complexity += max(0, len(node.values) - 1)
        self.branches_count += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def _inspect_condition(self, test_node: ast.AST) -> None:
        """Analyze conditions for null/empty checks or boundary value comparisons."""
        for child in ast.walk(test_node):
            if isinstance(child, ast.Compare):
                for op in child.ops:
                    # Boundary comparisons
                    if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                        self.guard_boundary_count += 1
                    # Is None / Is not None checks
                    elif isinstance(op, (ast.Is, ast.IsNot)):
                        for comparator in child.comparators:
                            if isinstance(comparator, ast.Constant) and comparator.value is None:
                                self.guard_null_count += 1
                    # Equality against empty string, empty list, or zero
                    elif isinstance(op, (ast.Eq, ast.NotEq)):
                        for comparator in child.comparators:
                            if isinstance(comparator, ast.Constant) and comparator.value in ("", 0, None):
                                self.guard_null_count += 1
                            elif isinstance(comparator, (ast.List, ast.Dict)) and len(getattr(comparator, 'elts', getattr(comparator, 'keys', []))) == 0:
                                self.guard_null_count += 1

            # Check for unary 'not x' (frequent null/empty check)
            elif isinstance(child, ast.UnaryOp) and isinstance(child.op, ast.Not):
                self.guard_null_count += 1


def module_imports(tree: ast.AST) -> Tuple[Set[str], Dict[str, str]]:
    """Import tokens (every dotted part and imported name) and module aliases ({bound name: module's last
    part}) for `import a.b as c` style imports. `from a import b` names may be functions, so they are tokens only."""
    tokens: Set[str] = set()
    aliases: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                tokens.update(parts)
                if alias.asname:
                    aliases[alias.asname] = parts[-1]
                else:
                    aliases[parts[0]] = parts[0]
        elif isinstance(node, ast.ImportFrom):
            tokens.update((node.module or "").split("."))
            tokens.update(alias.name for alias in node.names)
    tokens.discard("")
    return tokens, aliases


class TestSuiteAnalyzer(ast.NodeVisitor):
    """Analyzes a test file to collect all test functions, assertions, and called identifiers."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.tests: List[TestFunctionInfo] = []
        self._import_tokens: Set[str] = set()
        self._module_aliases: Dict[str, str] = {}
        self._current_test: Optional[TestFunctionInfo] = None
        self._assertion_count = 0
        self._has_pytest_raises = False
        self._called_ids: Set[str] = set()
        self._route_paths: Set[str] = set()

    def visit_Module(self, node: ast.Module) -> None:
        self._import_tokens, self._module_aliases = module_imports(node)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._process_test_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._process_test_function(node)

    def _process_test_function(self, node: Any) -> None:
        if not node.name.startswith("test_") and not node.name.endswith("_test"):
            self.generic_visit(node)
            return

        is_parametrized = False
        parametrized_cases = 0

        # Check for pytest.mark.parametrize
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call):
                func = dec.func
                if isinstance(func, ast.Attribute) and func.attr == "parametrize":
                    is_parametrized = True
                    # If arglist was provided as 2nd arg, count items
                    if len(dec.args) >= 2 and isinstance(dec.args[1], (ast.List, ast.Tuple)):
                        parametrized_cases = len(dec.args[1].elts)

        prev_test = self._current_test
        prev_assertions = self._assertion_count
        prev_raises = self._has_pytest_raises
        prev_calls = self._called_ids
        prev_routes = self._route_paths

        self._assertion_count = 0
        self._has_pytest_raises = False
        self._called_ids = set()
        self._route_paths = set()

        self._current_test = TestFunctionInfo(
            file_path=self.file_path,
            test_name=node.name,
            start_line=node.lineno,
            end_line=getattr(node, 'end_lineno', node.lineno),
            assertion_count=0,
            has_pytest_raises=False,
            is_parametrized=is_parametrized,
            parametrized_cases=parametrized_cases,
            import_tokens=self._import_tokens,
        )

        for child in node.body:
            self.visit(child)

        self._current_test.assertion_count = self._assertion_count
        self._current_test.has_pytest_raises = self._has_pytest_raises
        self._current_test.called_identifiers = self._called_ids
        self._current_test.route_paths_called = self._route_paths

        self.tests.append(self._current_test)

        self._current_test = prev_test
        self._assertion_count = prev_assertions
        self._has_pytest_raises = prev_raises
        self._called_ids = prev_calls
        self._route_paths = prev_routes

    def visit_Assert(self, node: ast.Assert) -> None:
        if self._current_test:
            self._assertion_count += 1
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self._current_test:
            # Check for unittest self.assert* or pytest.raises
            if isinstance(node.func, ast.Attribute):
                attr_name = node.func.attr
                if attr_name in ("assertRaises", "assertRaisesRegex"):
                    self._has_pytest_raises = True  # unittest's error-path test
                if attr_name == "subTest":
                    self._current_test.is_parametrized = True  # unittest's case matrix
                if attr_name.startswith("assert"):
                    self._assertion_count += 1
                elif attr_name == "raises":
                    self._has_pytest_raises = True
                    self._assertion_count += 1

                # Record attribute call. `module.attr` is kept only qualified (with the module's real name), so
                # `os.walk` never credits a local `walk`.
                owner = node.func.value.id if isinstance(node.func.value, ast.Name) else None
                if owner in self._module_aliases:
                    self._called_ids.add(f"{self._module_aliases[owner]}.{attr_name}")
                else:
                    self._called_ids.add(attr_name)
                    if owner:
                        self._called_ids.add(f"{owner}.{attr_name}")

                # Check for client.get("/route"), client.post(...)
                if attr_name in ("get", "post", "put", "patch", "delete") and node.args:
                    if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        self._route_paths.add(node.args[0].value.split("?")[0])

            elif isinstance(node.func, ast.Name):
                self._called_ids.add(node.func.id)

        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        if self._current_test:
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    func = item.context_expr.func
                    if isinstance(func, ast.Attribute) and func.attr == "raises":
                        self._has_pytest_raises = True
                        self._assertion_count += 1
        self.generic_visit(node)


class ExecutedCoverage:
    """Per-function line coverage from an Xcode result bundle (`xcrun xccov view --report --json`)."""

    def __init__(self, report: Any):
        self._by_path: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self._by_name: Dict[str, List[str]] = defaultdict(list)
        targets = report.get("targets", []) if isinstance(report, dict) else report
        for target in targets:
            for entry in target.get("files", []):
                path = os.path.realpath(entry.get("path", ""))
                if path not in self._by_path:
                    self._by_name[os.path.basename(path)].append(path)
                self._by_path[path].extend(entry.get("functions", []))

    @classmethod
    def load(cls, path: str) -> "ExecutedCoverage":
        """Accepts an `.xcresult` bundle, or the JSON `xccov view --report --json` already produced."""
        if path.endswith(".json"):
            with open(path, "r", encoding="utf-8") as f:
                return cls(json.load(f))
        result = subprocess.run(
            ["xcrun", "xccov", "view", "--report", "--json", path], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or f"xccov could not read {path}")
        return cls(json.loads(result.stdout))

    def lookup(self, file_path: str, start_line: int, end_line: int) -> Optional[float]:
        """Line coverage of the function declared at `start_line`, matched by path, or by file name when the
        bundle was built from another checkout. Closures are reported separately by xccov and are skipped."""
        path = os.path.realpath(file_path)
        functions = self._by_path.get(path)
        if functions is None:
            same_name = self._by_name.get(os.path.basename(path), [])
            if len(same_name) != 1:
                return None
            functions = self._by_path[same_name[0]]
        values = [
            fn.get("lineCoverage", 0.0) for fn in functions
            if start_line - 3 <= fn.get("lineNumber", -1) <= min(end_line, start_line + 1)
            and "closure #" not in fn.get("name", "")
        ]
        return round(max(values), 3) if values else None


class CodebaseCoverageScanner:
    """Orchestrates scanning of production modules and cross-referencing with test suites."""

    def __init__(
        self,
        target_path: str,
        tests_dir: Optional[str] = None,
        ignored_dirs: Optional[Set[str]] = None,
        lang: str = "auto",
        skip_view_builders: bool = False,
        executed_coverage: Optional["ExecutedCoverage"] = None,
    ):
        self.target_path = Path(target_path)
        self.tests_dir = Path(tests_dir) if tests_dir else None
        self.ignored_dirs = ignored_dirs or DEFAULT_IGNORED_DIRS
        self.languages = set(LANGUAGE_EXTENSIONS.values()) if lang == "auto" else {lang}
        self.skip_view_builders = skip_view_builders
        self.executed_coverage = executed_coverage
        self.test_inventory: List[TestFunctionInfo] = []
        self.file_coverages: List[FileCoverage] = []
        # Filled while reading files, resolved in _finalize once every function is known.
        self._files: List[Tuple[Path, int, List[FunctionCoverage]]] = []
        self._direct_tests: Dict[int, List[TestFunctionInfo]] = {}
        self._callees: Dict[int, Set[Tuple[Optional[str], str, bool]]] = {}
        self._endpoints: Dict[int, bool] = {}
        self._production_stems: Set[str] = set()  # module names of the scanned Python files
        self._module_aliases: Dict[str, str] = {}  # imports of the Python file being analyzed

    def scan(self) -> List[FileCoverage]:
        """Perform full scan and return catalog of FileCoverage metrics."""
        self._index_test_suite()
        self._analyze_production_code()
        self._finalize()
        return self.file_coverages

    # MARK: File discovery

    def _skip_dir(self, directory: Path) -> bool:
        """Ignored names, Xcode bundles, and nested repositories: a `.git` file or folder below the walk root
        marks another worktree, clone or submodule whose files would duplicate or pollute this project's."""
        name = directory.name
        if name in self.ignored_dirs or name.endswith(IGNORED_DIR_SUFFIXES):
            return True
        return (directory / ".git").exists()

    def _iter_files(self, root: Path, extension: str):
        """Yields (path, root) for files with `extension` under `root`, pruning skipped directories."""
        if root.is_file():
            if root.suffix == extension:
                yield root, root.parent
            return
        for dirpath, dirnames, filenames in os.walk(root):
            base = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if not self._skip_dir(base / d))
            for filename in sorted(filenames):
                if filename.endswith(extension):
                    yield base / filename, root

    def _index_test_suite(self) -> None:
        """Scan all test files in the project to index test functions, assertions, and calls."""
        if "python" in self.languages:
            self._index_python_tests()
        if "swift" in self.languages:
            self._index_swift_tests()

    def _index_swift_tests(self) -> None:
        """Swift tests live in sibling targets (`MyAppTests/`, `Tests/`), so search the tests dir if given,
        otherwise the working directory and the target, keeping only test files."""
        roots = [self.tests_dir] if self.tests_dir and self.tests_dir.exists() else [Path("."), self.target_path]
        seen: Set[Path] = set()
        for root in roots:
            for path, walk_root in self._iter_files(root, ".swift"):
                resolved = path.resolve()
                if resolved in seen or self._should_ignore_file(path, root=walk_root):
                    continue
                if not (self.tests_dir or self._is_swift_test_file(path)):
                    continue
                seen.add(resolved)
                try:
                    content = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for t in swift_coverage.analyze_test_file(content):
                    self.test_inventory.append(
                        TestFunctionInfo(
                            file_path=str(path),
                            test_name=t.test_name,
                            start_line=t.start_line,
                            end_line=t.end_line,
                            assertion_count=t.assertion_count,
                            has_pytest_raises=t.has_error_test,
                            is_parametrized=t.is_parametrized,
                            parametrized_cases=t.parametrized_cases,
                            called_identifiers=t.called_identifiers,
                        )
                    )

    @staticmethod
    def _is_swift_test_file(path: Path) -> bool:
        """Xcode / SwiftPM conventions: `FooTests.swift`, or inside `MyAppTests/`, `MyAppUITests/`, `Tests/`."""
        if path.name.endswith(("Tests.swift", "Test.swift")):
            return True
        return any(part.endswith("Tests") for part in path.parts[:-1])

    @staticmethod
    def _is_python_test_file(path: Path, root: Path) -> bool:
        """`test_*.py` / `*_test.py` anywhere, or any file inside a `tests/` or `test/` folder below `root`."""
        if path.name.startswith("test_") or path.name.endswith("_test.py"):
            return True
        try:
            parts = path.relative_to(root).parts[:-1]
        except ValueError:
            parts = path.parts[:-1]
        return "tests" in parts or "test" in parts

    def _index_python_tests(self) -> None:
        search_roots = []
        beside: Optional[Path] = None
        if self.tests_dir and self.tests_dir.exists():
            search_roots.append(self.tests_dir)
        else:
            # Common test directories, plus test files that sit beside the code under the target
            for candidate in ("tests", "api/tests", "Scripts/tests", "test"):
                cand_path = Path(candidate)
                if cand_path.exists() and cand_path.is_dir():
                    search_roots.append(cand_path)
            beside = self.target_path.parent if self.target_path.is_file() else self.target_path
            search_roots.append(beside)

        seen: Set[Path] = set()
        for root in search_roots:
            for py_path, walk_root in self._iter_files(root, ".py"):
                resolved = py_path.resolve()
                if resolved in seen or self._should_ignore_file(py_path, root=walk_root):
                    continue
                if root is beside and not self._is_python_test_file(py_path, walk_root):
                    continue
                seen.add(resolved)
                try:
                    with open(py_path, "r", encoding="utf-8", errors="replace") as f:
                        tree = ast.parse(f.read(), filename=str(py_path))
                    analyzer = TestSuiteAnalyzer(str(py_path))
                    analyzer.visit(tree)
                    self.test_inventory.extend(analyzer.tests)
                except (SyntaxError, UnicodeDecodeError):
                    continue

    def _analyze_production_code(self) -> None:
        """Scan production files and map functions to indexed tests."""
        py_files = []
        swift_files = []
        if self.target_path.is_file():
            if self.target_path.suffix == ".swift":
                swift_files.append(self.target_path)
            else:
                py_files.append(self.target_path)
        else:
            for ext, lang in LANGUAGE_EXTENSIONS.items():
                if lang not in self.languages:
                    continue
                bucket = swift_files if lang == "swift" else py_files
                for path, walk_root in self._iter_files(self.target_path, ext):
                    if not self._should_ignore_file(path, is_production=True, root=walk_root):
                        bucket.append(path)

        for swift_path in sorted(swift_files):
            try:
                content = swift_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            self._analyze_swift_file(swift_path, content)

        self._production_stems = {self._module_name(p) for p in py_files}
        for py_path in sorted(py_files):
            try:
                with open(py_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                    tree = ast.parse(content, filename=str(py_path))
                lines = content.splitlines()
            except (SyntaxError, UnicodeDecodeError):
                continue

            self._analyze_file(py_path, tree, len(lines))

    def _analyze_swift_file(self, file_path: Path, content: str) -> None:
        functions = [
            self._build_coverage(
                file_path=file_path,
                name=m.function.name,
                start_line=m.function.start_line,
                end_line=m.function.end_line,
                param_count=m.function.param_count,
                parent_class=m.function.parent,
                complexity=m.complexity,
                branches_count=m.branches_count,
                guard_null_count=m.guard_null_count,
                guard_boundary_count=m.guard_boundary_count,
                raises_count=m.raises_count,
                raised_exceptions=m.raised_exceptions,
                is_private=m.is_private,
                callees=m.callees,
            )
            for m in swift_coverage.analyze_production_file(content, self.skip_view_builders)
        ]
        self._files.append((file_path, len(content.splitlines()), functions))

    def _analyze_file(self, file_path: Path, tree: ast.AST, total_lines: int) -> None:
        functions: List[FunctionCoverage] = []
        self._module_aliases = module_imports(tree)[1]

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_cov = self._inspect_function(file_path, node)
                functions.append(fn_cov)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        fn_cov = self._inspect_function(file_path, item, parent_class=node.name)
                        functions.append(fn_cov)

        self._files.append((file_path, total_lines, functions))

    def _aggregate_file(self, file_path: Path, total_lines: int, functions: List[FunctionCoverage]) -> FileCoverage:
        tested_count = sum(1 for f in functions if f.status == "TESTED")
        partially_tested_count = sum(1 for f in functions if f.status == "PARTIALLY_TESTED")
        untested_count = sum(1 for f in functions if f.status == "UNTESTED")
        total_branches = sum(f.branches_count for f in functions)
        total_assertions = sum(f.assertion_count for f in functions)
        file_deficit = sum(f.deficit_score for f in functions)

        return FileCoverage(
            file_path=str(file_path),
            total_lines=total_lines,
            function_count=len(functions),
            tested_function_count=tested_count,
            partially_tested_count=partially_tested_count,
            untested_function_count=untested_count,
            total_branches=total_branches,
            total_assertions=total_assertions,
            deficit_score=round(file_deficit, 1),
            functions=functions,
        )

    def _inspect_function(
        self,
        file_path: Path,
        node: Any,
        parent_class: Optional[str] = None,
    ) -> FunctionCoverage:
        visitor = ASTComplexityAndBranchVisitor()
        visitor.visit(node)
        # Detect Flask / API route decorator
        is_endpoint, endpoint_path, endpoint_method = self._inspect_route_decorator(node)
        return self._build_coverage(
            file_path=file_path,
            name=node.name,
            start_line=node.lineno,
            end_line=getattr(node, "end_lineno", node.lineno),
            param_count=self._count_params(node, is_method=parent_class is not None),
            parent_class=parent_class,
            complexity=visitor.complexity,
            branches_count=visitor.branches_count,
            guard_null_count=visitor.guard_null_count,
            guard_boundary_count=visitor.guard_boundary_count,
            raises_count=visitor.raises_count,
            raised_exceptions=visitor.raised_exceptions,
            is_endpoint=is_endpoint,
            endpoint_path=endpoint_path,
            endpoint_method=endpoint_method,
            is_private=node.name.startswith("_") and not node.name.endswith("__"),
            callees=self._python_callees(node, self._module_aliases),
        )

    @staticmethod
    def _module_name(path: Path) -> str:
        return path.parent.name if path.name == "__init__.py" else path.stem

    @staticmethod
    def _python_callees(node: Any, module_aliases: Optional[Dict[str, str]] = None) -> Set[Tuple[Optional[str], str, bool]]:
        """Same shape as swift_coverage callees: `helper()`, `self.helper()`, `self.prop`, `Store.load()`.
        A call on an imported module (`ast.walk()`) gets the qualifier `module:<name>`."""
        module_aliases = module_aliases or {}
        found: Set[Tuple[Optional[str], str, bool]] = set()
        called_attrs = set()
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                func = child.func
                if isinstance(func, ast.Name):
                    found.add((None, func.id, True))
                elif isinstance(func, ast.Attribute):
                    called_attrs.add(id(func))
                    owner = func.value.id if isinstance(func.value, ast.Name) else "?"
                    if owner in module_aliases:
                        found.add((f"module:{module_aliases[owner]}", func.attr, True))
                        continue
                    found.add(("self" if owner in ("self", "cls") else owner, func.attr, True))
        for child in ast.walk(node):
            if isinstance(child, ast.Attribute) and id(child) not in called_attrs and isinstance(child.value, ast.Name):
                if child.value.id in ("self", "cls"):
                    found.add(("self", child.attr, False))  # property access
        return found

    def _build_coverage(
        self,
        file_path: Path,
        name: str,
        start_line: int,
        end_line: int,
        param_count: int,
        parent_class: Optional[str],
        complexity: int,
        branches_count: int,
        guard_null_count: int,
        guard_boundary_count: int,
        raises_count: int,
        raised_exceptions: List[str],
        is_endpoint: bool = False,
        endpoint_path: Optional[str] = None,
        endpoint_method: Optional[str] = None,
        is_private: bool = False,
        callees: Optional[Set[Tuple[Optional[str], str, bool]]] = None,
    ) -> FunctionCoverage:
        """Language-independent part: records metrics and directly matched tests. Status and score come in
        _finalize, once tests can be credited through callers."""
        line_count = max(1, end_line - start_line + 1)
        fc = FunctionCoverage(
            file_path=str(file_path),
            function_name=name,
            start_line=start_line,
            end_line=end_line,
            line_count=line_count,
            complexity=complexity,
            param_count=param_count,
            is_method=parent_class is not None,
            parent_class=parent_class,
            is_endpoint=is_endpoint,
            endpoint_path=endpoint_path,
            endpoint_method=endpoint_method,
            branches_count=branches_count,
            guard_null_count=guard_null_count,
            guard_boundary_count=guard_boundary_count,
            raises_count=raises_count,
            raised_exceptions=raised_exceptions,
            is_private=is_private,
        )
        self._direct_tests[id(fc)] = self._find_matching_tests(file_path, name, parent_class, endpoint_path)
        self._callees[id(fc)] = callees or set()
        self._endpoints[id(fc)] = is_endpoint
        return fc

    # MARK: Finalize: credit through callers, reconcile with executed coverage, classify, score

    def _finalize(self) -> None:
        functions = [fc for _, _, fns in self._files for fc in fns]
        inherited = self._propagate_through_callers(functions)
        for fc in functions:
            direct = self._direct_tests[id(fc)]
            via = inherited.get(id(fc), {})
            tests = direct or self._unique_tests(t for tests in via.values() for t in tests)
            fc.covered_via = [] if direct else sorted(via)
            fc.associated_tests = [t.test_name for t in tests]
            fc.test_count = len(tests)
            fc.assertion_count = sum(t.assertion_count for t in tests)
            fc.has_error_test = any(t.has_pytest_raises for t in tests)
            fc.has_boundary_test = any(t.is_parametrized for t in tests)
            fc.status, fc.flags = self._classify_status(
                tests, fc.branches_count, fc.assertion_count, fc.raises_count, fc.has_error_test,
                fc.guard_null_count, fc.guard_boundary_count, fc.has_boundary_test,
            )
            if tests and not direct:
                fc.flags.append("COVERED_VIA_CALLERS")
                if not fc.is_private:
                    # Public API should have its own test; reaching it through a caller is only partial.
                    fc.flags.append("NO_DIRECT_TEST")
                    if fc.status == "TESTED":
                        fc.status = "PARTIALLY_TESTED"
            self._apply_executed_coverage(fc)
            fc.deficit_score = self._calculate_deficit_score(
                file_path=fc.file_path,
                line_count=fc.line_count,
                complexity=fc.complexity,
                branch_count=fc.branches_count,
                test_count=fc.test_count,
                assertion_count=fc.assertion_count,
                is_endpoint=self._endpoints[id(fc)],
                status=fc.status,
                executed_coverage=fc.executed_coverage,
            )
        self.file_coverages = [self._aggregate_file(path, lines, fns) for path, lines, fns in self._files]

    @staticmethod
    def _unique_tests(tests) -> List[TestFunctionInfo]:
        seen, result = set(), []
        for t in tests:
            key = (t.file_path, t.test_name, t.start_line)
            if key not in seen:
                seen.add(key)
                result.append(t)
        return result

    def _propagate_through_callers(self, functions: List[FunctionCoverage]) -> Dict[int, Dict[str, List[TestFunctionInfo]]]:
        """For every function without a direct test, the tested callers that reach it (transitively) and their
        tests: {id(fc): {caller display name: tests}}."""
        by_name: Dict[str, List[FunctionCoverage]] = defaultdict(list)
        for fc in functions:
            by_name[fc.function_name].append(fc)
        reach_tests: Dict[int, List[TestFunctionInfo]] = {id(fc): self._direct_tests[id(fc)] for fc in functions}
        inherited: Dict[int, Dict[str, List[TestFunctionInfo]]] = {}
        queue = [fc for fc in functions if reach_tests[id(fc)]]
        while queue:
            caller = queue.pop()
            for qualifier, name, is_call in self._callees[id(caller)]:
                for target in self._resolve_callee(caller, qualifier, name, is_call, by_name):
                    if target is caller or self._direct_tests[id(target)]:
                        continue
                    via = inherited.setdefault(id(target), {})
                    if caller.display_name in via:
                        continue
                    via[caller.display_name] = reach_tests[id(caller)]
                    reach_tests[id(target)] = self._unique_tests(t for ts in via.values() for t in ts)
                    queue.append(target)
        return inherited

    @staticmethod
    def _resolve_callee(
        caller: FunctionCoverage,
        qualifier: Optional[str],
        name: str,
        is_call: bool,
        by_name: Dict[str, List[FunctionCoverage]],
    ) -> List[FunctionCoverage]:
        """Conservative resolution: same type first, then same file, then a project-wide unique name."""
        owner = caller.parent_class
        if is_call and qualifier is None and name[:1].isupper():
            # `Cart(...)`: the type's initializer (Swift `init`, Python `__init__`)
            return [
                fc for key in ("init", "__init__") for fc in by_name.get(key, [])
                if fc.parent_class and fc.parent_class.split(".")[-1] == name
            ]
        candidates = by_name.get(name, [])
        if not candidates:
            return []
        if qualifier and qualifier.startswith("module:"):
            # `scan.walk()` reaches only the module-level `walk` in a local `scan.py`; `os.walk()` reaches nothing.
            module = qualifier[len("module:"):]
            return [fc for fc in candidates if not fc.parent_class and Path(fc.file_path).stem == module]
        if qualifier in (None, "self", "Self"):
            same_type = [fc for fc in candidates if owner and fc.parent_class == owner]
            if same_type or not is_call:
                return same_type
            same_file = [fc for fc in candidates if fc.file_path == caller.file_path and not fc.parent_class]
            if same_file:
                return same_file
        elif qualifier[:1].isupper():  # `Store.load()`: static member of a named type
            return [fc for fc in candidates if fc.parent_class and fc.parent_class.split(".")[-1] == qualifier]
        return candidates if len(candidates) == 1 else []

    def _apply_executed_coverage(self, fc: FunctionCoverage) -> None:
        """--xcresult: what the tests actually executed overrides what static matching guessed."""
        if self.executed_coverage is None:
            return
        fc.executed_coverage = self.executed_coverage.lookup(fc.file_path, fc.start_line, fc.end_line)
        if fc.executed_coverage is None:
            return
        if fc.executed_coverage > 0 and fc.status == "UNTESTED" and "ZERO_ASSERTIONS" not in fc.flags:
            fc.status = "PARTIALLY_TESTED"
            fc.flags = [f for f in fc.flags if f != "UNTESTED"] + ["EXECUTED_ONLY"]
        elif fc.executed_coverage == 0 and fc.status != "UNTESTED":
            fc.status = "UNTESTED"
            fc.flags.append("NOT_EXECUTED")

    def _find_matching_tests(
        self,
        file_path: Path,
        func_name: str,
        parent_class: Optional[str],
        endpoint_path: Optional[str],
    ) -> List[TestFunctionInfo]:
        """Correlate test functions to a production function."""
        if file_path.suffix == ".swift":
            return self._find_matching_swift_tests(func_name, parent_class)
        matched = []
        base_stem = self._module_name(file_path)
        candidates = {
            f"test_{func_name}",
            f"test_{func_name.lower()}",
            f"test_{base_stem}_{func_name}",
        }
        if parent_class:
            candidates.add(f"test_{parent_class.lower()}_{func_name.lower()}")
            candidates.add(f"test_{parent_class}_{func_name}")

        for test in self.test_inventory:
            t_name = test.test_name.lower()

            # Endpoint path call match: route tests call the app, not the module
            if endpoint_path and any(endpoint_path in r for r in test.route_paths_called):
                matched.append(test)
                continue

            # Module-qualified call (`service.process()`)
            if f"{base_stem}.{func_name}" in test.called_identifiers:
                matched.append(test)
                continue

            # Bare names only count for tests that import this module or sit beside it, so one
            # `test_main_*` doesn't credit every `main()` in the repository.
            if not self._test_targets_module(test, file_path, base_stem):
                continue

            # Direct name match
            if any(c.lower() in t_name for c in candidates):
                matched.append(test)
                continue

            # Identifier call match
            if func_name in test.called_identifiers:
                matched.append(test)
                continue
            if parent_class and f"{parent_class}.{func_name}" in test.called_identifiers:
                matched.append(test)
                continue

        return matched

    def _test_targets_module(self, test: TestFunctionInfo, file_path: Path, module: str) -> bool:
        """The test imports `module`, is named after it (`test_<module>.py`), or imports no production module
        at all and sits in the same folder."""
        if module in test.import_tokens:
            return True
        test_path = Path(test.file_path)
        if test_path.stem in (f"test_{module}", f"{module}_test"):
            return True
        return not (test.import_tokens & self._production_stems) and test_path.resolve().parent == file_path.resolve().parent

    def _find_matching_swift_tests(self, func_name: str, parent_path: Optional[str]) -> List[TestFunctionInfo]:
        """camelCase test names (`testTotalAppliesDiscount`), calls and member access (`sut.total`), and for
        `init` the construction of its type (`Cart(...)`). `parent_path` may be dotted (`Outer.Inner`)."""
        owner = parent_path.split(".")[-1] if parent_path else None
        if func_name == "init":
            needles = {owner, f"{owner}.init"} if owner else set()
            return [t for t in self.test_inventory if t.called_identifiers & needles]
        if func_name == "subscript":
            return []
        candidates = {f"test{func_name}".lower(), f"test_{func_name}".lower()}
        if owner:
            candidates.add(f"test{owner}{func_name}".lower())
            candidates.add(f"test_{owner}_{func_name}".lower())
        matched = []
        for test in self.test_inventory:
            t_name = test.test_name.lower()
            if any(c in t_name for c in candidates):
                matched.append(test)
            elif func_name in test.called_identifiers or (owner and f"{owner}.{func_name}" in test.called_identifiers):
                matched.append(test)
        return matched

    def _classify_status(
        self,
        matched_tests: List[TestFunctionInfo],
        branches: int,
        assertions: int,
        raises: int,
        has_error_test: bool,
        guard_null: int,
        guard_boundary: int,
        has_boundary_test: bool,
    ) -> Tuple[str, List[str]]:
        """Determine test coverage status and identify blindspots."""
        flags = []
        if not matched_tests:
            flags.append("UNTESTED")
            return "UNTESTED", flags

        if assertions == 0:
            flags.append("ZERO_ASSERTIONS")
        elif assertions < max(1, branches // 2):
            flags.append("LOW_ASSERTION_DENSITY")

        if raises > 0 and not has_error_test:
            flags.append("MISSING_ERROR_PATH")

        if (guard_null > 0 or guard_boundary > 0) and not has_boundary_test:
            flags.append("MISSING_EDGE_CASES")

        if len(matched_tests) == 1 and branches >= 3 and not has_boundary_test:
            flags.append("MONO_FIXTURE")

        if "UNTESTED" in flags or "ZERO_ASSERTIONS" in flags:
            status = "UNTESTED"
        elif flags:
            status = "PARTIALLY_TESTED"
        else:
            status = "TESTED"

        return status, flags

    def _calculate_deficit_score(
        self,
        file_path: str,
        line_count: int,
        complexity: int,
        branch_count: int,
        test_count: int,
        assertion_count: int,
        is_endpoint: bool,
        status: str,
        executed_coverage: Optional[float] = None,
    ) -> float:
        """
        Compute Test Deficit Score (TDS):
        Higher score represents a greater risk and urgency for test coverage.
        """
        # Criticality multiplier based on domain risk
        multiplier = 1.0
        low_path = file_path.lower()
        if "auth" in low_path or "security" in low_path:
            multiplier = 2.0
        elif "billing" in low_path or "payment" in low_path or "polar" in low_path:
            multiplier = 1.8
        elif is_endpoint or "blueprint" in low_path or "routes" in low_path:
            multiplier = 1.5
        elif "services" in low_path or "orchestrator" in low_path:
            multiplier = 1.3

        # Base technical liability
        raw_deficit = (complexity * 2.0) + (line_count * 0.4) + (branch_count * 2.5)

        # Coverage mitigation
        if status == "TESTED":
            mitigation = min(0.95, 0.4 + (assertion_count * 0.1) + (test_count * 0.15))
        elif status == "PARTIALLY_TESTED":
            mitigation = min(0.60, 0.15 + (assertion_count * 0.05) + (test_count * 0.08))
        else:
            mitigation = 0.0
        if executed_coverage is not None:
            mitigation = max(mitigation, 0.8 * executed_coverage)

        tds = max(0.0, raw_deficit * (1.0 - mitigation) * multiplier)
        return round(tds, 1)

    def _inspect_route_decorator(self, node: Any) -> Tuple[bool, Optional[str], Optional[str]]:
        """Detect whether a function has a Flask route decorator (@*.route(...))."""
        for dec in getattr(node, "decorator_list", []):
            if isinstance(dec, ast.Call):
                func = dec.func
                if isinstance(func, ast.Attribute) and func.attr == "route":
                    path = None
                    method = "GET"
                    if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                        path = dec.args[0].value
                    for kw in dec.keywords:
                        if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                            methods = [elt.value for elt in kw.value.elts if isinstance(elt, ast.Constant)]
                            method = ",".join(methods)
                    return True, path, method
        return False, None, None

    def _count_params(self, node: Any, is_method: bool) -> int:
        args = node.args
        count = len(args.args) + len(args.kwonlyargs)
        if args.vararg:
            count += 1
        if args.kwarg:
            count += 1
        if is_method and args.args:
            first_arg = args.args[0].arg
            if first_arg in ("self", "cls"):
                count -= 1
        return max(0, count)

    def _should_ignore_file(self, path: Path, is_production: bool = False, root: Optional[Path] = None) -> bool:
        """Directory rules apply below `root`, so a target that itself sits in `.claude/worktrees/x` still scans."""
        try:
            relative = path.relative_to(root) if root is not None else path
        except ValueError:
            relative = path
        parts = set(relative.parts)
        if any(ignored in parts for ignored in self.ignored_dirs):
            return True
        if any(part.endswith(IGNORED_DIR_SUFFIXES) for part in relative.parts):
            return True
        for pattern in DEFAULT_IGNORED_FILE_PATTERNS:
            if fnmatch.fnmatch(path.name, pattern):
                return True
        if is_production:
            # Skip test files when scanning production files
            if path.suffix == ".swift" and self._is_swift_test_file(path):
                return True
            if "tests" in parts or "test" in parts or path.name.startswith("test_") or path.name.endswith("_test.py"):
                return True
        return False


def format_text_output(file_coverages: List[FileCoverage], top: int = 15) -> str:
    """Format console report with ANSI highlights and top deficit hotspots."""
    lines = []
    lines.append("=" * 78)
    lines.append("  TEST COVERAGE & QUALITY AUDIT REPORT")
    lines.append("=" * 78)

    all_functions: List[FunctionCoverage] = []
    for fc in file_coverages:
        all_functions.extend(fc.functions)

    total_funcs = len(all_functions)
    tested_funcs = sum(1 for f in all_functions if f.status == "TESTED")
    partial_funcs = sum(1 for f in all_functions if f.status == "PARTIALLY_TESTED")
    untested_funcs = sum(1 for f in all_functions if f.status == "UNTESTED")
    total_assertions = sum(f.assertion_count for f in all_functions)
    total_branches = sum(f.branches_count for f in all_functions)

    cov_pct = (tested_funcs / total_funcs * 100) if total_funcs > 0 else 100.0

    lines.append(f"Scanned Files:       {len(file_coverages)}")
    lines.append(f"Total Functions:     {total_funcs}")
    lines.append(f"Tested:              {tested_funcs} ({cov_pct:.1f}%)")
    lines.append(f"Partially Tested:    {partial_funcs}")
    lines.append(f"Untested:            {untested_funcs}")
    lines.append(f"Total Branches:      {total_branches}")
    lines.append(f"Total Assertions:    {total_assertions}")
    lines.append("-" * 78)

    # Top hotspot functions ranked by Test Deficit Score (TDS)
    sorted_funcs = sorted(all_functions, key=lambda f: f.deficit_score, reverse=True)
    hotspots = sorted_funcs[:top]

    lines.append(f"\nTOP {min(top, len(hotspots))} TEST DEFICIT HOTSPOTS (Highest Testing Urgency):")
    lines.append(f"{'Score':<7} {'Status':<16} {'CC':<4} {'Branches':<9} {'Asserts':<8} {'Function / Location'}")
    lines.append("-" * 78)

    for f in hotspots:
        loc = f"{f.file_path}:{f.start_line}"
        flag_str = f" [{', '.join(f.flags[:2])}]" if f.flags else ""
        lines.append(
            f"{f.deficit_score:<7.1f} {f.status:<16} {f.complexity:<4} {f.branches_count:<9} {f.assertion_count:<8} {f.display_name}{flag_str}"
        )
        lines.append(f"       --> {loc}")
        if f.covered_via:
            lines.append(f"       via: {', '.join(f.covered_via[:3])}{' ...' if len(f.covered_via) > 3 else ''}")
        if f.executed_coverage is not None:
            lines.append(f"       executed: {f.executed_coverage * 100:.0f}% of lines (xcresult)")

    lines.append("=" * 78)
    return "\n".join(lines)


def format_markdown_output(file_coverages: List[FileCoverage], top: int = 20) -> str:
    """Format GitHub-flavored Markdown report suitable for PRs and artifacts."""
    all_functions: List[FunctionCoverage] = []
    for fc in file_coverages:
        all_functions.extend(fc.functions)

    total_funcs = len(all_functions)
    tested_funcs = sum(1 for f in all_functions if f.status == "TESTED")
    partial_funcs = sum(1 for f in all_functions if f.status == "PARTIALLY_TESTED")
    untested_funcs = sum(1 for f in all_functions if f.status == "UNTESTED")
    total_assertions = sum(f.assertion_count for f in all_functions)
    total_branches = sum(f.branches_count for f in all_functions)
    cov_pct = (tested_funcs / total_funcs * 100) if total_funcs > 0 else 100.0

    md = []
    md.append("# 🧪 Test Coverage & Quality Audit Report\n")
    md.append("## Executive Summary\n")
    md.append("| Metric | Value | Target | Status |")
    md.append("|---|---|---|---|")
    md.append(f"| **Production Files** | `{len(file_coverages)}` | - | - |")
    md.append(f"| **Total Functions/Methods** | `{total_funcs}` | - | - |")
    md.append(f"| **Fully Tested Functions** | `{tested_funcs}` ({cov_pct:.1f}%) | $\\ge 85\\%$ | {'✅ Healthy' if cov_pct >= 85 else '⚠️ Needs Attention'} |")
    md.append(f"| **Partially Tested** | `{partial_funcs}` | Minimize | 🔍 Review Branches |")
    md.append(f"| **Completely Untested** | `{untested_funcs}` | $0$ | {'❌ High Risk' if untested_funcs > 0 else '✅ None'} |")
    md.append(f"| **Total Decision Branches** | `{total_branches}` | - | - |")
    md.append(f"| **Total Assertions** | `{total_assertions}` | - | - |")
    md.append("\n---\n")

    sorted_funcs = sorted(all_functions, key=lambda f: f.deficit_score, reverse=True)
    hotspots = sorted_funcs[:top]

    md.append(f"## Top {min(top, len(hotspots))} Test Deficit Hotspots\n")
    md.append("Hotspots are ranked by **Test Deficit Score (TDS)** combining cyclomatic complexity, branch points, exception raises, and missing assertions:\n")
    has_exec = any(f.executed_coverage is not None for f in all_functions)
    exec_head, exec_rule = (" Executed |", "---|") if has_exec else ("", "")
    md.append(f"| TDS Score | Status | CC | Branches | Asserts |{exec_head} Function | File & Line | Blindspots |")
    md.append(f"|---|---|---|---|---|{exec_rule}---|---|---|")

    for f in hotspots:
        flags_badges = " ".join(f"`{fl}`" for fl in f.flags) if f.flags else "`NONE`"
        if f.covered_via:
            flags_badges += " via " + ", ".join(f"`{c}`" for c in f.covered_via[:3])
        exec_cell = ""
        if has_exec:
            exec_cell = f" {f.executed_coverage * 100:.0f}% |" if f.executed_coverage is not None else " - |"
        md.append(
            f"| **{f.deficit_score:.1f}** | `{f.status}` | {f.complexity} | {f.branches_count} | {f.assertion_count} |{exec_cell} `{f.display_name}` | `{f.file_path}:{f.start_line}` | {flags_badges} |"
        )

    md.append("\n---\n")
    md.append("## File-Level Coverage Breakdown\n")
    md.append("| File | Total Funcs | Tested | Untested | Branches | Assertions | Deficit Score |")
    md.append("|---|---|---|---|---|---|---|")

    sorted_files = sorted(file_coverages, key=lambda fc: fc.deficit_score, reverse=True)
    for fc in sorted_files[:25]:
        md.append(
            f"| `{fc.file_path}` | {fc.function_count} | {fc.tested_function_count} | {fc.untested_function_count} | {fc.total_branches} | {fc.total_assertions} | **{fc.deficit_score:.1f}** |"
        )

    return "\n".join(md)


def format_json_output(file_coverages: List[FileCoverage]) -> str:
    """Format full JSON output for programmatic tool integration."""
    data = []
    for fc in file_coverages:
        file_dict = asdict(fc)
        data.append(file_dict)
    return json.dumps(data, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="AST-based Test Coverage & Quality Scanner for Python and Swift projects."
    )
    parser.add_argument(
        "target",
        nargs="?",
        default="api",
        help="Target directory or file to scan (default: api)",
    )
    parser.add_argument(
        "--tests-dir",
        default=None,
        help="Path to tests directory (auto-detected if omitted)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=15,
        help="Number of top deficit hotspots to display (default: 15)",
    )
    parser.add_argument(
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="Output format (default: text)",
    )
    parser.add_argument(
        "--lang",
        choices=["auto", "python", "swift"],
        default="auto",
        help="Language to scan: auto (every supported file), python or swift (default: auto)",
    )
    parser.add_argument(
        "--xcresult",
        default=None,
        help="Xcode result bundle (.xcresult, from a run with code coverage on) or its `xccov view --report --json` "
        "output; reconciles static matching with what the tests actually executed",
    )
    parser.add_argument(
        "--skip-view-builders",
        action="store_true",
        help="Swift: leave SwiftUI `body` and other `some View` builders out of the report",
    )

    args = parser.parse_args()

    executed = None
    if args.xcresult:
        try:
            executed = ExecutedCoverage.load(args.xcresult)
        except (OSError, RuntimeError, json.JSONDecodeError) as e:
            print(f"Error reading --xcresult: {e}", file=sys.stderr)
            sys.exit(1)

    scanner = CodebaseCoverageScanner(
        target_path=args.target,
        tests_dir=args.tests_dir,
        lang=args.lang,
        skip_view_builders=args.skip_view_builders,
        executed_coverage=executed,
    )
    results = scanner.scan()

    if args.format == "markdown":
        print(format_markdown_output(results, top=args.top))
    elif args.format == "json":
        print(format_json_output(results))
    else:
        print(format_text_output(results, top=args.top))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    main()
