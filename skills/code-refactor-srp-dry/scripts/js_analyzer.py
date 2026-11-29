#!/usr/bin/env python3
"""
js_analyzer.py

Dependency-free JavaScript and TypeScript support (.js .jsx .mjs .cjs .ts .tsx .mts .cts) for scan_project.py and
measure_function_lengths.py. Same approach as swift_analyzer.py, whose token and parameter helpers it reuses:

1. `mask_source` blanks comments, strings, template-literal text and regex literals (keeping offsets and line
   numbers). Template `${ ... }` stays visible as code.
2. Brackets are matched once; a function's body is the span from its `{` (or `(` for `() => (...)`) to the match.
3. Functions are found from their parameter list: `function name(...)`, `name(...) {` (methods, object methods),
   `name = (...) =>`, `name: (...) =>`, `name = x =>`, with an optional TypeScript return type. Anonymous callbacks
   (`arr.map(x => {...})`, `useEffect(() => {...})`) aren't reported; their lines count in the enclosing function.
4. Classes are `class Name ... {`. Interfaces, type aliases and enums aren't counted.

Known limits (heuristics, not a compiler): an apostrophe in JSX text opens a string that ends at the end of the line,
so that line's code is hidden; a TypeScript return type written as an object literal (`(): { a: T } {`) is mistaken
for the body.
"""

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from swift_analyzer import SwiftFunction, SwiftType, Token, _blank, _count_parameters, _is_ternary

# Previous significant character or keyword after which `/` starts a regex instead of dividing. `<` is left out so
# JSX closing tags (`</div>`) aren't read as regexes.
_REGEX_AFTER_CHARS = set("(,=:[!&|?{};+-*%~^>")
_REGEX_AFTER_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "yield", "await"}


class MaskedSource:
    """`code` has comments, strings and regexes blanked; every string literal keeps one `"` at its first character.
    `no_comments` only has comments blanked. `strings` maps a marker offset to the literal's text, or `None` when
    it's a template with `${}`."""

    def __init__(self, code: str, no_comments: str, strings: Dict[int, Optional[str]]):
        self.code, self.no_comments, self.strings = code, no_comments, strings


def _regex_allowed(src: str, i: int) -> bool:
    j = i - 1
    while j >= 0 and src[j].isspace():
        j -= 1
    if j < 0:
        return True
    if src[j] in _REGEX_AFTER_CHARS:
        return True
    word = re.search(r"[A-Za-z_$]+$", src[: j + 1])
    return bool(word and word.group(0) in _REGEX_AFTER_WORDS)


def _end_of_regex(src: str, i: int) -> int:
    """Offset after a regex literal starting at `i` (`/`), or -1 if the line ends first."""
    in_class, j, n = False, i + 1, len(src)
    while j < n and src[j] != "\n":
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < n and (src[j].isalnum()):
                j += 1  # flags
            return j
        j += 1
    return -1


