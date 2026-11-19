# Personal Agent Skills (`agent-skills`)

A centralized, portable repository for universal agent skills compatible with both **[Antigravity](https://deepmind.google/technologies/antigravity/)** and **Claude Code** (following the open Agent Skills `SKILL.md` standard).

This repository allows you to sync your personal development and engineering skills across multiple laptops and have them automatically discoverable across all your projects in both Antigravity and Claude Code.

---

## Hierarchical Naming Convention

Skills follow a predictable hierarchy: `<domain>-<category>[-<specialization>]`

This enables intuitive slash (`/`) command autocomplete in chat:
* Type `/code` to see all code analysis, refactoring, and review workflows.
* Type `/code-refactor` to drill down into refactoring tools.
* Type `/git` to access git operations.
* Type `/plan` to access planning & interview workflows.

---

## Included Skills

| Skill | Autocomplete Command | Description |
| :--- | :--- | :--- |
| **`code-review`** | `/code-review` | Comprehensive, senior-level code reviews evaluating architecture, clean code practices, security, and edge cases. |
| **`code-review-branch`** | `/code-review-branch` | Senior Software Engineer code review on all changes in the current git branch against `main`. |
| **`code-refactor-srp-dry`** | `/code-refactor-srp-dry` | Scans projects/modules to decompose monolithic functions and consolidate duplicate logic into SRP helpers and DRY abstractions. |
| **`code-analysis-test-coverage`** | `/code-analysis-test-coverage` | Diagnoses test coverage gaps, untested branches, failure modes, and outlines structured test schemas. |
| **`code-analysis-structure`** | `/code-analysis-structure` | Proposes a feature-folder architecture (everything one feature needs in one folder) from script-collected evidence for Swift, Python and Java, scores it before/after, and moves files one feature at a time on request. |
| **`code-analysis-security`** | `/code-analysis-security` | Scans Python, Java, JS/React and Swift code, dependencies, secrets, and Dockerfiles/compose plus their images (semgrep, osv-scanner, gitleaks, trivy), triages the results into `.security-scan/findings.json`, and can schedule recurring local scans. |
| **`ticket-create-findings`** | `/ticket-create-findings` | Files tickets for triaged findings on the project's platform (Jira, Trello or GitHub Issues, set in `.vuln-tickets.yml`), skipping any finding that already has a ticket via its fingerprint. |
| **`git-commit-message`** | `/git-commit-message` | Structured Conventional Commits message generator based on staged diffs and git status. |
| **`plan-grill-me`** | `/plan-grill-me` | Interview the user about every aspect of their task until reaching a shared understanding, walking down the design tree one question at a time. |

---

## Quick Setup on a New Laptop

To sync and activate these skills on another machine (for both Antigravity and Claude Code):

1. **Clone this repository** anywhere you like:
   ```bash
   git clone https://github.com/JorgeFrias/agent-skills.git
   ```

2. **Run the automated setup script**:
   ```bash
   cd agent-skills
   chmod +x install.sh
   ./install.sh
   ```

---

## Install Without Cloning

For teammates who just want to use the skills (not edit them). These install a **copy**, so updates come from the installer, not `git pull`. Don't combine them with `install.sh` on the same machine, or Claude Code will see every skill twice.

**Claude Code plugin** (auto-update optional, from `/plugin` → Marketplaces). Skills appear as `/jorge:<skill>`, e.g. `/jorge:code-review`:
```bash
claude plugin install jorge --marketplace JorgeFrias/agent-skills
```

**Any agent, via [`npx skills`](https://github.com/vercel-labs/skills)** (Claude Code, Cursor, Codex, Copilot and more; update with `npx skills update`):
```bash
npx skills add JorgeFrias/agent-skills -g
```

**Any agent, via the [GitHub CLI](https://cli.github.com/manual/gh_skill_install)** (pin a release with `--pin <tag>`):
```bash
gh skill install JorgeFrias/agent-skills --all --scope user --agent claude-code
```

---

## About the Setup Script (`install.sh`)

The repository includes an idempotent, automated installer (`install.sh`) designed to configure any machine in seconds:

### What `install.sh` Does Under the Hood:

1. **Antigravity & Open-Standard Discovery Symlinks**:
   The Antigravity UI (IDE & Desktop App) scans standard global directory paths to populate the chat's slash (`/`) autocomplete menu. `install.sh` creates clean symlinks pointing directly to your local `skills/` folder (`<repo>` is wherever you cloned it; the script finds it on its own):
   * `~/.gemini/config/skills` ➔ `<repo>/skills`
   * `~/.agents/skills` ➔ `<repo>/skills`
   * `~/.gemini/antigravity/skills` ➔ `<repo>/skills` (if Antigravity app directory exists)

2. **Claude Code Personal Skills (`~/.claude/skills/`)**:
   Claude Code discovers personal skills from `~/.claude/skills/<skill-name>/SKILL.md`. `install.sh` keeps `~/.claude/skills/` as a real directory and symlinks **each individual skill folder** into it (`~/.claude/skills/<skill-name>` ➔ `<repo>/skills/<skill-name>`).
   * Using per-skill symlinks avoids Claude Code's directory-symlink startup validation warning, preserves any unrelated Claude skills you already have, and prunes stale symlinks if a skill from this repo is removed or renamed.

3. **Zero-Maintenance Syncing**:
   Because both Antigravity and Claude Code point to this repository via symlinks, **any future `git pull` instantly reflects in both tools** (note: re-run `./install.sh` only when you add or rename a skill folder so Claude Code picks up the new per-skill symlink).

4. **Portable JSON Manifest Configuration**:
   It safely inspects `~/.gemini/config/skills.json` and adds the repository's path (`<repo>/skills`) to the `entries` list while preserving existing entries.

5. **Idempotent & Non-Destructive**:
   Safe to run repeatedly — refreshes symlinks cleanly (`ln -sfn`) and prevents duplicate JSON entries.

### Manual Configuration Alternative

If you prefer to configure manually instead of running `install.sh`:
```bash
REPO="$(pwd)"   # run from the repo root

# 1. Antigravity & open-standard discovery symlinks
mkdir -p ~/.gemini/config ~/.agents
ln -sfn "$REPO/skills" ~/.gemini/config/skills
ln -sfn "$REPO/skills" ~/.agents/skills

# 2. Claude Code per-skill symlinks
mkdir -p ~/.claude/skills
for d in "$REPO"/skills/*; do
  ln -sfn "$d" ~/.claude/skills/"$(basename "$d")"
done
```

---

## Keeping Laptops in Sync

Whenever you add new skills or modify existing ones:

1. **On your current machine**:
   ```bash
   cd path/to/agent-skills
   git add .
   git commit -m "feat(skills): add new-skill"
   git push
   ```

2. **On your other laptops**:
   ```bash
   cd path/to/agent-skills
   git pull
   ./install.sh   # Only needed if a new skill folder was added or renamed
   ```

---

## Adding New Skills

Follow the hierarchical taxonomy when adding new skills so they work in both **Antigravity** and **Claude Code**:
1. Choose an existing domain (`code-*`, `git-*`, `plan-*`, etc.) or define a new one.
2. Create a new directory under `skills/<domain>-<category>-<name>/`.
3. Add a `SKILL.md` with matching YAML frontmatter:
   ```yaml
   ---
   name: code-analysis-security
   description: Analyze security vulnerabilities, OWASP patterns, and credential leaks.
   ---
   ```
4. Keep instructions tool-agnostic (avoid hardcoding `.agent/skills/...` paths or client-specific tool names; link companion files via relative paths like `./scripts/...`).
5. Commit, push, and run `./install.sh` on any machine where the new folder needs to be linked into `~/.claude/skills/`.
