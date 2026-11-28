---
name: code-review
description: Perform a comprehensive, senior-level code review of changes on the current git branch, evaluating architecture, security, clean code practices, reusability, test coverage, edge cases, and business logic integrity.
---

# Senior Software Engineer Code Review Skill

This skill guides the agent in executing high-caliber, senior-level code reviews on the current branch. As a Senior/Staff Software Engineer, the goal is not only to spot syntax flaws, but to evaluate system longevity, architectural soundness, security vulnerabilities, edge-case resilience, test adequacy, and code reusability while providing constructive, actionable feedback.

---

## The Senior Review Philosophy

1. **Systems Thinking over Line-by-Line Reading**: Never review diff hunks in isolation. Understand the surrounding module, caller hierarchy, database models, and downstream effects.
2. **Pragmatic Rigor**: Distinguish critical architectural and security blockers from minor stylistic nitpicks.
3. **Constructive & Actionable**: Every identified issue must explain **why** it is a problem and provide a concrete, copy-paste ready solution or diff.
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
│ - Identify base branch (main/master/develop)           │
│ - Run git diff to gather all committed & staged changes│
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
│ STEP 4: Automated Sanity Verification                  │
│ - Run test suite & linters (if applicable/requested)   │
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
Execute git commands to inspect the branch status:
1. Identify current branch and base branch:
   ```bash
   git branch --show-current
   ```
2. Determine merge base against `main` (or `master`/target branch):
   ```bash
   git merge-base main HEAD
   ```
3. Get the list of modified files and statistics:
   ```bash
   git diff --stat $(git merge-base main HEAD)..HEAD
   git status --short
   ```
4. Extract the full diff:
   ```bash
   git diff $(git merge-base main HEAD)..HEAD
   ```
   *(Also check unstaged/staged working tree changes `git diff` / `git diff --cached` if working with uncommitted edits).*

### Step 2: Contextual Code Inspection
- For every modified or newly created file, read the entire file or relevant sections in full context.
- Check callers, imports, schemas, database models, and route definitions to verify end-to-end correctness.

### Step 3: Deep Pillar Analysis & Severity Classification
Classify every issue using standard severity levels:

| Tag | Severity | Definition & Action |
| :--- | :--- | :--- |
| 🔴 `[BLOCKER]` | Critical | Must be fixed before merging. Security flaws, data loss bugs, breaking architectural defects, crashes. |
| 🟡 `[MAJOR]` | High/Medium | Strongly recommended fix. Missing test coverage for complex logic, performance bottlenecks, unhandled edge cases. |
| 🔵 `[MINOR]` | Low | Polish & clean code. Code duplication, minor naming improvements, documentation gaps, small refactoring opportunities. |
| 🟢 `[PRAISE]` | Commendation | Highlight excellent craftsmanship, clean abstractions, thoughtful edge-case handling, or thorough tests. |

### Step 4: Verification (Optional / Targeted)
When relevant, run the repository's test suite or linters to verify there are no regressions (e.g., `pytest`, `npm test`, `npm run lint`, or the project's configured check commands).

### Step 5: Generate the Senior Code Review Report
Deliver a structured review using the standard template below.

---

## Senior Code Review Report Template

```markdown
# 📋 Senior Engineer Code Review: [Branch Name or Feature Summary]

## 1. Executive Summary & Verdict

- **Overall Verdict**: [ ✅ APPROVED | ⚠️ APPROVED WITH SUGGESTIONS | ❌ CHANGES REQUESTED ]
- **Risk Level**: [ LOW | MEDIUM | HIGH | CRITICAL ]
- **Summary**: 2-3 sentence high-level assessment of the changes, architectural impact, and overall quality.

---

## 2. Change Summary & Scope
- **Files Changed**: `X files (+Y lines, -Z lines)`
- **Key Modules Affected**: (e.g., `src/services/`, `src/components/`, `db/models.py`)
- **Primary Objective**: Brief recap of what this branch accomplishes.

---

## 3. Detailed Findings by Pillar

### 🏗️ Architecture & System Design
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.py:L12-L34]`: **[Issue Title]**
  - **Context & Impact**: Why this is an issue and how it impacts scalability or maintainability.
  - **Recommendation**:
    ```python
    # Proposed refactored code / snippet
    ```

### 🛡️ Security & Vulnerability Analysis
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.py:L50-L65]`: **[Issue Title]**
  - **Context & Impact**: Explanation of the security vulnerability or attack vector.
  - **Recommendation**:
    ```python
    # Safe implementation
    ```

### 🧹 Clean Code, Error Handling & Best Practices
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.tsx:L20-L40]`: **[Issue Title]**
  - **Context & Impact**:
  - **Recommendation**:

### 🧩 Reusability & Shared Patterns
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.tsx:L10-L25]`: **[Issue Title]**
  - **Context & Impact**: Opportunities to reuse existing utilities, design tokens, or components.
  - **Recommendation**:

### 🧪 Test Coverage & Edge Cases
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.py:L80-L95]`: **[Issue Title]**
  - **Context & Impact**: Unhandled edge cases (e.g. empty lists, null values, timeout failures) or missing test suites.
  - **Recommendation**: Suggested test case or defensive check.

### 💼 Business Logic & Domain Correctness
- [ ] 🔴/🟡/🔵/🟢 **[SEVERITY]** `[path/to/file.py:L100-L120]`: **[Issue Title]**
  - **Context & Impact**: Business rule alignment, data consistency, migration safety.
  - **Recommendation**:

---

## 4. Strengths & Commendations 🟢
- Highlight 2-3 specific aspects done exceptionally well (e.g., clean typing, thoughtful error messaging, modular abstractions).

---

## 5. Actionable Checklist for Merge Readiness

- [ ] **Must-Fix (Blockers)**:
  - [ ] Fix issue 1...
- [ ] **Recommended Improvements (Major/Minor)**:
  - [ ] Address suggestion 1...
- [ ] **Tests to Add / Run**:
  - [ ] Add unit test for edge case X...
```

---

## Error recovery

| Failure | Fix |
|---|---|
| `git merge-base main HEAD` fails (no `main`) | Use `master`, or the remote's default branch from `git symbolic-ref refs/remotes/origin/HEAD`. |
| Not a git repository | Ask the user which files or diff to review. |
| The branch diff is empty | Review `git diff` and `git diff --cached` instead. If those are empty too, tell the user there is nothing to review. |
| The diff is too large to read in full | Review by `--stat`, highest-risk files first (auth, data, money, public APIs), and say in the report which files were skimmed. |
| Tests or build can't run here (Step 4) | Say so in the report. Don't mark the change as verified. |

---

## Repository-Specific Context

Before concluding a review, check the active repository's local conventions if present (such as `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, design-system tokens, or workspace-specific rules/skills) so architectural, localization, and styling checks align with the codebase's own standards.
