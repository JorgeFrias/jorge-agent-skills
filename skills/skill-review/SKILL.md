---
name: skill-review
description: Review Agent Skills (SKILL.md folders) in any repository against a shared rulebook (shape, steps, error recovery, scripts and tests, cheaper subagents, one report format and severity scale). Lints them with a script, judges the rest, reports findings by severity, and applies fixes only on request.
---

# Skill Review

Reviews skills against [references/skill-rules.md](./references/skill-rules.md). A script checks what can be checked mechanically. You judge the rest: whether steps are concrete, recovery rows are real, and skills overlap.

Replace `<skill-dir>` with the directory containing this `SKILL.md`, and `<target>` with what to review: a repository, a skills folder, or one skill folder.

## Step 1: Find the skills

Use the path the user gave. Otherwise use the current repository's root. The linter finds every `SKILL.md` below it (`skills/`, `.claude/skills/`, `.agents/skills/`, `.cursor/skills/` and so on), skipping `.git` and `node_modules`.

Read the repository's own conventions if present (`AGENTS.md`, `CLAUDE.md`, contributing guide). They win over the rulebook; note any conflict.

## Step 2: Lint

```bash
python3 <skill-dir>/scripts/lint_skills.py <target> --format json
```

It lists the skills found and one finding per problem, with a severity: `high` (the skill may not load or be picked), `medium` (breaks a rule), `low` (polish). Exit 1 means at least one `high` or `medium`; exit 2 means no skills were found. Check that the skills list matches what you expected before going on.

## Step 3: Review what the script can't

Read [references/skill-rules.md](./references/skill-rules.md), then each `SKILL.md` and the files it points to. For each skill, check:

1. **Overlap:** does another skill's description match the same requests? Name both.
2. **Steps:** does each step give a concrete command or action and say how to check its result?
3. **Error recovery:** are the rows real failures (actual error messages, missing tools, empty input), including the rules that prevent damage? Do the rows match what the scripts really print?
4. **Code over the model:** are there steps that never vary and should be a script? Do scripts check their input and have tests?
5. **Cheaper model:** is there a mechanical step with large output that a subagent on a small model should do?
6. **Agent-agnostic:** client-only syntax, absolute or client-specific paths, tool names used as more than examples.
7. **Reporting:** if the skill reports findings, does it use the order, the severity scale and the file locations from section 6 of the rules?

Each problem is a finding with a severity from the scale. With more than about 10 skills, review the ones the linter flagged first and say which skills only got the lint pass.

## Step 4: Report

Follow section 6 of the rules:
- **Outcome:** skills reviewed, how many pass the lint, and findings by severity.
- **Scope:** the path, the skills found, lint run (and any skill that only got the lint pass).
- **Findings:** grouped by skill, most severe first within each skill, each with `path:line` and the concrete fix.
- **Next step:** offer to apply the fixes, one skill at a time, and to test a skill in a real run (section 7 of the rules; it costs a model run).
- **Limits:** what wasn't checked.

## Step 5: Apply fixes (only when asked)

1. Fix one skill at a time. Change structure and wording, not what the skill does. Ask before changing behavior.
2. Write recovery rows only from real failures: read the scripts for their actual error messages. Don't invent them.
3. Re-run the linter on that skill (`lint_skills.py <skill-folder>`) and its script tests after each skill.
4. Report what changed per skill, and what still fails.

## Error recovery

| Failure | Fix |
|---|---|
| Exit 2, `no SKILL.md files under <path>` | Ask the user where the skills are. They may sit outside the repo, such as `~/.claude/skills/`. |
| Exit 2, `path not found` | Check the path from the current directory, or use an absolute path. |
| A skill is missing from the list | It may be in a skipped folder (`.git`, `node_modules`, a virtualenv) or its file isn't named exactly `SKILL.md`. Lint its folder directly. |
| `python3` is missing | Skip Step 2, review every rule by reading, and say in the report that the lint pass didn't run. |
| The repository's conventions conflict with a rule | Follow the repository. Report the conflict as a note, not a finding. |
| A fix breaks the skill's script tests | Revert that change (`git restore <file>`) and report it. Never weaken a test to make it pass. |
