# Agent Skills

Personal engineering skills for AI coding agents: code review, codebase analysis, refactoring, security scanning, ticketing, commits and planning. Each skill is a folder with a `SKILL.md` ([open Agent Skills standard](https://agentskills.io)), so it works in **Claude Code**, **Antigravity**, and any agent that reads `SKILL.md`.

## Install

**Claude Code (recommended): the `jorge` plugin.** Skills load as `/jorge:<name>`, so typing `/jorge:` lists all of them.

To use and edit the skills, clone the repo and install the plugin from your clone. Claude Code reads it from that folder, so your edits and a `git pull` take effect at the next session or after `/reload-plugins`:

```bash
git clone https://github.com/JorgeFrias/jorge-agent-skills.git
```

```bash
cd jorge-agent-skills && ./install.sh
```

On Windows, in PowerShell: `cd jorge-agent-skills; .\install.ps1`. It does the same as `install.sh`. Without Developer Mode (or an elevated shell) it can't make symlinks, so the folder links become junctions (still live).

`install.sh` runs `claude plugin install jorge --marketplace <this folder>` (or `claude plugin update` if it's already installed), and removes links an older version made in `~/.claude/skills/` and `~/.claude/agents/`, so no skill shows up twice. For other agents it links each skill into `~/.agents/skills/`, `~/.gemini/config/skills/` and `~/.gemini/antigravity/skills/`. These are real folders, not links to this repo, so skills that `npx skills` or another tool installs land there, never inside your clone. It is safe to re-run.

To just use them, without a clone:

```bash
claude plugin install jorge --marketplace JorgeFrias/jorge-agent-skills
```

Update with `claude plugin update jorge@jorge-agent-skills`.

**Other agents** (installs a copy; pick one, and don't mix it with the plugin, or every skill shows up twice):

| Tool | Command | Update with |
| :--- | :--- | :--- |
| [`npx skills`](https://github.com/vercel-labs/skills) (any agent) | `npx skills add JorgeFrias/jorge-agent-skills -g` | `npx skills update` |
| [GitHub CLI](https://cli.github.com/manual/gh_skill_install) (any agent) | `gh skill install JorgeFrias/jorge-agent-skills --all --scope user --agent claude-code` | `gh skill update` |

The repo is private: you need read access, and git or `gh` signed in to GitHub.

## Skills

Names follow `<domain>-<category>[-<specialization>]`, so with the plugin, typing `/jorge:code`, `/jorge:code-analysis` or `/jorge:git` in chat narrows the list.

| Skill | What it does |
| :--- | :--- |
| `code-review` | Senior-level review of the branch's changes: architecture, security, clean code, tests, edge cases, business logic. |
| `code-refactor-srp-dry` | Finds long, complex and duplicated functions (Python, Swift, JS/TS), then splits them into single-purpose helpers without changing behavior. |
| `code-analysis-test-coverage` | Finds untested functions, branches and failure modes, and proposes the tests to write. |
| `code-analysis-structure` | Proposes a feature-folder layout from evidence (references, git co-change, names) for Swift, Python and Java; moves files on request. |
| `code-analysis-security` | Scans code, dependencies, secrets and Docker files/images (semgrep, osv-scanner, gitleaks, trivy), triages the results, and can run on a schedule. |
| `ticket-create-findings` | Files tickets for security findings in Jira, Trello or GitHub Issues, skipping any that already have one. |
| `guardrail-enforce-rule` | Turns a correction into a check that fails (type, lint rule, test, or a regex rule in the repo's `.agent-checks/`) instead of another prose rule, in a sub-task of its own. |
| `guardrail-prune-markdown` | Audits `AGENTS.md`, `CLAUDE.md` and similar files, turns enforceable rules into checks, and deletes lines once what replaces them passes CI. |
| `guardrail-audit-comments` | Finds comments that excuse bad practices: a script catches suppressions and HACK-style excuses, a small model judges every other comment with its code. Fixes the causes in sub-tasks, and adds checks so they don't return. |
| `git-commit-message` | Writes a Conventional Commit message from the staged diff. |
| `skill-review` | Reviews skills in any repo against this repo's rulebook (shape, steps, error recovery, tests, portability, report format), asks which rule groups apply there (say, Claude Code only), and fixes those. |
| `product-team` | Delivers a whole feature with a virtual product team: a PM agent orchestrates an architect, UI/UX and copy designer, implementers, reviewers and a test runner, and asks you only about user-facing or product-direction calls. |
| `plan-grill-me` | Interviews you about a task, one decision at a time, until the plan is clear. |

### Requirements

- **Python 3** for the skills with scripts. On Windows the command is usually `python` (or `py`), not `python3`; read the commands in this repo that way. (`code-analysis-*`, `code-refactor-srp-dry`, `guardrail-*`, `skill-review`, `ticket-create-findings`). `guardrail-*` needs 3.10 or later.
- **`code-analysis-security`**: semgrep, osv-scanner, gitleaks and trivy. Its `--check` step lists what's missing with the install command (`brew` on macOS and Linux, `scoop` or `pip` on Windows).
- **`ticket-create-findings`**: a `.vuln-tickets.yml` in the target repo, plus the Atlassian or Trello connector, or `gh auth login` for GitHub Issues.

## How Each Agent Loads the Skills

How a change reaches each agent depends on how it was installed:

| Agent | Where it reads skills from | After you edit a skill | After you add, rename or remove a skill |
| :--- | :--- | :--- | :--- |
| Claude Code (plugin from a clone) | Your clone, as the `jorge` plugin (`/jorge:<name>`) | `/reload-plugins` or a new session | Same |
| Antigravity | One link per skill in `~/.gemini/config/skills/` and `~/.gemini/antigravity/skills/` | Nothing | Re-run `./install.sh` (or `.\install.ps1`) |
| Codex, Cursor and others that read `~/.agents/skills` | One link per skill in `~/.agents/skills/` | Nothing | Re-run `./install.sh` (or `.\install.ps1`) |
| Plugin from GitHub, `npx skills`, `gh skill` | A copy | Push, then that tool's update command | Same |

These folders are real, not links to this repo, so skills that `npx skills` installs land there and not in your clone. After a `git pull`, follow the same table.

## Adding a Skill

Follow [AGENTS.md](AGENTS.md): the rules every new skill must meet (standard frontmatter, numbered steps, an error-recovery table, scripts with tests, cheaper subagents for mechanical work, one report format and severity scale), and how to test it in a real run. Agents working in this repo read it on their own: `CLAUDE.md` imports it, and Codex, Cursor and others read `AGENTS.md`. Before committing:

```bash
python3 skills/skill-review/scripts/lint_skills.py skills
```
