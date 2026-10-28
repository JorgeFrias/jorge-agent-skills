---
name: code-review-branch
description: Perform a Senior Software Engineer code review on all changes in the current git branch against main.
---

# Review Current Branch

This skill executes a comprehensive Senior/Staff Software Engineer review on all changes in the current branch against `main`.

1. Inspect current branch, git status, and diff against the merge base with `main`:
```bash
git branch --show-current && git status --short && git diff $(git merge-base main HEAD)..HEAD --stat
```

2. Activate and follow the [`code-reviewer` skill](file:///Users/Jorge/Documents/Developer/resume_monster/.agent/skills/code-reviewer/SKILL.md) to inspect files in full context and perform a multi-pillar review covering:
   - Architecture & System Design
   - Security & Vulnerability Analysis
   - Clean Code & Engineering Best Practices
   - Reusable Code & Component Architecture
   - Test Coverage & Edge Cases
   - Business Logic & Domain Correctness

3. Deliver the structured Senior Engineer Code Review Report with executive verdict, risk level, severity-tagged findings, and copy-paste ready diff solutions.
