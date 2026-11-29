# Agent Skills

Personal engineering skills for AI coding agents: code review, codebase analysis, refactoring, security scanning, ticketing, commits and planning. Each skill is a folder with a `SKILL.md` ([open Agent Skills standard](https://agentskills.io)), so it works in **Claude Code**, **Antigravity**, and any agent that reads `SKILL.md`.

## Install

**To use and edit the skills** (live: a `git pull` updates every agent):

```bash
git clone https://github.com/JorgeFrias/agent-skills.git
```

```bash
cd agent-skills && ./install.sh
```

`install.sh` symlinks each skill into `~/.claude/skills/`, and the `skills/` folder into `~/.agents/skills`, `~/.gemini/config/skills` and `~/.gemini/antigravity/skills`. It also symlinks each subagent in `agents/` into `~/.claude/agents/`. It is safe to re-run and leaves your other skills alone. If a real folder with the same name as one of these skills is already in `~/.claude/skills/`, it skips that skill with a warning, because the old copy would win.

**To just use them** (installs a copy; pick one, and don't mix it with `install.sh`, or every skill shows up twice):

| Tool | Command | Update with |
| :--- | :--- | :--- |
| Claude Code plugin | `claude plugin install jorge --marketplace JorgeFrias/agent-skills` | `claude plugin update jorge@jorge-agent-skills` |
| [`npx skills`](https://github.com/vercel-labs/skills) (any agent) | `npx skills add JorgeFrias/agent-skills -g` | `npx skills update` |
| [GitHub CLI](https://cli.github.com/manual/gh_skill_install) (any agent) | `gh skill install JorgeFrias/agent-skills --all --scope user --agent claude-code` | `gh skill update` |

The repo is private: you need read access, and git or `gh` signed in to GitHub. The Claude Code plugin prefixes skill names, so `/code-review` becomes `/jorge:code-review`.

## Skills

Names follow `<domain>-<category>[-<specialization>]`, so typing `/code`, `/code-analysis` or `/git` in chat narrows the list.

| Skill | What it does |
| :--- | :--- |
| `code-review` | Senior-level review of the branch's changes: architecture, security, clean code, tests, edge cases, business logic. |
| `code-refactor-srp-dry` | Finds long, complex and duplicated functions, then splits them into single-purpose helpers without changing behavior. |
| `code-analysis-test-coverage` | Finds untested functions, branches and failure modes, and proposes the tests to write. |
| `code-analysis-structure` | Proposes a feature-folder layout from evidence (references, git co-change, names) for Swift, Python and Java; moves files on request. |
| `code-analysis-security` | Scans code, dependencies, secrets and Docker files/images (semgrep, osv-scanner, gitleaks, trivy), triages the results, and can run on a schedule. |
| `ticket-create-findings` | Files tickets for security findings in Jira, Trello or GitHub Issues, skipping any that already have one. |
| `git-commit-message` | Writes a Conventional Commit message from the staged diff. |
| `plan-grill-me` | Interviews you about a task, one decision at a time, until the plan is clear. |

### Requirements

- **Python 3** for the skills with scripts (`code-analysis-*`, `code-refactor-srp-dry`, `ticket-create-findings`).
- **`code-analysis-security`**: semgrep, osv-scanner, gitleaks and trivy. Its `--check` step lists what's missing with the `brew install` command.
- **`ticket-create-findings`**: a `.vuln-tickets.yml` in the target repo, plus the Atlassian or Trello connector, or `gh auth login` for GitHub Issues.

## Updating

- **Cloned:** `git pull`. Re-run `./install.sh` only after a skill folder is added, renamed or removed.
- **Installed a copy:** use the update command from the install table.

## Adding a Skill

1. Create `skills/<domain>-<category>[-<specialization>]/SKILL.md`, with frontmatter `name` matching the folder and a `description` saying when to use it.
2. Keep it agent-agnostic: no client-specific paths or tool names; reference bundled files relatively (`./scripts/...`).
3. Give it numbered steps and an `## Error recovery` section with a table of failures and their fixes ("try again" doesn't count).
4. Run the linter. It checks the frontmatter, description length, a body under 500 lines, numbered steps and the recovery table, and exits 1 on any error:

   ```bash
   python3 scripts/lint_skills.py
   ```

5. Add it to the table above, commit, push, and run `./install.sh`.

## Cheaper Models for Simple Work

A skill can hand a mechanical job to a subagent that runs on a smaller model. The subagent keeps the large output (a diff, scanner results) out of the main conversation. For example, `git-commit-message` hands off to `agents/commit-writer.md` (Haiku).

- **The skill stays agent-agnostic.** Its body says in plain words: "if a subagent named `X` exists, delegate to it; otherwise do the steps yourself". No `model:` or `context:` fields go in `SKILL.md`. Only Claude Code reads them, and the Agent Skills validator rejects them.
- **The model lives in the subagent file**, in each agent's own format. `agents/*.md` is Claude Code's format, and Cursor reads `.claude/agents/` too. Codex (`.codex/agents/*.toml`), Antigravity (`~/.gemini/config/agents/*.md`, `model: flash`) and OpenCode (`mode: subagent`) each need their own copy under the same name. That isn't generated yet, so in those agents the skill falls back to doing the work itself.
