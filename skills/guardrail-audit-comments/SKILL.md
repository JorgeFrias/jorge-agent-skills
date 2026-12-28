---
name: guardrail-audit-comments
description: Find comments that hide a problem (lint and type suppressions, HACK or "for now" excuses, long justifications), fix the causes in sub-tasks, remove the comments, and add checks so the same patterns can't return. Scans a whole repo or only a branch's changes. Python, JS/TS, Go, Rust, Java, C#, Swift.
---

# Audit Comments

Agents copy what they find. A comment that excuses a workaround teaches the next agent that the workaround is fine. This skill finds those comments, fixes what they excuse, and makes the pattern fail a check.

It doesn't remove useful comments: one that explains a surprising external API or an ordering that must hold is worth keeping.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and run commands from the root of the target repository. On Windows, use `python` (or `py -3`) instead of `python3`.

## Step 1: Scan

Choose the scope from the request. "This branch" or "my PR" means the first command; with no hint, use it too if the branch has changes.

```bash
python3 <skill-dir>/scripts/scan_comments.py --save --base origin/main   # lines this branch changed (use the repo's base branch)
python3 <skill-dir>/scripts/scan_comments.py --save --git-diff           # lines not committed yet
python3 <skill-dir>/scripts/scan_comments.py --save                      # the whole repo
```

It prints a summary and writes the full list to `.guardrails/scan_comments.json`, which ignores itself in git.

| Category | Finds | Severity |
|---|---|---|
| `suppression` | `eslint-disable`, `@ts-ignore`, `# type: ignore`, `# noqa`, `#[allow(`, `@SuppressWarnings`, `//nolint` and similar | medium |
| `justification` | HACK, FIXME, workaround, "for now", "unfortunately", "because of a bug" and similar | medium |
| `long-comment` | 4 or more comment lines in a row (`--max-block`), without API docs and license headers | low |

Check: the summary's `skipped` count. Files with a syntax error are only partly read; name them in the report.

**A whole-repo scan can list hundreds of items.** Don't read them all. Take suppressions and justifications first, narrow to a folder with `--glob "src/ui/**"`, and agree with the user on a first batch.

## Step 2: Group by root cause

Read the code around each item, not only the comment. Then:

1. Group items with the same cause, across files: twelve `setTimeout` hacks waiting for the same layout event are one group.
2. Raise the severity to `high` when the hidden problem can cause a bug or a security hole.
3. For each group, choose an outcome:

| Outcome | When |
|---|---|
| **Fix** the cause and remove the comment | The default |
| **Check**: replace the comment with a type, lint rule or test | The comment tells people what not to do |
| **Keep** | Rare: an external API's quirk, a concurrency invariant, or a suppression of a proven tool bug with a link to it |

## Step 3: Get the groups approved

Show this, most severe first, and wait:

| Group | Severity | Items | Root cause | Outcome | Files touched |
|---|---|---|---|---|---|

Say how many sub-tasks that makes, and ask which to run, and whether they may push branches and open pull requests. Skip the question only if the user already said to fix everything found in this scope.

## Step 4: Send out the sub-tasks

Always use sub-tasks, even for a small group: they keep each diff to one cause, and the reasoning out of this conversation.

Start one subagent per approved group, each in its own worktree and branch, starting from the branch you scanned (in Claude Code, the `Agent` tool with `isolation: "worktree"`). Each gets only this:

```
GOAL: remove the cause of <group>, then the comments
ITEMS: <id, path:line and excerpt of each>
ROOT CAUSE: <what you found, and how sure you are>
OUTCOME: fix | check | keep. If the code says otherwise, stop and report why.
VERIFY: <the repo's lint, type-check and test commands>
APPROVED: <what the user agreed to, including push and pull request: yes or no>
LIMITS: only these items. If the fix changes a public signature or return value, stop with needs-owner. No new suppression, no reworded excuse. Don't edit .agent-checks/baseline.json.
RETURN: STATUS done | blocked | needs-owner; branch; root cause as fixed; before and after snippet; commands run and their result
```

Groups that touch the same files run one after another. The rest can run in parallel.

Check, for each branch:
- Its diff has no change outside the group.
- The scanner no longer lists the group's items, and lists nothing new.
- Lint, types and tests pass. If the code had no test, the sub-task added one before changing it.