def mask_source(src: str) -> MaskedSource:
    code, no_comments = list(src), list(src)
    strings: Dict[int, Optional[str]] = {}
    # Frames: ["code", brace_depth or None] | ["tpl", content_start, literal_start, interpolated]
    stack: List[list] = [["code", None]]
    i, n = 0, len(src)

    while i < n:
        frame = stack[-1]
        c = src[i]
        if frame[0] == "code":
            if src.startswith("//", i):
                end = src.find("\n", i)
                end = n if end == -1 else end
                _blank(code, i, end)
                _blank(no_comments, i, end)
                i = end
                continue
            if src.startswith("/*", i):
                end = src.find("*/", i + 2)
                end = n if end == -1 else end + 2
                _blank(code, i, end)
                _blank(no_comments, i, end)
                i = end
                continue
            if c in "'\"":
                # Quoted strings can't span lines: stop at the newline so a stray apostrophe (JSX text) hides one line.
                j = i + 1
                while j < n and src[j] != c and src[j] != "\n":
                    j += 2 if src[j] == "\\" else 1
                j = min(j, n)
                strings[i] = src[i + 1 : j]
                end = j + 1 if j < n and src[j] == c else j
                code[i] = '"'
                _blank(code, i + 1, end)
                i = end
                continue
            if c == "`":
                stack.append(["tpl", i + 1, i, False])
                code[i] = '"'
                i += 1
                continue
            if c == "/" and _regex_allowed(src, i):
                end = _end_of_regex(src, i)
                if end != -1:
                    _blank(code, i, end)
                    i = end
                    continue
            if frame[1] is not None:  # inside `${ ... }`
                if c == "{":
                    frame[1] += 1
                elif c == "}":
                    frame[1] -= 1
                    if frame[1] == 0:
                        code[i] = " "
                        stack.pop()
            i += 1
            continue

        # Template literal text.
        if c == "\\":
            _blank(code, i, i + 2)
            i += 2
            continue
        if src.startswith("${", i):
            frame[3] = True
            _blank(code, i, i + 2)
            stack.append(["code", 1])
            i += 2
            continue
        if c == "`":
            strings[frame[2]] = None if frame[3] else src[frame[1] : i]
            code[i] = " "
            stack.pop()
            i += 1
            continue
        if c != "\n":
            code[i] = " "
        i += 1

    return MaskedSource("".join(code), "".join(no_comments), strings)


_TOKEN = re.compile(
    r"[A-Za-z_$#][A-Za-z0-9_$]*"   # identifier / keyword / #private
    r"|\d[\w.]*"                   # number
    r"|=>|&&|\|\||\?\?|\?\."       # multi-char operators that matter
    r'|"'                          # string literal marker
    r"|[^\s\w]"                    # any other single punctuation character
)


def tokenize(code: str) -> List[Token]:
    tokens, line = [], 1
    last = 0
    for m in _TOKEN.finditer(code):
        line += code.count("\n", last, m.start())
        last = m.start()
        tokens.append(Token(m.group(0), m.start(), line))
    return tokens


