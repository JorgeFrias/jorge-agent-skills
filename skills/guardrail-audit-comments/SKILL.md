---
name: guardrail-audit-comments
description: Find comments that excuse bad practices. A script finds suppressions and HACK-style excuses, a model judges the rest with their code. Then fix the causes in sub-tasks, remove the comments, and add checks so the same patterns can't return. Use for "audit our comments" or "find hacks", on a repo or a branch. Python, JS/TS, Go, Rust, Java, C#, Swift.
---

# Audit Comments

Agents copy what they find. A comment that excuses a workaround teaches the next agent that the workaround is fine. This skill finds those comments, fixes what they excuse, and makes the pattern fail a check.

It doesn't remove useful comments: one that explains a surprising external API or an ordering that must hold is worth keeping.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and run commands from the root of the target repository. On Windows, use `python` (or `py -3`) instead of `python3`.

## Step 1: Scan

Choose the scope from the request. "This branch" or "my PR" means the first command; with no hint, use it too if the branch has changes.

```bash
python3 <skill-dir>/scripts/scan_comments.py --review --base origin/main   # lines this branch changed (use the repo's base branch)
python3 <skill-dir>/scripts/scan_comments.py --review --git-diff           # lines not committed yet
python3 <skill-dir>/scripts/scan_comments.py --review                      # the whole repo
```

It prints a summary and writes to `.guardrails/`, which ignores itself in git: the full list in `scan_comments.json`, and every comment that needs judgment, with the code around it, in `review/batch-NNN.md`.

| Category | Finds | Severity |
|---|---|---|
| `suppression` | `eslint-disable`, `@ts-ignore`, `# type: ignore`, `# noqa`, `#[allow(`, `@SuppressWarnings`, `//nolint` and similar | medium |
| `justification` | HACK, FIXME, workaround, "for now", "unfortunately", "because of a bug" and similar | medium |
| `unjudged-comment` | Every other comment. No keyword gives it away, so Step 2 judges it | set in Step 3 |
| `pragma-without-reason` | `keep-comment` without a reason of three words or more on the same line | medium |
| `new-pragma` | `keep-comment: <reason>` on a line the branch changed. Show each one to the user | low |
| `long-comment` | 4 or more comment lines in a row (`--max-block`). Also judged in Step 2 | low |

API docs (`/** */`, `///`, and Go comments that start with the name they document) and license headers are only searched for the keywords. Python docstrings are not read.

Check: the summary's `skipped` count. It includes the comments that existing `keep-comment` pragmas leave out; give their number in the report. Files with a syntax error or an unclosed template are only partly read; name them in the report.

**A whole repo can hold thousands of comments.** Over 10 batches, tell the user the number and agree on a first part: a folder (`--glob "src/ui/**"`), or only suppressions and justifications (`--save` instead of `--review`, then skip Step 2).

## Step 2: Judge the comments no keyword catches

Many excuses use no telltale word: "callers already check this", "keep in sync with the server". Each one has to be read together with its code.

1. Start one subagent per batch file, on a small model (in Claude Code, the `Agent` tool with `model: "haiku"`), several at a time. Give it the paths of the batch file and of [references/comment-rubric.md](./references/comment-rubric.md), and tell it to read both in full, change nothing, and return only the rubric's answer lines.
2. Check that each reply's `judged` count equals the number of comments in its batch (`grep -c "^=== "`). If not, send the batch out again.
3. **Confirm every `bad` and `unsure` yourself.** Open the file and read the whole function. The small model only screens, and it flags good comments too. Drop what doesn't hold up.

Confirmed ones join the suppressions and justifications in Step 3, with their rubric code. The rest are good comments: leave them alone, and don't list them.

**Redundant comments** only repeat the code (`// increment the counter`). The reviewers report them only when the scan covered a branch or uncommitted work, so they are removed from lines the branch changed and never from old code. Read each one, drop any that adds something, and put the rest in one group of severity `low`.

## Step 3: Group by root cause

Read the code around each item, not only the comment. Then:

1. Group items with the same cause, across files: twelve `setTimeout` hacks waiting for the same layout event are one group.
2. Give each confirmed comment from Step 2 a severity: `medium` by default, `low` for `dead-code` and `convoluted`. Raise any item to `high` when the hidden problem can cause a bug or a security hole.
3. For each group, choose an outcome:

