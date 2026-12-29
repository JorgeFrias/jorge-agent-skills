---
name: guardrail-enforce-rule
description: Turn one correction or repeated mistake into a check that fails (type, lint rule, test or regex rule in .agent-checks/) instead of another line in AGENTS.md. Use when the user corrects an approach and wants it to stick, says "never do this again" or "make this a rule", or when another guardrail skill hands over a pattern. For cleaning up a whole rule file, use guardrail-prune-markdown.
---

# Enforce a Rule

A correction written as prose is read sometimes. A check is applied every time, and its error message tells the next agent what to do instead. This skill moves one correction into the strongest layer that can hold it.

One run handles one rule. Replace `<skill-dir>` with the directory containing this `SKILL.md`, and run commands from the root of the target repository. On Windows, use `python` (or `py -3`) instead of `python3`.

**Three limits that hold in every step:**
- Ask before adding a dependency.
- Ask before turning on a broad rule: one that flags files the correction wasn't about.
- Never edit the feature the user is working on. The check goes on its own branch.

If another agent started you with a handoff packet, you are the sub-task: start at Step 3. If the user pasted the packet into a new conversation, first create a branch (or a worktree, if the working tree has changes), then start at Step 3 and ask the user directly.

## Step 1: Write the handoff packet

Fill this in from the conversation. It is all the sub-task gets, so it must stand alone, and it must stay short: no transcript, no feature context.

```
GOAL: a check that stops <anti-pattern> from coming back
START: <the commit to branch from: the default branch, or the fix branch if the bad code is being fixed there>
BAD: <path:line, and the snippet that was wrong>
GOOD: <the snippet that replaced it>
ROOT CAUSE: <why the bad version breaks, or which design rule it violates>
STACK: <enforcement the repo already has: see below>
APPROVED: <what the user already agreed to, or "nothing yet">
RETURN: the proposal of Step 4; after approval, the report of Step 8
```

For `STACK`, list which of these exist: `eslint.config.*` or `.eslintrc*`, `biome.json`, `tsconfig.json`, `pyproject.toml` or `ruff.toml`, `clippy.toml` or `[lints]` in `Cargo.toml`, `.golangci.*`, `.swiftlint.yml`, `.editorconfig`, `.dependency-cruiser.*`, `.agent-checks/rules.json`, and the CI file that runs them.

Check: could someone who never saw this conversation tell `BAD` from `GOOD`, and say why? If the root cause is a guess, ask the user before going on.

## Step 2: Hand it to a sub-task

Always hand it over, even when the rule looks small: the point is that the user's conversation and working tree stay on the feature.

Start one subagent with the packet and this skill's path, in its own worktree so its edits never touch the user's working tree (in Claude Code, the `Agent` tool with `isolation: "worktree"`). Tell it to create its branch from `START`, follow Steps 3 and 4, commit nothing, and return the proposal (trial edits in its worktree are fine). Then go back to the user's feature.

A subagent can't talk to the user. You carry the discussion: show its proposal, collect the answer, and send that back to the same subagent (or a new one with packet, proposal and answer) for Steps 5 to 8.

If you were given a packet to hand over, use it as it is and skip Step 1.

If the user would rather discuss it in a separate conversation, print the packet for them to paste there.

## Step 3: Choose the layer

Take the first layer that can hold the rule:

| Layer | Fits when | Example |
|---|---|---|
| 1. API or type design | The wrong call can be made impossible to write | A branded `UserId` type; a constructor that needs the client |
| 2. Compiler or bundler setting | A strictness flag already covers it | `noUncheckedIndexedAccess`, `[lints.rust]` |
| 3. Existing linter rule | The repo's linter, or a plugin it already has, ships the rule | Ruff `BLE001`, ESLint `no-restricted-imports` |
| 4. Custom rule in the existing linter | It needs syntax: scope, arguments, nesting | ESLint `no-restricted-syntax` with a selector |
| 5. Test | It is about behavior or structure across files | "Every route has an auth test" |
| 6. `.agent-checks/rules.json` | One line of text gives it away, and layers 1 to 5 don't fit | `setTimeout(` under `src/ui/` |
| 7. Prose | It needs judgment. Say why no check works | "Prefer boring names" |

A regex sees text, not code: it also matches comments and strings, and misses calls split over lines. If that matters for this rule, use layer 4.

Check: name the layer you chose, and for each stronger layer the reason it doesn't fit.

## Step 4: Count what it would flag, and propose

Try the check without committing it, and list the existing violations:
- **Linter rule:** run the linter with only that rule on.
- **Regex rule:** do Step 5's setup in the worktree, then `python3 .agent-checks/check_rules.py --rule <id> --format text`.

Return this proposal:

```
LAYER: <number and name>, because <reason>
RULE: <config, or pattern and globs>
MESSAGE: <the error text the next agent will read>
VIOLATIONS: <count> in <files>; <count> look like false positives
EXISTING CODE: fix all now | accept as baseline, fail on new ones
CI: <the step to add, or "already runs it">
NEEDS A YES: <new dependency, broad rule, or "nothing">
```

Suggest fixing all now when there are few and the fix is mechanical. Otherwise suggest a baseline.

**Stop here for the user's answer**, unless `APPROVED` already covers this rule and `NEEDS A YES` is "nothing".

## Step 5: Build it

**Linter, type or test:** make the smallest change to the config the repo already has.

**Existing violations, if the user chose "fix all now":** fix them on this branch, in a commit before the one that adds the check, and run the tests. Leave out files the user's current feature changes: list them in the report instead, or accept them as baseline if the user agreed.

**Existing violations, if the user chose a baseline:** use the tool's own, and check that a normal run reads it:

