#!/usr/bin/env python3
"""
scan.py

Runs semgrep (code), osv-scanner (dependencies), gitleaks (secrets, in files and git history) and trivy (Dockerfile/compose config and the
base/service images they reference) over a repository, and normalizes everything into one findings.json with a
stable fingerprint per finding, plus a readable report.md. Dependency-free Python 3; the scanners are external CLIs.

    python3 scan.py <root>                 # scan, write <root>/.security-scan/{findings.json,report.md}
    python3 scan.py <root> --check         # preflight only: which tools are installed, how to install the rest
    python3 scan.py <root> --no-images     # skip pulling and scanning referenced container images
    python3 scan.py <root> --base main     # also mark each finding as added by the branch or already there
    python3 scan.py <root> --add-review    # add the manual review in .security-scan/review.json to findings.json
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
SEMGREP_PACKS = ["default", "owasp-top-ten", "secrets", "sql-injection", "jwt", "python", "flask", "java", "swift",
                 "typescript", "react", "nextjs", "dockerfile", "github-actions"]  # semgrep only runs the rules for languages it finds
REVIEW_QUESTIONS = ["data-ownership", "paid-features", "token-verification", "access-revocation", "rate-limits"]
REVIEW_FIELDS = ["question", "file", "symbol", "severity", "title", "description", "fix"]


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


def line_range(text, start, end):
    return "\n".join(text.splitlines()[max(start - 1, 0):max(end, start)])


def read_text(root, path):
    try:
        return (Path(root) / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_snippet(root, path, start, end):
    return line_range(read_text(root, path), start, end)[:600]


def git(root, *args):
    """stdout of a git command, or None when it fails (not a repository, unknown ref, git missing)."""
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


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
    """Findings from `gitleaks dir`, or from `gitleaks git` when an entry has a Commit."""
    out = []
    for f in data or []:
        path, start, commit = posix(f["File"]), f.get("StartLine", 0), f.get("Commit") or ""
        text = (git(root, "show", f"{commit}:./{path}") or "") if commit else read_text(root, path)
        # --redact blanks Match, so hash the source lines: otherwise two secrets in one file share a fingerprint
        source = " ".join(line_range(text, start, f.get("EndLine") or start).split()) or f.get("Match", "")
        out.append(finding(
            fingerprint=fingerprint("gitleaks", f["RuleID"], path, hashlib.sha256(source.encode()).hexdigest()),
            severity="high", category="secret", tool="gitleaks", rule_id=f["RuleID"],
            title=f"Hardcoded secret ({f['RuleID']}) in {path}" + (" (git history)" if commit else ""),
            location=f"{path}:{start}" + (f" (commit {commit[:12]})" if commit else ""),
            description=f"{f.get('Description', 'Secret')} "
                        + ("in the git history, where deleting the file does not remove it." if commit else "in a file.")
                        + " The value is not shown here.",
            fix="Revoke and rotate the secret first, then move it to a secret store or environment variable, "
                "and purge it from git history if the repository is shared.",
            **({"commit": commit} if commit else {}),
        ))
    return out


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

def run_json(cmd, cwd, ok_codes=(0, 1), on_stderr=None):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    if proc.returncode not in ok_codes:
        message = proc.stderr.strip()
        if not message:  # semgrep --quiet reports its errors only in the JSON
            try:
                message = "; ".join(e.get("message", "") for e in json.loads(proc.stdout)["errors"])
            except (ValueError, KeyError, TypeError):
                message = "no error message"
        raise RuntimeError(f"exit {proc.returncode}: {message[-400:]}")
    if on_stderr:
        on_stderr(proc.stderr)
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_gitleaks(root, *args):
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "gitleaks.json"
        proc = subprocess.run(["gitleaks", *args, "--report-format", "json", "--report-path", str(report),
                               "--redact", "--no-banner", "--no-color", "--exit-code", "0"], cwd=root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
        # `gitleaks git` exits 0 with an empty report when git fails, which would read as "no secrets"
        if proc.returncode or " ERR " in proc.stderr:
            raise RuntimeError(f"exit {proc.returncode}: {proc.stderr.strip()[-400:]}")
        return parse_gitleaks(json.loads(report.read_text(encoding="utf-8") or "[]"), root)


def run_step(status, name, fn):
    """Run one check and record its status. fn may set status[name] itself when it only covered part of the input."""
    tool = name.split(":")[0]
    if not shutil.which(tool):
        status[name] = f"skipped: not installed ({TOOLS[tool]})"
        return []
    try:
        found = fn()
        status.setdefault(name, "ok")
        return found
    except Exception as e:  # one broken scanner must not hide the others' results
        status[name] = f"error: {e}"
        return []


def file_of(f):
    return re.sub(r":\d+$", "", f["location"])


def skip_rule(root):
    """Paths not to report: other worktrees inside root, and untracked files in dependency or build folders.
    A tracked file is always reported, even in a folder called build/ or vendor/."""
    tracked = set((git(root, "ls-files", "-z") or "").split("\0"))
    nested = []
    for line in (git(root, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):]).resolve()
            if Path(root).resolve() in path.parents:
                nested.append(path.relative_to(Path(root).resolve()).as_posix() + "/")
    return lambda path: path.startswith(tuple(nested)) or \
        (path not in tracked and not SKIP_DIRS.isdisjoint(path.split("/")[:-1]))


def scan_files(root):
    """The checks that read only the files under root, so they can also run on a checkout of the base commit."""
    status = {}

    def semgrep():
        packs = [arg for p in SEMGREP_PACKS for arg in ("--config", f"p/{p}")]
        data = run_json(["semgrep", "scan", *packs, "--json", "--metrics", "off", "--quiet", "."], root)
        files = {posix(e["path"]) for e in data.get("errors", []) if e.get("path")}
        if files:
            status["semgrep"] = f"partial: {len(files)} files not fully analyzed: {', '.join(sorted(files)[:10])}"
        return parse_semgrep(data, root)

    findings = run_step(status, "semgrep", semgrep)

    def osv():
        def note_failures(stderr):  # osv-scanner still exits 0 or 1 when part of its work failed
            errors = [line for line in stderr.splitlines() if line.startswith(("Error", "failed"))]
            if errors:
                status["osv-scanner"] = f"partial: indirect dependencies or files may be missing: {errors[0][:300]}"
        return parse_osv(run_json(["osv-scanner", "scan", "source", "-r", "--format", "json", "."], root, (0, 1, 128),
                                  note_failures), root)

    findings += run_step(status, "osv-scanner", osv)
    findings += run_step(status, "gitleaks", lambda: run_gitleaks(root, "dir", "."))
    findings += run_step(status, "trivy:config", lambda: parse_trivy_config(run_json(
        ["trivy", "config", "--format", "json", "--quiet", "--exit-code", "0", "."], root), root))
    skip = skip_rule(root)
    kept = [f for f in findings if not skip(file_of(f))]
    if len(kept) < len(findings):
        status["skipped folders"] = f"{len(findings) - len(kept)} results in dependency, build or worktree folders left out"
    return kept, status


def run_all(root, scan_images, base=None):
    findings, status = scan_files(root)

    def history():
        if git(root, "rev-parse", "HEAD") is None:
            status["gitleaks:history"] = "skipped: not a git repository, or it has no commits"
            return []
        if (git(root, "rev-parse", "--is-shallow-repository") or "").strip() == "true":
            status["gitleaks:history"] = "partial: shallow clone, older commits not scanned (git fetch --unshallow)"
        return run_gitleaks(root, "git", ".", "--log-opts=--relative HEAD")
    findings += run_step(status, "gitleaks:history", history)

    if scan_images:
        skip = skip_rule(root)
        for image, used_in in referenced_images(root).items():
            used_in = [p for p in used_in if not skip(p)]
            if used_in:
                findings += run_step(status, f"trivy:image {image}", lambda: parse_trivy_image(run_json(
                    ["trivy", "image", "--format", "json", "--quiet", "--scanners", "vuln", "--exit-code", "0", image],
                    root), image, used_in))
    if base:
        set_origins(findings, status, root, base)
    return merge(findings), status


def set_origins(findings, status, root, base):
    """Scan a clean checkout of the base commit with the same tools, and set each finding's origin:
    branch, existing, ignored-file (git ignores the file, so no branch added it) or unknown (the base scan failed)."""
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp).resolve() / "base"
        # no hooks: a post-checkout hook would run the project's own code
        if git(root, "-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", str(tree), base) is None:
            status["base comparison"] = f"error: could not check out {base}"
            for f in findings:
                f["origin"] = "unknown"
            return
        try:
            base_root = tree / (git(root, "rev-parse", "--show-prefix") or "").strip()
            base_root.mkdir(parents=True, exist_ok=True)  # root may be a subfolder the base doesn't have
            base_findings, base_status = scan_files(str(base_root))
            base_images = referenced_images(base_root)
        finally:
            git(root, "worktree", "remove", "--force", str(tree))
    known = {f["fingerprint"] for f in base_findings}
    failed = {k for k, v in base_status.items() if v.startswith("error")}
    status.update({f"{k} (base)": v for k, v in base_status.items() if v.startswith(("error", "partial"))})
    new_commits = set((git(root, "rev-list", f"{base}..HEAD") or "").split())
    for f in findings:
        if f["category"] == "container-image":
            f["origin"] = "existing" if f["rule_id"] in base_images else "branch"
        elif f.get("commit"):
            f["origin"] = "branch" if f["commit"] in new_commits else "existing"
        elif f["fingerprint"] in known:
            f["origin"] = "existing"
        elif ("trivy:config" if f["tool"] == "trivy" else f["tool"]) in failed:
            f["origin"] = "unknown"
        else:
            f["origin"] = "branch" if git(root, "check-ignore", "-q", file_of(f)) is None else "ignored-file"


def merge(findings):
    """Same fingerprint twice (a repeated snippet, or a secret in a file and in history) becomes one finding with
    extra locations. It counts as existing if any copy of it was."""
    by_fp = {}
    for f in findings:
        first = by_fp.setdefault(f["fingerprint"], f)
        if f["location"] not in [first["location"], *first["other_locations"]]:
            first["other_locations"].append(f["location"])
        if f.get("origin") == "existing":
            first["origin"] = "existing"
    return sorted(by_fp.values(), key=lambda f: (SEVERITIES.index(f["severity"]), f["category"], f["location"]))


# ---------- manual review ----------

def review_problems(review):
    """What is wrong with review.json, one line each. Every question needs an answer, so none is skipped silently."""
    if not isinstance(review, dict) or not isinstance(review.get("answers"), dict) \
            or not isinstance(review.get("findings"), list):
        return ['top level must be {"answers": {...}, "findings": [...]}']
    seen = set()
    out = [f"answers: {q} has no answer" for q in REVIEW_QUESTIONS
           if not isinstance(review["answers"].get(q), str) or not review["answers"][q].strip()]
    for i, f in enumerate(review["findings"]):
        if not isinstance(f, dict):
            out.append(f"finding {i}: not an object")
            continue
        missing = [k for k in REVIEW_FIELDS if not isinstance(f.get(k), str) or not f[k].strip()]
        if missing:
            out.append(f"finding {i}: missing {', '.join(missing)}")
        if "question" not in missing and f["question"] not in REVIEW_QUESTIONS:
            out.append(f"finding {i}: question {f['question']!r} is not one of {', '.join(REVIEW_QUESTIONS)}")
        if "severity" not in missing and f["severity"] not in SEVERITIES:
            out.append(f"finding {i}: severity {f['severity']!r} is not one of {', '.join(SEVERITIES)}")
        if f.get("origin") not in (None, "branch", "existing"):
            out.append(f"finding {i}: origin {f['origin']!r} is not branch or existing")
        key = (f.get("question"), f.get("file"), f.get("symbol"))
        if not missing and key in seen:  # the same fingerprint would drop the second one
            out.append(f"finding {i}: same question, file and symbol as an earlier finding, combine them")
        elif not missing:
            seen.add(key)
    return out


def triage_problems(result):
    """What triage edits broke in findings.json, one line each."""
    if not isinstance(result, dict) or not isinstance(result.get("findings"), list):
        return ['top level must be {"findings": [...]}']
    out = []
    for i, f in enumerate(result["findings"]):
        if not isinstance(f, dict):
            out.append(f"finding {i}: not an object")
            continue
        missing = [k for k in ("fingerprint", "category", "location", "other_locations") if k not in f]
        if missing:
            out.append(f"finding {i}: missing {', '.join(missing)}")
        if f.get("severity") not in SEVERITIES:
            out.append(f"finding {i}: severity {f.get('severity')!r} is not one of {', '.join(SEVERITIES)}")
    return out


def parse_review(review):
    out = []
    for f in review["findings"]:
        path = posix(f["file"])
        out.append(dict(finding(
            fingerprint=fingerprint("manual", f["question"], path, f["symbol"]),
            severity=f["severity"], category="manual", tool="manual-review", rule_id=f["question"], title=f["title"],
            location=f"{path}:{f['line']}" if f.get("line") else path, description=f["description"], fix=f["fix"],
            **({"origin": f["origin"]} if f.get("origin") else {}),
        ), triage="confirmed"))
    return out


def add_review(out):
    """Put review.json into findings.json, replacing an earlier review. Scanner findings and their triage stay."""
    loaded = []
    for name in ("findings.json", "review.json"):
        try:
            loaded.append(json.loads((out / name).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            print(f"cannot read {out / name}: {e}", file=sys.stderr)
            return 1
    result, review = loaded
    for problem, bad in (("findings.json is damaged", triage_problems(result)),
                         ("review.json is not complete", review_problems(review))):
        if bad:
            print(f"{problem}:\n" + "\n".join(bad), file=sys.stderr)
            return 1
    added = parse_review(review)
    result["findings"] = merge([f for f in result["findings"] if f["category"] != "manual"] + added)
    result["manual_review"] = {q: review["answers"][q] for q in REVIEW_QUESTIONS}
    (out / "findings.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"{len({f['fingerprint'] for f in added})} manual findings -> {out}/findings.json")
    return 0


# ---------- output ----------

def report_md(result):
    fs = result["findings"]
    lines = [f"# Vulnerability scan: {result['root']}", "", f"Generated {result['generated_at']}", "",
             f"Commit: {result['commit'] or 'none (not a git repository)'}"
             + (", plus uncommitted changes" if result["uncommitted_changes"] else ""), "",
             "## Tools", "", "| Check | Status |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in result["tools"].items()]
    lines += ["", "## Summary", "", "| Severity | Count |", "|---|---|"]
    lines += [f"| {s} | {sum(1 for f in fs if f['severity'] == s)} |" for s in SEVERITIES]
    lines += ["", "## Findings", ""]
    for f in fs:
        lines += [f"### [{f['severity'].upper()}] {f['title']}", "",
                  f"- **Where:** `{f['location']}`" + (f" (+{len(f['other_locations'])} more)" if f["other_locations"] else ""),
                  f"- **Tool:** {f['tool']} `{f['rule_id']}`", f"- **Fingerprint:** `{f['fingerprint']}`",
                  *([f"- **Origin:** {f['origin']}"] if f.get("origin") else []),
                  f"- **Triage:** {f['triage']}", "", f["description"], "", f"**Fix:** {f['fix']}", ""]
    return "\n".join(lines)


def preflight():
    return {t: bool(shutil.which(t)) for t in TOOLS}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--check", action="store_true", help="preflight only")
    ap.add_argument("--no-images", action="store_true", help="do not pull and scan referenced container images")
    ap.add_argument("--base", help="branch or commit to compare with: marks each finding as added by the branch or existing")
    ap.add_argument("--add-review", action="store_true", help="add review.json from the output dir to findings.json")
    ap.add_argument("--out", help="output dir (default <root>/.security-scan)")
    args = ap.parse_args(argv)
    root = str(Path(args.root).resolve())

    tools = preflight()
    if args.check:
        for t, ok in tools.items():
            print(f"{'ok     ' if ok else 'MISSING'} {t}" + ("" if ok else f"   -> {TOOLS[t]}"))
        return 0 if all(tools.values()) else 1

    out = Path(args.out) if args.out else Path(root) / ".security-scan"
    if args.add_review:
        return add_review(out)

    commit = (git(root, "rev-parse", "HEAD") or "").strip() or None
    base = None
    if args.base:
        base = (git(root, "merge-base", args.base, "HEAD") or "").strip()
        if not base:
            print(f"--base {args.base}: no common commit with HEAD (unknown ref, shallow clone or not a git repository)",
                  file=sys.stderr)
            return 1
    dirty = bool(commit and git(root, "status", "--porcelain"))
    findings, status = run_all(root, not args.no_images, base)
    result = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "root": root,
              "commit": commit, "uncommitted_changes": dirty, "base_commit": base,
              "tools": status, "findings": findings}
    out.mkdir(parents=True, exist_ok=True)
    (out / ".gitignore").write_text("*\n", encoding="utf-8")  # keep scan output out of git without touching the repo's .gitignore
    (out / "findings.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report_md(result), encoding="utf-8")

    counts = ", ".join(f"{sum(1 for f in findings if f['severity'] == s)} {s}" for s in SEVERITIES)
    print(f"{len(findings)} findings ({counts}) -> {out}/findings.json")
    print(f"  commit: {commit or 'none'}" + (" plus uncommitted changes" if dirty else ""))
    if base:
        origins = [f["origin"] for f in findings]
        print(f"  against {base[:12]}: " + ", ".join(f"{origins.count(o)} {o}" for o in dict.fromkeys(origins)))
    for k, v in status.items():
        if v != "ok":
            print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which crashes on non-ASCII
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
