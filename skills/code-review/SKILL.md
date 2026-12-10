---
name: code-review
description: Perform a comprehensive, senior-level code review of the changes on any git branch or worktree (default: the current one) against its base branch or a commit you name, evaluating architecture, security, clean code practices, reusability, test coverage, edge cases, and business logic integrity.
---

# Senior Software Engineer Code Review Skill

This skill guides the agent in executing high-caliber, senior-level code reviews on a branch (by default the current branch or worktree) against the branch it was cut from. As a Senior/Staff Software Engineer, the goal is not only to spot syntax flaws, but to evaluate system longevity, architectural soundness, security vulnerabilities, edge-case resilience, test adequacy, and code reusability while providing constructive, actionable feedback.

---

## The Senior Review Philosophy

1. **Systems Thinking over Line-by-Line Reading**: Never review diff hunks in isolation. Understand the surrounding module, caller hierarchy, database models, and downstream effects.
2. **Pragmatic Rigor**: Distinguish critical architectural and security blockers from minor stylistic nitpicks.
3. **Constructive & Actionable**: Every identified issue must explain **why** it is a problem and provide a concrete fix: a copy-paste ready snippet or diff for `critical`, `high` and `medium`; one line is enough for `low`.
4. **Balanced Perspective**: Recognize and commend elegant abstractions, robust test cases, and solid patterns alongside areas for improvement.

---

## The 6 Core Review Pillars

### 1. 🏗️ Architecture & System Design
- **Layer Separation & Boundaries**: Are presentation (frontend/API routes), business/domain logic, and data persistence layers cleanly decoupled?
- **Coupling & Cohesion**: Do components and modules have single responsibilities? Are modules tightly coupled to implementation details rather than clear interfaces?
- **State Management & Data Flow**: Is state mutated predictably? Are there race conditions, stale closures (in React/frontend), or idempotency failures in backend processing?
- **Scalability & Concurrency**: Are async operations properly awaited? Are database queries optimized (no N+1 queries, unindexed heavy filters, or long-running synchronous locks)?

### 2. 🛡️ Security & Vulnerability Analysis
- **Injection Risks**: Check for SQL injection (raw query string interpolation), command injection, template injection, and XSS (e.g. `dangerouslySetInnerHTML`).
- **Auth & Authorization**: Are API endpoints properly authenticated and checked against appropriate tenant/user permissions? Is there Broken Object Level Authorization (BOLA/IDOR)?
- **Secrets & Data Privacy**: Ensure no hardcoded API keys, JWT secrets, passwords, or PII logged in plain text.
- **Input Validation & Sanitization**: Are request payloads validated at boundaries using strict schemas (e.g., Pydantic models, Zod schemas)?
- **Resource Limits & DoS Vectors**: Are timeouts configured for external HTTP/LLM calls? Are file uploads validated for size and MIME type?

### 3. 🧹 Clean Code & Engineering Best Practices
- **SOLID, KISS & DRY**: Is code readable and self-documenting? Are function signatures concise and clear?
- **Error Handling & Resilience**:
  - Are exceptions caught specifically rather than broad `except Exception: pass`?
  - Does the system fail gracefully with informative error responses or fallback states?
  - Is context preserved when re-raising exceptions?
- **Resource Management**: Are database sessions, file handles, network streams, and subprocesses properly closed or used within context managers (`with` / `async with`)?
- **Logging & Observability**: Is logging structured, meaningful, and configured at appropriate log levels (`DEBUG`, `INFO`, `WARNING`, `ERROR`)?

### 4. 🧩 Reusable Code & Component Architecture
- **Duplication Detection**: Has code been copied and pasted instead of utilizing or extending existing utilities, services, or UI components?
- **Design System Adherence**: In frontend code, are existing design tokens (CSS/SCSS variables, theme tokens) and shared UI components reused?
- **Right Abstraction Level**: Avoid premature over-engineering, but extract shared domain helpers when common logic appears in multiple places.

### 5. 🧪 Test Coverage & Edge Cases
- **Test Completeness**: Are new endpoints, domain services, or stateful UI flows accompanied by automated unit or integration tests?
- **Boundary & Edge Conditions**:
  - `None`, `null`, `undefined`, empty strings, empty arrays/collections.
  - Off-by-one errors, zero division, negative values, extreme input lengths.
  - Unicode/special characters in strings.
  - Network timeouts, external API failure, and malformed external/LLM JSON responses.
- **Test Quality**: Do tests assert specific outcomes and invariants rather than merely asserting "no exception raised"? Are mocks realistic?

