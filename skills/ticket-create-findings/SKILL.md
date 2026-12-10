---
name: ticket-create-findings
description: File tickets for triaged findings (code-analysis-security's findings.json, or any file with the same shape) on the platform set in the repo's .vuln-tickets.yml (Jira, Trello or GitHub Issues). Skips findings that already have a ticket in any state by searching for each fingerprint, asks for approval on a project's first run, and caps unattended scheduled runs.
---

# Create Tickets from Findings

Turns findings into actionable tickets, never twice for the same finding. **The platform is the source of truth:** a finding is skipped if a ticket carrying its fingerprint exists in any state. Closing a ticket as Won't Fix therefore silences that finding for good, with no extra ignore list.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and `<root>` with the scanned repository.

## Modes

| Mode | When | Behavior |
|---|---|---|
| **Interactive** (default) | A person is in the session. | Show the tickets that would be filed and file only what they approve. On a project's first run, after approval, write `<root>/.security-scan/approved`. |
| **Unattended** | A scheduled task said so. | Never ask anything. Refuse to file if `<root>/.security-scan/approved` is missing (the first run must be interactive); report what would have been filed instead. File at most `max_new_tickets` (default 10), most severe first, and report the rest. |

## Step 1: Load the config

Read `<root>/.vuln-tickets.yml`.
- **Missing, interactive:** copy [references/vuln-tickets.yml.template](./references/vuln-tickets.yml.template) to `<root>/.vuln-tickets.yml`, ask the user for the platform and target, fill it in, and suggest committing it.
- **Missing, unattended:** stop and report that the project has no config.
- **Invalid:** `platform` not in `jira | trello | github`, or its section missing: stop and say which key is wrong.

Then read the platform adapter: [jira](./references/platforms/jira.md), [trello](./references/platforms/trello.md) or [github](./references/platforms/github.md). On the first interactive run, do the adapter's setup check.

## Step 2: Render the candidate tickets

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
python3 <skill-dir>/scripts/render_tickets.py <root>/.security-scan/findings.json --min-severity <min_severity>
```

It prints payloads (`fingerprint`, `severity`, `triage`, `title`, `body`), most severe first, with false positives and lower severities removed. Findings still in `triage: pending` mean triage was skipped: finish triage first (code-analysis-security step 3), or in unattended mode, file them but say in the summary that they were not triaged.

## Step 3: Drop findings that already have a ticket

Search the platform for each candidate's fingerprint as the adapter describes. Remove every candidate that has a match in any state. If the search itself fails, file nothing: an unreliable search would create duplicates. Report the error.

## Step 4: File

- **Interactive:** show a table (severity, title, location) of the new tickets and ask which to file: all, a subset, or none. File only those.
- **Unattended:** file the first `max_new_tickets` of them.

Create each ticket exactly as the adapter describes: `title`, `body` unchanged, plus the fingerprint (label or body) and the priority from `priority_map[severity]`. Never put a secret value in a ticket; bodies are already redacted, so don't add raw code from the repo to them.

If a create fails, keep going with the rest and list the failures.

## Step 5: Summary

Report:
- tickets created, with links;
- skipped because a ticket already exists (count, plus the existing keys if they were returned);
- held back by the cap (titles);
- not filed because the user declined them, or because the run was unattended without `approved`;
- failures.

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Run the same command with `python` or `py -3`. If neither works, ask the user to install Python 3. Never guess what the script would have output. |
| `findings.json` is missing | Run code-analysis-security first, or ask the user for the path to their findings file. |
| `render_tickets.py` says `findings.json does not match the contract`, or the JSON doesn't parse | It lists each finding's missing field or bad severity. Fix the skill that wrote the file (contract below), not the payloads, and re-run. |
| Connector not connected, or `gh` not signed in | Interactive: tell the user which one to connect (`gh auth login`, or the Atlassian or Trello connector) and stop. Unattended: stop and report it. |
| The fingerprint search fails or times out | File nothing and report the error. A failed search would create duplicates. |
| One create fails (bad field, missing permission, wrong priority name) | Keep filing the rest, list the failure with the platform's message, and check `priority_map` and the target in `.vuln-tickets.yml`. |
| Unattended and `.security-scan/approved` is missing | File nothing. Report what would have been filed and that the first run must be interactive. |

---

## findings.json contract

Other skills can feed this one by writing `{ "findings": [ ... ] }`, where each finding has at least `fingerprint` (unique, stable, one word), `severity` (`critical|high|medium|low`), `title`, `location`, `description`, `fix`, `tool`, `rule_id`, and optionally `triage`, `snippet`, `references`, `other_locations`, `severity_reason`.
