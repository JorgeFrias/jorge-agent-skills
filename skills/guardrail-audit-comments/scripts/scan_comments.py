#!/usr/bin/env python3
"""List comments that hide a problem: suppressions, workaround excuses and long prose blocks.

    python3 scan_comments.py --save                    # whole repo: list in .guardrails/, summary here
    python3 scan_comments.py --git-diff --format text  # lines changed since HEAD, plus untracked files
    python3 scan_comments.py --base origin/main        # lines this branch changed
    python3 scan_comments.py --review                  # also every other comment, with its code, for a model to judge

Reads Python, JavaScript, TypeScript, Go, Rust, Java, C# and Swift. API docs (`/** */`, `///`, Go declarations) and
license headers don't count as long blocks; generated files are listed as skipped.

`keep-comment: <reason>` leaves its comment, the comment lines right below it, and a suppression on those lines out. Without a reason of three
words it is reported. With --git-diff or --base, new ones are listed as new-pragma; otherwise they are listed as skipped.

--review writes .guardrails/review/batch-NNN.md: the comments no keyword catches, and the long blocks, each with the
lines around it. Judge them with ../references/comment-rubric.md.
Exit codes: 0 done, 1 items left with --fail-on-findings, 2 bad input or setup.
"""
import json
import re
from bisect import bisect_right
from pathlib import Path

from comment_lexer import LANGS, comments_of
from todo_list import ScanError, finish, list_files, make_item, matcher, parser, read_text, root_of, run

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
LICENSE = re.compile(  # the wording of a header, not any comment that mentions a license
    r"SPDX-|\ball rights reserved\b|\blicensed (?:under|to)\b|copyright \(c\)|©"
    r"|^[ \t]*(?:copyright\b|(?:the )?(?:[\w.-]+ )?licen[sc]e[ \t]*(?::|$))", re.I | re.M)
GENERATED = re.compile(r"@generated|\bDO NOT EDIT\b|auto-?generated", re.I)
DOC = re.compile(r"/\*[*!]|//[/!]")
GO_DECLARATION = re.compile(r"\n(?:func(?:\s*\([^)\n]*\))?|type|var|const|package)\s+(\w+)")

PRAGMA = re.compile(r"\bkeep-comment(?::|[ \t]*$)(.*)", re.S | re.M)  # needs the colon, so prose can mention it
MIN_REASON_WORDS = 3
BULK = ("suppression", "justification")  # what --write-baseline accepts
BULK_RULES = ("lint-or-type-suppression", "workaround-keyword")

SUPPRESSION_FIX = "Fix the type or lint error it hides, then delete the suppression."
WORKAROUND_FIX = "Check whether the workaround is still needed. Fix the root cause, then delete the comment."
PRAGMA_RULE = "keep-comment"
REVIEW_RULE = "needs-judgment"
REVIEW_FIX = "Judge it with references/comment-rubric.md: does the code need fixing instead of explaining?"
BATCH = 40         # comments per file: what one small-model pass reads carefully
MAX_SHOWN = 60     # lines per comment
REASON_FIX = "Say why it stays (keep-comment: <reason>), or fix the code and delete the comment."
NEW_PRAGMA_FIX = "Show it to the user: only they approve a keep-comment."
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
        opens = PRAGMA.search(MARKERS.sub("", text[c.start:c.end]))  # a pragma never covers the lines above it
        if whole and not opens and blocks and blocks[-1].whole_line and blocks[-1].last == first - 1:
            blocks[-1].end, blocks[-1].last = c.end, last
        else:
            blocks.append(Block(c.start, c.end, first, last, whole))
    return blocks


def is_documentation(text, block, lang):
    body = text[block.start:block.end]
    if DOC.match(body):
        return True
    plain = MARKERS.sub("", body)
    if LICENSE.search(plain) and not re.search(r"^(?!\s*(?:#|$))", text[:block.start], re.M):
        return True  # license header: only a shebang, #region or blank lines above it
    if lang != "go" or not block.whole_line:
        return False
    declared = GO_DECLARATION.match(text, block.end)  # Go docs start with the name they document
    return bool(declared and re.match(rf"\s*(?:(?:A|An|The|Package)\s+)?{declared[1]}\b", plain))


def with_context(lines, first, last, context):
    """The numbered lines around a comment, its own marked with `>`."""
    start, end = max(1, first - context), min(len(lines), last + context, first + MAX_SHOWN)
    return "\n".join(f"{'>' if first <= n <= last else ' '} {n:5} {lines[n - 1]}" for n in range(start, end + 1))


