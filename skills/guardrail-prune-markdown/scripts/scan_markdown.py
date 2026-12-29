#!/usr/bin/env python3
"""List the lines of agent rule files (AGENTS.md, CLAUDE.md, .cursor/rules and similar) that may not need to be prose.

    python3 scan_markdown.py --save            # list in .guardrails/, summary here
    python3 scan_markdown.py --format md       # checklist
    python3 scan_markdown.py --glob "docs/conventions/*.md"

Reports rules a check could enforce, references to missing files, rules stated twice, and files over the line budget.
Code fences and frontmatter are not read as rules.
Exit codes: 0 done, 1 items left with --fail-on-findings, 2 bad input or setup.
"""
import posixpath
import re
from typing import NamedTuple
from urllib.parse import unquote

from todo_list import ScanError, finish, git, list_files, make_item, matcher, parser, read_text, root_of, run

TOOL = "scan_markdown.py"
RULE_FILES = ["**/{AGENTS,CLAUDE,GEMINI}.md", "**/.cursor/rules/**/*.{md,mdc}", "**/.cursorrules", "**/.claude/rules/**/*.md",
              ".github/copilot-instructions.md", ".github/instructions/**/*.instructions.md"]
ENFORCEABLE = re.compile(r"\b(?:never|always|don['\u2019]t|do not|must|avoid|ban|forbid(?:den)?|instead of)\b", re.I)
FENCE = re.compile(r"\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+)?(`{3,}|~{3,})(.*)")
BULLET = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+(.*)")
NOT_PROSE = re.compile(r"\s*(?:#{1,6}\s|\||<!--|-{3,}\s*$|={3,}\s*$|$)")
CODE_PATH = re.compile(r"`((?:\.{1,2}/)*[\w.@-]+(?:/[\w.@+-]+)+/?)(?::\d+(?:-\d+)?)?`")
LINK = re.compile(r"\]\(<?([^)>\s]+)>?(?:\s+\"[^\"]*\")?\)")
IMPORT = re.compile(r"(?:^|\s)@((?:[\w.-]+/)*[\w.-]+\.mdc?)\b")
CODE_SPAN = re.compile(r"`[^`]*`")
STOP_WORDS = set("a an the and or of to in on for with is are be it its this that as by from at when if you your we our".split())
OVERLAP = 0.6         # share of words two rules have in common
MIN_OVERLAP_WORDS = 4  # shorter rules match by accident


class Rule(NamedTuple):
    file: str
    line: int
    end: int
    text: str
    words: frozenset


def prose_lines(text):
    """(number, line) outside frontmatter and code fences."""
    lines = text.split("\n")
    start = 0
    if lines[0].strip() == "---":
        start = next((n for n, line in enumerate(lines[1:], start=2) if line.strip() == "---"), 0)
    fence = ""
    for n, line in enumerate(lines[start:], start=start + 1):
        m = FENCE.match(line)
        if fence:
            if m and m[1][0] == fence[0] and len(m[1]) >= len(fence) and not m[2].strip():
                fence = ""
        elif m and not (m[1][0] == "`" and "`" in m[2]):  # ```inline``` on one line isn't a fence
            fence = m[1]
        else:
            yield n, line


def rules_of(file, lines):
    """Bullets and paragraphs, each with its wrapped lines joined."""
    rules, current = [], None  # current: [first line, last line, text]

    def close():
        if current:
            words = frozenset(re.findall(r"[\w./-]*\w", current[2].lower().replace("\u2019", "'"))) - STOP_WORDS
            rules.append(Rule(file, *current, words))

    for n, line in lines:
        bullet = BULLET.match(line)
        if NOT_PROSE.match(line):
            close()
            current = None
        elif bullet or not current or n != current[1] + 1:
            close()
            current = [n, n, (bullet[1] if bullet else line).strip()]
        else:
            current[1:] = [n, f"{current[2]} {line.strip()}"]
    close()
    return rules


