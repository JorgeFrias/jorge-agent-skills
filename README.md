# Personal Agent Skills (`agent-skills`)

A centralized, portable repository for universal [Antigravity](https://deepmind.google/technologies/antigravity/) agent skills.

This repository allows you to sync your personal development and engineering skills across multiple laptops and have them automatically discoverable by Antigravity across all your projects.

---

## Included Skills

| Skill | Description |
| :--- | :--- |
| **`code-reviewer`** | Comprehensive, senior-level code reviews evaluating architecture, clean code practices, security, and edge cases. |
| **`commit-message-generator`** | Structured Conventional Commits message generator based on staged diffs and git status. |
| **`review-branch`** | Senior Software Engineer code review on all changes in the current git branch against `main`. |
| **`srp-dry-refactorer`** | Scans projects/modules to decompose monolithic functions and consolidate duplicate logic into SRP helpers and DRY abstractions. |
| **`test-coverage-analyzer`** | Diagnoses test coverage gaps, untested branches, failure modes, and outlines structured test schemas. |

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

## How It Works

Antigravity checks `~/.gemini/config/skills.json` as part of its global configuration hierarchy. Any skill directory placed in `skills/<skill-name>/SKILL.md` is automatically indexed and made available across all workspaces on your machine via progressive disclosure.

---

## Adding New Universal Skills

1. Create a new directory under `skills/<new-skill-name>/`.
2. Add a `SKILL.md` with YAML frontmatter (`name` and `description`).
3. Commit and push:
   ```bash
   git add skills/<new-skill-name>
   git commit -m "feat(skills): add <new-skill-name>"
   git push
   ```
4. On your other laptop(s), simply run:
   ```bash
   git pull
   ```