| Tool | Create it | Then |
|---|---|---|
| `.agent-checks/` | See below | Nothing: every run reads it |
| ESLint | `--suppress-rule <id>` | Commit `eslint-suppressions.json` |
| SwiftLint | `--write-baseline <file>` | Commit the file, and pass `--baseline <file>` in every later run, CI too |
| golangci-lint | `new-from-merge-base: <branch>` in its config | Nothing to commit, but CI must fetch the full history (`fetch-depth: 0` in `actions/checkout`) |
| No baseline (such as `tsc`) | | Turn the rule on for clean folders only, or fix all now. Don't add a suppression per line |

**Regex rule:** copy the checker into the repo (safe to re-run; it keeps existing rules):

```bash
python3 <skill-dir>/scripts/install_checks.py .
```

If the repo's linter or formatter also covers `.agent-checks/*.py`, exclude that folder in its config: the files are copies, so don't reformat them.

Then add the rule to `.agent-checks/rules.json`. [references/rules.starter.json](./references/rules.starter.json) has four examples to copy from; offer them, don't add them unasked.

```json
{
  "id": "no-raw-set-timeout-ui",
  "pattern": "\\bsetTimeout\\s*\\(",
  "globs": ["src/ui/**/*.{ts,tsx}"],
  "exclude": ["src/ui/scheduler.ts"],
  "severity": "medium",
  "message": "A timer in UI code hides an ordering problem. React to the state change or event you are waiting for.",
  "bad": ["setTimeout(() => setOpen(true), 0);"],
  "good": ["scheduler.after(100, open);"]
}
```

`bad` and `good` are required: every run checks the pattern against them first. Take them from the packet, one line each, because files are matched line by line.

**The message** is the part the next agent acts on. Say what the pattern hides and what to do instead. "Don't use X" alone invites a workaround.

If the user chose a baseline: `python3 .agent-checks/check_rules.py --rule <id> --write-baseline`. Always pass `--rule`: without it, the command also accepts new violations of every other rule.

## Step 6: Prove it

1. Put `BAD` into a real file the check covers, and run the check exactly as CI will: it must **fail** (exit code other than 0) with your message. For a regex rule that is `python3 .agent-checks/check_rules.py --format text --fail-on-findings`; without the flag it exits 0.
2. Replace it with `GOOD` and run again: it must **pass**.
3. Undo the edit. Run the repository's whole lint and test command: it must pass.

Don't skip this for a rule that came with a linter. A rule that is configured but not active is the most common failure.

## Step 7: Make CI run it, and commit

Check that the CI file runs the command you just proved. A linter rule usually needs nothing. For `.agent-checks/`, add the step from [references/ci.md](./references/ci.md); approving the proposal's `CI` line approves this edit. If the user didn't approve it, report that the check does not run in CI yet.

Commit everything on the check's branch: the rule, the baseline, the checker files and the CI step. Then `git status --short` must be empty. Work left uncommitted in a worktree is lost with it.

## Step 8: Report

1. **Outcome:** the rule, its layer, and the proof ("fails on `BAD`, passes on `GOOD`").
2. **Scope:** violations fixed, accepted as baseline, or left; what CI runs; any check that didn't run.
3. **Next step:** the branch to review. Push or open a pull request only if the user agreed to it.
4. **Limits:** what the check can't see.

If the rule replaces a line in `AGENTS.md` or a similar file, leave that line in place until the check has passed in CI, and say that it can go then.

## Baseline

`.agent-checks/baseline.json` is committed. It records existing violations by file, rule and text, not by line number, so unrelated edits don't disturb it. Editing a flagged line, or renaming its file, makes it count as new.

| Command | Does |
|---|---|
| `--rule <id> --write-baseline` | Accepts everything that rule flags now (`pending`: debt to pay off). Without `--rule`, every rule |
| `--prune-baseline` | Removes what has been fixed. Never adds. Run it after every fix |
| `--accept <fingerprint> --reason "<why>"` | Keeps an item on purpose (`won_t_fix`), with every identical line in the same file. Repeat the flag for more items |

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Use `python` or `py -3`. If neither works, ask the user to install Python 3.10 or later. Never guess the output. |
| `rules.json has N problem(s)` | Each line names the rule and what is wrong. `pattern does not catch its bad example` means the regex is wrong: fix the pattern, never the example. |
| `skipped: <rule> (its globs match no files)` | The rule checks nothing. Correct the globs; `**/` means any depth. |
| `warning: <folder> is not the repository root` | Run the command again from the repository root. From a subfolder, accepted items show up as new. |
| `not a valid baseline` | Fix the JSON by hand if you can: it may hold `--accept` reasons that aren't committed. Otherwise copy the broken file aside, then restore the committed one with `git checkout -- .agent-checks/baseline.json`. If it was never committed, ask the user before recreating it. Don't regenerate it to get past the error: that would accept new violations. |
| The check passes on `BAD` | The rule is not active, or its globs exclude the file. Fix it before going on. Never report an unproven check as done. |
| golangci-lint: `Can't process results by diff processor` | The checkout has no common commit with the base branch, so accepted violations fail too. Fetch the full history (`fetch-depth: 0`). |
| The check flags correct code | Narrow the pattern or globs, or move up to layer 4. Don't accept false positives into the baseline. |
| A finished sub-task's worktree is still there | Run `git -C <path> status --short` first: anything listed is not on the branch yet, so have it committed. Then `git worktree remove <path>`, or give the user that command. Never use `--force`. Never add the folder to a commit. |
| No subagent tool, or worktrees don't work here | Do Steps 3 to 8 yourself on a new branch, after the current feature is committed or stashed by the user. |
| The user doesn't answer the proposal | Change nothing. Leave the proposal in your report. |

Never loosen an existing rule, delete a test, or add a suppression to make the new check pass.
