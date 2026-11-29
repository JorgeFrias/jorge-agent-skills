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
STEP_HEADING = re.compile(r"^#{2,6}\s+step\s+\d+", re.I | re.M)
# a numbered list counts only with at least "1." and "2.": one stray "1." line is not steps
LIST_ITEM = {n: re.compile(rf"^\s*{n}\.\s", re.M) for n in (1, 2)}
BLOCK_SCALAR = re.compile(r"^description:\s*[>|][-+]?\s*\n((?:[ \t]+.*(?:\n|$))+)", re.M)


FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1", re.S | re.M)


def has_steps(body: str) -> bool:
    body = FENCE.sub("", body)  # a "1." inside a code example is not a step
    return bool(STEP_HEADING.search(body)) or all(p.search(body) for p in LIST_ITEM.values())


def lint(folder: str, text: str):
    """Return (errors, warnings) for one SKILL.md."""
    errors, warnings = [], []
    text = text.replace("\r\n", "\n")
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return ["missing YAML frontmatter"], warnings
    meta, body = m.groups()
    fields = dict(re.findall(r"^(\w+):\s*(.*)$", meta, re.M))
    block = BLOCK_SCALAR.search(meta)
    if block:  # description: > or | spans the indented lines that follow
        fields["description"] = " ".join(line.strip() for line in block.group(1).splitlines())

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
    if not has_steps(body):
        errors.append("no numbered steps ('## Step 1' headings, or a list with '1.' and '2.')")

    rec = RECOVERY_HEADING.search(body)
    if not rec:
        errors.append("no error-recovery section (e.g. '## Error recovery' or '## Troubleshooting')")
    else:
        section = re.split(r"^#{1,6}\s", body[rec.end():], maxsplit=1, flags=re.M)[0]
        if not re.search(r"^\s*\|.*\|", section, re.M):
            errors.append("error-recovery section has no table of failures and fixes")
    return errors, warnings


def check_shared_copies(skills_dir: Path):
    """Errors for scripts with the same name in 2+ skills but different contents.

    Each installed skill must stand alone, so shared helpers are copied; this keeps the copies in sync.
    """
    by_name = {}
    for f in sorted(skills_dir.glob("*/scripts/*.py")):
        by_name.setdefault(f.name, []).append(f)
    errors = []
    for name, copies in by_name.items():
        if len(copies) > 1 and len({c.read_bytes() for c in copies}) > 1:
            skills = ", ".join(c.parent.parent.name for c in copies)
            errors.append(f"{name} differs between copies in: {skills}")
    return errors


def check_script_tests(skills_dir: Path):
    """Errors for skills whose scripts/ folder has Python but no test_*.py."""
    return [f"{d.parent.name}: scripts/ has no test_*.py"
            for d in sorted(skills_dir.glob("*/scripts"))
            if any(d.glob("*.py")) and not any(d.glob("test_*.py"))]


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
    drift = check_shared_copies(skills_dir) + check_script_tests(skills_dir)
    for e in drift:
        print(f"error: {e}")
    return 1 if failed or drift else 0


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
    assert lint("demo", good.replace("\n", "\r\n")) == ([], []), "CRLF file must lint like LF"
    one_item = good.replace("## Step 1: Run", "## Run\n1. only item")
    assert any("numbered steps" in e for e in lint("demo", one_item)[0])
    fenced = good.replace("## Step 1: Run", "## Run\n```\n1. a\n```\n  2. b")
    assert any("numbered steps" in e for e in lint("demo", fenced)[0]), "a '1.' in a code fence is not a step"
    for fence in ("  ```", "~~~"):
        hidden = good.replace("## Step 1: Run", f"## Run\n{fence}\n1. a\n2. b\n{fence}")
        assert any("numbered steps" in e for e in lint("demo", hidden)[0]), fence
    two_items = good.replace("## Step 1: Run", "## Run\n1. first\n2. second")
    assert not any("numbered steps" in e for e in lint("demo", two_items)[0])
    folded = good.replace("description: Does one job.", "description: >\n  Does one\n  job well.")
    assert lint("demo", folded) == ([], []), lint("demo", folded)
    folded_long = good.replace("description: Does one job.", "description: |\n  " + "y" * 500)
    assert lint("demo", folded_long)[1], "block-scalar description must be length-checked"
    long_body = good + "line\n" * MAX_BODY_LINES
    assert any("body is" in e for e in lint("demo", long_body)[0])

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for skill in ("a", "b"):
            (root / skill / "scripts").mkdir(parents=True)
            (root / skill / "scripts" / "shared.py").write_text("x = 1\n")
        assert check_shared_copies(root) == []
        (root / "b" / "scripts" / "shared.py").write_text("x = 2\n")
        assert check_shared_copies(root) == ["shared.py differs between copies in: a, b"]
        assert check_script_tests(root) == ["a: scripts/ has no test_*.py", "b: scripts/ has no test_*.py"]
        (root / "a" / "scripts" / "test_shared.py").write_text("")
        assert check_script_tests(root) == ["b: scripts/ has no test_*.py"]
    print("self-test passed")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        sys.exit(0)
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "skills"
    sys.exit(main(root))
