---
name: guardrail-prune-markdown
description: Shrink AGENTS.md, CLAUDE.md, .cursor/rules and similar agent rule files. A script lists rules a check could enforce, missing paths, repeated rules and bloat; you triage them, the user approves, and each item goes to its own sub-task that fixes the cause before the line is deleted. Use for "clean up my AGENTS.md" or "audit our rule files". For one new correction, use guardrail-enforce-rule.
---

# Prune Markdown Rules

Every line in an agent rule file is read in every session, and only sometimes followed. This skill replaces lines with checks, fixes the code they apologize for, and deletes what is out of date. What needs judgment stays.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and run commands from the root of the target repository. On Windows, use `python` (or `py -3`) instead of `python3`.

**Two limits that hold in every step:**
- Start no sub-task and edit nothing before the user approves the triage table.
- Never delete a Markdown line until the check or fix that replaces it has passed CI.

## Step 1: Scan

```bash
python3 <skill-dir>/scripts/scan_markdown.py --save
```

It prints a summary and writes the full list to `.guardrails/scan_markdown.json`, which ignores itself in git. By default it reads `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` in any folder, `.cursor/rules/`, `.cursorrules`, `.claude/rules/` and GitHub Copilot instructions. Add `--glob "<pattern>"` to read other files instead.

| Category | Means |
|---|---|
| `enforceable-candidate` | Says never, always, must or similar. The script can't tell if a check is possible: you decide |
| `stale-reference` | Names a path that doesn't exist |
| `duplicate` | Shares most of its words with another rule. It may repeat it, or contradict it |
| `bloat` | The file is over the line budget (150; change with `--max-lines`) |

Check: the summary's file count matches the rule files you expect.

## Step 2: Triage

Read each item in its file, with the lines around it. Also read the rules the script didn't list: it only finds rules by keyword. Put every item in one bucket:

| Bucket | Test | What happens |
|---|---|---|
| **Enforceable** | You can write a line that breaks the rule and one that follows it | `guardrail-enforce-rule` builds the check, then the line goes |
| **Codebase drift** | The rule only exists because old code still does it the old way (search for the old pattern) | Fix the old code, add a check if it could return, then the line goes |
| **Stale or redundant** | The path or API is gone, or a tool already enforces it | The line goes. For "already enforced", prove it: break the rule and watch the tool fail |
| **Judgment** | Two good engineers could disagree on a case | Keep it. Shorten it if you can |

When two rules contradict each other, don't choose. Ask the user which one is right.

## Step 3: Get the table approved

Show this, most severe first, and wait. Start from the scanner's severity; raise it to `high` when breaking the rule can cause a bug or a security hole:

| ID | Severity | Line | Rule (short) | Bucket | Proposed action | Cluster |
|---|---|---|---|---|---|---|

Group items with the same cause into one cluster; each cluster becomes one sub-task and one pull request. Say how many sub-tasks that makes, and ask which to run, whether to fix existing violations or accept them as a baseline, and whether they may push branches and open pull requests.

## Step 4: Send out the sub-tasks

Always use sub-tasks for enforceable and drift clusters, even small ones: they keep each diff to one cause. Stale lines need none (Step 5).

Start one subagent per approved cluster, each in its own worktree and branch (in Claude Code, the `Agent` tool with `isolation: "worktree"`). Each gets only this:

```
GOAL: <what makes the line unnecessary>
START: <the commit that was scanned. Create your branch from it: `git switch -c <name> <commit>`>
ITEMS: <id, path:line and full text of each rule in the cluster>
BUCKET: enforceable | drift
BAD / GOOD: <a snippet that breaks the rule, one that follows it>
ROOT CAUSE: <why the rule exists>
STACK: <the linters, type checker, tests and CI file the repo has>
APPROVED: <what the user agreed to, including push and pull request: yes or no>
LIMITS: only this cluster. If the fix changes a public signature or return value, stop with needs-owner. In .agent-checks/baseline.json, only add this rule's existing violations, and only if APPROVED says baseline. Don't delete the Markdown line yet.
RETURN: STATUS done | proposal | blocked | needs-owner; branch; commands run and their result; what is left
```

For **enforceable** items, tell the subagent to follow the `guardrail-enforce-rule` skill from its Step 3, with this as the packet. If that skill isn't installed, it should add the check to the repo's own linter or tests, and prove that it fails on `BAD` and passes on `GOOD`.

`STATUS: proposal` means that skill needs an answer (a new dependency, a broad rule, or a choice the table didn't cover). Show it to the user, and send the answer back to the same sub-task.

Sub-tasks that touch the same config file (a linter config, `.agent-checks/rules.json`) run one after another. The rest can run in parallel.

Check: each report shows the command that failed on `BAD` and passed on `GOOD`. Without that, it isn't done.

## Step 5: Delete the lines

For each finished cluster:

1. **CI is green on its branch:** delete the line as the last commit of that branch. If only part of a rule is enforced, keep the rest.
2. **The branch isn't pushed, or CI hasn't run:** leave the line, and list it as "ready to delete once CI passes".
3. **Stale or redundant lines** have nothing to wait for. Delete them together in one branch.

Check each branch by running Step 1's command in its worktree: the lines you deleted there must be gone, with no new `stale-reference`. The user's own checkout still shows them until the branches are merged.

To stop the scan from listing rules you keep, record them with the reason: `--accept <fingerprint> --reason "<why it needs judgment>"`, plus the same `--glob` if you used one. They go to `.agent-checks/baseline.json`. Commit it on the branch that deletes the stale lines, or on a new one.

## Step 6: Report

1. **Outcome:** lines before and after, and how many rules are now checks ("212 to 140 lines; 6 rules became checks").
2. **Scope:** files read, items per bucket, and every check that was skipped or didn't run.
3. **Per cluster:** what replaced the line, the branch or pull request, and the CI state. Problems still open, most severe first: severity, `path:line`, why it matters, the fix.
4. **Next step:** pull requests to review, lines waiting for CI, contradictions to settle.
5. **Limits:** what wasn't verified.

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Use `python` or `py -3`. If neither works, ask the user to install Python 3.10 or later. Never guess the output. |
| `no agent rule files found` | Check that you are in the repository root. Rule files ignored by git aren't read. Pass others with `--glob`. |
| A `stale-reference` is an example, or a file created at build time | A false positive. Keep the line and record it with `--accept`. |
| A `duplicate` pair says different things | Neither is a duplicate. Put both in Judgment, or in their own buckets. |
| `warning: <folder> is not the repository root` | Run the command again from the repository root. From a subfolder, accepted items show up as new. |
| `not a valid baseline` | Fix the JSON by hand if you can: it may hold `--accept` reasons that aren't committed. Otherwise copy the broken file aside, then restore the committed one with `git checkout -- .agent-checks/baseline.json`. If it was never committed, ask the user before recreating it. |
| A sub-task reports `needs-owner` | Ask the user its question, then continue that sub-task. Let the others run on. |
| A sub-task's check can't be made to fail on `BAD` | The rule isn't enforced. Keep the Markdown line and move the item to Judgment, or try another layer. |
| A finished sub-task's worktree is still there | Run `git -C <path> status --short` first: anything listed is not on the branch yet, so have it committed. Then `git worktree remove <path>`, or give the user that command. Never use `--force`. Never add the folder to a commit. |
| An item isn't in the sub-task's worktree | It started from another commit, often the default branch. Run `git switch -c <name> <START commit>` in the worktree. |
| No subagent tool, or worktrees don't work here | Do the clusters yourself, one branch at a time, with the same packet as your brief. |
| The user approves only some rows | Run only those. Leave the other lines as they are. |