def is_ignored(root, path):
    try:
        git(root, "check-ignore", "-q", path)
        return True
    except ScanError:
        return False


def missing_refs(root, file, line):
    """Paths the line mentions that don't exist from the repo root or from the file's own folder."""
    folder = posixpath.dirname(file)

    def exists(ref):
        return (root / ref).exists() or (root / folder / ref).exists()

    refs = []
    for ref in CODE_PATH.findall(line):
        # `origin/main` or `application/json` isn't a path; `src/gone` and `docs/gone.md` are
        looks_like_path = "." in ref.rstrip("/").rsplit("/", 1)[1] or exists(ref.split("/", 1)[0]) or ref.startswith(".")
        if looks_like_path and not ref.startswith("@"):
            refs.append(ref)
    plain = CODE_SPAN.sub("", line)
    refs += [unquote(re.split("[#?]", ref)[0]) for ref in LINK.findall(plain)
             if not re.match(r"[a-z][a-z0-9+.-]*:|/|#", ref, re.I)]
    refs += IMPORT.findall(plain)
    return [r for r in dict.fromkeys(refs) if r and not exists(r) and not is_ignored(root, r)]


def overlaps(rules):
    """(rule, earlier rule it repeats). Compares every pair: fine for the few hundred rules a repo has."""
    rules = [r for r in rules if len(r.words) >= MIN_OVERLAP_WORDS]
    for n, rule in enumerate(rules):
        for other in rules[:n]:
            if len(rule.words & other.words) >= OVERLAP * len(rule.words | other.words):
                yield rule, other
                break


def scan(root, globs, max_lines):
    wanted = matcher(globs or RULE_FILES)
    files = [f for f in list_files(root) if wanted(f)]
    items, all_rules = [], []

    def add(*args, **kwargs):
        items.append(make_item(TOOL, *args, **kwargs))

    for file in files:
        text = read_text(root / file)
        lines = list(prose_lines(text))
        total = len(text.rstrip("\n").split("\n"))
        if total > max_lines:
            add(file, 1, "bloat", "too-many-lines", f"over {max_lines} lines",
                "Move what a check can enforce into checks, and prune the rest.", "low",
                excerpt=f"{total} lines (budget {max_lines})")
        for n, line in lines:
            for ref in missing_refs(root, file, line):
                add(file, n, "stale-reference", "missing-path", ref,
                    "Update the path, or delete the instruction if what it describes is gone.", "medium",
                    excerpt=f"{ref} not found, in: {line.strip()}")
        rules = rules_of(file, lines)
        all_rules += rules
        for r in rules:
            if ENFORCEABLE.search(r.text):
                add(file, r.line, "enforceable-candidate", "prose-rule", r.text,
                    "Decide if a type, lint rule or test can enforce it. Delete the line only after that check passes CI.",
                    "low", end_line=r.end)
    for rule, other in overlaps(all_rules):
        add(rule.file, rule.line, "duplicate", "overlapping-rule", f"{rule.text} {other.file}",
            "Keep one copy, in the file that applies to both places. If the two disagree, ask which is right.", "medium",
            excerpt=f"repeats or contradicts {other.file}:{other.line}: {rule.text}", end_line=rule.end)
    items.sort(key=lambda i: (i["file"], i["line"], i["category"]))
    skipped = [] if files else [{"what": "all checks", "reason": "no agent rule files found"}]
    return items, len(files), skipped


def main(argv=None):
    ap = parser(__doc__, globs=True)
    ap.add_argument("--max-lines", type=int, default=150, help="line budget per file (default 150)")
    args = ap.parse_args(argv)
    root, wanted = root_of(args), matcher(args.globs or RULE_FILES)
    return finish(args, TOOL, "MD", root, *scan(root, args.globs, args.max_lines),
                  covers=lambda e: wanted(e["file"]))


if __name__ == "__main__":
    run(main)
