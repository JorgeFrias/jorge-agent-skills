#!/usr/bin/env python3
"""
render_tickets.py

Turns a findings.json (from code-analysis-security, or anything with the same shape) into ticket payloads:
title, markdown body, severity and fingerprint. Drops false positives and findings below --min-severity.
Platform-neutral; the agent maps the payloads onto Jira, Trello or GitHub.

    python3 render_tickets.py <findings.json> --min-severity high
"""

import argparse
import json
import sys

SEVERITIES = ["critical", "high", "medium", "low"]
REQUIRED = ["fingerprint", "severity", "title", "location", "description", "fix", "tool", "rule_id"]


def problems(data):
    """Contract violations, one line each; findings.json can come from any skill."""
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return ['top level must be {"findings": [...]}']
    out, seen = [], set()
    for i, f in enumerate(data["findings"]):
        if not isinstance(f, dict):
            out.append(f"finding {i}: not an object")
            continue
        missing = [k for k in REQUIRED if not f.get(k)]
        if missing:
            out.append(f"finding {i}: missing {', '.join(missing)}")
        if f.get("severity") and f["severity"] not in SEVERITIES:
            out.append(f"finding {i}: severity {f['severity']!r} is not one of {', '.join(SEVERITIES)}")
        fp = f.get("fingerprint")
        if fp is not None and not isinstance(fp, str):  # [] and {} are unhashable too
            out.append(f"finding {i}: fingerprint must be a string")
        elif fp in seen:  # duplicates would file two tickets for one finding
            out.append(f"finding {i}: duplicate fingerprint {fp!r}")
        elif fp:
            seen.add(fp)
    return out


def body(f):
    where = f"`{f['location']}`"
    if f.get("other_locations"):
        where += " (also " + ", ".join(f"`{loc}`" for loc in f["other_locations"]) + ")"
    parts = [f"**What:** {f['description']}", "", f"**Where:** {where}"]
    if f.get("snippet"):
        parts += ["", "```", f["snippet"], "```"]
    if f.get("severity_reason"):
        parts += ["", f"**Why this severity:** {f['severity_reason']}"]
    parts += ["", f"**Fix:** {f['fix']}"]
    if f.get("references"):
        parts += ["", "**References:**"] + [f"- {r}" for r in f["references"]]
    parts += ["", "---", f"Found by {f['tool']} (`{f['rule_id']}`), severity {f['severity']}.",
              f"Fingerprint: {f['fingerprint']}"]
    return "\n".join(parts)


def render(findings, min_severity):
    cutoff = SEVERITIES.index(min_severity)
    keep = [f for f in findings
            if f.get("triage") != "false_positive" and SEVERITIES.index(f["severity"]) <= cutoff]
    keep.sort(key=lambda f: SEVERITIES.index(f["severity"]))
    return [{"fingerprint": f["fingerprint"], "severity": f["severity"], "triage": f.get("triage", "pending"),
             "title": f"[Security][{f['severity'].capitalize()}] {f['title']}"[:250], "body": body(f)}
            for f in keep]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("findings")
    ap.add_argument("--min-severity", default="high", choices=SEVERITIES)
    args = ap.parse_args(argv)
    with open(args.findings, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as e:
            print(f"findings.json is not valid JSON: {e}", file=sys.stderr)
            return 1
    bad = problems(data)
    if bad:
        print("findings.json does not match the contract:\n" + "\n".join(bad), file=sys.stderr)
        return 1
    print(json.dumps(render(data["findings"], args.min_severity), indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
