---
name: git-commit-message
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

## 2. Determining Scope

Derive the optional `<scope>` from the active repository's structure and recent commit conventions (`git log --oneline -n 20`):
- Match existing project conventions if the repo already uses consistent scopes (e.g., `api`, `web`, `auth`, `ui`, `db`, `config`, `skills`).
- Otherwise, use the concise module, package, or feature directory name most affected by the change (or omit the scope for cross-cutting changes).

---

## 3. Workflow for Generating Commit Messages

**Delegate first.** If your agent has a subagent named `commit-writer` (possibly prefixed with a plugin name, such as `jorge:commit-writer`), hand it the whole job: tell it whether to use staged or unstaged changes, then present the message it returns as is. It runs on a small, cheap model and keeps the diff out of this conversation, so don't re-read the diff yourself to check it. If it returns `NO_CHANGES`, follow the error-recovery row for an empty diff. If there is no such subagent, do the steps below yourself.

1. **Inspect Changes**:
   - Run `git status`, `git diff`, or `git diff --cached` to inspect exact code modifications.
   - Optionally check `git log --oneline -n 15` to match repository style and existing scope names.
2. **Determine Scope and Intent**:
   - Identify the primary area impacted.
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

---

## Error recovery

| Failure | Fix |
|---|---|
| `git diff --cached` is empty | Nothing is staged. Show `git status` and ask the user what to stage, or write the message from `git diff` if they asked for that. |
| Not a git repository | Ask the user to describe the change, and write the message from that. |
| The staged changes mix unrelated work | Say so, and suggest splitting them into separate commits with one message each. |
| The `commit-writer` subagent fails or returns a malformed message | Do the steps yourself instead. |
| `git log` shows no scope convention (new repo) | Use the most affected folder name as the scope, or omit it. |
