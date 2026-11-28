#!/usr/bin/env python3
"""Lint every skills/*/SKILL.md for the checks Uber found matter at scale.

Errors fail the run (exit 1); warnings are printed only.
Usage: python3 scripts/lint_skills.py [skills_dir]   |   --self-test
"""
import re
import sys
from pathlib import Path

MAX_BODY_LINES = 500         # body loads on every run; keep it short
MAX_DESC_CHARS = 1024        # Agent Skills spec limit
WARN_DESC_CHARS = 400        # ~100 tokens: the part every session pays for
# not bare "error": skills like code-review have "Error Handling" headings about the reviewed code
RECOVERY_HEADING = re.compile(r"^#{2,6}\s.*(recover|troubleshoot)", re.I | re.M)
STEP = re.compile(r"^(#{2,6}\s+step\s+\d+|\d+\.\s)", re.I | re.M)


def lint(folder: str, text: str):
    """Return (errors, warnings) for one SKILL.md."""
    errors, warnings = [], []
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return ["missing YAML frontmatter"], warnings
    meta, body = m.groups()
    fields = dict(re.findall(r"^(\w+):\s*(.*)$", meta, re.M))

    if fields.get("name") != folder:
        errors.append(f"name {fields.get('name')!r} does not match folder {folder!r}")
    desc = fields.get("description", "").strip()
    if not desc:
        errors.append("missing description")
    elif len(desc) > MAX_DESC_CHARS:
        errors.append(f"description is {len(desc)} chars (max {MAX_DESC_CHARS})")
    elif len(desc) > WARN_DESC_CHARS:
        warnings.append(f"description is {len(desc)} chars (aim for <= {WARN_DESC_CHARS})")

    lines = body.count("\n") + 1
    if lines > MAX_BODY_LINES:
        errors.append(f"body is {lines} lines (max {MAX_BODY_LINES}); move detail to reference files")
    if not STEP.search(body):
        errors.append("no numbered steps ('## Step 1' headings or a '1.' list)")

    rec = RECOVERY_HEADING.search(body)
    if not rec:
        errors.append("no error-recovery section (e.g. '## Error recovery' or '## Troubleshooting')")
    else:
        section = re.split(r"^#{1,6}\s", body[rec.end():], maxsplit=1, flags=re.M)[0]
        if not re.search(r"^\s*\|.*\|", section, re.M):
            errors.append("error-recovery section has no table of failures and fixes")
    return errors, warnings


def main(skills_dir: Path) -> int:
    files = sorted(skills_dir.glob("*/SKILL.md"))
    if not files:
        print(f"no SKILL.md files under {skills_dir}", file=sys.stderr)
        return 1
    failed = 0
    for f in files:
        errors, warnings = lint(f.parent.name, f.read_text(encoding="utf-8"))
        status = "FAIL" if errors else "ok"
        print(f"{status:4}  {f.parent.name}")
        for e in errors:
            print(f"      error: {e}")
        for w in warnings:
            print(f"      warn:  {w}")
        failed += bool(errors)
    print(f"\n{len(files) - failed}/{len(files)} skills pass")
    return 1 if failed else 0


def self_test():
    good = ("---\nname: demo\ndescription: Does one job.\n---\n# Demo\n## Step 1: Run\n`make`\n"
            "## Error recovery\n| Failure | Fix |\n|---|---|\n| make fails | install make |\n")
    assert lint("demo", good) == ([], []), lint("demo", good)
    assert "missing YAML frontmatter" in lint("demo", "# no meta")[0]
    assert any("does not match" in e for e in lint("other", good)[0])
    no_table = good.split("| Failure")[0] + "Try again.\n"
    assert any("no table" in e for e in lint("demo", no_table)[0])
    no_steps = good.replace("## Step 1: Run", "## Run")
    assert any("numbered steps" in e for e in lint("demo", no_steps)[0])
    domain_heading = good.replace("## Error recovery", "## Error Handling")
    assert any("no error-recovery" in e for e in lint("demo", domain_heading)[0])
    long_desc = good.replace("Does one job.", "x" * 500)
    assert lint("demo", long_desc)[1] and not lint("demo", long_desc)[0]
    long_body = good + "line\n" * MAX_BODY_LINES
    assert any("body is" in e for e in lint("demo", long_body)[0])
    print("self-test passed")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        sys.exit(0)
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "skills"
    sys.exit(main(root))
