#!/usr/bin/env python3
"""
swift_coverage.py

Swift support for scan_test_coverage.py, built on swift_analyzer.py (a dependency-free lexer and brace parser).

Production side: for every func, init, subscript and computed property it measures branches, nil/empty guards,
boundary comparisons (`<`, `<=`, `>`, `>=` written with spaces, so generics stay out) and `throw` statements.

Test side: it recognises
- XCTest: `func test...()` methods; assertions are `XCTAssert*`, `XCTFail`, `XCTUnwrap`; `XCTAssertThrowsError`
  counts as an error-path test.
- Swift Testing: functions marked `@Test`; assertions are `#expect` and `#require`; `#expect(throws: ...)` counts
  as an error-path test, and `@Test(arguments: [...])` as a parametrized test.
Called identifiers are every name followed by `(` or reached through `.`, so `sut.total` matches the `total`
computed property and `Cart(...)` matches `Cart.init`.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Set, Tuple

from swift_analyzer import BRANCH_KEYWORDS, DECLARATION_KEYWORDS, SwiftFileAnalyzer, SwiftFunction, Token

ASSERTION_PREFIXES = ("XCTAssert", "XCTFail", "XCTUnwrap")
MACRO_ASSERTIONS = {"expect", "require"}
BINDING_KEYWORDS = {"if", "guard", "while"}


@dataclass
class SwiftFunctionMetrics:
    function: SwiftFunction
    complexity: int
    branches_count: int
    guard_null_count: int
    guard_boundary_count: int
    raises_count: int
    raised_exceptions: List[str] = field(default_factory=list)
    is_private: bool = False
    # (qualifier, name, is_call): `helper()` -> (None, "helper", True), `self.total` -> ("self", "total", False),
    # `store.load()` -> ("store", "load", True), `Cart(...)` -> (None, "Cart", True)
    callees: Set[Tuple[Optional[str], str, bool]] = field(default_factory=set)


@dataclass
class SwiftTestFunction:
    test_name: str
    start_line: int
    end_line: int
    assertion_count: int
    has_error_test: bool
    is_parametrized: bool
    parametrized_cases: int
    called_identifiers: Set[str] = field(default_factory=set)


def _is_spaced_operator(code: str, start: int, length: int) -> bool:
    before = code[start - 1] if start > 0 else " "
    after = code[start + length] if start + length < len(code) else " "
    return before.isspace() and after.isspace()


def _measure(analyzer: SwiftFileAnalyzer, fn: SwiftFunction) -> SwiftFunctionMetrics:
    tokens, code = analyzer.tokens, analyzer.masked.code
    null_guards = boundary_guards = 0
    raised: List[str] = []
    for k in range(fn.body_start + 1, fn.body_end):
        text = tokens[k].text
        previous = tokens[k - 1].text
        following = tokens[k + 1].text if k + 1 < len(tokens) else ""
        if text in ("let", "var") and previous in BINDING_KEYWORDS:
            null_guards += 1  # optional binding: `if let`, `guard let`
        elif text == "nil" and previous == "=" and k >= 2 and tokens[k - 2].text in ("=", "!"):
            null_guards += 1  # `== nil`, `!= nil`
        elif text == "isEmpty" and previous == ".":
            null_guards += 1
        elif text in ("0", '"') and previous == "=" and k >= 2 and tokens[k - 2].text in ("=", "!"):
            null_guards += 1  # `== 0`, `== ""`
        elif text in ("<", ">"):
            length = 2 if following == "=" and tokens[k + 1].offset == tokens[k].offset + 1 else 1
            if _is_spaced_operator(code, tokens[k].offset, length):
                boundary_guards += 1
        elif text == "throw":
            raised.append(following if following[:1].isalpha() else "Error")
    complexity = fn.complexity
    return SwiftFunctionMetrics(
        function=fn,
        complexity=complexity,
        branches_count=complexity - 1,
        guard_null_count=null_guards,
        guard_boundary_count=boundary_guards,
        raises_count=len(raised),
        raised_exceptions=raised,
        is_private=_is_private(analyzer, fn),
        callees=_callees(tokens, fn.body_start, fn.body_end),
    )


_NOT_CALLEES = BRANCH_KEYWORDS | DECLARATION_KEYWORDS | {
    "switch", "return", "try", "await", "throw", "in", "where", "else", "do", "catch", "defer", "self", "Self",
    "super", "nil", "true", "false", "as", "is", "some", "any",
}


def _callees(tokens: List[Token], start: int, end: int) -> Set[Tuple[Optional[str], str, bool]]:
    found: Set[Tuple[Optional[str], str, bool]] = set()
    for k in range(start + 1, end):
        text = tokens[k].text
        if not (text[:1].isalpha() or text[:1] == "_") or text in _NOT_CALLEES:
            continue
        previous = tokens[k - 1].text
        if previous == "#":  # #expect, #if
            continue
        is_call = k + 1 < len(tokens) and tokens[k + 1].text == "("
        if previous == ".":
            owner = tokens[k - 2].text if k >= 2 else ""
            qualifier = owner if (owner[:1].isalpha() or owner[:1] == "_") else "?"
            found.add((qualifier, text, is_call))
        else:
            found.add((None, text, is_call))
    return found


def _is_private(analyzer: SwiftFileAnalyzer, fn: SwiftFunction) -> bool:
    """`private` / `fileprivate`, but not `private(set)`, which only restricts the setter."""
    decl = _declaration_index(analyzer.tokens, fn)
    if decl is None:
        return False
    attrs = _attribute_tokens(analyzer.tokens, decl)
    for i, token in enumerate(attrs):
        if token.text in ("private", "fileprivate"):
            if i + 1 < len(attrs) and attrs[i + 1].text == "(":
                continue
            return True
    return False


def analyze_production_file(content: str, skip_view_builders: bool = False) -> List[SwiftFunctionMetrics]:
    """Top-level functions and type members; local functions and `deinit` are left out, like nested Python defs."""
    return production_metrics(SwiftFileAnalyzer(content).analyze(), skip_view_builders)


def production_metrics(analyzer: SwiftFileAnalyzer, skip_view_builders: bool = False) -> List[SwiftFunctionMetrics]:
    result = []
    for fn in analyzer.functions:
        if fn.kind == "deinit" or not (fn.is_method or fn.parent is None):
            continue
        if skip_view_builders and fn.returns_some_view:
            continue
        result.append(_measure(analyzer, fn))
    return sorted(result, key=lambda m: m.function.start_line)


# ----------------------------------------------------------------------
# Test files
# ----------------------------------------------------------------------


def _find_keyword(tokens: List[Token], fn: SwiftFunction) -> Optional[int]:
    for k in range(fn.body_start - 1, -1, -1):
        if tokens[k].text == "func" and tokens[k].line == fn.start_line:
            return k
    return None


def _attribute_tokens(tokens: List[Token], func_index: int) -> List[Token]:
    """Tokens of the attributes and modifiers in front of `func` (`@Test(arguments: [...]) @MainActor`)."""
    depth, k = 0, func_index - 1
    while k >= 0:
        text = tokens[k].text
        if text in (")", "]"):
            depth += 1
        elif text in ("(", "["):
            depth -= 1
        elif depth == 0 and (text in ("{", "}", ";") or text in DECLARATION_KEYWORDS):
            break
        k -= 1
    return tokens[k + 1 : func_index]


def _parse_test_attribute(attrs: List[Token]) -> Tuple[bool, bool, int]:
    """Returns (is_swift_testing_test, is_parametrized, case_count)."""
    texts = [t.text for t in attrs]
    is_test = any(a == "@" and b == "Test" for a, b in zip(texts, texts[1:]))
    if not is_test or "arguments" not in texts:
        return is_test, False, 0
    k = texts.index("arguments") + 1
    if k + 1 >= len(texts) or texts[k] != ":" or texts[k + 1] != "[":
        return True, True, 0  # e.g. `arguments: Mode.allCases`
    depth, commas, has_content = 0, 0, False
    for text in texts[k + 1 :]:
        if text in ("(", "[", "{"):
            depth += 1
        elif text in (")", "]", "}"):
            depth -= 1
            if depth == 0:
                break
        elif text == "," and depth == 1:
            commas += 1
        if depth >= 1 and text != "[":
            has_content = True
    return True, True, commas + 1 if has_content else 0


def _scan_test_body(tokens: List[Token], start: int, end: int) -> Tuple[int, bool, Set[str]]:
    assertions, has_error_test, called = 0, False, set()
    for k in range(start + 1, end):
        text = tokens[k].text
        previous = tokens[k - 1].text
        following = tokens[k + 1].text if k + 1 < len(tokens) else ""
        if text.startswith(ASSERTION_PREFIXES):
            assertions += 1
            if text == "XCTAssertThrowsError":
                has_error_test = True
        elif previous == "#" and text in MACRO_ASSERTIONS:
            assertions += 1
            if following == "(" and k + 3 < len(tokens) and tokens[k + 2].text == "throws" and tokens[k + 3].text == ":":
                has_error_test = True
        if not text[:1].isalpha() and not text.startswith(("_", "`")):
            continue
        name = text.strip("`")
        if previous == ".":
            called.add(name)
            owner = tokens[k - 2].text if k >= 2 else ""
            if owner[:1].isalpha():
                called.add(f"{owner}.{name}")
        elif following == "(":
            called.add(name)
    return assertions, has_error_test, called


def analyze_test_file(content: str) -> List[SwiftTestFunction]:
    analyzer = SwiftFileAnalyzer(content).analyze()
    tokens = analyzer.tokens
    tests = []
    for fn in analyzer.functions:
        if fn.kind != "func":
            continue
        func_index = _find_keyword(tokens, fn)
        attrs = _attribute_tokens(tokens, func_index) if func_index is not None else []
        is_swift_testing, is_parametrized, cases = _parse_test_attribute(attrs)
        if not (is_swift_testing or (fn.name.startswith("test") and fn.is_method)):
            continue
        assertions, has_error_test, called = _scan_test_body(tokens, fn.body_start, fn.body_end)
        tests.append(
            SwiftTestFunction(
                test_name=fn.name,
                start_line=fn.start_line,
                end_line=fn.end_line,
                assertion_count=assertions,
                has_error_test=has_error_test,
                is_parametrized=is_parametrized,
                parametrized_cases=cases,
                called_identifiers=called,
            )
        )
    return tests


# ----------------------------------------------------------------------
# Signatures (used by propose_test_schema.py)
# ----------------------------------------------------------------------

SIGNATURE_KEYWORDS = {"func", "init", "subscript", "var"}


@dataclass
class SwiftParam:
    label: Optional[str]  # argument label used at the call site; None for `_` (and subscripts by default)
    name: str
    type: str
    default: Optional[str] = None


@dataclass
class SwiftSignature:
    params: List[SwiftParam]
    return_type: Optional[str]
    throws: bool
    is_async: bool
    is_static: bool
    is_mutating: bool = False


def _declaration_index(tokens: List[Token], fn: SwiftFunction) -> Optional[int]:
    for k in range(fn.body_start - 1, -1, -1):
        if tokens[k].line < fn.start_line:
            return None
        if tokens[k].text in SIGNATURE_KEYWORDS and tokens[k].line == fn.start_line:
            return k
    return None


def _split_top_level(text: str) -> List[str]:
    parts, depth, current = [], 0, ""
    for ch in text:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>" and depth > 0:
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def _parse_param(text: str, is_subscript: bool) -> SwiftParam:
    head, _, rest = text.partition(":")
    type_text, _, default = rest.partition("=")
    names = head.split()
    names = [n for n in names if n not in ("inout", "isolated", "borrowing", "consuming")]
    if len(names) >= 2:
        label = None if names[0] == "_" else names[0]
        name = names[1]
    else:
        name = names[0] if names else "value"
        label = None if is_subscript else name
    return SwiftParam(label=label, name=name.strip("`"), type=type_text.strip(), default=default.strip() or None)


def parse_signature(analyzer: SwiftFileAnalyzer, fn: SwiftFunction) -> SwiftSignature:
    tokens, code, src = analyzer.tokens, analyzer.masked.code, analyzer.content
    decl = _declaration_index(tokens, fn)
    if decl is None:
        return SwiftSignature([], None, False, False, False)
    modifiers = {t.text for t in _attribute_tokens(tokens, decl)}
    is_static = bool(modifiers & {"static", "class"})
    is_mutating = "mutating" in modifiers
    start, end = tokens[decl].offset, tokens[fn.body_start].offset
    masked_sig = code[start:end]

    if fn.kind == "property":
        _, _, type_text = src[start:end].partition(":")
        return SwiftSignature([], type_text.strip() or None, "throws" in masked_sig.split(), "async" in masked_sig.split(), is_static)

    params: List[SwiftParam] = []
    open_paren = masked_sig.find("(")
    close_paren = open_paren
    if open_paren != -1:
        depth = 0
        for i in range(open_paren, len(masked_sig)):
            if masked_sig[i] == "(":
                depth += 1
            elif masked_sig[i] == ")":
                depth -= 1
                if depth == 0:
                    close_paren = i
                    break
        params = [
            _parse_param(p, fn.kind == "subscript")
            for p in _split_top_level(src[start + open_paren + 1 : start + close_paren])
        ]
    tail = masked_sig[close_paren + 1 :]
    words = re.findall(r"[A-Za-z_]+", tail.split("->")[0])
    return_type = None
    if "->" in tail:
        arrow = start + close_paren + 1 + tail.index("->") + 2
        return_text = src[arrow:end]
        return_type = re.split(r"\bwhere\b", return_text)[0].strip() or None
    return SwiftSignature(
        params=params,
        return_type=return_type,
        throws="throws" in words or "rethrows" in words,
        is_async="async" in words,
        is_static=is_static,
        is_mutating=is_mutating,
    )
