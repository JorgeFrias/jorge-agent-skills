#!/usr/bin/env python3
"""
swift_analyzer.py

Dependency-free Swift support for scan_project.py and measure_function_lengths.py.

Copies of this file live in code-refactor-srp-dry/, code-analysis-test-coverage/ and code-analysis-structure/
scripts/ so each skill stays self-contained. Keep all copies identical.

Python has `ast`; Swift has no parser in the standard library, so this module uses a small lexer and a
brace-tracking parser that is good enough for metrics:

1. `mask_source` blanks comments and string contents (keeping offsets and line numbers), so braces, keywords and
   operators inside them are never counted. String interpolations `\\( ... )` stay visible as code.
2. `tokenize` splits the masked code into tokens with line numbers.
3. `SwiftFileAnalyzer` walks the tokens with a brace stack and records:
   - functions: `func`, `init`, `deinit`, `subscript`, and computed properties (`var x: T { ... }`),
     with their line range, cyclomatic complexity and parameter count;
   - types: `class`, `struct`, `enum`, `actor`, `extension`, `protocol`, with their method count;
   - array literals of 3+ string literals (repeated schema candidates);
   - comment-free lines for duplicate detection.

Known limits (heuristics, not a compiler): regex literals (`/.../`) aren't recognised, and operator overloads named
with `<`/`>` can confuse generic-parameter counting. Both are rare in app code.
"""

import bisect
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ----------------------------------------------------------------------
# Masking: blank comments and string contents, keep offsets
# ----------------------------------------------------------------------

_STRING_OPEN = re.compile(r'(#*)("""|")')


@dataclass
class MaskedSource:
    """`code` has comments and string contents blanked; every string literal keeps a single `"` marker at its first
    character. `no_comments` only has comments blanked. `strings` maps a marker offset to the literal's text, or
    `None` when it contains an interpolation."""

    code: str
    no_comments: str
    strings: Dict[int, Optional[str]]


def _blank(buf: List[str], start: int, end: int) -> None:
    for k in range(start, min(end, len(buf))):
        if buf[k] != "\n":
            buf[k] = " "


def _skip_block_comment(src: str, i: int) -> int:
    """Returns the offset after a (possibly nested) block comment starting at `i`."""
    depth, j, n = 0, i, len(src)
    while j < n:
        if src.startswith("/*", j):
            depth += 1
            j += 2
        elif src.startswith("*/", j):
            depth -= 1
            j += 2
            if depth == 0:
                return j
        else:
            j += 1
    return n


def mask_source(src: str) -> MaskedSource:
    code, no_comments = list(src), list(src)
    strings: Dict[int, Optional[str]] = {}
    # Frames: ["code", paren_depth or None] | ["str", hashes, multiline, content_start, literal_start, interpolated]
    stack: List[list] = [["code", None]]
    i, n = 0, len(src)

    while i < n:
        frame = stack[-1]
        if frame[0] == "code":
            if src.startswith("//", i):
                end = src.find("\n", i)
                end = n if end == -1 else end
                _blank(code, i, end)
                _blank(no_comments, i, end)
                i = end
                continue
            if src.startswith("/*", i):
                end = _skip_block_comment(src, i)
                _blank(code, i, end)
                _blank(no_comments, i, end)
                i = end
                continue
            if src[i] in '"#':
                match = _STRING_OPEN.match(src, i)
                if match:
                    stack.append(["str", len(match.group(1)), match.group(2) == '"""', match.end(), i, False])
                    code[i] = '"'
                    _blank(code, i + 1, match.end())
                    i = match.end()
                    continue
            if frame[1] is not None:  # inside `\( ... )`
                if src[i] == "(":
                    frame[1] += 1
                elif src[i] == ")":
                    frame[1] -= 1
                    if frame[1] == 0:
                        code[i] = " "
                        stack.pop()
            i += 1
            continue

        _, hashes, multiline, content_start, literal_start, _ = frame
        if src[i] == "\\" and src.startswith("#" * hashes, i + 1):
            k = i + 1 + hashes
            if k < n and src[k] == "(":
                frame[5] = True
                _blank(code, i, k + 1)
                stack.append(["code", 1])
                i = k + 1
                continue
            _blank(code, i, k + 1)
            i = k + 1
            continue
        closer = ('"""' if multiline else '"') + "#" * hashes
        if src.startswith(closer, i):
            strings[literal_start] = None if frame[5] else src[content_start:i]
            _blank(code, i, i + len(closer))
            stack.pop()
            i += len(closer)
            continue
        if src[i] != "\n":
            code[i] = " "
        i += 1

    return MaskedSource(code="".join(code), no_comments="".join(no_comments), strings=strings)