| Outcome | When |
|---|---|
| **Fix** the cause and remove the comment | The default |
| **Correct** the wrong side | The comment and the code disagree (`untrue`). Find out which is right first |
| **Delete** only the comment | It is commented-out code, or redundant on a line the branch changed |
| **Check**: replace the comment with a type, lint rule or test | The comment tells people what not to do |
| **Keep** | Rare: an external API's quirk, a concurrency invariant, or a suppression of a proven tool bug with a link to it |

**A comment that excuses a problem is only removed in the commit that fixes the problem.** If the fix is not approved or doesn't work out, the comment stays: it is the only warning a reader has.

## Step 4: Get the groups approved

Show this, most severe first, and wait:

| Group | Severity | Items | Root cause | Outcome | Files touched |
|---|---|---|---|---|---|

Say how many sub-tasks that makes, and ask which to run, and whether they may push branches and open pull requests. Skip the question only if the user already said to fix everything found in this scope.

## Step 5: Send out the sub-tasks

Always use sub-tasks, even for a small group: they keep each diff to one cause, and the reasoning out of this conversation.

**First make sure the scanned code is committed.** A worktree only holds commits, so items from `--git-diff`, and uncommitted ones from `--base`, don't exist there. Ask the user to commit them, or fix those groups yourself in the working tree without a sub-task.

**Keep** groups need no sub-task: go to Step 7.

Start one subagent per remaining group, each in its own worktree and branch (in Claude Code, the `Agent` tool with `isolation: "worktree"`). Each gets only this:

```
GOAL: remove the cause of <group>, then the comments
START: <the commit that was scanned. Create your branch from it: `git switch -c <name> <commit>`>
ITEMS: <id, path:line and excerpt of each>
ROOT CAUSE: <what you found, and how sure you are>
OUTCOME: fix | correct | delete | check. If the code says otherwise, stop and report why.
VERIFY: <the repo's lint, type-check and test commands>
APPROVED: <what the user agreed to, including push and pull request: yes or no>
LIMITS: only these items. If the fix changes a public signature or return value, stop with needs-owner. No new suppression, no reworded excuse, no `keep-comment`: propose one in your report instead. Don't edit .agent-checks/baseline.json.
RETURN: STATUS done | blocked | needs-owner; branch; root cause as fixed; before and after snippet; commands run and their result
```

Run the redundant group last, on a new branch from the last fix, so it doesn't conflict with it. Its diff may only delete comments.

Groups that touch the same files run one after another. The rest can run in parallel.

Check, for each branch:
- Its diff has no change outside the group.
- The scanner no longer lists the group's items, and the diff adds no comment that the rubric calls bad.
- Lint, types and tests pass. If the code had no test, the sub-task added one before changing it.

Unless the output is only a few lines, hand the lint, type and test runs to one subagent on the smallest model available (in Claude Code, the `Agent` tool with `model: "haiku"`). Give it the branches' worktree paths and the `VERIFY` commands, and tell it to change nothing and return, per branch, pass or fail with only the failing lines. Use its report as is. Judge the diffs yourself.

Removing a comment and leaving the workaround is not a fix. Send it back.

## Step 6: Stop the pattern from coming back

Read the diffs of the finished fixes and ask of each: **could an agent write this bad pattern again?** Look for the ones that appeared more than once, or that a line of code gives away.

For each yes, prepare one `guardrail-enforce-rule` packet from what the sub-task returned:

```
GOAL: a check that stops <pattern> from coming back
START: <the last commit of the fix branch, so the check doesn't flag code that is already fixed there>
BAD: <path:line and the snippet before the fix>
GOOD: <the snippet after the fix>
ROOT CAUSE: <as fixed>
STACK: <the linters, type checker, tests and CI file the repo has>
APPROVED: <what the user agreed to, or "nothing yet">
RETURN: the proposal; after approval, the report
```

Show the user the list in one message, then run `guardrail-enforce-rule` from its Step 2 for the ones they pick, one at a time. If that skill isn't installed, propose the rule for the repo's own linter instead.

For the suppressions themselves, the linter often has the check already: ESLint `--report-unused-disable-directives`, Ruff `RUF100`, mypy `warn_unused_ignores`, Clippy `allow_attributes_without_reason`.

## Step 7: Record what stays

**One comment to keep: a pragma in the code.** Add `keep-comment: <reason>` to the comment, in the language's own comment syntax. It leaves out that comment, the comment lines directly below it, and any suppression on those lines. Comment lines above it are still audited:

```
// keep-comment: Safari fires resize twice, https://example.com/bug/123
value = load()  # type: ignore[no-any-return]  # keep-comment: the vendor's stub is wrong, see issue 42
```

