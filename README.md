# Personal Agent Skills (`agent-skills`)

A centralized, portable repository for universal [Antigravity](https://deepmind.google/technologies/antigravity/) agent skills.

This repository allows you to sync your personal development and engineering skills across multiple laptops and have them automatically discoverable by Antigravity across all your projects.

---

## Hierarchical Naming Convention

Skills follow a predictable hierarchy: `<domain>-<category>[-<specialization>]`

This enables intuitive slash (`/`) command autocomplete in chat:
* Type `/code` to see all code analysis, refactoring, and review workflows.
* Type `/code-refactor` to drill down into refactoring tools.
* Type `/git` to access git operations.

---

## Included Skills

| Skill | Autocomplete Command | Description |
| :--- | :--- | :--- |
| **`code-review`** | `/code-review` | Comprehensive, senior-level code reviews evaluating architecture, clean code practices, security, and edge cases. |
| **`code-review-branch`** | `/code-review-branch` | Senior Software Engineer code review on all changes in the current git branch against `main`. |
| **`code-refactor-srp-dry`** | `/code-refactor-srp-dry` | Scans projects/modules to decompose monolithic functions and consolidate duplicate logic into SRP helpers and DRY abstractions. |
| **`code-analysis-test-coverage`** | `/code-analysis-test-coverage` | Diagnoses test coverage gaps, untested branches, failure modes, and outlines structured test schemas. |
| **`git-commit-message`** | `/git-commit-message` | Structured Conventional Commits message generator based on staged diffs and git status. |
| **`plan-grill-me`** | `/plan-grill-me` | Interview the user about every aspect of their task until reaching a shared understanding, walking down the design tree one question at a time. |

---

## Quick Setup on a New Laptop

To sync and activate these skills on another machine:

1. **Clone this repository** (recommended location):
   ```bash
   git clone https://github.com/JorgeFrias/agent-skills.git ~/Documents/Developer/agent-skills
   ```

2. **Run the automated setup script**:
   ```bash
   cd ~/Documents/Developer/agent-skills
   chmod +x install.sh
   ./install.sh
   ```

---

## About the Setup Script (`install.sh`)

The repository includes an idempotent, automated installer (`install.sh`) designed to configure any machine in seconds:

### What `install.sh` Does Under the Hood:

1. **Global Discovery Symlinks for Instant UI Autocomplete**:
   The Antigravity UI (IDE & Desktop App) scans standard global directory paths to populate the chat's slash (`/`) autocomplete menu. `install.sh` creates clean symlinks pointing directly to your local `skills/` folder:
   * `~/.gemini/config/skills` ➔ `~/Documents/Developer/agent-skills/skills`
   * `~/.agents/skills` ➔ `~/Documents/Developer/agent-skills/skills`
   * `~/.gemini/antigravity/skills` ➔ `~/Documents/Developer/agent-skills/skills`
   
   Because these are symlinks, **any future `git pull` instantly reflects in Antigravity** without needing to re-run the script or re-copy files.

2. **Portable JSON Manifest Configuration**:
   It safely inspects `~/.gemini/config/skills.json` and adds the repository's path (`~/Documents/Developer/agent-skills/skills`) to the `entries` list. Existing entries and settings are preserved.

3. **Idempotent & Non-Destructive**:
   The script can be run multiple times safely. It detects existing JSON entries and refreshes existing symlinks using `ln -sfn`.

### Manual Alternative

If you prefer to configure manually instead of running `install.sh`:
```bash
# 1. Create discovery symlinks
mkdir -p ~/.gemini/config ~/.agents
ln -sfn ~/Documents/Developer/agent-skills/skills ~/.gemini/config/skills
ln -sfn ~/Documents/Developer/agent-skills/skills ~/.agents/skills

# 2. Add entry to ~/.gemini/config/skills.json
# Ensure "entries" contains: {"path": "~/Documents/Developer/agent-skills/skills"}
```

---

## Keeping Laptops in Sync

Whenever you add new skills or modify existing ones:

1. **On your current machine**:
   ```bash
   cd ~/Documents/Developer/agent-skills
   git add .
   git commit -m "feat(skills): add new-skill"
   git push
   ```

2. **On your other laptops**:
   ```bash
   cd ~/Documents/Developer/agent-skills
   git pull
   ```
   *Because Antigravity reads directly from the linked directory, updates take effect immediately after `git pull`.*

---

## Adding New Skills

Follow the hierarchical taxonomy when adding new skills:
1. Choose an existing domain (`code-*`, `git-*`, etc.) or define a new one.
2. Create a new directory under `skills/<domain>-<category>-<name>/`.
3. Add a `SKILL.md` with matching YAML frontmatter:
   ```yaml
   ---
   name: code-analysis-security
   description: Analyze security vulnerabilities, OWASP patterns, and credential leaks.
   ---
   ```
4. Commit and push:
   ```bash
   git add skills/<domain>-<category>-<name>
   git commit -m "feat(skills): add <domain>-<category>-<name>"
   git push
   ```
