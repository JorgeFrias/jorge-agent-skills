---
name: commit-message-generator
description: Generate clear, structured Conventional Commits messages based on git changes, staged files, or user request.
---

# Commit Message Generator Skill

This skill provides guidelines and procedures for crafting concise, informative, and standardized Git commit messages adhering to the **Conventional Commits** specification.

---

## Commit Message Format

```
<type>(<scope>): <short summary in imperative mood>

[optional body: explain WHAT changed and WHY, not how]

[optional footer: breaking changes, issue references, or bullet points]
```

---

## 1. Commit Types

| Type | When to use |
| :--- | :--- |
| `feat` | Adding a new user-facing feature, endpoint, or major capability |
| `fix` | Bug fixes, correcting improper logic, or unexpected behavior |
| `refactor` | Code restructuring without altering functionality or fixing bugs |
| `style` | Formatting, CSS adjustments, whitespace, linting |
| `docs` | Documentation changes (READMEs, comments, architectural docs) |
| `test` | Adding, updating, or fixing unit/integration tests |
| `chore` | Dependency updates, tooling, build scripts, configuration changes |
| `perf` | Performance improvements and optimizations |
| `ci` | CI/CD workflow configuration updates |

---

## 2. Common Scopes in this Repository

- **front**: General frontend changes (`front/src/...`)
- **api**: General backend API changes (`api/...`)
- **vault-matcher**: Experience Vault / Fit Matcher logic (`api/vault_matcher/...`)
- **ats**: ATS scoring & processing engine (`api/ats/...`)
- **nav**: Navigation, navbar, breadcrumbs, locale switchers
- **blog**: Marketing & blog subsystem
- **interview**: Interview preparation & audio modules
- **ui**: Reusable design system / UI components (`front/src/components/...`)
- **config**: Root project configurations, Dockerfiles, workspace configs

---

## 3. Workflow for Generating Commit Messages

1. **Inspect Changes**:
   - Run `git status` and `git diff` (or `git diff --cached`) to inspect exact code modifications.
2. **Determine Scope and Intent**:
   - Identify the primary area impacted (`front`, `api`, `vault-matcher`, etc.).
   - Distinguish whether it is a `feat`, `fix`, `refactor`, `style`, `chore`, etc.
3. **Write the Title**:
   - Limit to 50-72 characters.
   - Use imperative, present tense ("fix", "add", "prevent", not "fixed", "adds", "preventing").
   - Do not end with a period.
   - All lowercase for the summary text unless referencing code symbols/constants.
4. **Add Body / Bullet Points (if non-trivial)**:
   - Provide context on *why* the change was made and *what* problem it solves.
   - Use bullet points for multiple related changes.
5. **Output**:
   - Present the commit message in a fenced `gitcommit` code block so it can be easily copied or used.
