#!/usr/bin/env python3
"""
source_facts.py

Per-file facts for collect_evidence.py: what a source file declares, what it references, whether it is a test,
whether it is an entry point, and which of its types have no header comment.

One parser per language, all dependency-free:
- Python: the standard `ast` module.
- Swift: the lexer in swift_analyzer.py (comments and strings masked, so names inside them never count).
- Java: a small regex masker plus regexes for `package`, `import` and type declarations.

These are heuristics for grouping files, not compilers. A reference is a name that appears in code; resolving it to
the file that declares it happens in collect_evidence.py, where the whole project is known.
"""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Set, Tuple

from swift_analyzer import SwiftFileAnalyzer

LANGUAGES = {".py": "python", ".swift": "swift", ".java": "java"}

# File-name words that say what kind of thing a file is, not which feature it belongs to.
ROLE_WORDS = {
    "view", "views", "screen", "page", "viewmodel", "vm", "viewcontroller", "controller", "service", "services",
    "manager", "repository", "repo", "store", "client", "api", "endpoint", "endpoints", "router", "route", "routes",
    "coordinator", "model", "models", "entity", "dto", "schema", "schemas", "request", "response", "provider",
    "helper", "helpers", "util", "utils", "extension", "extensions", "cell", "component", "adapter", "handler",
    "factory", "builder", "mapper", "parser", "formatter", "validator", "protocol", "delegate", "config",
    "configuration", "constants", "error", "errors", "tests", "test", "mock", "mocks", "fake", "stub", "spec",
    "impl", "interface", "dao", "sheet", "row", "item", "list", "detail", "details", "form", "card", "modal",
    "dialog", "fragment", "activity", "presenter", "interactor", "use", "case", "usecase", "state", "action",
    "actions", "reducer", "feature", "module", "flow", "section", "cli", "main", "app", "init",
}
# The role a file plays, from the last role-like word of its name (CheckoutViewModel -> viewmodel).
ROLE_GROUPS = {
    "view": {"view", "views", "screen", "page", "cell", "component", "sheet", "row", "card", "modal", "dialog",
             "fragment", "activity", "viewcontroller", "controller", "form"},
    "viewmodel": {"viewmodel", "vm", "presenter", "interactor", "store", "state", "reducer"},
    "service": {"service", "services", "manager", "provider", "coordinator", "handler", "usecase"},
    "api": {"api", "client", "endpoint", "endpoints", "router", "route", "routes", "request", "response", "dto"},
    "model": {"model", "models", "entity", "schema", "schemas", "dao", "repository", "repo"},
    "util": {"helper", "helpers", "util", "utils", "extension", "extensions", "formatter", "parser", "mapper",
             "validator", "factory", "builder", "adapter"},
}
# First words that never name a feature.
GENERIC_WORDS = {"app", "main", "base", "abstract", "default", "my", "common", "shared", "core", "custom", "root",
                 "content", "generic", "general", "global", "basic", "simple", "new", "old", "test", "tests", "mock"}

_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|\d+")


@dataclass
class TypeDecl:
    name: str
    kind: str
    line: int
    has_doc: bool
    public: bool = True
    top_level: bool = True  # nested types aren't visible by their plain name from other files


@dataclass
class FileFacts:
    path: str  # relative to the scan root, POSIX separators
    language: str
    is_test: bool
    declared: List[TypeDecl] = field(default_factory=list)
    references: Set[str] = field(default_factory=set)  # Swift/Java: type names used in code
    imports: List[Tuple[str, Tuple[str, ...], int]] = field(default_factory=list)  # (module, names, level)
    package: str = ""  # Java package / Python dotted module
    extends: Set[str] = field(default_factory=set)  # Swift `extension Foo`: types this file adds to
    entry_points: List[str] = field(default_factory=list)
    module_has_doc: bool = True  # Python: module docstring present
    parse_error: Optional[str] = None

    @property
    def stem(self) -> str:
        return PurePosixPath(self.path).stem

    @property
    def undocumented(self) -> List[str]:
        names = [t.name for t in self.declared
                 if t.public and t.top_level and not t.has_doc and not t.name.endswith("_Previews")]
        if self.language == "python" and not self.module_has_doc and not self.declared:
            names.append("<module>")
        return names


# ----------------------------------------------------------------------
# Names: feature words and roles
# ----------------------------------------------------------------------

def split_words(name: str) -> List[str]:
    """`PaymentMethodListView+Preview` -> ['payment', 'method', 'list', 'view', 'preview']."""
    words: List[str] = []
    for part in re.split(r"[_\-+.\s]+", name):
        words.extend(w.lower() for w in _WORD.findall(part))
    return words


