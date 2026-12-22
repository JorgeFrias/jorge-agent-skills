# Agent Skills

Engineering skills for AI coding agents: code review, codebase analysis, refactoring, security scanning, ticketing, commits, planning and whole-feature delivery. They run in Claude Code, Antigravity, Codex, Cursor and any other agent that reads the [open Agent Skills standard](https://agentskills.io).

A skill is a folder with a `SKILL.md`: written instructions an agent loads when a task calls for them, plus the scripts those instructions run. This repo treats skills as software. They have rules, a linter, tests, CI on Linux and Windows, and a way to be retired.

[Philosophy](#philosophy) · [Install](#install) · [Skills](#skills) · [How skills are managed](#how-skills-are-managed) · [How skill-review works](#how-skill-review-works)

## Philosophy

A skill has to work again next week, in another repo and in another agent, and say so when it couldn't do its job. It also has to keep the main conversation short enough for the model to stay on the task. That comes down to four requirements:

| Requirement | What it means here | How it is held to |
| :--- | :--- | :--- |
| **Testable** | Logic that can be code lives in scripts, and every `scripts/` folder has unit tests. The skill as a whole is tried in a fresh agent session, checking the steps it took and what it cost, not only its answer. | The linter fails a `scripts/` folder without tests, and CI runs them all. The live run is a manual step. |
| **Repeatable** | Steps that never vary are code, not instructions. The rest are numbered steps, each with a result to check, and a table of known failures with their fixes. | The linter requires the steps and the error-recovery section. Whether they are any good is a review question. |
| **Platform-agnostic** | Standard frontmatter, relative paths, no syntax only one agent understands, and scripts that run on macOS, Linux and Windows. Extras such as Claude Code subagents always have a fallback. | The linter flags client-only syntax and machine paths. CI runs on Linux and Windows. |
| **Focused** | The main conversation is for judgment. Mechanical work with large output (reading a diff, running tests, going through logs) goes to a subagent on a smaller model, which returns only a short result. The main model's context stays short and on the task, and the work should cost less, which is measured, not assumed. | A review question, checked in the live run: did it delegate, did it avoid redoing the work, and what did it cost? |

For example, `git-commit-message` hands the whole diff to [`commit-writer`](agents/commit-writer.md) on Haiku, and only the finished message comes back. `product-team` does the same with test runs, through [`product-team-validator`](agents/product-team-validator.md). Triage, review and design never go to the small model.

Four more principles shape how the skills behave:

- **Scripts measure, the model judges.** Parsing, counting and scanning are cheaper and more reliable in code. The model does what code can't: triage, design and explaining why something matters.
- **Never hide a gap.** A check that was skipped or failed is reported as skipped or failed, never as "nothing found".
- **You decide.** Skills file tickets, move files, change code or push only when you asked for it or approved it. Unattended runs file nothing until you have approved a first run.
- **Keep only what helps.** Descriptions stay short because every session loads them, and a skill that no longer beats the plain agent gets dropped.

The full rulebook is [skill-rules.md](skills/skill-review/references/skill-rules.md). The `skill-review` skill applies it to any repository, including this one: see [how it works](#how-skill-review-works).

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
| `git-commit-message` | Writes a Conventional Commit message from the staged diff. |
| `skill-review` | Reviews skills in any repo against this repo's rulebook (shape, steps, error recovery, tests, portability, report format), asks which rule groups apply there (say, Claude Code only), and fixes those. |
| `product-team` | Delivers a whole feature with a virtual product team: a PM agent orchestrates an architect, UI/UX and copy designer, implementers, reviewers and a test runner, and asks you only about user-facing or product-direction calls. |
| `plan-grill-me` | Interviews you about a task, one decision at a time, until the plan is clear. |

### Requirements

- **Python 3** for the skills with scripts. On Windows the command is usually `python` (or `py`), not `python3`; read the commands in this repo that way. (`code-analysis-*`, `code-refactor-srp-dry`, `skill-review`, `ticket-create-findings`).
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

## How Skills Are Managed

Every skill goes through the same stages:

1. **Decide.** Check that no existing skill covers the request, and extend that one if it does. Two skills that match the same request make the agent guess. One skill does one workflow.
2. **Write.** Follow the [rulebook](skills/skill-review/references/skill-rules.md) and this repo's conventions in [AGENTS.md](AGENTS.md). Agents follow the same rules as people: Claude Code loads both files through `CLAUDE.md`, and Codex, Cursor and others read `AGENTS.md`, which points to the rulebook.
3. **Check.** Run the linter and the skill's script tests, then `skill-review` for what a script can't judge:

   ```bash
   python3 skills/skill-review/scripts/lint_skills.py skills
   ```

4. **Try it for real.** Run the skill in a fresh, headless session in a throwaway repo. Check which steps it took and what it cost. The command is in [section 7 of the rulebook](skills/skill-review/references/skill-rules.md#7-test-it-in-a-real-run).
5. **Ship.** Add it to the table above and push. CI repeats the lint and tests. [How Each Agent Loads the Skills](#how-each-agent-loads-the-skills) says how the change reaches each agent.
6. **Learn.** Every failure in use becomes a fix plus an error-recovery row, or a new test case.
7. **Retire.** Compare the skill's answers with the plain agent's. If they are no better, shorten the skill or delete it. Merge skills that overlap: `code-review-branch` was folded into `code-review` for that reason.

## How skill-review Works

[`skill-review`](skills/skill-review/SKILL.md) checks skills against the rulebook, in this repo or any other. Run it with `/jorge:skill-review` in Claude Code, or ask your agent to review your skills.

1. **Find.** It lists every `SKILL.md` in the repo and reads the repo's own conventions (`AGENTS.md`, `CLAUDE.md`), which win over the rulebook.
2. **Lint.** A script checks what can be checked mechanically: frontmatter, length, numbered steps, an error-recovery section, tests for scripts, machine-specific paths and client-only syntax.
3. **Judge.** The model reads each skill for what a script can't see: whether the steps are concrete, the recovery rows are real failures, a small model could do some of the work, or two skills overlap.
4. **Report.** Findings are grouped by rule group, most severe first, each with its `path:line`, why it matters and the fix.
5. **Ask.** Nothing has changed so far. You pick which groups to fix, and it can record the ones that don't apply to your repo, so later reviews skip them. A repo that only targets Claude Code, for example, can drop the platform-agnostic rules.
6. **Fix.** It fixes only the groups you chose, one skill at a time, and re-runs the linter and the skill's tests after each. It asks before changing what a skill does.

The linter also runs on its own, without an agent, which is how CI uses it here. It exits with an error on any `high` or `medium` finding.
