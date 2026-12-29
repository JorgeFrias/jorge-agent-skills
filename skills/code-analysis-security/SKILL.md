---
name: code-analysis-security
description: Scan a repository for vulnerabilities in code, dependencies, secrets (files and git history), Dockerfiles and images with semgrep, osv-scanner, gitleaks and trivy, then review access, payment and login logic by hand. Writes .security-scan/findings.json for ticket-create-findings. Use for security scans or audits, leaked secrets, vulnerable packages or recurring scans; to review a change, use code-review.
---

# Vulnerability Scan

Proven scanners do the mechanical detection. You do the rest: drop false positives, judge real impact, and read the code for what scanners can't see, such as one user reaching another's data. The worst problems are often in that last group, so a scan without the manual review is only half done. The output is `findings.json`, the contract that the `ticket-create-findings` skill turns into tickets. It is a separate skill, so it may not be installed.

| What | Tool | Notes |
|---|---|---|
| Code (Python, Java, JS/React, Swift) | `semgrep` with 14 rule packs | The general packs plus Python, Flask, Java, Swift, TypeScript, React, Next.js, JWT, SQL injection, secrets, Dockerfile and GitHub Actions. Thin for Swift. By default semgrep skips test folders and files git ignores. |
| Dependencies (pip/poetry, Maven/Gradle, npm/yarn/pnpm, SwiftPM `Package.resolved`) | `osv-scanner` | One finding per vulnerable package version, with all its advisories grouped. |
| Secrets in files, including ones git ignores | `gitleaks dir` | Values are redacted and never written to the output. |
| Secrets in git history | `gitleaks git` | Every commit reachable from `HEAD`. Deleting a file does not remove its secrets from history. |
| Dockerfile / IaC misconfiguration | `trivy config` | Root user, `:latest`, secrets in `ENV`, and so on. |
| Base and service images | `trivy image` | Every image named in a `FROM` or a compose `image:` is pulled and scanned. One finding per image. App images are not built. |
| Access, payments, logins, limits | You, in step 4 | Five fixed questions no scanner can answer. |

osv-scanner is the only dependency check on purpose: `trivy fs` reads the same lockfiles and repeats its results.

In the commands below, replace `<skill-dir>` with the directory containing this `SKILL.md` and `<root>` with the repository to scan.

---