def feature_words(stem: str) -> List[str]:
    """The words of a file name that can name a feature: leading role words and generic prefixes dropped, trailing
    role words dropped. `CheckoutViewModel` -> ['checkout']; `test_checkout_service` -> ['checkout']."""
    base = stem.split("+")[0]  # Swift `Type+Extension.swift` belongs with Type
    words = split_words(base)
    while words and (words[0] in GENERIC_WORDS or words[0] in {"test", "tests", "i"} or len(words[0]) < 3):
        words = words[1:]
    while words and words[-1] in ROLE_WORDS:
        words = words[:-1]
    return words


def role_of(stem: str) -> str:
    words = split_words(stem.split("+")[0])
    for i in range(len(words) - 1, -1, -1):
        # Compound roles first: View+Model -> viewmodel, View+Controller -> viewcontroller.
        candidates = ([words[i - 1] + words[i]] if i > 0 else []) + [words[i]]
        for word in candidates:
            for role, members in ROLE_GROUPS.items():
                if word in members:
                    return role
    if "+" in stem:
        return "util"
    return "other"


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------

def is_test_path(path: str, language: str) -> bool:
    p = PurePosixPath(path)
    parts = [part.lower() for part in p.parts[:-1]]
    name = p.name
    if language == "python":
        return (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
                or any(part in ("tests", "test") for part in parts))
    if language == "swift":
        return (p.stem.endswith("Tests") or p.stem.endswith("Test")
                or any(part.endswith("tests") for part in parts))
    if language == "java":
        return ("/src/test/" in f"/{path}" or p.stem.endswith("Test") or p.stem.endswith("Tests")
                or p.stem.endswith("IT"))
    return False


# ----------------------------------------------------------------------
# Header comments (Swift and Java share the rule)
# ----------------------------------------------------------------------

def _has_comment_above(lines: List[str], decl_line: int) -> bool:
    """True when the lines right above `decl_line` (1-based), skipping attributes/annotations, are a comment."""
    k = decl_line - 2
    while k >= 0 and lines[k].strip().startswith("@"):
        k -= 1
    if k < 0:
        return False
    above = lines[k].strip()
    return above.startswith(("///", "//", "/**", "*")) or above.endswith("*/")


# ----------------------------------------------------------------------
# Python
# ----------------------------------------------------------------------

_PY_ROUTE_ATTRS = {"get", "post", "put", "patch", "delete", "route", "websocket", "command", "group", "callback",
                   "api_route", "task"}
_PY_ENTRY_FILES = {"__main__.py", "main.py", "cli.py", "app.py", "views.py", "urls.py", "routes.py", "manage.py"}


def parse_python(path: str, source: str) -> FileFacts:
    facts = FileFacts(path=path, language="python", is_test=is_test_path(path, "python"))
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    facts.package = ".".join(parts)
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        facts.parse_error = f"syntax error line {exc.lineno}"
        return facts

    facts.module_has_doc = ast.get_docstring(tree) is not None
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            facts.declared.append(TypeDecl(node.name, "class", node.lineno, ast.get_docstring(node) is not None,
                                           public=not node.name.startswith("_")))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            reason = _python_route(node)
            if reason:
                facts.entry_points.append(f"{reason} {node.name}()")
        elif isinstance(node, ast.If) and _is_main_guard(node.test):
            facts.entry_points.append('if __name__ == "__main__"')

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                facts.imports.append((alias.name, (), 0))
        elif isinstance(node, ast.ImportFrom):
            facts.imports.append((node.module or "", tuple(a.name for a in node.names), node.level or 0))

    if PurePosixPath(path).name in _PY_ENTRY_FILES and not facts.is_test:
        facts.entry_points.append(f"entry file {PurePosixPath(path).name}")
    return facts


def _python_route(node) -> Optional[str]:
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        if isinstance(target, ast.Attribute) and target.attr in _PY_ROUTE_ATTRS:
            owner = target.value.id if isinstance(target.value, ast.Name) else "?"
            return f"@{owner}.{target.attr}"
    return None


def _is_main_guard(test) -> bool:
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators))


# ----------------------------------------------------------------------
# Swift
# ----------------------------------------------------------------------

_SWIFT_ENTRY = [
    (re.compile(r"@main\b"), "@main"),
    (re.compile(r"\b(?:struct|class)\s+\w+\s*:\s*(?:[\w.]+\s*,\s*)*App\b"), "SwiftUI App"),
    (re.compile(r"\bclass\s+\w+\s*:\s*(?:UI|NS)(?:\w*ViewController|HostingController)\b"), "view controller"),
    (re.compile(r"\b(?:struct|class|final class)\s+\w*(?:Screen|Page|Coordinator|Flow)\b"), "screen/flow type"),
]


