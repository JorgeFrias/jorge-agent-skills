---
name: code-analysis-security
description: Scan a repository for security vulnerabilities in Python, Java, JS/React and Swift code, dependencies, hardcoded secrets, Dockerfiles, compose files and container images. Runs semgrep, osv-scanner, gitleaks and trivy, triages the results, writes .security-scan/findings.json and report.md, and can schedule a recurring local scan that files tickets through ticket-create-findings.
---

# Vulnerability Scan

Proven scanners do the mechanical detection. You do the triage: drop false positives, judge real impact, and explain each finding so a developer can act on it. The output is `findings.json`, the contract that the `ticket-create-findings` skill turns into tickets. It is a separate skill, so it may not be installed.

| What | Tool | Notes |
|---|---|---|
| Code (Python, Java, JS/React, Swift) | `semgrep` with `p/default` | Free rules are strong for Python, Java and JS, thin for Swift. |
| Dependencies (pip/poetry, Maven/Gradle, npm/yarn/pnpm, SwiftPM `Package.resolved`) | `osv-scanner` | One finding per vulnerable package version, with all its advisories grouped. |
| Secrets in the working tree | `gitleaks dir` | Values are redacted and never written to the output. |
| Dockerfile / IaC misconfiguration | `trivy config` | Root user, `:latest`, secrets in `ENV`, and so on. |
| Base and service images | `trivy image` | Every image named in a `FROM` or a compose `image:` is pulled and scanned. One finding per image. App images are not built. |

In the commands below, replace `<skill-dir>` with the directory containing this `SKILL.md` and `<root>` with the repository to scan.

---

## Step 1: Preflight

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
python3 <skill-dir>/scripts/scan.py <root> --check
```

It lists each tool as `ok` or `MISSING` with its install command (`brew install` on macOS and Linux, `scoop` or `pip` on Windows).
- **Interactive session:** if a tool is missing, show the commands and ask whether to install them. Don't install without a yes.
- **Scheduled (unattended) run:** never install anything. Scan with what is available; the skipped checks appear in the output and must appear in your run summary, so a missing tool never reads as "no vulnerabilities".

## Step 2: Scan

```bash
python3 <skill-dir>/scripts/scan.py <root>              # everything
python3 <skill-dir>/scripts/scan.py <root> --no-images  # skip image pulls (offline, or a slow network)
```

It writes `<root>/.security-scan/findings.json` and `report.md`. The folder ignores itself with its own `.gitignore`, so the repo's `.gitignore` stays untouched. One failing scanner is recorded as `error: ...` in `tools` and does not stop the others.

Every finding has:

| Field | Meaning |
|---|---|
| `fingerprint` | `vulnfp` + 16 hex characters. Stable across runs: code findings hash the rule, file and normalized snippet (not the line number); dependencies hash lockfile, package and version; images hash the image ref. |
| `severity` | `critical` / `high` / `medium` / `low`. Unknown severity becomes `medium`. |
| `category` | `code`, `dependency`, `secret`, `container-config`, `container-image` |
| `title`, `location`, `snippet`, `description`, `fix`, `references`, `tool`, `rule_id` | What a ticket needs. Snippets are redacted for secret-related rules. |
| `other_locations` | The same snippet found again in the same file. |
| `triage` | `pending` from the script; you set it in step 3. |

## Step 3: Triage (agent judgment)

Work through findings with severity at or above the project's `min_severity` (from `.vuln-tickets.yml`, default `high`) first, then the rest if time allows. For each, open the code at `location` and decide:

- **`confirmed`**: reachable and exploitable as described. Improve `description` if the scanner text is generic: say what an attacker could do here, in one or two lines.
- **`false_positive`**: add `"triage_reason"` (e.g. "test fixture", "input is a hardcoded constant", "dev-only image never deployed"). These are never ticketed.
- **Adjust `severity`** when context clearly changes it, e.g. a vulnerable function the code never calls, or a dev-only dependency. Add `"severity_reason"`.
- **Improve `fix`** with the concrete change for this codebase when the generic text isn't enough.

Rules:
- Don't invent findings the scanners didn't report, and don't drop one without a `triage_reason`.
- Never copy a secret value into any field.
- Edit `findings.json` in place and keep it valid JSON. `report.md` stays the raw scanner view; the ticket skill reads only the JSON.

## Step 4: Report and hand off

Summarize for the user: counts by severity after triage, the top findings, what was marked false positive and why, and any skipped or failed checks. Then:

- **Interactive:** offer to run `ticket-create-findings` on `<root>/.security-scan/findings.json`. Its first run on a project needs your approval of each ticket.
- **Scheduled:** run `ticket-create-findings` in unattended mode (it applies the per-run cap).

## Step 5: Offer a schedule (interactive only, once per project)

Offer this only after the first ticket run has been approved, so `.security-scan/approved` exists. Ask for the cadence (suggest weekly, Monday 09:00), then create a local scheduled task with `create_scheduled_task` (task id `vuln-scan-<repo-name>`), using this prompt with the placeholders filled in:

```
Scheduled vulnerability scan for the repository at <absolute root>. Unattended: do not ask questions, do not install software.
1. cd to the repository. Run `git pull --ff-only`; if it fails, scan the current checkout and say so in the summary.
2. Follow the code-analysis-security skill (<skill-dir>/SKILL.md) in scheduled mode: preflight, scan, triage.
3. Follow the ticket-create-findings skill in unattended mode on .security-scan/findings.json.
4. End with a short summary: tickets created (with links), findings skipped as existing tickets, findings over the cap, false positives, and skipped or failed checks.
```

Tell the user it runs only while the app is open; a missed run happens at the next launch.

---

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Run the same command with `python` or `py -3`. If neither works, ask the user to install Python 3. Never guess what the script would have output. |
| `--check` shows a tool as `MISSING` | Interactive: offer the install command it prints. Unattended: scan without it and name the skipped check in the summary. |
| A scanner is recorded as `error: ...` in `tools` | Read the message, fix the cause (network, auth, unsupported file), and re-run the scan. If it can't be fixed, report that check as failed, never as clean. |
| `trivy image` fails to pull an image (offline, private registry, rate limit) | Re-run with `--no-images` and report the images as not scanned. For a private registry, ask the user to `docker login` first. |
| `findings.json` is invalid after triage edits | Re-read the file, fix the JSON syntax at the reported position, and validate with `python3 -m json.tool <root>/.security-scan/findings.json`. |
| The `ticket-create-findings` skill isn't installed | Keep `findings.json` and `report.md` as they are. Interactive: tell the user that filing tickets needs that skill installed, and don't offer a schedule. Unattended: say in the summary that no tickets were filed because the skill is missing. Never file tickets by hand. |
| The schedule's `git pull --ff-only` fails | Scan the current checkout and say in the summary that it may be stale. |
| `create_scheduled_task` isn't available in this agent | Give the user the scheduled prompt and suggest their agent's own scheduler, cron (macOS, Linux) or Task Scheduler (Windows). |

---

## Checklist

- [ ] Preflight shown; missing tools installed only with a yes, or reported as skipped.
- [ ] Every finding at or above `min_severity` has `triage` set; every `false_positive` has a reason.
- [ ] No secret values in `findings.json`, the summary or tickets.
- [ ] Summary names skipped or failed checks.
- [ ] Schedule offered only after the first approved ticket run.