## Step 1: Preflight and pin the commit

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
python3 <skill-dir>/scripts/scan.py <root> --check
```

It lists each tool as `ok` or `MISSING` with its install command (`brew install` on macOS and Linux, `scoop` or `pip` on Windows).
- **Interactive session:** if a tool is missing, show the commands and ask whether to install them. Don't install without a yes.
- **Scheduled (unattended) run:** never install anything. Scan with what is available; the skipped checks appear in the output and must appear in your run summary, so a missing tool never reads as "no vulnerabilities".

Then settle which commit you are scanning. Run `git -C <root> status --short --branch`:
- Don't switch branches, pull or edit files until the report is done. The scan records the commit and whether there were uncommitted changes.
- On a branch other than the default one, use `--base <default branch>` in step 2, so the report can separate what the branch added from what was already there.

## Step 2: Scan

```bash
python3 <skill-dir>/scripts/scan.py <root>              # everything
python3 <skill-dir>/scripts/scan.py <root> --no-images  # skip image pulls (offline, or a slow network)
python3 <skill-dir>/scripts/scan.py <root> --base main  # also compare with the commit the branch started from
```

`--base` scans a temporary checkout of that commit with the same tools, so it takes about twice as long. Use the remote name (`origin/main`) if the local branch may be old.

It writes `<root>/.security-scan/findings.json` and `report.md`. The folder ignores itself with its own `.gitignore`, so the repo's `.gitignore` stays untouched. One failing scanner is recorded as `error: ...` in `tools` and does not stop the others.

Every finding has:

| Field | Meaning |
|---|---|
| `fingerprint` | `vulnfp` + 16 hex characters. Stable across runs: code findings hash the rule, file and normalized snippet (not the line number); dependencies hash lockfile, package and version; images hash the image ref; secrets hash the rule, file and source line; manual findings hash the question, file and symbol. |
| `severity` | `critical` / `high` / `medium` / `low`. Unknown severity becomes `medium`. |
| `category` | `code`, `dependency`, `secret`, `container-config`, `container-image`, `manual` |
| `title`, `location`, `snippet`, `description`, `fix`, `references`, `tool`, `rule_id` | What a ticket needs. Snippets are redacted for secret-related rules. |
| `other_locations` | The same snippet found again in the same file, or the same secret in git history. |
| `origin` | Only with `--base`: `branch` (the branch added it), `existing`, `ignored-file` (in a file git ignores) or `unknown` (the base scan failed). A line the branch edited or a file it renamed counts as `branch`. |
| `triage` | `pending` from the script; you set it in step 3. |

The same file records `commit`, `uncommitted_changes`, `base_commit` and the status of every check in `tools`. A status other than `ok` means something was not covered: `partial` names files semgrep could not read, a dependency lookup that failed, or a shallow history, and `skipped folders` counts results left out of untracked dependency and build folders and other worktrees.

## Step 3: Triage (agent judgment)

Work through findings with severity at or above the project's `min_severity` (from `.vuln-tickets.yml`, default `high`) first, then the rest if time allows. For each, open the code at `location` and decide:

- **Can the app reach it?** For code, trace the input back to an entry point. For a dependency, search for its imports and for the vulnerable function the advisory names, and check whether it ships or is only a development tool. Expect few to need urgent action.
- **`confirmed`**: reachable and exploitable as described. Improve `description` if the scanner text is generic: say what an attacker could do here, in one or two lines.
- **`false_positive`**: add `"triage_reason"` (e.g. "test fixture", "input is a hardcoded constant", "dev-only image never deployed"). These are never ticketed.
- **Duplicates:** the semgrep packs overlap, so several rules can report one problem on one line. Keep the most severe, and mark the others `false_positive` with `"triage_reason": "duplicate of <fingerprint>"`.
- **Adjust `severity`** when context clearly changes it, e.g. a vulnerable function the code never calls, or a dev-only dependency. Add `"severity_reason"`.
- **Improve `fix`** with the concrete change for this codebase when the generic text isn't enough.

Rules:
- Don't add your own findings here: they go through step 4, which gives them a stable fingerprint. Don't drop one without a `triage_reason`.
- Never copy a secret value into any field.
- Edit `findings.json` in place and keep it valid JSON. `report.md` stays the raw scanner view; the ticket skill reads only the JSON.

## Step 4: Review by hand

**Scheduled run:** skip this step and say "manual review not run" in the summary. Wording varies between runs, so unattended findings could file the same problem twice.

1. Read [references/manual-review.md](./references/manual-review.md) and answer its five questions from the code: data ownership, paid features, token verification, access after a password change, and limits on costly routes.
2. Write the answers and findings to `<root>/.security-scan/review.json` in the format it shows. A question you could not answer is `not checked: <why>`, never `ok`.
3. Add them to `findings.json`:

```bash
python3 <skill-dir>/scripts/scan.py <root> --add-review
```

It refuses a review with an unanswered question, and running it again replaces the earlier review. A new scan rewrites `findings.json`, so triage and this command must follow every scan.

## Step 5: Report and hand off

First check that no secret got into the output. Triage text and snippets are the likely places:

```bash
gitleaks dir <root>/.security-scan --redact --no-banner --verbose
```

Exit 0 means clean. Exit 1 means it found a value: replace it with `<redacted>` in the file it names and run it again before you go on. If gitleaks isn't installed, read the snippets and your own text for values yourself, and list this check as not run.

Then summarize for the user, in this order:
1. **Outcome:** counts by severity after triage, and whether anything must be fixed now.
2. **Scope:** the commit, the base, the checks that ran, and every check with a status other than `ok`.
3. **Findings, most severe first.** Each has its severity, `path:line`, a short title, what it means for this app, and the fix. With `--base`, list what the branch added first and what was already there separately.
4. **False positives,** each with its reason (group the ones that share a reason).
5. **The answer to each manual question.**
6. **Next step:** what the user has to decide. See below for tickets.
7. **Not checked:** every `not checked` answer, test folders (semgrep), and running systems, because this scan only reads files.

For the tickets:

- **Interactive:** offer to run `ticket-create-findings` on `<root>/.security-scan/findings.json`. On its first run in a project, the user approves each ticket.
- **Scheduled:** run `ticket-create-findings` in unattended mode (it applies the per-run cap).

## Step 6: Fix (interactive only, when the user asks)

The scan never changes the project's code. When the user asks for a fix, take one finding at a time:

1. Write a test that shows the problem, such as one user requesting another's record, and run it. It must fail. If it passes, the finding may be wrong: go back to its triage.
2. Make the fix and run the test again. It must pass, along with the existing tests.
3. For a dependency, configuration or image, where a test makes no sense, scan again with `--out <a temporary folder>` and check that the fingerprint is gone. Without `--out`, the new scan overwrites your triage and manual findings.
4. For a secret, ask the user to revoke it first. Never rewrite git history unless they ask for it.

## Step 7: Offer a schedule (interactive only, once per project)

Offer this only after the first ticket run has been approved, so `.security-scan/approved` exists. Ask for the cadence (suggest weekly, Monday 09:00), then create a local scheduled task with your agent's scheduler, such as `create_scheduled_task` in the Claude desktop app (task id `vuln-scan-<repo-name>`), using this prompt with the placeholders filled in:

```
Scheduled vulnerability scan for the repository at <absolute root>. Unattended: do not ask questions, do not install software.
1. cd to the repository. Run `git pull --ff-only`; if it fails, scan the current checkout and say so in the summary.
2. Follow the code-analysis-security skill (<skill-dir>/SKILL.md) in scheduled mode: preflight, scan, triage, secret check. No manual review and no fixes.
3. Follow the ticket-create-findings skill in unattended mode on .security-scan/findings.json.
4. End with a short summary: tickets created (with links), findings skipped as existing tickets, findings over the cap, false positives, skipped or failed checks, and that the manual review was not run.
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
| `osv-scanner` says `partial` | Direct dependencies were checked, indirect ones may not be. Allow the host the message names (usually `api.deps.dev`) and scan again, or list it as not checked. |
| `semgrep` says `partial` | Read the files it names yourself for the step 3 and 4 questions, or list them as not checked. |
| `gitleaks:history` says `partial: shallow clone` | Interactive: offer `git fetch --unshallow`, then scan again. Unattended: say in the summary that older commits were not scanned. |
| `--base ...: no common commit with HEAD` | Check the name with `git branch -a`, use `origin/<branch>`, or fetch it. Don't guess another base. |
| `base comparison` is an error, or a check ends in `(base)` | The findings are valid, but the ones marked `unknown` can't be split into added and existing. Say so; never report them as added by the branch. If a `(base)` check is only `partial`, some findings marked `branch` may be older: check those against the base before you blame the branch. |
| A stopped run left a temporary worktree | `git worktree prune` once its temporary folder is gone. Never remove a worktree the scan did not create. |
| `review.json is not complete` | It lists each unanswered question or missing field. Answer from the code, or write `not checked: <why>`. Never write `ok` to get past the check. |
| `findings.json is damaged`, `cannot read ...`, or the JSON is invalid after triage edits | Re-read the file, fix the field or position the message names, and validate with `python3 -m json.tool <root>/.security-scan/findings.json`. |
| The `ticket-create-findings` skill isn't installed | Keep `findings.json` and `report.md` as they are. Interactive: tell the user that filing tickets needs that skill installed, and don't offer a schedule. Unattended: say in the summary that no tickets were filed because the skill is missing. Never file tickets by hand. |
| The schedule's `git pull --ff-only` fails | Scan the current checkout and say in the summary that it may be stale. |
| This agent has no scheduler | Give the user the scheduled prompt and suggest their agent's own scheduler, cron (macOS, Linux) or Task Scheduler (Windows). |

---

## Checklist

- [ ] Preflight shown; missing tools installed only with a yes, or reported as skipped.
- [ ] Every finding at or above `min_severity` has `triage` set; every `false_positive` has a reason.
- [ ] All five manual questions answered and added, or reported as not run (scheduled).
- [ ] The secret check on `.security-scan` is clean; no secret values in the summary or tickets.
- [ ] Summary names the commit, separates branch from existing findings (with `--base`), and lists what was not checked.
- [ ] No fix without being asked, and none without a test that failed first.
- [ ] Schedule offered only after the first approved ticket run.