### 6. 💼 Business Logic & Domain Correctness
- **Domain Invariants**: Does the code faithfully implement the intended business rules without subtle logic inversions or missed requirements?
- **Data Integrity & Migrations**: Are database schema changes accompanied by reversible, safe migrations? Are defaults and foreign key cascades safe?
- **Backward Compatibility**: Do API changes break existing mobile/web clients or public consumers?

---

## Step-by-Step Review Workflow

```
┌────────────────────────────────────────────────────────┐
│ STEP 1: Branch & Diff Discovery                       │
│ - Pick the target branch and its base branch           │
│ - Diff from their merge base, plus uncommitted work    │
└──────────────────────────┬─────────────────────────────┘
                           │
                           ▼
┌────────────────────────────────────────────────────────┐
│ STEP 2: Contextual Code Inspection                     │
│ - Read full files for modified/added source files       │
│ - Trace call sites, dependencies, routes & models      │
└──────────────────────────┬─────────────────────────────┘
                           │
                           ▼
┌────────────────────────────────────────────────────────┐
│ STEP 3: Multi-Pillar Deep Dive                         │
│ - Evaluate code against all 6 pillars                  │
│ - Formulate categorized findings with severity tags    │
└──────────────────────────┬─────────────────────────────┘
                           │
                           ▼
┌────────────────────────────────────────────────────────┐
│ STEP 4: Run the Repository's Checks                    │
│ - Run the repo's checks unless told not to             │
└──────────────────────────┬─────────────────────────────┘
                           │
                           ▼
┌────────────────────────────────────────────────────────┐
│ STEP 5: Generate Senior Code Review Report             │
│ - Output structured report with executive summary,     │
│   verdict, line-by-line critiques, and diff fixes      │
└────────────────────────────────────────────────────────┘
```

### Step 1: Branch & Diff Discovery
Never assume the base is `main`. Run the commands from the folder being reviewed; inside a worktree, git uses that worktree's checkout.

1. **Pick the target**: the branch the user named, otherwise the current one:
   ```bash
   git branch --show-current   # empty in detached HEAD: use HEAD
   ```
2. **Pick the base** (a branch or a commit), taking the first that works, and say in the report which one you used:
   1. The base the user named.
   2. The target's pull request base, if it has one: `gh pr view <target> --json baseRefName -q .baseRefName` (skip this if `gh` is missing or there's no PR).
   3. The remote's default branch: `git symbolic-ref --short refs/remotes/origin/HEAD`.
   4. `main`, then `master`, if they exist (`git rev-parse --verify -q <name>`).
3. **Get the changes** from the merge base, so commits made on the base after the branch was cut don't show:
   ```bash
   git merge-base <base> <target>
   git diff --stat <base>...<target>
   git diff <base>...<target>
   ```
   The three dots diff from the merge base, in any shell. If the merge base isn't the base you picked (a named commit that isn't an ancestor of the target), say so in the report.
4. **If the target is the current checkout** (`git rev-parse <target>` equals `git rev-parse HEAD`), also review uncommitted work:
   ```bash
   git status --short
   git diff
   git diff --cached
   ```

### Step 2: Contextual Code Inspection
- For every modified or newly created file, read it in full context. In a large file with a small change, read the changed region and everything it touches, not the whole file.
- Check callers, imports, schemas, database models, and route definitions to verify end-to-end correctness.

### Step 3: Deep Pillar Analysis & Severity Classification
Classify every issue using standard severity levels:

| Tag | Severity | Definition & Action |
| :--- | :--- | :--- |
| 🔴 `critical` | Broken or exploitable now | Must be fixed before merging. Security flaws, data loss, crashes, breaking changes. |
| 🟠 `high` | Likely to break | Fix before merging. Unhandled edge cases on a real code path, race conditions, wrong business logic. |
| 🟡 `medium` | Worth fixing | Recommended. Missing tests on complex logic, slow paths, fragile design. |
| 🔵 `low` | Polish | Optional. Naming, small duplication, documentation gaps, small refactors. |

This is [the shared scale](../skill-review/references/skill-rules.md). Praise isn't a severity: put it in the "Strengths" section of the report.

**The verdict follows from the findings:** any `critical` or `high` → ❌ changes requested; only `medium` or `low` → ⚠️ approved with suggestions; none → ✅ approved.

### Step 4: Run the Repository's Checks
Run the repository's configured checks (e.g., `pytest`, `npm test`, `npm run lint`, its CI commands) unless the user says not to, or they would change tracked files or anything outside the repo (gitignored caches and build output are fine). List every check as run (with its result) or skipped (with why) in the report.