def match_brackets(tokens: List[Token]) -> Dict[int, int]:
    """Opening token index -> closing token index for (), [] and {}. Unbalanced brackets are left out."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: List[int] = []
    matches: Dict[int, int] = {}
    for k, token in enumerate(tokens):
        if token.text in "([{" and len(token.text) == 1:
            stack.append(k)
        elif token.text in pairs:
            while stack and tokens[stack[-1]].text != pairs[token.text]:
                stack.pop()
            if stack:
                matches[stack.pop()] = k
    return matches


NOT_FUNCTION_NAMES = {"if", "for", "while", "switch", "catch", "with", "await", "return", "typeof", "case", "new", "super", "function"}
_IDENT = re.compile(r"[A-Za-z_$#]")


def cyclomatic_complexity(tokens: List[Token], code: str, start: int, end: int) -> int:
    """McCabe complexity over tokens[start...end]: 1 + if/for/while + switch cases + catch + &&, ||, ?? + ternary."""
    complexity = 1
    for token in tokens[start : end + 1]:
        text = token.text
        if text in ("if", "for", "while", "case", "catch", "&&", "||", "??"):
            complexity += 1
        elif text == "?" and _is_ternary(code, token.offset):
            complexity += 1
    return complexity


class JsFileAnalyzer:
    """Same outputs as swift_analyzer.SwiftFileAnalyzer, for one JavaScript or TypeScript file."""

    def __init__(self, content: str):
        self.content = content
        self.masked = mask_source(content)
        self.tokens = tokenize(self.masked.code)
        self.matches = match_brackets(self.tokens)
        self.functions: List[SwiftFunction] = []
        self.types: List[SwiftType] = []
        self.literal_tuples: List[Tuple[Tuple[str, ...], int]] = []

    def analyze(self) -> "JsFileAnalyzer":
        found = []  # (body_start, body_end, name, kind, start_line, param_count)
        classes = []  # (body_start, body_end, name, start_line)
        tokens = self.tokens
        for k, token in enumerate(tokens):
            if token.text == "(":
                fn = self._function_at_params(k)
                if fn:
                    found.append(fn)
            elif token.text == "=>" and k > 0 and _IDENT.match(tokens[k - 1].text):
                fn = self._single_param_arrow(k)
                if fn:
                    found.append(fn)
            elif token.text == "class" and (k == 0 or tokens[k - 1].text != "."):
                cls = self._class_at(k)
                if cls:
                    classes.append(cls)
        self._build(found, classes)
        self._extract_literal_tuples()
        return self

    # MARK: Detection

    def _skip_generics_back(self, k: int) -> int:
        """`k` is the index before `(`; steps back over `<T, U>` and returns the index before it."""
        if k < 0 or self.tokens[k].text != ">":
            return k
        depth = 0
        while k >= 0:
            if self.tokens[k].text == ">":
                depth += 1
            elif self.tokens[k].text == "<":
                depth -= 1
                if depth == 0:
                    return k - 1
            k -= 1
        return k

    def _body_after(self, k: int) -> Tuple[Optional[int], bool]:
        """`k` is the index after a parameter list. Skips a `: ReturnType`, then returns (index of `{`, `=>` or None,
        is_arrow)."""
        tokens = self.tokens
        if k < len(tokens) and tokens[k].text == ":":
            depth = 0
            k += 1
            while k < len(tokens):
                text = tokens[k].text
                if depth == 0 and text in ("{", "=>"):
                    break
                if text in ("(", "[", "<"):
                    depth += 1
                elif text in (")", "]", ">"):
                    depth -= 1
                    if depth < 0:
                        return None, False
                elif depth == 0 and text in (";", ",", "=", "}"):
                    return None, False
                k += 1
        if k >= len(tokens):
            return None, False
        if tokens[k].text == "=>":
            return k, True
        return (k, False) if tokens[k].text == "{" else (None, False)

    def _arrow_body(self, arrow: int) -> Optional[Tuple[int, int]]:
        """Body span of an arrow function whose `=>` is at `arrow`: a `{ block }` or a `( expression )`."""
        k = arrow + 1
        if k < len(self.tokens) and self.tokens[k].text in ("{", "(") and k in self.matches:
            return k, self.matches[k]
        return None

    def _name_before(self, k: int) -> Optional[str]:
        """Name of an anonymous function or arrow whose first token is right after `k`: `name =`, `name:`,
        `export default`. None for callbacks."""
        tokens = self.tokens
        while k >= 0 and tokens[k].text in ("async", "function", "*"):
            k -= 1
        if k < 1:
            return None
        text = tokens[k].text
        if text == "default":
            return "default"
        if text == "=" and tokens[k - 1].text not in ("=", "!", "<", ">"):
            k -= 1
            # Skip a TypeScript type annotation: `const f: Handler = ...`
            j = k
            while j >= 0 and tokens[j].text not in ("const", "let", "var", ";", "{", "}", "(", ","):
                if tokens[j].text == ":" and j > 0 and _IDENT.match(tokens[j - 1].text):
                    k = j - 1
                    break
                j -= 1
            return tokens[k].text if _IDENT.match(tokens[k].text) else None
        if text == ":" and _IDENT.match(tokens[k - 1].text):
            return tokens[k - 1].text
        return None

    def _function_at_params(self, k: int):
        tokens = self.tokens
        close = self.matches.get(k)
        if close is None:
            return None
        body, is_arrow = self._body_after(close + 1)
        if body is None:
            return None
        before = self._skip_generics_back(k - 1)
        prev = tokens[before].text if before >= 0 else ""
        if is_arrow:
            span = self._arrow_body(body)
            if span is None:
                return None
            if prev == "async":
                before -= 1
            name = self._name_before(before)
            kind = "arrow"
        else:
            span = (body, self.matches.get(body))
            if span[1] is None or prev in NOT_FUNCTION_NAMES and prev != "function":
                return None
            if prev == "function":
                name, kind = self._name_before(before - 1), "function"
            elif prev == "]":
                name, kind = "[computed]", "method"
            elif _IDENT.match(prev):
                is_decl = before > 0 and tokens[before - 1].text in ("function", "*")
                name, kind = prev, "function" if is_decl else "method"
            else:
                return None
        if name is None:
            return None
        count, _ = _count_parameters(tokens, self.masked.code, k)
        return span[0], span[1], name, kind, tokens[max(before, 0)].line, count

    def _single_param_arrow(self, k: int):
        """`x => { ... }`, where `k` is the `=>`."""
        param = k - 1
        if param > 0 and self.tokens[param - 1].text == ")":
            return None
        span = self._arrow_body(k)
        if span is None:
            return None
        before = param - 1
        if before >= 0 and self.tokens[before].text == "async":
            before -= 1
        name = self._name_before(before)
        return (span[0], span[1], name, "arrow", self.tokens[param].line, 1) if name else None

    def _class_at(self, k: int):
        tokens = self.tokens
        nxt = tokens[k + 1].text if k + 1 < len(tokens) else ""
        if not (_IDENT.match(nxt) or nxt == "{"):
            return None
        name = nxt if nxt not in ("extends", "implements", "{") else (self._name_before(k - 1) or "<anonymous>")
        j = k + 1
        while j < len(tokens) and tokens[j].text != "{":
            if tokens[j].text in (";", ")"):
                return None
            j += 1
        if j not in self.matches:
            return None
        return j, self.matches[j], name, tokens[k].line

    # MARK: Results

    def _build(self, found, classes) -> None:
        containers = [(s, e, name, "function") for s, e, name, *_ in found] + [(s, e, n, "class") for s, e, n, _ in classes]

        def enclosing(start: int, end: int) -> List[Tuple[int, int, str, str]]:
            outer = [c for c in containers if c[0] < start and end <= c[1]]
            return sorted(outer, key=lambda c: c[0])

        method_counts: Dict[int, int] = {}
        for start, end, name, kind, line, params in found:
            chain = enclosing(start, end)
            is_method = bool(chain) and chain[-1][3] == "class"
            if is_method:
                method_counts[chain[-1][0]] = method_counts.get(chain[-1][0], 0) + 1
            self.functions.append(
                SwiftFunction(
                    name=name,
                    kind="method" if is_method else kind,
                    start_line=line,
                    end_line=self.tokens[end].line,
                    complexity=cyclomatic_complexity(self.tokens, self.masked.code, start, end),
                    param_count=params,
                    parent=".".join(c[2] for c in chain) or None,
                    is_method=is_method,
                    returns_some_view=False,
                    body_start=start,
                    body_end=end,
                )
            )
        for start, end, name, line in classes:
            self.types.append(SwiftType(name, "class", line, self.tokens[end].line, method_counts.get(start, 0)))
        self.functions.sort(key=lambda f: f.start_line)

    def _extract_literal_tuples(self) -> None:
        """Array literals whose elements are all 3+ plain string literals: `['a', 'b', 'c']`."""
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

    _TRIVIAL_LINE = re.compile(r"^[\]\)\}]+[\]\)\},;]*$|^import\s|^</[\w.]*>$|^'use \w+';?$|^\"use \w+\";?$")

    def normalized_lines(self) -> List[Tuple[int, str]]:
        """Comment-free, stripped lines, without blank lines, lone closing brackets or tags, and imports."""
        result: List[Tuple[int, str]] = []
        for lineno, line in enumerate(self.masked.no_comments.splitlines(), start=1):
            stripped = line.strip()
            if stripped and not self._TRIVIAL_LINE.match(stripped):
                result.append((lineno, stripped))
        return result


def analyze_js_file(path: Path) -> JsFileAnalyzer:
    return JsFileAnalyzer(path.read_text(encoding="utf-8")).analyze()
