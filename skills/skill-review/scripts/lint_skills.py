#!/usr/bin/env python3
"""Lint Agent Skills (SKILL.md folders) against the rules in ../references/skill-rules.md.

Finds every SKILL.md under the path (a repo, a skills folder, or one skill folder),
skipping .git and node_modules. Each problem gets a severity on the repo-wide scale:
high and medium fail the run (exit 1); low is reported only.

    python3 lint_skills.py [path] [--format text|json] [--skip rule,rule]
"""
import argparse
import json
import re
import sys
from pathlib import Path

MAX_BODY_LINES = 500         # body loads on every run; keep it short
MAX_DESC_CHARS = 1024        # Agent Skills spec limit
WARN_DESC_CHARS = 400        # ~100 tokens: the part every session pays for
RULES = ["frontmatter", "description", "client-only", "body-length", "steps", "machine-path",
         "error-recovery", "shared-copies", "script-tests"]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv"}
# not bare "error": skills like code-review have "Error Handling" headings about the reviewed code
RECOVERY_HEADING = re.compile(r"^#{2,6}\s.*(recover|troubleshoot)", re.I | re.M)
STEP_HEADING = re.compile(r"^#{2,6}\s+step\s+\d+", re.I | re.M)
# a numbered list counts only with at least "1." and "2.": one stray "1." line is not steps
LIST_ITEM = {n: re.compile(rf"^\s*{n}\.\s", re.M) for n in (1, 2)}
BLOCK_SCALAR = re.compile(r"^description:\s*[>|][-+]?\s*\n((?:[ \t]+.*(?:\n|$))+)", re.M)
# Claude Code runs "!" + backtick at skill load, even as an example in prose
LOAD_COMMAND = re.compile(r"(?:^|\s)!`", re.M)
MACHINE_PATH = re.compile(r"(?<![\w.~/])(/Users/[^/\s`]+|/home/[^/\s`]+|[A-Za-z]:\\Users\\[^\\\s`]+)")
FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1", re.S | re.M)


def has_steps(body: str) -> bool:
    body = FENCE.sub("", body)  # a "1." inside a code example is not a step
    return bool(STEP_HEADING.search(body)) or all(p.search(body) for p in LIST_ITEM.values())


def lint(folder: str, text: str):
    """Return [(severity, rule, message)] for one SKILL.md. high: may not load or route; medium: breaks a rule."""
    out = []
    text = text.replace("\r\n", "\n")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return [("high", "frontmatter", "missing YAML frontmatter")]
    meta, body = m.groups()
    fields = dict(re.findall(r"^([\w-]+):\s*(.*)$", meta, re.M))
    block = BLOCK_SCALAR.search(meta)
    if block:  # description: > or | spans the indented lines that follow
        fields["description"] = " ".join(line.strip() for line in block.group(1).splitlines())

    if fields.get("name") != folder:
        out.append(("high", "frontmatter", f"name {fields.get('name')!r} does not match folder {folder!r}"))
    desc = fields.get("description", "").strip()
    if not desc:
        out.append(("high", "description", "missing description"))
    elif len(desc) > MAX_DESC_CHARS:
        out.append(("high", "description", f"description is {len(desc)} chars (max {MAX_DESC_CHARS})"))
    elif len(desc) > WARN_DESC_CHARS:
        out.append(("low", "description", f"description is {len(desc)} chars (aim for <= {WARN_DESC_CHARS})"))
    client_only = sorted(set(fields) & {"model", "context", "agent", "effort"})
    if client_only:
        out.append(("low", "client-only", f"client-only frontmatter {', '.join(client_only)}: other agents ignore it"))

    lines = body.count("\n") + 1
    if lines > MAX_BODY_LINES:
        out.append(("medium", "body-length", f"body is {lines} lines (max {MAX_BODY_LINES}); move detail to reference files"))
    if not has_steps(body):
        out.append(("medium", "steps", "no numbered steps ('## Step 1' headings, or a list with '1.' and '2.')"))

    if LOAD_COMMAND.search(body):
        out.append(("medium", "client-only", "'!' before a backtick runs as a shell command when Claude Code loads the skill; "
                    "other agents show it as text"))
    machine = MACHINE_PATH.search(body)
    if machine:  # works only on the author's machine; bundle the file and use a relative path
        out.append(("medium", "machine-path", f"absolute path {machine.group(0)}... only exists on one machine"))

    rec = RECOVERY_HEADING.search(body)
    if not rec:
        out.append(("medium", "error-recovery", "no error-recovery section (e.g. '## Error recovery' or '## Troubleshooting')"))
    else:
        section = re.split(r"^#{1,6}\s", body[rec.end():], maxsplit=1, flags=re.M)[0]
        if not re.search(r"^\s*\|.*\|", section, re.M):
            out.append(("medium", "error-recovery", "error-recovery section has no table of failures and fixes"))
    return out


