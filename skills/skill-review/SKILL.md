---
name: skill-review
description: Review Agent Skills (SKILL.md folders) in any repository against a shared rulebook (shape, steps, error recovery, scripts and tests, portability, cheaper subagents, report format). Lints them with a script, judges the rest, reports findings by rule group, asks which groups apply to this repo, and fixes only those.
---

# Skill Review

Reviews skills against [references/skill-rules.md](./references/skill-rules.md). A script checks what can be checked mechanically. You judge the rest. Not every rule fits every repo, so the user picks which rule groups to fix.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and `<target>` with what to review: a repository, a skills folder, or one skill folder.

## Rule groups

Every finding belongs to one group. The user can opt a repo out of a whole group.

| Group | Linter rules (`--skip` ids) | Judgment checks |
|---|---|---|
| Shape | `frontmatter`, `description`, `body-length` | The description says when to use the skill. |
| Steps & recovery | `steps`, `error-recovery` | Each step is concrete and checks its result. Recovery rows are real failures. |
| Scripts & tests | `script-tests`, `shared-copies` | Fixed steps that should be scripts. Scripts check their input. |
| Portability | `machine-path` | Paths and tools that only exist on the author's machine. |
| Agent-agnostic | `client-only` | Client-only syntax (an exclamation mark before a backticked command, which Claude Code runs at load), tool names used as more than examples. |
| Cheaper models | none | Mechanical steps with large output that a small-model subagent should do. |
| Reporting | none | Report order, severity scale and file locations (rules section 6). |
| Overlap | none | Two skills whose descriptions match the same requests. |

## Step 1: Find the skills and the repo's choices

1. Use the path the user gave. Otherwise use the current repository's root. The linter finds every `SKILL.md` below it (`skills/`, `.claude/skills/`, `.agents/skills/` and so on), skipping `.git` and `node_modules`.
2. Read the repository's conventions if present (`AGENTS.md`, `CLAUDE.md`, contributing guide). They win over the rulebook. Look for a line that names the agents the skills target or the groups skill-review skips, such as "Skills here target Claude Code only; skill-review skips: Agent-agnostic". Treat those groups as opted out from the start.

## Step 2: Lint

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
python3 <skill-dir>/scripts/lint_skills.py <target> --format json --skip <linter rules of opted-out groups>
```

It lists the skills found and one finding per problem, with a `severity` (`high`: may not load or be picked; `medium`: breaks a rule; `low`: polish) and a `rule` id. Exit 1 means at least one `high` or `medium`; exit 2 means no skills were found or a `--skip` id is wrong. Check that the skills list matches what you expected.

## Step 3: Review what the script can't

Read [references/skill-rules.md](./references/skill-rules.md), then each `SKILL.md` and the files it points to. Go through the judgment checks in the table for every group that isn't opted out. Each problem is a finding with a severity from the scale and its group. With more than about 10 skills, review the ones the linter flagged first and say which skills only got the lint pass.

## Step 4: Report

Follow section 6 of the rules:
- **Outcome:** skills reviewed, how many pass the lint, and findings by severity.
- **Scope:** the path, the skills found, the groups opted out (and why), and any skill that only got the lint pass.
- **Findings, grouped by rule group,** with a count per group. Inside a group, most severe first. Each finding names its skill, `path:line`, why it matters, and the concrete fix.
- **Limits:** what wasn't checked.

## Step 5: Ask what to fix

Don't fix anything yet. Use your interactive question tool if you have one (such as `AskUserQuestion` in Claude Code), otherwise ask in plain text.

1. **If there are Agent-agnostic findings** and the repo didn't say which agents it targets, ask first: "Do these skills need to work in agents other than Claude Code (Codex, Cursor, Antigravity…)?" If not, drop the Agent-agnostic group: Claude Code features such as `model:`, `context: fork` and load-time commands become fine to use. Keep Portability: a path on one person's machine breaks for every other person, whatever the agent.
2. **Ask which groups to fix,** listing each remaining group with its counts by severity. Recommend every group that has a `high` or `medium` finding. If the tool can't fit all groups in one question, list them numbered in text and let the user answer with numbers.
3. **Offer to record the answer** in the repo's `AGENTS.md` (or `CLAUDE.md` if that's what it uses), as one line like the example in Step 1, so later reviews skip the same groups. Write it only on a yes. For a repo with CI that runs the linter, suggest adding the same `--skip` ids there.

## Step 6: Apply the chosen fixes

1. Fix only the chosen groups, one skill at a time. Change structure and wording, not what the skill does. Ask before changing behavior (merging skills, adding a confirmation step, changing what a script does).
2. Write recovery rows only from real failures: read the scripts for their actual error messages. Don't invent them.
3. After each skill, re-run the linter on it (`lint_skills.py <skill-folder> --skip ...`) and its script tests.
4. Report what changed per skill, what still fails, and which findings were left because their group wasn't chosen.

## Error recovery

| Failure | Fix |
|---|---|
| Exit 2, `no SKILL.md files under <path>` | Ask the user where the skills are. They may sit outside the repo, such as `~/.claude/skills/`. |
| Exit 2, `unknown rule(s) in --skip` | Use the linter rule ids from the Rule groups table. Groups without linter rules have nothing to skip. |
| Exit 2, `path not found` | Check the path from the current directory, or use an absolute path. |
| A skill is missing from the list | It may be in a skipped folder (`.git`, `node_modules`, a virtualenv) or its file isn't named exactly `SKILL.md`. Lint its folder directly. |
| `python3` is missing | On Windows, try `python` or `py -3` first. If none works, skip Step 2, review every rule by reading, and say in the report that the lint pass didn't run. |
| The user picks no groups | Stop after the report. Offer to record the opted-out groups (Step 5.3) so the next review is shorter. |
| A fix breaks the skill's script tests | Revert that change (`git restore <file>`) and report it. Never weaken a test to make it pass. |