def parse_swift(path: str, source: str) -> FileFacts:
    facts = FileFacts(path=path, language="swift", is_test=is_test_path(path, "swift"))
    analyzer = SwiftFileAnalyzer(source).analyze()
    lines = source.splitlines()
    code = analyzer.masked.code
    code_lines = code.splitlines()

    for t in analyzer.types:
        simple = t.name.split(".")[-1]
        if t.kind == "extension":
            facts.extends.add(simple)
            continue
        decl_text = lines[t.start_line - 1] if t.start_line - 1 < len(lines) else ""
        public = not re.search(r"\b(private|fileprivate)\b", decl_text)
        nested = any(o is not t and o.start_line <= t.start_line and t.end_line <= o.end_line
                     and (o.start_line, -o.end_line) < (t.start_line, -t.end_line) for o in analyzer.types)
        facts.declared.append(TypeDecl(simple, t.kind, t.start_line, _has_comment_above(lines, t.start_line), public,
                                       top_level=not nested))

    tokens = analyzer.tokens
    for k, tok in enumerate(tokens):
        if tok.text == "import" and k + 1 < len(tokens):
            line = code_lines[tok.line - 1].strip() if tok.line - 1 < len(code_lines) else ""
            if line.startswith(("import", "@testable", "@_exported", "@preconcurrency")):
                facts.imports.append((tokens[k + 1].text, (), 0))
    declared_names = {t.name for t in facts.declared}
    for tok in tokens:
        text = tok.text.strip("`")
        if text[:1].isupper() and text not in declared_names:
            facts.references.add(text)
    facts.references |= facts.extends

    for pattern, reason in _SWIFT_ENTRY:
        if pattern.search(code) and not facts.is_test:
            facts.entry_points.append(reason)
    return facts


# ----------------------------------------------------------------------
# Java
# ----------------------------------------------------------------------

_JAVA_MASK = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*[\s\S]*?\*/|//[^\n]*')
_JAVA_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
_JAVA_IMPORT = re.compile(r"^\s*import\s+(static\s+)?([\w.]+?)(\.\*)?\s*;", re.M)
_JAVA_TYPE = re.compile(r"(?<![\w@])(@interface|class|interface|enum|record)\s+([A-Z]\w*)")
_JAVA_ENTRY = [
    (re.compile(r"@(?:Rest)?Controller\b"), "Spring controller"),
    (re.compile(r"@SpringBootApplication\b"), "Spring Boot application"),
    (re.compile(r"\bpublic\s+static\s+void\s+main\s*\("), "main()"),
    (re.compile(r"\bextends\s+(?:AppCompat|Component|Fragment)?Activity\b"), "Android activity"),
    (re.compile(r"\bextends\s+(?:\w+)?Fragment\b"), "Android fragment"),
    (re.compile(r"@Path\s*\("), "JAX-RS resource"),
]


def _brace_depths(code: str):
    """Returns a function giving the `{}` nesting depth at an offset of masked code."""
    import bisect
    offsets, depths, depth = [], [], 0
    for i, ch in enumerate(code):
        if ch in "{}":
            depth += 1 if ch == "{" else -1
            offsets.append(i)
            depths.append(depth)

    def depth_at(offset: int) -> int:
        k = bisect.bisect_left(offsets, offset)
        return depths[k - 1] if k else 0

    return depth_at


def mask_java(source: str) -> str:
    """Blanks comments and string/char literals, keeping newlines so line numbers survive."""
    return _JAVA_MASK.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)


def parse_java(path: str, source: str) -> FileFacts:
    facts = FileFacts(path=path, language="java", is_test=is_test_path(path, "java"))
    code = mask_java(source)
    lines = source.splitlines()
    pkg = _JAVA_PACKAGE.search(code)
    facts.package = pkg.group(1) if pkg else ""
    for m in _JAVA_IMPORT.finditer(code):
        if m.group(1):  # static import: the class is everything but the member
            module, _, member = m.group(2).rpartition(".")
            facts.imports.append((module, (member,), 0))
        elif m.group(3):
            facts.imports.append((m.group(2), ("*",), 0))
        else:
            facts.imports.append((m.group(2), (), 0))
    body = _JAVA_IMPORT.sub("", _JAVA_PACKAGE.sub("", code))
    depth_at = _brace_depths(code)
    for m in _JAVA_TYPE.finditer(code):
        line = code.count("\n", 0, m.start()) + 1
        decl_text = lines[line - 1] if line - 1 < len(lines) else ""
        facts.declared.append(TypeDecl(m.group(2), m.group(1).lstrip("@"), line, _has_comment_above(lines, line),
                                       public=not re.search(r"\bprivate\b", decl_text),
                                       top_level=depth_at(m.start()) == 0))
    declared_names = {t.name for t in facts.declared}
    facts.references = {w for w in re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", body) if w not in declared_names}
    for pattern, reason in _JAVA_ENTRY:
        if pattern.search(code) and not facts.is_test:
            facts.entry_points.append(reason)
    return facts


PARSERS = {"python": parse_python, "swift": parse_swift, "java": parse_java}


def parse_file(root: Path, rel: str, language: str) -> FileFacts:
    try:
        source = (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return FileFacts(path=rel, language=language, is_test=is_test_path(rel, language), parse_error=str(exc))
    return PARSERS[language](rel, source)
