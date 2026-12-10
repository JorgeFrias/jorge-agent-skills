#!/usr/bin/env python3
"""
scan.py

Runs semgrep (code), osv-scanner (dependencies), gitleaks (secrets) and trivy (Dockerfile/compose config and the
base/service images they reference) over a repository, and normalizes everything into one findings.json with a
stable fingerprint per finding, plus a readable report.md. Dependency-free Python 3; the scanners are external CLIs.

    python3 scan.py <root>                 # scan, write <root>/.security-scan/{findings.json,report.md}
    python3 scan.py <root> --check         # preflight only: which tools are installed, how to install the rest
    python3 scan.py <root> --no-images     # skip pulling and scanning referenced container images
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

TOOLS = {  # install hint per tool: Scoop's main bucket on Windows, Homebrew elsewhere
    "semgrep": "pip install semgrep" if os.name == "nt" else "brew install semgrep",
    "osv-scanner": "scoop install osv-scanner" if os.name == "nt" else "brew install osv-scanner",
    "gitleaks": "scoop install gitleaks" if os.name == "nt" else "brew install gitleaks",
    "trivy": "scoop install trivy" if os.name == "nt" else "brew install trivy",
}
SEVERITIES = ["critical", "high", "medium", "low"]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "vendor", "Pods", "build", "dist", "DerivedData",
             ".build", "target", ".security-scan", "__pycache__"}
SECRET_WORDS = re.compile(r"secret|password|passwd|token|api[-_]?key|credential|private[-_]?key", re.I)
TIMEOUT = 900


# ---------- shared helpers ----------

def fingerprint(*parts):
    """Stable token: one alphanumeric word so it works as a Jira label, a Trello search term and a GitHub search."""
    return "vulnfp" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def posix(path):
    """Forward slashes on every OS, so fingerprints and locations match across machines."""
    return str(path).replace("\\", "/")


def norm_severity(value):
    """Map scanner severities (ERROR/WARNING, CRITICAL/HIGH/MODERATE, CVSS numbers) to critical|high|medium|low."""
    if value is None or value == "":
        return "medium"  # unknown severity: reported, but not ticketed at the default min_severity of high
    try:
        score = float(value)
        return "critical" if score >= 9 else "high" if score >= 7 else "medium" if score >= 4 else "low"
    except (TypeError, ValueError):
        pass
    v = str(value).strip().lower()
    return {"error": "high", "warning": "medium", "info": "low", "moderate": "medium",
            "critical": "critical", "high": "high", "medium": "medium", "low": "low"}.get(v, "medium")


def max_severity(values):
    ranked = [v for v in SEVERITIES if v in values]
    return ranked[0] if ranked else "medium"


def version_key(v):
    return tuple(int(n) for n in re.findall(r"\d+", v or ""))


def read_snippet(root, path, start, end):
    try:
        lines = (Path(root) / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[max(start - 1, 0):max(end, start)])[:600]


def redact(text):
    return re.sub(r"""(["'])[^"'\n]{6,}\1""", r"\1<redacted>\1", text)


def finding(**kw):
    kw.setdefault("references", [])
    kw.setdefault("snippet", "")
    kw.setdefault("other_locations", [])
    kw["triage"] = "pending"
    return kw


# ---------- parsers (pure: scanner JSON in, findings out) ----------

def parse_semgrep(data, root):
    out = []
    for r in data.get("results", []):
        path, start, end = posix(r["path"]), r["start"]["line"], r["end"]["line"]
        extra = r.get("extra", {})
        meta = extra.get("metadata", {})
        rule = r["check_id"]
        raw = read_snippet(root, path, start, end)
        snippet = redact(raw) if SECRET_WORDS.search(rule + extra.get("message", "")) else raw
        refs = [c for c in meta.get("cwe", []) if isinstance(c, str)] if isinstance(meta.get("cwe"), list) \
            else [meta["cwe"]] if meta.get("cwe") else []
        refs += meta.get("references", []) if isinstance(meta.get("references"), list) else []
        out.append(finding(
            fingerprint=fingerprint("semgrep", rule, path, " ".join(raw.split())),
            severity=norm_severity(meta.get("impact") or extra.get("severity")),
            category="code", tool="semgrep", rule_id=rule,
            title=f"{rule.split('.')[-1]} in {path}",
            location=f"{path}:{start}", snippet=snippet,
            description=extra.get("message", "").strip(),
            fix=extra.get("fix") or "See the rule references for the safe pattern.",
            references=refs,
        ))
    return out


def _smallest_fix_above(vuln, pkg_name, installed):
    fixes = [e["fixed"] for a in vuln.get("affected", [])
             if a.get("package", {}).get("name", pkg_name) == pkg_name
             for rng in a.get("ranges", []) for e in rng.get("events", []) if "fixed" in e]
    above = [f for f in fixes if version_key(f) > version_key(installed)]
    return min(above, key=version_key) if above else None


def parse_osv(data, root):
    out = []
    for res in data.get("results", []):
        source = posix(os.path.relpath(res.get("source", {}).get("path", ""), root))
        for p in res.get("packages", []):
            pkg = p["package"]
            name, ver, eco = pkg.get("name", "?"), pkg.get("version", "?"), pkg.get("ecosystem", "?")
            vulns = p.get("vulnerabilities", [])
            if not vulns:
                continue
            by_id = {v["id"]: v for v in vulns}
            sevs, lines, fixes, unfixed = [], [], [], []
            groups = p.get("groups") or [{"ids": [v["id"]]} for v in vulns]
            for g in groups:
                v = by_id.get(g["ids"][0], {})
                sev = norm_severity(g.get("max_severity") or v.get("database_specific", {}).get("severity"))
                sevs.append(sev)
                cve = next((a for a in v.get("aliases", []) if a.startswith("CVE-")), v.get("id", g["ids"][0]))
                lines.append(f"{cve} ({sev}): {v.get('summary', '').strip()}")
                fix = _smallest_fix_above(v, name, ver)
                (fixes.append(fix) if fix else unfixed.append(cve))
            fix_text = f"Upgrade {name} from {ver} to {max(fixes, key=version_key)} or later." if fixes else \
                "No fixed version published yet; consider replacing or isolating the package."
            if fixes and unfixed:
                fix_text += f" Not fixed by any release yet: {', '.join(unfixed)}."
            out.append(finding(
                fingerprint=fingerprint("osv", source, eco, name, ver),
                severity=max_severity(sevs), category="dependency", tool="osv-scanner", rule_id=f"{eco}:{name}",
                title=f"Vulnerable {name} {ver} ({len(groups)} advisories) in {source}",
                location=source, description="\n".join(lines), fix=fix_text,
                references=[f"https://osv.dev/vulnerability/{g['ids'][0]}" for g in groups],
            ))
    return out


def parse_gitleaks(data, root):
    return [finding(
        fingerprint=fingerprint("gitleaks", f["RuleID"], posix(f["File"]), hashlib.sha256(f.get("Match", "").encode()).hexdigest()),
        severity="high", category="secret", tool="gitleaks", rule_id=f["RuleID"],
        title=f"Hardcoded secret ({f['RuleID']}) in {posix(f['File'])}",
        location=f"{posix(f['File'])}:{f.get('StartLine', 0)}",
        description=f"{f.get('Description', 'Secret')} committed to the repository. The value is not shown here.",
        fix="Revoke and rotate the secret first, then move it to a secret store or environment variable, "
            "and purge it from git history if the repository is shared.",
    ) for f in (data or [])]


def parse_trivy_config(data, root):
    out = []
    for res in data.get("Results", []) or []:
        target = posix(res.get("Target", ""))
        for m in res.get("Misconfigurations", []) or []:
            if m.get("Status") == "PASS":
                continue
            line = (m.get("CauseMetadata") or {}).get("StartLine")
            out.append(finding(
                fingerprint=fingerprint("trivy-config", m.get("AVDID") or m.get("ID", ""), target, m.get("Message", "")),
                severity=norm_severity(m.get("Severity")), category="container-config", tool="trivy",
                rule_id=m.get("AVDID") or m.get("ID", ""),
                title=f"{m.get('Title', m.get('ID'))} in {target}",
                location=f"{target}:{line}" if line else target,
                description=(m.get("Message") or m.get("Description", "")).strip(),
                fix=m.get("Resolution", ""), references=[m["PrimaryURL"]] if m.get("PrimaryURL") else [],
            ))
    return out


def parse_trivy_image(data, image, used_in):
    vulns = [v for res in data.get("Results", []) or [] for v in res.get("Vulnerabilities", []) or []]
    if not vulns:
        return []
    sevs = [norm_severity(v.get("Severity")) for v in vulns]
    worst = sorted(vulns, key=lambda v: SEVERITIES.index(norm_severity(v.get("Severity"))))
    fixable = sum(1 for v in vulns if v.get("FixedVersion"))
    lines = [f"{v['VulnerabilityID']} ({norm_severity(v.get('Severity'))}) {v.get('PkgName')} "
             f"{v.get('InstalledVersion')} -> {v.get('FixedVersion') or 'no fix'}" for v in worst[:25]]
    if len(vulns) > 25:
        lines.append(f"... and {len(vulns) - 25} more")
    counts = ", ".join(f"{sevs.count(s)} {s}" for s in SEVERITIES if s in sevs)
    return [finding(
        fingerprint=fingerprint("trivy-image", image),
        severity=max_severity(sevs), category="container-image", tool="trivy", rule_id=image,
        title=f"Vulnerable container image {image} ({len(vulns)} CVEs)",
        location=", ".join(used_in), description=f"{counts}. {fixable} have a fixed package version.\n" + "\n".join(lines),
        fix=f"Move {image} to a newer patched tag (or a slimmer/distroless variant) and rebuild; "
            f"pin it by digest so scans and deploys see the same image.",
        references=sorted({v["PrimaryURL"] for v in worst[:10] if v.get("PrimaryURL")}),
    )]


# ---------- discovery ----------

def walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for f in filenames:
            yield Path(dirpath) / f


def is_docker_file(name):
    n = name.lower()
    return n.startswith("dockerfile") or n.endswith(".dockerfile") or \
        re.fullmatch(r"(docker-)?compose[\w.-]*\.ya?ml", n) is not None


def images_in(text, is_compose):
    """Image refs a Dockerfile or compose file pulls. Skips build stages, scratch and ${VAR} refs (unresolvable)."""
    if is_compose:
        refs = re.findall(r"^\s*image:\s*[\"']?([^\"'\s#]+)", text, re.M)
    else:
        refs, stages = [], set()
        for m in re.finditer(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", text, re.M | re.I):
            ref, stage = m.group(1), m.group(2)
            if ref.lower() not in stages:
                refs.append(ref)
            if stage:
                stages.add(stage.lower())
    return [r for r in refs if "$" not in r and r.lower() != "scratch"]


def referenced_images(root):
    images = {}
    for p in walk(root):
        if is_docker_file(p.name):
            rel = p.relative_to(root).as_posix()
            for ref in images_in(p.read_text(encoding="utf-8", errors="replace"), p.suffix.lower() in (".yml", ".yaml")):
                images.setdefault(ref, []).append(rel)
    return images


# ---------- running tools ----------

def run_json(cmd, cwd, ok_codes=(0, 1)):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    if proc.returncode not in ok_codes:
        raise RuntimeError(f"exit {proc.returncode}: {proc.stderr.strip()[-400:]}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_all(root, scan_images):
    findings, status = [], {}

    def step(name, fn):
        if not shutil.which(name.split(":")[0]):
            status[name] = f"skipped: not installed ({TOOLS[name.split(':')[0]]})"
            return
        try:
            findings.extend(fn())
            status[name] = "ok"
        except Exception as e:  # one broken scanner must not hide the others' results
            status[name] = f"error: {e}"

    step("semgrep", lambda: parse_semgrep(run_json(
        ["semgrep", "scan", "--config", "p/default", "--json", "--metrics", "off", "--quiet", "."], root), root))
    step("osv-scanner", lambda: parse_osv(run_json(
        ["osv-scanner", "scan", "source", "-r", "--format", "json", "."], root, (0, 1, 128)), root))

    def gitleaks():
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "gitleaks.json"
            subprocess.run(["gitleaks", "dir", ".", "--report-format", "json", "--report-path", str(report),
                            "--redact", "--no-banner", "--exit-code", "0"], cwd=root, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT, check=True)
            return parse_gitleaks(json.loads(report.read_text(encoding="utf-8") or "[]"), root)
    step("gitleaks", gitleaks)
    step("trivy:config", lambda: parse_trivy_config(run_json(
        ["trivy", "config", "--format", "json", "--quiet", "--exit-code", "0", "."], root), root))

    if scan_images:
        for image, used_in in referenced_images(root).items():
            step_name = f"trivy:image {image}"
            if not shutil.which("trivy"):
                status[step_name] = f"skipped: not installed ({TOOLS['trivy']})"
                continue
            try:
                findings.extend(parse_trivy_image(run_json(
                    ["trivy", "image", "--format", "json", "--quiet", "--scanners", "vuln", "--exit-code", "0", image],
                    root), image, used_in))
                status[step_name] = "ok"
            except Exception as e:
                status[step_name] = f"error: {e}"
    return merge(findings), status


def merge(findings):
    """Same fingerprint twice (identical snippet repeated in a file) becomes one finding with extra locations."""
    by_fp = {}
    for f in findings:
        if f["fingerprint"] in by_fp:
            by_fp[f["fingerprint"]]["other_locations"].append(f["location"])
        else:
            by_fp[f["fingerprint"]] = f
    return sorted(by_fp.values(), key=lambda f: (SEVERITIES.index(f["severity"]), f["category"], f["location"]))


# ---------- output ----------

def report_md(result):
    fs = result["findings"]
    lines = [f"# Vulnerability scan: {result['root']}", "", f"Generated {result['generated_at']}", "",
             "## Tools", "", "| Check | Status |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in result["tools"].items()]
    lines += ["", "## Summary", "", "| Severity | Count |", "|---|---|"]
    lines += [f"| {s} | {sum(1 for f in fs if f['severity'] == s)} |" for s in SEVERITIES]
    lines += ["", "## Findings", ""]
    for f in fs:
        lines += [f"### [{f['severity'].upper()}] {f['title']}", "",
                  f"- **Where:** `{f['location']}`" + (f" (+{len(f['other_locations'])} more)" if f["other_locations"] else ""),
                  f"- **Tool:** {f['tool']} `{f['rule_id']}`", f"- **Fingerprint:** `{f['fingerprint']}`",
                  f"- **Triage:** {f['triage']}", "", f["description"], "", f"**Fix:** {f['fix']}", ""]
    return "\n".join(lines)


def preflight():
    return {t: bool(shutil.which(t)) for t in TOOLS}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--check", action="store_true", help="preflight only")
    ap.add_argument("--no-images", action="store_true", help="do not pull and scan referenced container images")
    ap.add_argument("--out", help="output dir (default <root>/.security-scan)")
    args = ap.parse_args(argv)
    root = str(Path(args.root).resolve())

    tools = preflight()
    if args.check:
        for t, ok in tools.items():
            print(f"{'ok     ' if ok else 'MISSING'} {t}" + ("" if ok else f"   -> {TOOLS[t]}"))
        return 0 if all(tools.values()) else 1

    findings, status = run_all(root, not args.no_images)
    result = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "root": root,
              "tools": status, "findings": findings}
    out = Path(args.out) if args.out else Path(root) / ".security-scan"
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n", encoding="utf-8")  # keep scan output out of git without touching the repo's .gitignore
    (out / "findings.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report_md(result), encoding="utf-8")

    counts = ", ".join(f"{sum(1 for f in findings if f['severity'] == s)} {s}" for s in SEVERITIES)
    print(f"{len(findings)} findings ({counts}) -> {out}/findings.json")
    for k, v in status.items():
        if v != "ok":
            print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