# ----------------------------------------------------------------------
# Tokens
# ----------------------------------------------------------------------

_TOKEN = re.compile(
    r"`[^`\n]*`"                # escaped identifier
    r"|[A-Za-z_][A-Za-z0-9_]*"  # identifier / keyword
    r"|\d[\w.]*"                # number
    r"|&&|\|\||\?\?|->"         # multi-char operators that matter
    r'|"'                       # string literal marker
    r"|[^\s\w]"                 # any other single punctuation character
)


@dataclass
class Token:
    text: str
    offset: int
    line: int


def tokenize(code: str) -> List[Token]:
    line_starts = [0] + [m.end() for m in re.finditer("\n", code)]
    return [
        Token(m.group(0), m.start(), bisect.bisect_right(line_starts, m.start()))
        for m in _TOKEN.finditer(code)
    ]


# ----------------------------------------------------------------------
# Declarations
# ----------------------------------------------------------------------

FUNCTION_KEYWORDS = {"func", "init", "deinit", "subscript"}
TYPE_KEYWORDS = {"class", "struct", "enum", "actor", "extension", "protocol"}
# A pending declaration without a body is cancelled when one of these starts the next declaration.
DECLARATION_KEYWORDS = FUNCTION_KEYWORDS | TYPE_KEYWORDS | {"var", "let", "case", "typealias", "import", "associatedtype"}
ACCESSOR_ONLY = {"get", "set", "async", "throws", "mutating", "nonmutating"}
BRANCH_KEYWORDS = {"if", "guard", "for", "while"}


@dataclass
class SwiftFunction:
    name: str
    kind: str  # "func" | "init" | "deinit" | "subscript" | "property"
    start_line: int
    end_line: int
    complexity: int
    param_count: int
    parent: Optional[str]
    is_method: bool
    returns_some_view: bool
    body_start: int = 0  # token index of the opening `{`
    body_end: int = 0  # token index of the closing `}`

    @property
    def line_count(self) -> int:
        return self.end_line - self.start_line + 1


@dataclass
class SwiftType:
    name: str
    kind: str
    start_line: int
    end_line: int
    method_count: int

    @property
    def line_count(self) -> int:
        return self.end_line - self.start_line + 1


@dataclass
class _Frame:
    kind: str  # "type" | "func" | "property" | "block"
    name: str = ""
    decl_kind: str = ""
    start_line: int = 0
    body_start: int = 0  # token index of `{`
    param_count: int = 0
    returns_some_view: bool = False
    method_count: int = 0
    parent_path: Optional[str] = None
    is_method: bool = False


@dataclass
class _Pending:
    kind: str  # "type" | "func" | "property"
    decl_kind: str
    name: str
    line: int
    params_done: bool = False
    param_count: int = 0
    tokens: List[str] = field(default_factory=list)


def _is_decl_keyword(tokens: List[Token], k: int) -> bool:
    """`init` in `self.init(...)` or `.init(...)` is a call, not a declaration."""
    return k == 0 or tokens[k - 1].text != "."


def _is_type_declaration(tokens: List[Token], k: int) -> bool:
    """`class func`, `class var` and `.class` aren't type declarations."""
    if not _is_decl_keyword(tokens, k) or k + 1 >= len(tokens):
        return False
    following = tokens[k + 1].text
    return following not in DECLARATION_KEYWORDS and bool(re.match(r"[A-Za-z_`]", following))


def _read_name(tokens: List[Token], k: int) -> Tuple[str, int]:
    """Reads a (possibly dotted) name starting at `k`. Returns the name and the next index."""
    parts: List[str] = []
    while k < len(tokens):
        text = tokens[k].text
        if re.match(r"[A-Za-z_`]", text):
            parts.append(text.strip("`"))
            k += 1
            if k < len(tokens) and tokens[k].text == "." and k + 1 < len(tokens) and re.match(r"[A-Za-z_`]", tokens[k + 1].text):
                k += 1
                continue
        break
    return ".".join(parts), k


def _read_function_name(tokens: List[Token], k: int) -> Tuple[str, int]:
    """After `func`: an identifier or an operator (`==`, `<`, ...), up to `(` or a generic `<`."""
    if k < len(tokens) and re.match(r"[A-Za-z_`]", tokens[k].text):
        return tokens[k].text.strip("`"), k + 1
    name = ""
    while k < len(tokens) and tokens[k].text not in ("(", "{"):
        name += tokens[k].text
        k += 1
    return name, k


