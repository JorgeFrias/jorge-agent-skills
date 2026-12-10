# Writing Skills in This Repo

The rules for every skill live in [skills/skill-review/references/skill-rules.md](skills/skill-review/references/skill-rules.md). Read them before adding or changing a skill. The `skill-review` skill applies the same rules to skills in any repository.

What is specific to this repo:

- **Lint before committing.** CI runs the same command, plus each skill's script tests, on every push:

  ```bash
  python3 skills/skill-review/scripts/lint_skills.py skills
  ```

- **Windows:** use `python` instead of `python3`, and `install.ps1` instead of `install.sh`. Scripts must stay OS-neutral: build relative paths with `.as_posix()`, and pass `encoding="utf-8"` to file and subprocess text I/O. CI runs lint and tests on Windows too.
- **Names** follow `skills/<domain>-<category>[-<specialization>]/`.
- **Subagents** live in `agents/<name>.md` (Claude Code format). `install.sh` links them into `~/.claude/agents/`, and the Claude Code plugin picks them up. Example: `git-commit-message` hands off to `agents/commit-writer.md` on Haiku.
- **Reporting** uses the severity scale and the `findings.json` contract owned by `ticket-create-findings`, so any skill's findings can become tickets.
- **Ship:** add the skill to the table in `README.md`, commit, push, and re-run `./install.sh` (or `.\install.ps1`) if a skill or agent was added, renamed or removed. It skips, with a warning, any name already taken by a real folder in `~/.claude/skills/`. Move that folder away, or the old copy keeps loading.
- **Past lessons:** `code-review-branch` was folded into `code-review` because both matched the same requests.
