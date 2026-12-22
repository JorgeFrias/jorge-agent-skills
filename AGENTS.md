# Writing Skills in This Repo

Skills here must be **testable, repeatable, platform-agnostic and focused** (mechanical work goes to smaller models, so the main conversation stays short). [README.md](README.md#philosophy) explains why, and [How Skills Are Managed](README.md#how-skills-are-managed) lists the stages from idea to retirement. Follow them when you add, change or remove a skill.

The rules for every skill live in [skills/skill-review/references/skill-rules.md](skills/skill-review/references/skill-rules.md). Read them before adding or changing a skill. The `skill-review` skill applies the same rules to skills in any repository.

What is specific to this repo:

- **Lint before committing.** CI runs the same command, plus each skill's script tests, on every push:

  ```bash
  python3 skills/skill-review/scripts/lint_skills.py skills
  ```

- **Windows:** use `python` instead of `python3`, and `install.ps1` instead of `install.sh`. Scripts must stay OS-neutral: build relative paths with `.as_posix()`, and pass `encoding="utf-8"` to file and subprocess text I/O. CI runs lint and tests on Windows too.
- **Names** follow `skills/<domain>-<category>[-<specialization>]/`.
- **Subagents** live in `agents/<name>.md` (Claude Code format). The `jorge` Claude Code plugin picks them up. Example: `git-commit-message` hands off to `agents/commit-writer.md` on Haiku.
- **Reporting** uses the severity scale and the `findings.json` contract owned by `ticket-create-findings`, so any skill's findings can become tickets.
- **Ship:** add the skill to the table in `README.md`, commit and push. Claude Code loads skills from this folder as the `jorge` plugin, so run `/reload-plugins` to test a change. Re-run `./install.sh` (or `.\install.ps1`) after adding, renaming or removing a skill, so `~/.agents/skills/` (Codex, Cursor and others) picks it up. README's "How Each Agent Loads the Skills" has the full table.
- **Past lessons:** `code-review-branch` was folded into `code-review` because both matched the same requests.
