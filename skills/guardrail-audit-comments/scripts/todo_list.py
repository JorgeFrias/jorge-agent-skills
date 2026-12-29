#!/usr/bin/env python3
"""
todo_list.py

What the guardrail scanners share: which files to read, the todo JSON shape, stable fingerprints, the baseline for
existing violations, and the output formats. Python 3.10+, standard library only. Copied byte-identical into each
guardrail skill, and into a target repo's .agent-checks/ next to check_rules.py.

A todo item: id, file, line, category, rule, excerpt, suggested_action, status, severity, fingerprint.
Ids are renumbered on every run. The fingerprint (scanner, file, rule and normalized text, never the line number) is
what identifies an item between runs, so the baseline survives unrelated edits.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__", ".next", "vendor", "Pods",
             "DerivedData", ".build", "target", ".guardrails", ".agent-checks"}
# tracked folders with these names are still copies or bundles; a tracked src/build or src/target is real code
TRACKED_SKIP_DIRS = SKIP_DIRS - {"build", "target", ".build", "DerivedData", ".next"}
SEVERITIES = ("critical", "high", "medium", "low")
BASELINE = ".agent-checks/baseline.json"
EXCERPT = 160


class ScanError(Exception):
    """Bad input or setup: shown as one message, exit code 2."""


# ---------- files ----------

def git(root, *args):
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=root, capture_output=True,
                           encoding="utf-8", errors="replace")
    except OSError as e:
        raise ScanError(f"git could not run: {e}") from e
    if p.returncode:
        raise ScanError(f"git {args[0]} failed: {p.stderr.strip()}")
    return p.stdout


def list_files(root):
    """Sorted posix paths under root. In a git repo: tracked plus untracked, without ignored files. Symlinks are left
    out, so a CLAUDE.md linked to AGENTS.md isn't read twice."""
    skip = TRACKED_SKIP_DIRS
    try:
        paths = set(git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")) - {""}
    except ScanError:
        paths, skip = set(), SKIP_DIRS
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            paths.update((Path(folder) / f).relative_to(root).as_posix() for f in files)
    return sorted(p for p in paths if not skip & set(p.split("/")[:-1])
                  and (root / p).is_file() and not (root / p).is_symlink())


def read_text(path):
    return path.read_text(encoding="utf-8-sig", errors="replace")


def glob_regex(glob):
    """`**/` any folders (or none), `*` and `?` within one folder, `{a,b}` alternatives."""
    out, i, depth = "", 0, 0
    while i < len(glob):
        c = glob[i]
        if glob.startswith("**/", i):
            out, i = out + "(?:[^/]+/)*", i + 3
            continue
        if glob.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        if c == "{":
            out, depth = out + "(?:", depth + 1
        elif c == "}" and depth:
            out, depth = out + ")", depth - 1
        elif c == "," and depth:
            out += "|"
        else:
            out += {"*": "[^/]*", "?": "[^/]"}.get(c, re.escape(c))
        i += 1
    if depth:
        raise ScanError(f"glob {glob!r} has an unclosed '{{'")
    return re.compile(out)


def matcher(globs):
    regexes = [glob_regex(g) for g in globs]
    return lambda path: any(r.fullmatch(path) for r in regexes)


HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_diff(diff):
    """{path: set of added or modified line numbers} from `git diff -U0` output."""
    changed, path, skip = {}, None, 0
    for line in diff.split("\n"):
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if skip:  # hunk content, which can itself look like a header
            skip -= 1
            continue
        hunk = HUNK.match(line)
        if hunk:
            old, start, new = int(hunk[1] or 1), int(hunk[2]), int(hunk[3] or 1)
            skip = old + new
            if path:
                changed[path].update(range(start, start + new))
        elif line.startswith("+++ "):
            name = line[4:].rstrip("\t")
            path = name[2:] if name.startswith("b/") else None  # /dev/null: deleted file
            if path:
                changed.setdefault(path, set())
    return changed


def changed_lines(root, base=None):
    """{path: changed line numbers, or None for a whole new file}: the working tree against HEAD, or against the
    point where the branch left `base`."""
    try:
        git(root, "rev-parse", "--verify", "HEAD")
    except ScanError as e:
        raise ScanError("comparing with git needs a git repository with at least one commit. "
                        "Drop --git-diff and --base to scan everything.") from e
    if base:
        try:
            ref = git(root, "merge-base", base, "HEAD").strip()
        except ScanError as e:
            raise ScanError(f"no common commit with {base!r}. Check the name; in CI, fetch the full history "
                            f"(fetch-depth: 0). {e}") from e
    else:
        ref = "HEAD"
    changed = parse_diff(git(root, "diff", "-U0", "--no-color", "--no-ext-diff", "--relative", "--src-prefix=a/",
                             "--dst-prefix=b/", ref))
    for path in git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0"):
        if path:
            changed[path] = None
    return changed


# ---------- items ----------

def make_item(tool, file, line, category, rule, text, action, severity, excerpt=None, end_line=None):
    """`text` is what the fingerprint is made of; `excerpt` is what people see (default: the same text)."""
    text = " ".join(text.split())
    digest = hashlib.sha256("|".join((tool, file, rule, text)).encode()).hexdigest()[:16]
    return {"file": file, "line": line, "category": category, "rule": rule,
            "excerpt": " ".join((excerpt or text).split())[:EXCERPT], "suggested_action": action,
            "status": "pending", "severity": severity, "fingerprint": "guardfp" + digest,
            "end_line": end_line or line}


def on_changed_line(item, changed):
    if item["file"] not in changed:
        return False
    lines = changed[item["file"]]
    return lines is None or any(n in lines for n in range(item.get("start_line", item["line"]), item["end_line"] + 1))


# ---------- baseline ----------

def load_baseline(path):
    if path.is_dir():
        raise ScanError(f"--baseline must be a file, not a folder: {path}")
    if not path.is_file():
        return []
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
        for e in entries:
            if not (isinstance(e["fingerprint"], str) and isinstance(e["generated_by"], str)
                    and isinstance(e["count"], int) and e["status"] in ("pending", "won_t_fix")):
                raise ValueError(f"bad entry {e}")
    except (ValueError, KeyError, TypeError) as err:
        raise ScanError(f"{path} is not a valid baseline ({type(err).__name__}: {err}). Repair it by hand first: it may hold "
                        "reasons that are not committed.") from err
    return entries


def write_baseline(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = sorted(entries, key=lambda e: (e["generated_by"], e["file"], e["rule"], e["fingerprint"]))
    path.write_text(json.dumps({"entries": entries}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def baseline_entry(tool, item, count, status="pending", **extra):
    return {"fingerprint": item["fingerprint"], "generated_by": tool, "file": item["file"], "rule": item["rule"],
            "excerpt": item["excerpt"], "count": count, "status": status, **extra}


def every_entry(entry):
    return True


def in_scope(entry, tool, covers):
    return entry["generated_by"] == tool and covers(entry)


def updated_baseline(entries, tool, items, mode, fingerprint=None, reason=None, covers=every_entry):
    """write: every current item becomes accepted debt. prune: only shrink, so fixed items can't come back.
    accept: keep one item on purpose, with a reason. Entries of other scanners, and entries this run
    doesn't cover, are never touched."""
    others = [e for e in entries if not in_scope(e, tool, covers)]
    own = {e["fingerprint"]: e for e in entries if in_scope(e, tool, covers)}
    found = Counter(i["fingerprint"] for i in items)
    first = {}
    for i in items:
        first.setdefault(i["fingerprint"], i)
    if mode == "accept":
        if fingerprint not in found:
            raise ScanError(f"no current item has fingerprint {fingerprint}")
        own[fingerprint] = baseline_entry(tool, first[fingerprint], found[fingerprint], "won_t_fix", reason=reason)
        return others + list(own.values())
    kept = [{**e, "count": min(e["count"], found[fp])} for fp, e in own.items() if found[fp]]
    if mode == "write":
        kept = [{**e, "count": found[e["fingerprint"]]} for e in kept]
        kept += [baseline_entry(tool, first[fp], n) for fp, n in found.items() if fp not in own]
    return others + kept


def apply_baseline(items, entries, tool, changed=None):
    """(new items, how many the baseline hid). When the same line exists more often than the baseline allows, the
    copies on changed lines are the ones reported."""
    allowed = {e["fingerprint"]: e["count"] for e in entries if e["generated_by"] == tool}
    hidden = set()
    order = sorted(range(len(items)), key=lambda n: changed is not None and on_changed_line(items[n], changed))
    for n in order:
        fp = items[n]["fingerprint"]
        if allowed.get(fp, 0) > 0:
            allowed[fp] -= 1
            hidden.add(n)
    return [i for n, i in enumerate(items) if n not in hidden], len(hidden)


# ---------- output ----------

def to_findings(tool, items):
    """The findings.json contract of ticket-create-findings, one finding per fingerprint."""
    merged = {}
    for i in items:
        where = f"{i['file']}:{i['line']}"
        if i["fingerprint"] in merged:
            merged[i["fingerprint"]].setdefault("other_locations", []).append(where)
            continue
        merged[i["fingerprint"]] = {
            "fingerprint": i["fingerprint"], "severity": i["severity"], "title": f"{i['rule']} in {i['file']}",
            "location": where, "description": f"{i['category']}: {i['excerpt'] or i['rule']}",
            "fix": i["suggested_action"], "tool": tool, "rule_id": i["rule"]}
    return {"findings": list(merged.values())}


def render(result, fmt):
    items = result["items"]
    if fmt == "json":
        return json.dumps(result, indent=2, ensure_ascii=False)
    if fmt == "findings":
        return json.dumps(to_findings(result["generated_by"], items), indent=2, ensure_ascii=False)
    if fmt in ("md", "markdown"):
        def code(s):  # a longer fence keeps backticks in the excerpt from closing the code span
            fence = "`" * (max(map(len, re.findall("`+", s)), default=0) + 1)
            return f"{fence} {s} {fence}" if "`" in s else f"`{s}`"
        out = [f"# {result['generated_by']}: {summary(result)}", ""]
        out += [f"- [ ] **{i['id']}** {i['severity']} `{i['file']}:{i['line']}` ({i['category']}, {i['rule']}): "
                f"{code(i['excerpt'])}. {i['suggested_action']}" for i in items]
    else:
        out = [f"{i['id']} {i['severity']} {i['file']}:{i['line']} [{i['rule']}] {i['excerpt']}\n"
               f"    fix: {i['suggested_action']}" for i in items] + [summary(result)]
    out += [f"skipped: {s['what']} ({s['reason']})" if fmt == "text" else f"\nSkipped: `{s['what']}` ({s['reason']})"
            for s in result["skipped"]]
    return "\n".join(out)


def summary(result):
    counts = Counter(i["category"] for i in result["items"])
    text = f"{result['total']} items" + (f" ({', '.join(f'{n} {c}' for c, n in sorted(counts.items()))})" if counts else "")
    text += f" in {result['files_scanned']} files scanned"
    if result["baselined"]:
        text += f"; {result['baselined']} hidden by the baseline"
    if result["stale_baseline"]:
        text += f"; {result['stale_baseline']} baseline entries are fixed, run --prune-baseline"
    if result["skipped"]:
        text += f"; {len(result['skipped'])} skipped"
    return text


# ---------- command line ----------

def parser(doc, diff=False, globs=False):
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="repository root (default: current folder)")
    ap.add_argument("--format", choices=["json", "md", "markdown", "text", "findings"], default="json",
                    help="findings: the findings.json shape that ticket-create-findings reads")
    ap.add_argument("--save", action="store_true",
                    help="write the full JSON list to <root>/.guardrails/ (ignored by git) and print only the summary")
    ap.add_argument("--fail-on-findings", action="store_true", help="exit 1 if any item is left after the baseline")
    ap.add_argument("--baseline", default=BASELINE, help=f"file of accepted items, relative to root (default: {BASELINE})")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write-baseline", action="store_true", help="accept every current item as existing debt")
    mode.add_argument("--prune-baseline", action="store_true", help="drop fixed items from the baseline; never adds any")
    mode.add_argument("--accept", metavar="FINGERPRINT", action="append",
                      help="keep an item, and identical lines in its file, on purpose (won_t_fix); needs --reason; repeatable")
    ap.add_argument("--reason", help="why --accept keeps the item")
    if globs:
        ap.add_argument("--glob", action="append", dest="globs", help="only read files matching this glob (repeatable)")
    if diff:
        ap.add_argument("--git-diff", action="store_true",
                        help="only items on lines changed since HEAD, plus untracked files")
        ap.add_argument("--base", metavar="REF", help="only items on lines this branch changed since it left REF (use in CI)")
    return ap


def finish(args, tool, prefix, root, items, files_scanned, skipped, covers=every_entry):
    """Baseline, numbering, output. `covers` says which baseline entries this run looked for. Returns the exit code."""
    base_ref = getattr(args, "base", None)
    by_diff = bool(base_ref or getattr(args, "git_diff", False))
    partial = by_diff or bool(getattr(args, "globs", None))
    path = root / args.baseline
    if args.save and args.format != "json":
        raise ScanError("--save always writes JSON: drop --format, or drop --save to print that format")
    entries = load_baseline(path)
    mode = "write" if args.write_baseline else "prune" if args.prune_baseline else "accept" if args.accept else None
    if mode:
        if partial and mode != "accept":  # accepting adds one entry and can't forget others
            raise ScanError("--write-baseline and --prune-baseline need a full scan: drop --git-diff, --base and --glob")
        if mode == "accept" and not (args.reason or "").strip():
            raise ScanError("--accept needs --reason: say why this item stays")
        for fingerprint in args.accept or [None]:
            entries = updated_baseline(entries, tool, items, mode, fingerprint, args.reason, covers)
        write_baseline(path, entries)
        own = [e for e in entries if in_scope(e, tool, covers)]
        print(f"{args.baseline}: {len(own)} entries from {tool}, covering {sum(e['count'] for e in own)} items")
        return 0

    changed = changed_lines(root, base_ref) if by_diff else None
    found = Counter(i["fingerprint"] for i in items)
    left, hidden = apply_baseline(items, entries, tool, changed)
    if changed is not None:
        left = [i for i in left if on_changed_line(i, changed)]
    result = {
        "generated_by": tool, "total": len(left), "files_scanned": files_scanned, "baselined": hidden,
        "stale_baseline": 0 if partial else sum(in_scope(e, tool, covers) and found[e["fingerprint"]] < e["count"]
                                                for e in entries),
        "skipped": skipped,
        "items": [{"id": f"{prefix}-{n:03d}", **{k: v for k, v in i.items() if k not in ("start_line", "end_line")}}
                  for n, i in enumerate(left, start=1)]}
    if args.save:
        out = root / ".guardrails"
        out.mkdir(exist_ok=True)
        (out / ".gitignore").write_text("*\n", encoding="utf-8")
        saved = out / f"{Path(tool).stem}.json"
        saved.write_text(render(result, "json") + "\n", encoding="utf-8")
        print(f"{summary(result)} -> {saved.relative_to(root).as_posix()}")
        for name, n in Counter(i["file"] for i in result["items"]).most_common(10):
            print(f"  {n:4} {name}")
        for s in skipped[:10]:
            print(f"skipped: {s['what']} ({s['reason']})")
        if len(skipped) > 10:
            print(f"skipped: {len(skipped) - 10} more, listed in {saved.name}")
    else:
        print(render(result, args.format))
    return 1 if args.fail_on_findings and left else 0


def run(main):
    """Entry point for each scanner: UTF-8 output and one-line errors."""
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except ScanError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)


def root_of(args):
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise ScanError(f"folder not found: {args.root}")
    try:
        inside = git(root, "rev-parse", "--show-prefix").strip()
    except ScanError:  # not a git repo
        inside = ""
    if inside and not (root / ".agent-checks").is_dir():  # a package with its own .agent-checks is a root too
        print(f"warning: {inside} is not the repository root, so the root's baseline is not used", file=sys.stderr)
    return root