def _count_parameters(tokens: List[Token], code: str, open_index: int) -> Tuple[int, int]:
    """Counts parameters in the list opened at `open_index`. Returns (count, index of the closing paren).

    Default values may contain closures and calls, so nesting of (), [], {} is tracked. Generic arguments
    (`Result<A, B>`) count as nesting only when `<` touches the preceding identifier, which keeps `a < b` out.
    """
    depth = {"(": 0, "[": 0, "{": 0, "<": 0}
    closers = {")": "(", "]": "[", "}": "{"}
    commas, has_content, k = 0, False, open_index
    while k < len(tokens):
        text = tokens[k].text
        if text in depth and text != "<":
            depth[text] += 1
        elif text == "<" and k > 0 and tokens[k].offset > 0 and not code[tokens[k].offset - 1].isspace():
            depth["<"] += 1
        elif text == ">" and depth["<"] > 0:
            depth["<"] -= 1
        elif text in closers:
            depth[closers[text]] -= 1
            if text == ")" and depth["("] == 0:
                return (commas + 1 if has_content else 0), k
        elif text == "," and depth["("] == 1 and depth["["] == 0 and depth["{"] == 0 and depth["<"] == 0:
            commas += 1
        if k > open_index and not (text == ")" and depth["("] == 0):
            has_content = True
        k += 1
    return (commas + 1 if has_content else 0), k


def _is_ternary(code: str, offset: int) -> bool:
    before = code[offset - 1] if offset > 0 else " "
    after = code[offset + 1] if offset + 1 < len(code) else " "
    return before.isspace() and after.isspace()


def cyclomatic_complexity(tokens: List[Token], code: str, start: int, end: int) -> int:
    """McCabe complexity over tokens[start...end]: 1 + if/guard/for/while + switch cases + catch + &&, ||, ??
    and the ternary operator. `#if` and `if case` are counted once."""
    complexity = 1
    for k in range(start, min(end + 1, len(tokens))):
        text = tokens[k].text
        previous = tokens[k - 1].text if k > 0 else ""
        if text in BRANCH_KEYWORDS:
            if previous != "#":
                complexity += 1
        elif text == "case":
            if previous not in BRANCH_KEYWORDS and previous != ",":
                complexity += 1
        elif text in ("catch", "&&", "||", "??"):
            complexity += 1
        elif text == "?" and _is_ternary(code, tokens[k].offset):
            complexity += 1
    return complexity


def _returns_some_view(signature: List[str]) -> bool:
    return any(a == "some" and b in ("View", "Scene", "Commands") for a, b in zip(signature, signature[1:]))