- Add one only after the user approved that comment and its reason. An unapproved pragma is a suppression like any other.
- The reason says why the code can't be fixed. "Needed" or "false positive" is not a reason.
- Good comments need none. It is for a comment the audit questions again and again.

**Old debt in bulk: the baseline.** It accepts every suppression and keyword excuse in the whole repo, also outside the folder you audited. It leaves out long comments and pragmas without a reason, because someone has to read those. Run the scan without `--review`, show the user the counts, and if they agree to accept them, do this once the fixes are merged, on a new branch from the updated base branch:

```bash
python3 <skill-dir>/scripts/scan_comments.py --write-baseline   # accept the suppressions and keyword excuses
python3 <skill-dir>/scripts/scan_comments.py --prune-baseline   # later, after fixes: drop what is gone
```

This updates `.agent-checks/baseline.json`, which is meant to be committed. Where a pragma can't go in the code, `--accept <fingerprint> --reason "<why>"` records an item there, with every identical line in the same file (with `--review` if Step 2 found it).

## Step 8: Report

1. **Outcome:** comments judged, and items fixed, kept and left ("212 comments judged, 17 excused a problem: 14 fixed, 2 kept, 1 blocked; 2 new checks").
2. **Scope:** what was scanned, files skipped, and any check that didn't run.
3. **Open items**, most severe first: severity, `path:line`, why it matters, the fix.
4. **Next step:** branches or pull requests to review, checks waiting for a yes. To file open items as tickets, write only the ones you confirmed to `.guardrails/findings.json` as `{"findings": [...]}`, and run `ticket-create-findings` on it. Take `fingerprint` and `rule_id` (the `rule`) from `scan_comments.json`, `location` as `path:line`, `tool` as `scan_comments.py`, and use your own `severity`, `title`, `description` and `fix`.
5. **Limits:** languages not read, comments not judged, causes you weren't sure of.

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Use `python` or `py -3`. If neither works, ask the user to install Python 3.10 or later. Never guess the output. |
| `no common commit with '<ref>'` | Fetch it (`git fetch origin <branch>`). In a shallow clone, run `git fetch --unshallow` first. |
| `only read up to a syntax error` | The file doesn't parse with this Python. Run the scanner with the project's Python, or read that file yourself. |
| `comparing with git needs a git repository with at least one commit` | Scan everything: drop `--git-diff` and `--base`. |
| `only partly read: a template literal never closes` | A JavaScript construct confused the scanner. Read that file yourself. |
| `--write-baseline and --prune-baseline need a full scan` | Drop `--git-diff`, `--base` and `--glob`. A partial scan would forget the files it didn't read. |
| `warning: <folder> is not the repository root` | Run the command again from the repository root. From a subfolder, accepted items show up as new. |
| `not a valid baseline` | Fix the JSON by hand if you can: it may hold `--accept` reasons that aren't committed. Otherwise copy the broken file aside, then restore the committed one with `git checkout -- .agent-checks/baseline.json`. If it was never committed, ask the user before recreating it. |
| Removing a suppression brings back an error nobody can fix | It is a Keep: use the narrowest suppression (one rule, one line), link the upstream issue, and propose a `keep-comment` with the reason. |
| Tests fail after a fix | The workaround was holding something up, so the root cause was wrong. Go back to it. Never restore the comment and call it done, and never change the test to fit. |
| A sub-task added a `keep-comment` on its own | Send it back: fix the code, or propose the pragma in the report. |
| A sub-task reports `needs-owner` | Ask the user its question, then continue that sub-task. Let the others run on. |
| A finished sub-task's worktree is still there | Run `git -C <path> status --short` first: anything listed is not on the branch yet, so have it committed. Then `git worktree remove <path>`, or give the user that command. Never use `--force`. Never add the folder to a commit. |
| The small-model subagent is missing or fails, or its report names no commands | Run the lint, type and test commands yourself. For Step 2, judge the batches yourself, one at a time. |
| A reviewer reports hundreds of `redundant` comments in old code | The scan had no `--base` or `--git-diff`. Ignore them, and don't delete any. |
| A reviewer's `judged` count is wrong twice | Judge that batch yourself. |
| `--write-baseline with --review would accept every comment unread` | Drop `--review`. To keep one judged comment, use `keep-comment` (Step 7). |
| An item isn't in the sub-task's worktree | It started from another commit, often the default branch. Run `git switch -c <name> <START commit>` in the worktree. |
| No subagent tool, or worktrees don't work here | Do the groups yourself, one branch at a time, with the same packet as your brief. |