def scan_text(file, text, lang, max_block, context=None):
    """(items, error or None) for one file. With `context`, every other comment is listed too, for review."""
    comments, code, error = comments_of(text, lang)
    lines = text.split("\n")
    items, kept = [], set()  # kept: lines a valid pragma covers
    blocks = []
    for b in group(text, comments):
        plain = MARKERS.sub("", text[b.start:b.end])
        pragma = PRAGMA.search(plain)
        if not pragma:
            blocks.append(b)
            continue
        reason = pragma[1].split("\n")[0].replace("*/", "").strip()  # the next line may be another comment
        if len(reason.split()) >= MIN_REASON_WORDS:
            kept.update(range(b.first, b.last + 1))
            items.append(make_item(TOOL, file, b.first, "new-pragma", PRAGMA_RULE, text[b.start:b.end], NEW_PRAGMA_FIX,
                                   "low", excerpt=plain, end_line=b.last))
        else:
            items.append(make_item(TOOL, file, b.first, "pragma-without-reason", "keep-comment-reason",
                                   text[b.start:b.end], REASON_FIX, "medium", end_line=b.last))

    def line_of(offset):
        return text.count("\n", 0, offset) + 1

    def suppression(offset):
        n = line_of(offset)
        if n in kept:
            return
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

    for b in blocks:
        body = text[b.start:b.end]
        plain = MARKERS.sub("", body)  # same line count, so "because of\n// a bug" still matches
        excuse = WORKAROUND.search(plain)
        length = b.last - b.first + 1
        # what is left without the lines that are only a suppression, which has its own item
        rest = MARKERS.sub("", "\n".join(line for line in body.split("\n") if not SUPPRESSION.match(line)))
        if excuse:  # one item per block: a long excuse isn't also a long comment
            n = b.first + plain.count("\n", 0, excuse.start())
            items.append(make_item(TOOL, file, n, "justification", "workaround-keyword", body, WORKAROUND_FIX, "medium",
                                   excerpt=lines[n - 1], end_line=max(n, b.last)))
            items[-1]["start_line"] = b.first
        elif b.whole_line and length >= max_block and rest.strip() and not is_documentation(text, b, lang):
            items.append(make_item(TOOL, file, b.first, "long-comment", "long-comment-block", body, LONG_FIX, "low",
                                   excerpt=f"{length} lines: {plain}", end_line=b.last))
        elif context is not None and re.search(r"[^\W\d_]", rest) and not body.startswith("#!") \
                and not is_documentation(text, b, lang):
            items.append(make_item(TOOL, file, b.first, "unjudged-comment", REVIEW_RULE, body, REVIEW_FIX, "low",
                                   excerpt=plain, end_line=b.last))
        else:
            continue
        if context is not None:
            items[-1]["context"] = with_context(lines, b.first, b.last, context)
    return items, error


def scan(root, globs, max_block, context=None):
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
        found, error = scan_text(file, text, lang, max_block, context)
        items += found
        if error:
            skipped.append({"what": file, "reason": error})
    items.sort(key=lambda i: (i["file"], i["line"], i["category"]))
    return items, count, skipped


def write_batches(root, by_diff):
    """Split what needs judgment into files small enough for one reviewer each."""
    items = json.loads((root / ".guardrails/scan_comments.json").read_text(encoding="utf-8"))["items"]
    items = [i for i in items if i["category"] in ("unjudged-comment", "long-comment")]
    folder = root / ".guardrails/review"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("batch-*.md"):
        old.unlink()
    batches = [items[n:n + BATCH] for n in range(0, len(items), BATCH)]
    for n, batch in enumerate(batches, start=1):
        text = f"Report redundant comments: {'yes' if by_diff else 'no'}\n\n"  # old files keep theirs: no noisy diffs
        text += "\n".join(f"=== {i['id']} {i['file']}:{i['line']}\n{i['context']}\n" for i in batch)
        (folder / f"batch-{n:03d}.md").write_text(text, encoding="utf-8")
    print(f"{len(items)} comments to judge in {len(batches)} batches -> .guardrails/review/")


def main(argv=None):
    ap = parser(__doc__, diff=True, globs=True)
    ap.add_argument("--max-block", type=int, default=4, help="report comment blocks of this many lines or more (default 4)")
    ap.add_argument("--review", action="store_true", help="also list every other comment with its code, in batches to judge")
    ap.add_argument("--context", type=int, default=6, help="code lines shown on each side with --review (default 6)")
    args = ap.parse_args(argv)
    if args.review:
        if args.write_baseline:
            raise ScanError("--write-baseline with --review would accept every comment unread: drop one of them")
        args.save = True
    root = root_of(args)
    by_diff = bool(args.base or args.git_diff)
    items, count, skipped = scan(root, args.globs, args.max_block, args.context if args.review else None)
    if not by_diff:  # existing pragmas were approved: count them, don't ask again
        skipped += [{"what": f"{i['file']}:{i['line']}", "reason": i["excerpt"]}
                    for i in items if i["rule"] == PRAGMA_RULE]
        items = [i for i in items if i["rule"] != PRAGMA_RULE]
    if args.write_baseline:  # the rest needs someone to read it first
        items = [i for i in items if i["category"] in BULK]
    unread = {s["what"] for s in skipped}

    def covers(entry):
        return entry["file"] not in unread and (args.review or entry["rule"] != REVIEW_RULE) \
            and (not args.write_baseline or entry["rule"] in BULK_RULES)

    code = finish(args, TOOL, "CMT", root, items, count, skipped, covers=covers)
    if args.review and not (args.prune_baseline or args.accept):
        write_batches(root, by_diff)
    return code


if __name__ == "__main__":
    run(main)