Unless the output is only a few lines, hand the lint, type and test runs to one subagent on the smallest model available (in Claude Code, the `Agent` tool with `model: "haiku"`). Give it the branches' worktree paths and the `VERIFY` commands, and tell it to change nothing and return, per branch, pass or fail with only the failing lines. Use its report as is. Judge the diffs yourself.

Removing a comment and leaving the workaround is not a fix. Send it back.

## Step 5: Stop the pattern from coming back

Read the diffs of the finished fixes and ask of each: **could an agent write this bad pattern again?** Look for the ones that appeared more than once, or that a line of code gives away.

For each yes, prepare one `guardrail-enforce-rule` packet from what the sub-task returned:

```
GOAL: a check that stops <pattern> from coming back
BAD: <path:line and the snippet before the fix>
GOOD: <the snippet after the fix>
ROOT CAUSE: <as fixed>
STACK: <the linters, type checker, tests and CI file the repo has>
APPROVED: <what the user agreed to, or "nothing yet">
RETURN: the proposal; after approval, the report
```

Show the user the list in one message, then run `guardrail-enforce-rule` from its Step 2 for the ones they pick, one at a time. If that skill isn't installed, propose the rule for the repo's own linter instead.

For the suppressions themselves, the linter often has the check already: ESLint `--report-unused-disable-directives`, Ruff `RUF100`, mypy `warn_unused_ignores`, Clippy `allow_attributes_without_reason`.

## Step 6: Record what stays

Do this once the fixes are merged, on a new branch from the updated base branch. Until then, list the items to keep and their reasons in the report as "to record after the merge".

```bash
python3 <skill-dir>/scripts/scan_comments.py --accept <fingerprint> --reason "<why it stays>"   # each Keep
python3 <skill-dir>/scripts/scan_comments.py --prune-baseline                                  # after fixes
```

This updates `.agent-checks/baseline.json`, which is meant to be committed, so the next scan lists only new items. To accept all the remaining debt and only look at new comments from now on, use `--write-baseline`, if the user agrees.

## Step 7: Report

1. **Outcome:** items fixed, kept and left ("14 of 17 comments removed, 2 kept, 1 blocked; 2 new checks").
2. **Scope:** what was scanned, files skipped, and any check that didn't run.
3. **Open items**, most severe first: severity, `path:line`, why it matters, the fix.
4. **Next step:** branches or pull requests to review, checks waiting for a yes. To file open items as tickets, `--format findings` prints the shape `ticket-create-findings` reads.
5. **Limits:** languages not read, causes you weren't sure of.

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Use `python` or `py -3`. If neither works, ask the user to install Python 3.10 or later. Never guess the output. |
| `no common commit with '<ref>'` | Fetch it (`git fetch origin <branch>`). In a shallow clone, run `git fetch --unshallow` first. |
| `only read up to a syntax error` | The file doesn't parse with this Python. Run the scanner with the project's Python, or read that file yourself. |
| `baseline changes need a full scan` | Drop `--git-diff`, `--base` and `--glob`. A partial scan would forget the files it didn't read. |
| `warning: <folder> is not the repository root` | Run the command again from the repository root. From a subfolder, accepted items show up as new. |
| `not a valid baseline` | Fix the JSON by hand if you can: it may hold `--accept` reasons that aren't committed. Otherwise copy the broken file aside, then restore the committed one with `git checkout -- .agent-checks/baseline.json`. If it was never committed, ask the user before recreating it. |
| Removing a suppression brings back an error nobody can fix | It is a Keep: use the narrowest suppression (one rule, one line), link the upstream issue, and `--accept` it with the reason. |
| Tests fail after a fix | The workaround was holding something up, so the root cause was wrong. Go back to it. Never restore the comment and call it done, and never change the test to fit. |
| A sub-task reports `needs-owner` | Ask the user its question, then continue that sub-task. Let the others run on. |
| A finished sub-task's worktree is still there | Its branch is safe. Remove the folder with `git worktree remove <path>`, or give the user that command. Never add the folder to a commit. |
| The small-model subagent is missing or fails, or its report names no commands | Run the lint, type and test commands yourself. |
| No subagent tool, or worktrees don't work here | Do the groups yourself, one branch at a time, with the same packet as your brief. |
