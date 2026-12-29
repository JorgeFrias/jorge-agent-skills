#!/usr/bin/env python3
"""
comment_lexer.py

Finds the real comments in source code, so `//` in a URL string or `#` in C# isn't mistaken for one. Python uses the
standard tokenizer; the C-like languages use a small scanner that knows each language's strings.

Known limits (it is not a compiler): code inside a Swift "\\( )" or C# "{ }" interpolation that itself contains a string
can be misread, and an apostrophe in JSX text hides the rest of its line.
"""
import io
import re
import tokenize
from typing import NamedTuple

LANGS = {".py": "py", ".go": "go", ".rs": "rust", ".java": "java", ".cs": "cs", ".swift": "swift",
         **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), "js")}


class Comment(NamedTuple):
    start: int  # offsets into the source
    end: int


LINE = r"(?P<line>//[^\n]*)"
BLOCK = r"(?P<block>/\*)"
TEXT = r'"(?:\\.|[^"\\\n])*"?'
CHAR = r"'(?:\\.|[^'\\\n])*'?"
RUST_CHAR = r"'(?:\\.[^'\n]*|[^\\'\n])'"  # strict, so a lifetime ('a) isn't the start of a literal
STRINGS = {  # longest delimiter first
    "go": ["`[^`]*`?", TEXT, CHAR],
    "java": [r'"""(?:\\[\s\S]|[^\\])*?"""', TEXT, CHAR],
    "cs": [r'(?:\$@|@\$|@)"(?:""|[^"])*"?', r'\$*(?P<q>"{3,})[\s\S]*?(?P=q)', TEXT, CHAR],
    "swift": [r'(?P<h>#+)"[\s\S]*?"(?P=h)', r'"""(?:\\[\s\S]|[^\\])*?"""', TEXT],
    "rust": [r'\b(?:r|br|cr)(?P<h>#*)"[\s\S]*?"(?P=h)', r'"(?:\\[\s\S]|[^"\\])*"?', RUST_CHAR],
    "js": [TEXT, CHAR],
}
SCANNERS = {lang: re.compile("|".join([
    # `://` in JSX text is a URL
    LINE.replace("//", "(?<!:)//", 1) if lang == "js" else LINE, BLOCK, f"(?P<string>{'|'.join(strings)})"]
    + ([r"(?P<js>[`{}()/])"] if lang == "js" else []))) for lang, strings in STRINGS.items()}
NESTED_BLOCKS = {"rust", "swift"}
BLOCK_EDGE = re.compile(r"/\*|\*/")
TEMPLATE_TEXT = re.compile(r"(?:\\[\s\S]|\$(?!\{)|[^`\\$])*(`|\$\{|$)")
REGEX_LITERAL = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
REGEX_AFTER = re.compile(r"(?:^|[(,=:\[!&|?{};+\-*%~^>]|\b(?:return|typeof|case|do|else|in|of|void|throw|yield|await))\s*\Z")
CONDITION = re.compile(r"\b(?:if|while|for|with)\s*\Z")  # `if (x) /re/.test(y)`


def block_end(text, start, nested):
    depth = 0
    for m in BLOCK_EDGE.finditer(text, start):
        if m[0] == "/*":
            depth += 1 if nested or not depth else 0
        elif m.start() > start + 1:  # not the `*/` inside `/*/`
            depth -= 1
            if not depth:
                return m.end()
    return len(text)


def c_like(text, lang):
    """(comments, code spans that are string literals, error or None)"""
    comments, strings, pos = [], [], 0
    error = None
    parens, condition_end = [], -1  # per open paren: does it follow if/while/for; where the last such one closed
    templates = []  # open braces inside each `${ ... }` we are in
    scanner = SCANNERS[lang]

    def template(start):
        """Skip template-literal text; stops after the closing backtick or after `${`."""
        m = TEMPLATE_TEXT.match(text, start)
        strings.append((start, m.end()))
        nonlocal error
        if m[1] == "${":
            templates.append(0)
        elif not m[1]:
            error = "only partly read: a template literal never closes"
        return m.end()

    while m := scanner.search(text, pos):
        pos = m.end()
        kind = m[0]
        if m["line"]:
            comments.append(Comment(m.start(), m.end()))
        elif m["block"]:
            pos = block_end(text, m.start(), lang in NESTED_BLOCKS)
            comments.append(Comment(m.start(), pos))
        elif m["string"]:
            strings.append(m.span())
        elif kind == "`":
            pos = template(pos)
        elif kind == "{" and templates:
            templates[-1] += 1
        elif kind == "}" and templates:
            if templates[-1]:
                templates[-1] -= 1
            else:
                templates.pop()
                pos = template(pos)
        elif kind == "(":
            parens.append(bool(CONDITION.search(text[max(0, m.start() - 20):m.start()])))
        elif kind == ")":
            if parens and parens.pop():
                condition_end = pos
        elif kind == "/" and text[pos:pos + 1] == ">" and text[max(0, m.start() - 80):m.start()].rstrip()[-1:] == "}":
            pass  # the end of a JSX tag: `<Row item={item} />`
        elif kind == "/" and (REGEX_AFTER.search(text[max(0, m.start() - 80):m.start()])
                              or condition_end >= 0 and not text[condition_end:m.start()].strip()):
            literal = REGEX_LITERAL.match(text, m.start())
            if literal:
                strings.append(literal.span())
                pos = literal.end()
    return comments, strings, error


def python(text):
    """(comments, error or None). After a syntax error, the comments found before it are still returned."""
    starts = [0]
    for line in text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    comments, error = [], None
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                at = starts[tok.start[0] - 1] + tok.start[1]
                comments.append(Comment(at, at + len(tok.string)))
    except (tokenize.TokenError, SyntaxError) as e:
        error = f"only read up to a syntax error: {e.args[0]}"
    return comments, error


def comments_of(text, lang):
    """(comments, code with comments and strings blanked, error or None)"""
    if lang == "py":
        comments, error = python(text)
        return comments, "", error
    comments, strings, error = c_like(text, lang)
    code, last = [], 0
    for start, end in sorted([*comments, *strings]):
        code += [text[last:start], re.sub(r"[^\n]", " ", text[start:end])]
        last = end
    return comments, "".join(code) + text[last:], error
