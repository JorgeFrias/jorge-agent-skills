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

The script safely registers this repository's `skills/` path inside `~/.gemini/config/skills.json` without overriding any existing configurations.

### Manual Configuration Alternative

If you prefer to configure manually, ensure `~/.gemini/config/skills.json` contains:

```json
{
  "entries": [
    {
      "path": "~/Documents/Developer/agent-skills/skills"
    }
  ]
}
```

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
5. On your other laptop(s), simply run:
   ```bash
   git pull
   ```
