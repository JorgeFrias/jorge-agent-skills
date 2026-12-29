#!/usr/bin/env python3
"""Run the regex rules in .agent-checks/rules.json over a repository and list the violations.

    python3 .agent-checks/check_rules.py --format text --fail-on-findings    # what CI runs

A rule: id, pattern (Python regex, matched line by line), message (how to fix the root cause), bad (lines it must
catch), good (lines it must leave alone), and optionally globs (default **/*), exclude (globs) and severity (default
medium). Every run checks each rule against its own bad and good lines first.
Exit codes: 0 done, 1 violations with --fail-on-findings, 2 bad rules file or setup.
"""
import json
import re
import sys

sys.dont_write_bytecode = True  # no __pycache__ in the repo this file is copied into
from todo_list import SEVERITIES, ScanError, finish, list_files, make_item, matcher, parser, read_text, root_of, run

TOOL = "check_rules.py"
TEXT_KEYS, LIST_KEYS = ("id", "pattern", "message"), ("bad", "good")
KNOWN_KEYS = {*TEXT_KEYS, *LIST_KEYS, "globs", "exclude", "severity"}


def is_text_list(value):
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) for v in value)


def rule_problems(rule):
    out = [f"missing or empty {k!r} (text)" for k in TEXT_KEYS if not (isinstance(rule.get(k), str) and rule[k])]
    out += [f"{k!r} must be a non-empty list of example lines" for k in LIST_KEYS if not is_text_list(rule.get(k))]
    out += [f"{k!r} must be a non-empty list of globs" for k in ("globs", "exclude")
            if k in rule and not is_text_list(rule[k])]
    unknown = sorted(set(rule) - KNOWN_KEYS)
    if unknown:  # a typo such as "glob" would silently scan every file
        out.append(f"unknown key(s) {', '.join(unknown)}")
    if rule.get("severity", "medium") not in SEVERITIES:
        out.append(f"severity must be one of {', '.join(SEVERITIES)}")
    if any("\n" in line for k in LIST_KEYS if is_text_list(rule.get(k)) for line in rule[k]):
        out.append("bad and good examples must be single lines, because files are matched line by line")
    if out:
        return out
    try:
        regex = re.compile(rule["pattern"])
        for glob_list in (rule.get("globs", []), rule.get("exclude", [])):
            matcher(glob_list)
    except (re.error, ScanError) as e:
        return [f"invalid pattern: {e}"]
    return ([f"pattern does not catch its bad example: {s}" for s in rule["bad"] if not regex.search(s)]
            + [f"pattern catches its good example: {s}" for s in rule["good"] if regex.search(s)])


def load_rules(path):
    try:
        rules = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ScanError(f"rules file not found: {path}. Create it with install_checks.py.") from None
    except ValueError as e:
        raise ScanError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
        raise ScanError(f"{path}: top level must be a list of rules")
    problems, seen = [], set()
    for n, rule in enumerate(rules, start=1):
        name = rule.get("id") or f"rule {n}"
        problems += [f"{name}: {p}" for p in rule_problems(rule)]
        if str(name) in seen:
            problems.append(f"{name}: duplicate id")
        seen.add(str(name))
    if problems:
        raise ScanError(f"{path} has {len(problems)} problem(s):\n  " + "\n  ".join(problems))
    return rules


def scan(root, rules):
    """(items, files read, skipped)"""
    items, read, skipped = [], set(), []
    if not rules:
        skipped.append({"what": "all checks", "reason": "rules.json has no rules yet"})
    files, cache = list_files(root), {}
    for rule in rules:
        regex, wanted = re.compile(rule["pattern"]), matcher(rule.get("globs", ["**/*"]))
        excluded = matcher(rule.get("exclude", []))
        targets = [f for f in files if wanted(f) and not excluded(f)]
        if not targets:
            skipped.append({"what": rule["id"], "reason": "its globs match no files"})
        for file in targets:
            if file not in cache:
                cache[file] = read_text(root / file)
            if "\0" in cache[file]:  # binary
                continue
            read.add(file)
            items += [make_item(TOOL, file, n, "rule-violation", rule["id"], line, rule["message"],
                                rule.get("severity", "medium"))
                      for n, line in enumerate(cache[file].split("\n"), start=1) if regex.search(line)]
    items.sort(key=lambda i: (i["file"], i["line"], i["rule"]))
    return items, len(read), skipped


def main(argv=None):
    ap = parser(__doc__)
    ap.add_argument("--rules", default=".agent-checks/rules.json", help="rules file, relative to root")
    ap.add_argument("--rule", metavar="ID", help="run only this rule; baseline changes then leave other rules alone")
    args = ap.parse_args(argv)
    root = root_of(args)
    rules = load_rules(root / args.rules)
    if args.rule:
        rules = [r for r in rules if r["id"] == args.rule]
        if not rules:
            raise ScanError(f"no rule {args.rule!r} in {args.rules}")
    items, count, skipped = scan(root, rules)
    return finish(args, TOOL, "CHK", root, items, count, skipped, covers=lambda e: args.rule in (None, e["rule"]))


if __name__ == "__main__":
    run(main)