class SwiftFileAnalyzer:
    """Same outputs as scan_project's Python analyzer, for one `.swift` file."""

    def __init__(self, content: str):
        self.content = content
        self.masked = mask_source(content)
        self.tokens = tokenize(self.masked.code)
        self.functions: List[SwiftFunction] = []
        self.types: List[SwiftType] = []
        self.literal_tuples: List[Tuple[Tuple[str, ...], int]] = []

    def analyze(self) -> "SwiftFileAnalyzer":
        self._parse_declarations()
        self._extract_literal_tuples()
        return self

    # MARK: Declarations

    def _scope_path(self, stack: List[_Frame]) -> Optional[str]:
        names = [f.name for f in stack if f.kind in ("type", "func", "property") and f.name]
        return ".".join(names) if names else None

    def _parse_declarations(self) -> None:
        tokens, code = self.tokens, self.masked.code
        stack: List[_Frame] = []
        pending: Optional[_Pending] = None
        k = 0
        while k < len(tokens):
            token = tokens[k]
            text = token.text

            if pending is not None:
                # A declaration without a body (protocol requirement, stored property) ends at the next declaration,
                # at the end of its scope, or, for a property, at `=` or the end of its line.
                cancelled = (
                    text == "}"
                    or (text in DECLARATION_KEYWORDS and _is_decl_keyword(tokens, k))
                    or (pending.kind == "property" and (text == "=" or token.line != pending.line))
                )
                if cancelled:
                    pending = None

            if text == "{":
                stack.append(self._open_frame(pending, stack, k))
                pending = None
            elif text == "}":
                if stack:
                    self._close_frame(stack.pop(), stack, k)
            elif pending is not None and pending.kind == "func" and not pending.params_done and text == "(":
                pending.param_count, k = _count_parameters(tokens, code, k)
                pending.params_done = True
            elif text in FUNCTION_KEYWORDS and _is_decl_keyword(tokens, k):
                pending = self._start_function(tokens, k)
                if text == "func":
                    k = _read_function_name(tokens, k + 1)[1] - 1
            elif text in TYPE_KEYWORDS and _is_type_declaration(tokens, k):
                name, next_k = _read_name(tokens, k + 1)
                pending = _Pending(kind="type", decl_kind=text, name=name, line=token.line)
                k = next_k - 1
            elif text == "var" and _is_decl_keyword(tokens, k) and k + 1 < len(tokens):
                pending = _Pending(kind="property", decl_kind="var", name=tokens[k + 1].text.strip("`"), line=token.line)
                k += 1
            elif pending is not None:
                pending.tokens.append(text)
            k += 1

    def _start_function(self, tokens: List[Token], k: int) -> _Pending:
        keyword = tokens[k].text
        name = _read_function_name(tokens, k + 1)[0] if keyword == "func" else keyword
        return _Pending(kind="func", decl_kind=keyword, name=name, line=tokens[k].line, params_done=keyword == "deinit")

    def _open_frame(self, pending: Optional[_Pending], stack: List[_Frame], k: int) -> _Frame:
        parent_path = self._scope_path(stack)
        if pending is None or (pending.kind == "func" and not pending.params_done):
            return _Frame(kind="block", body_start=k)
        enclosing = next((f for f in reversed(stack) if f.kind != "block"), None)
        return _Frame(
            kind=pending.kind,
            name=pending.name,
            decl_kind=pending.decl_kind,
            start_line=pending.line,
            body_start=k,
            param_count=pending.param_count,
            returns_some_view=_returns_some_view(pending.tokens),
            parent_path=parent_path,
            is_method=enclosing is not None and enclosing.kind == "type",
        )

    def _close_frame(self, frame: _Frame, stack: List[_Frame], k: int) -> None:
        end_line = self.tokens[k].line
        if frame.kind == "type":
            self.types.append(SwiftType(frame.name, frame.decl_kind, frame.start_line, end_line, frame.method_count))
            return
        if frame.kind not in ("func", "property"):
            return
        body = {t.text for t in self.tokens[frame.body_start + 1 : k]}
        if frame.kind == "property" and body <= ACCESSOR_ONLY:
            return  # protocol requirement `{ get set }`
        if frame.kind == "func":
            enclosing = next((f for f in reversed(stack) if f.kind != "block"), None)
            if enclosing is not None and enclosing.kind == "type":
                enclosing.method_count += 1
        self.functions.append(
            SwiftFunction(
                name=frame.name,
                kind="property" if frame.kind == "property" else frame.decl_kind,
                start_line=frame.start_line,
                end_line=end_line,
                complexity=cyclomatic_complexity(self.tokens, self.masked.code, frame.body_start, k),
                param_count=frame.param_count,
                parent=frame.parent_path,
                is_method=frame.is_method,
                returns_some_view=frame.returns_some_view,
                body_start=frame.body_start,
                body_end=k,
            )
        )

    # MARK: Literal collections

    def _extract_literal_tuples(self) -> None:
        """Array literals whose elements are all 3+ plain string literals: `["a", "b", "c"]`."""
        tokens = self.tokens
        for k, token in enumerate(tokens):
            if token.text != "[":
                continue
            values: List[str] = []
            expect_value, j = True, k + 1
            while j < len(tokens):
                text = tokens[j].text
                if expect_value and text == '"':
                    value = self.masked.strings.get(tokens[j].offset)
                    if value is None:
                        break
                    values.append(value)
                    expect_value = False
                elif not expect_value and text == ",":
                    expect_value = True
                elif text == "]":
                    canon = tuple(sorted(v.strip() for v in values if v.strip()))
                    if len(canon) >= 3:
                        self.literal_tuples.append((canon, token.line))
                    break
                else:
                    break
                j += 1

    # MARK: Duplicate detection input

    _TRIVIAL_LINE = re.compile(r"^[\]\)\}]+[\]\)\},;]*$|^import\s")

    def normalized_lines(self) -> List[Tuple[int, str]]:
        """Comment-free, stripped lines, without blank lines, lone closing brackets and imports."""
        result: List[Tuple[int, str]] = []
        for lineno, line in enumerate(self.masked.no_comments.splitlines(), start=1):
            stripped = line.strip()
            if stripped and not self._TRIVIAL_LINE.match(stripped):
                result.append((lineno, stripped))
        return result


def analyze_swift_file(path: Path) -> SwiftFileAnalyzer:
    return SwiftFileAnalyzer(path.read_text(encoding="utf-8")).analyze()
