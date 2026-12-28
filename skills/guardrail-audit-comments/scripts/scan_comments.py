#!/usr/bin/env python3
"""List comments that hide a problem: suppressions, workaround excuses and long prose blocks.

    python3 scan_comments.py --save                    # whole repo: list in .guardrails/, summary here
    python3 scan_comments.py --git-diff --format text  # lines changed since HEAD, plus untracked files
    python3 scan_comments.py --base origin/main        # lines this branch changed

Reads Python, JavaScript, TypeScript, Go, Rust, Java, C# and Swift. API docs (`/** */`, `///`, Go declarations) and
license headers don't count as long blocks; generated files are listed as skipped.
Exit codes: 0 done, 1 items left with --fail-on-findings, 2 bad input or setup.
"""
import re
from bisect import bisect_right
from pathlib import Path

from comment_lexer import LANGS, comments_of
from todo_list import finish, list_files, make_item, matcher, parser, read_text, root_of, run

TOOL = "scan_comments.py"
# only at the start of a comment (or after another marker), so prose that mentions a directive isn't one
SUPPRESSION = re.compile(
    r"(?:^|//|/\*|#|\*)[ \t]*(?:eslint-disable|oxlint-disable|tslint:disable|biome-ignore|@ts-ignore|@ts-expect-error"
    r"|@ts-nocheck|type:\s*ignore|noqa\b|pyright:\s*ignore|mypy:\s*ignore|pylint:\s*disable|ruff:\s*noqa|nosec\b"
    r"|nolint\b|swiftlint:disable|noinspection\b|NOSONAR\b)", re.I | re.M)
CODE_SUPPRESSION = {  # suppressions that are code, not comments
    "rust": re.compile(r"#!?\[\s*(?:allow|expect)\s*\("),
    "java": re.compile(r"@SuppressWarnings\b"),
    "cs": re.compile(r"^[ \t]*#pragma\s+warning\s+disable\b|\[\s*(?:\w+:\s*)?SuppressMessage\b", re.M),
}
WORKAROUND = re.compile(
    r"\b(?:HACK|FIXME|WORK-?AROUND|KLUDGE|quick\s+fix|for\s+now|unfortunately|because\s+of\s+a\s+bug"
    r"|temporar(?:y|ily)\s+(?:fix|hack|solution|disabled?|bypass|patch))\b|(?-i:\bTEMP\b)", re.I)
MARKERS = re.compile(r"^[ \t]*(?://[/!]?|/\*[*!]?|\*(?!/)|#+)?[ \t]?", re.M)
LICENSE = re.compile(r"copyright|licen[sc]e|SPDX-", re.I)
GENERATED = re.compile(r"@generated|\bDO NOT EDIT\b|auto-?generated", re.I)
DOC = re.compile(r"/\*[*!]|//[/!]")
GO_DECLARATION = re.compile(r"\s*(?:func|type|var|const|package)\b")

SUPPRESSION_FIX = "Fix the type or lint error it hides, then delete the suppression."
WORKAROUND_FIX = "Check whether the workaround is still needed. Fix the root cause, then delete the comment."
LONG_FIX = "Check whether this explains a brittle pattern. If so, fix the pattern or enforce the rule in code."


class Block:
    """Whole-line comments on consecutive lines, or one comment that shares its line with code."""

    def __init__(self, start, end, first, last, whole_line):
        self.start, self.end, self.first, self.last, self.whole_line = start, end, first, last, whole_line


def group(text, comments):
    newlines = [m.start() for m in re.finditer("\n", text)]
    blocks = []
    for c in comments:
        first, last = bisect_right(newlines, c.start - 1) + 1, bisect_right(newlines, c.end - 1) + 1
        line_start = text.rfind("\n", 0, c.start) + 1
        line_end = text.find("\n", c.end)
        around = text[line_start:c.start] + text[c.end:line_end if line_end != -1 else len(text)]
        whole = around.strip() in ("", "{}")  # {/* a JSX comment */}
        if whole and blocks and blocks[-1].whole_line and blocks[-1].last == first - 1:
            blocks[-1].end, blocks[-1].last = c.end, last
        else:
            blocks.append(Block(c.start, c.end, first, last, whole))
    return blocks


def is_documentation(text, block, lang):
    body = text[block.start:block.end]
    if DOC.match(body):
        return True
    if LICENSE.search(body) and not re.search(r"^(?!\s*(?:#|$))", text[:block.start], re.M):
        return True  # license header: only a shebang, #region or blank lines above it
    return lang == "go" and bool(GO_DECLARATION.match(text, min(block.end + 1, len(text))))


def scan_text(file, text, lang, max_block):
    """(items, error or None) for one file."""
    comments, code, error = comments_of(text, lang)
    lines = text.split("\n")
    items = []

    def line_of(offset):
        return text.count("\n", 0, offset) + 1

    def suppression(offset):
        n = line_of(offset)
        items.append(make_item(TOOL, file, n, "suppression", "lint-or-type-suppression", lines[n - 1],
                               SUPPRESSION_FIX, "medium"))

    for c in comments:
        seen = set()
        for m in SUPPRESSION.finditer(text, c.start, c.end):
            if (n := line_of(m.start())) not in seen:  # two directives on one line are one fix
                seen.add(n)
                suppression(m.start())
    if lang in CODE_SUPPRESSION:
        for m in CODE_SUPPRESSION[lang].finditer(code):
            suppression(m.start())

    for b in group(text, comments):
        body = text[b.start:b.end]
        plain = MARKERS.sub("", body)  # same line count, so "because of\n// a bug" still matches
        excuse = WORKAROUND.search(plain)
        length = b.last - b.first + 1
        if excuse:  # one item per block: a long excuse isn't also a long comment
            n = b.first + plain.count("\n", 0, excuse.start())
            items.append(make_item(TOOL, file, n, "justification", "workaround-keyword", body, WORKAROUND_FIX, "medium",
                                   excerpt=lines[n - 1], end_line=max(n, b.last)))
        elif b.whole_line and length >= max_block and not is_documentation(text, b, lang) \
                and not SUPPRESSION.match(body):
            items.append(make_item(TOOL, file, b.first, "long-comment", "long-comment-block", body, LONG_FIX, "low",
                                   excerpt=f"{length} lines: {plain}", end_line=b.last))
    return items, error


def scan(root, globs, max_block):
    wanted = matcher(globs or ["**/*"])
    items, count, skipped = [], 0, []
    for file in list_files(root):
        lang = LANGS.get(Path(file).suffix.lower())
        if not lang or not wanted(file):
            continue
        text = read_text(root / file)
        head = "\n".join(text.split("\n")[:5])
        if GENERATED.search(head) or file.endswith(".min.js"):
            skipped.append({"what": file, "reason": "generated file"})
            continue
        count += 1
        found, error = scan_text(file, text, lang, max_block)
        items += found
        if error:
            skipped.append({"what": file, "reason": error})
    items.sort(key=lambda i: (i["file"], i["line"], i["category"]))
    return items, count, skipped


def main(argv=None):
    ap = parser(__doc__, diff=True, globs=True)
    ap.add_argument("--max-block", type=int, default=4, help="report comment blocks of this many lines or more (default 4)")
    args = ap.parse_args(argv)
    root = root_of(args)
    return finish(args, TOOL, "CMT", root, *scan(root, args.globs, args.max_block))


if __name__ == "__main__":
    run(main)