def find_skills(root: Path):
    if (root / "SKILL.md").is_file():
        return [root / "SKILL.md"]
    return sorted(p for p in root.rglob("SKILL.md") if not SKIP_DIRS & set(p.relative_to(root).parts))


def check_shared_copies(skill_dirs):
    """Scripts with the same name in 2+ skills must stay byte-identical (installed skills stand alone, so helpers are copied)."""
    by_name = {}
    for d in skill_dirs:
        for f in sorted(d.glob("scripts/*.py")):
            by_name.setdefault(f.name, []).append(f)
    return [("medium", "shared-copies", f"{name} differs between copies in: {', '.join(c.parent.parent.name for c in copies)}")
            for name, copies in by_name.items()
            if len(copies) > 1 and len({c.read_bytes() for c in copies}) > 1]


def check_script_tests(skill_dirs):
    return [("medium", "script-tests", f"{d.name}: scripts/ has no test_*.py")
            for d in skill_dirs
            if any((d / "scripts").glob("*.py")) and not any((d / "scripts").glob("test_*.py"))]


def run(root: Path):
    """Return (skills, findings): findings are dicts with skill, path, severity, message."""
    files = find_skills(root)
    findings = []
    for f in files:
        for sev, rule, msg in lint(f.parent.name, f.read_text(encoding="utf-8")):
            findings.append({"skill": f.parent.name, "path": str(f), "severity": sev, "rule": rule, "message": msg})
    dirs = [f.parent for f in files]
    for sev, rule, msg in check_shared_copies(dirs) + check_script_tests(dirs):
        findings.append({"skill": None, "path": str(root), "severity": sev, "rule": rule, "message": msg})
    return [f.parent.name for f in files], findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default=".")
    ap.add_argument("--format", choices=["text", "json"], default="text")
    ap.add_argument("--skip", default="", help=f"comma-separated rules this repo opts out of: {', '.join(RULES)}")
    args = ap.parse_args(argv)
    skip = {r.strip() for r in args.skip.split(",") if r.strip()}
    if skip - set(RULES):
        print(f"unknown rule(s) in --skip: {', '.join(sorted(skip - set(RULES)))}. Known: {', '.join(RULES)}", file=sys.stderr)
        return 2
    root = Path(args.path)
    if not root.exists():
        print(f"path not found: {root}", file=sys.stderr)
        return 2
    skills, findings = run(root)
    findings = [f for f in findings if f["rule"] not in skip]
    if not skills:
        print(f"no SKILL.md files under {root}", file=sys.stderr)
        return 2
    failing = {f["skill"] for f in findings if f["severity"] != "low" and f["skill"]}
    blocking = any(f["severity"] != "low" for f in findings)
    if args.format == "json":
        print(json.dumps({"skills": skills, "findings": findings,
                          "passing": len(skills) - len(failing)}, indent=2))
    else:
        for name in skills:
            own = [f for f in findings if f["skill"] == name]
            print(f"{'FAIL' if name in failing else 'ok':4}  {name}")
            for f in own:
                print(f"      {f['severity']} [{f['rule']}]: {f['message']}")
        for f in findings:
            if f["skill"] is None:
                print(f"{f['severity']} [{f['rule']}]: {f['message']}")
        print(f"\n{len(skills) - len(failing)}/{len(skills)} skills pass")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