### Step 5: Generate the Senior Code Review Report
Deliver a structured review using the standard template below. If these instructions themselves are unclear or wrong (for example when reviewing this skill), list that after the report under "Skill notes", not as findings.

---

## Senior Code Review Report Template

```markdown
# 📋 Senior Engineer Code Review: [Branch Name or Feature Summary]

## 1. Executive Summary & Verdict

- **Overall Verdict**: [ ✅ APPROVED | ⚠️ APPROVED WITH SUGGESTIONS | ❌ CHANGES REQUESTED ], with the reason in a few words (e.g. "1 high finding").
- **Findings**: `N critical, N high, N medium, N low`
- **Summary**: 2-3 sentence high-level assessment of the changes, architectural impact, and overall quality.

---

## 2. Change Summary & Scope
- **Compared**: `<target>` against `<base>` (how the base was picked), plus uncommitted changes if any
- **Checks run / skipped**: e.g. `pytest` 42/42 pass; lint not run (no config). A skipped check is never "verified".
- **Files Changed**: `X files (+Y lines, -Z lines)`
- **Key Modules Affected**: (e.g., `src/services/`, `src/components/`, `db/models.py`)
- **Primary Objective**: Brief recap of what this branch accomplishes.

---

## 3. Detailed Findings by Pillar

Within each pillar, list findings most severe first. Write "No findings." under a pillar with none.

### 🏗️ Architecture & System Design
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.py:L12-L34]`: **[Issue Title]**
  - **Context & Impact**: Why this is an issue and how it impacts scalability or maintainability.
  - **Recommendation**:
    ```python
    # Proposed refactored code / snippet
    ```

### 🛡️ Security & Vulnerability Analysis
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.py:L50-L65]`: **[Issue Title]**
  - **Context & Impact**: Explanation of the security vulnerability or attack vector.
  - **Recommendation**:
    ```python
    # Safe implementation
    ```

### 🧹 Clean Code, Error Handling & Best Practices
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.tsx:L20-L40]`: **[Issue Title]**
  - **Context & Impact**:
  - **Recommendation**:

### 🧩 Reusability & Shared Patterns
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.tsx:L10-L25]`: **[Issue Title]**
  - **Context & Impact**: Opportunities to reuse existing utilities, design tokens, or components.
  - **Recommendation**:

### 🧪 Test Coverage & Edge Cases
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.py:L80-L95]`: **[Issue Title]**
  - **Context & Impact**: Unhandled edge cases (e.g. empty lists, null values, timeout failures) or missing test suites.
  - **Recommendation**: Suggested test case or defensive check.

### 💼 Business Logic & Domain Correctness
- [ ] 🔴/🟠/🟡/🔵 **`critical|high|medium|low`** `[path/to/file.py:L100-L120]`: **[Issue Title]**
  - **Context & Impact**: Business rule alignment, data consistency, migration safety.
  - **Recommendation**:

---

## 4. Strengths
- Highlight 2-3 specific aspects done exceptionally well (e.g., clean typing, thoughtful error messaging, modular abstractions).

---

## 5. Tests to Add

- [ ] Add unit test for edge case X... (the tests that would catch section 3's findings, plus other gaps. A missing test that matters is also a finding in section 3, with its severity; the fixes themselves aren't repeated here.)

---

## 6. Next Step & Limits
- **Next step**: the decision left to the user. Offer actions (apply the fixes, add the tests); don't take them.
- **Limits**: what wasn't checked or verified, in one line.
```

---

## Error recovery

| Failure | Fix |
|---|---|
| No base found by any rule in Step 1 | Ask the user which branch this one was cut from. |
| `git merge-base` finds nothing (unrelated histories, shallow clone) | Run `git fetch --unshallow` or fetch the base branch, then retry. If that fails, ask the user for the base commit. |
| The named target branch doesn't exist locally | Try `origin/<target>` after `git fetch`. If it isn't there either, ask the user. |
| Not a git repository | Ask the user which files or diff to review. |
| The target is the base itself, or the branch diff is empty | Review the uncommitted changes. If there are none, ask the user for a base commit to review recent work, offering the last few commits (`git log --oneline -n 10`) or `@{upstream}` if the branch is ahead of it. |
| The diff is too large to read in full | Review by `--stat`, highest-risk files first (auth, data, money, public APIs), and say in the report which files were skimmed. |
| Tests or build can't run here (Step 4) | Say so in the report. Don't mark the change as verified. |

---

## Repository-Specific Context

Before concluding a review, check the active repository's local conventions if present (such as `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, design-system tokens, or workspace-specific rules/skills) so architectural, localization, and styling checks align with the codebase's own standards.
