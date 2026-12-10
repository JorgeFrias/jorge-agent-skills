---
name: code-refactor-srp-dry
description: Scan entire projects or target modules to identify, rank, decompose, and consolidate monolithic functions, high cyclomatic complexity, and duplicated code into clean SRP helpers and unified DRY abstractions without breaking interfaces or behavior.
---

# SRP & DRY Refactoring Skill (Single Responsibility & Don't Repeat Yourself)

This skill guides the agent in systematically diagnosing, decomposing, and consolidating monolithic, multi-responsibility, or duplicated Python, Swift, JavaScript or TypeScript code into clean, modular, and maintainable functions.

The core objective is to achieve **high cohesion, loose coupling, minimal cyclomatic complexity, and zero code duplication** while guaranteeing **100% backward compatibility and test stability**.

---

## The Refactoring Philosophy

1. **Target Highest-Leverage Hotspots First**: Refactor proactively by scanning the codebase for functions with high cyclomatic complexity, excessive line counts, and cross-file code clones before doing targeted surgery.
2. **One Function, One Reason to Change**: A function should either coordinate high-level steps (orchestration) or perform a single atomic operation (computation, predicate, or transformation)—never both.
3. **Behavioral Invariance**: Never alter external behavior, public function signatures, side-effect semantics (in-place mutation vs. copy), or error contracts during an architectural refactoring.
4. **Continuous Test Verification**: Run automated tests before any modification, after every isolated extraction, and after final consolidation.
5. **Measured Improvement**: Use AST-based line count, cyclomatic complexity, and duplicate block metrics to quantify progress rather than relying on subjective impression.

---

## The 4-Stage Refactoring Cycle

```mermaid
graph TD
    subgraph Stage 0: Project-Wide Discovery & Triage
        P1[Run Project Scanner] --> P2[Rank Hotspots by Priority Score]
        P2 --> P3[Select Target Module or Clone Cluster]
    end

    subgraph Stage 1: Diagnosis & Measurement
        P3 --> A[Run AST Line Profiler on Target]
        A --> B[Catalog Responsibilities & Complexity]
        B --> C[Identify Parallel & Duplicate Paths]
    end

    subgraph Stage 2: SRP Decomposition
        C --> D[Extract Pure Predicates & Guards]
        D --> E[Extract Adapters & Field Accessors]
        E --> F[Extract Single-Domain Cleaners]
        F --> G[Reduce Parent to High-Level Orchestrator]
        G --> H[Verify Tests Pass]
    end

    subgraph Stage 3: DRY Consolidation
        H --> I[Unify Parallel Data Structures]
        I --> J[Consolidate Loop & Filter Patterns]
        J --> K[Re-run Scanner & Full Test Suite]
    end
```

---

## Companion Scripts

This skill bundles two utilities inside its own directory. Both handle **Python** (`ast`), **Swift** (`.swift` files, parsed by the dependency-free [swift_analyzer.py](./scripts/swift_analyzer.py)) and **JavaScript / TypeScript** (`.js .jsx .mjs .cjs .ts .tsx .mts .cts`, parsed by the dependency-free [js_analyzer.py](./scripts/js_analyzer.py)):
- [scan_project.py](./scripts/scan_project.py) — project-wide SRP & DRY hotspot scanner
- [measure_function_lengths.py](./scripts/measure_function_lengths.py) — per-file/per-directory line count profiler

Swift notes: functions are `func`, `init`, `deinit`, `subscript` and computed properties; complexity counts `if`/`guard`/`for`/`while`, switch `case`s, `catch`, `&&`, `||`, `??` and the ternary. Use `--lang swift` to skip other languages, `--skip-view-builders` to leave SwiftUI bodies and other `some View` builders out of the SRP numbers (they're still checked for duplicates), and `--min-duplicate-lines 4` to catch short repeated SwiftUI blocks.

JavaScript / TypeScript notes: functions are `function` declarations, class and object methods, and named arrow functions (`const f = () => ...`, class fields `handle = () => ...`). Anonymous callbacks (`arr.map(x => ...)`, `useEffect(() => ...)`) count toward the enclosing function. Complexity counts `if`/`for`/`while`, switch `case`s, `catch`, `&&`, `||`, `??` and the ternary. `*.d.ts`, `*.min.js`, `*.test.*`, `*.spec.*` and `__tests__/` are handled like Python test files and generated code. Use `--lang js` for both languages, or `--lang javascript` / `--lang typescript` for one.

In the commands below, replace `<skill-dir>` with the directory containing this `SKILL.md` (for example, `~/.claude/skills/code-refactor-srp-dry` in Claude Code or `~/.gemini/config/skills/code-refactor-srp-dry` in Antigravity).

---

## Stage 0: Project-Wide Discovery & Opportunity Triage

Before refactoring an individual file, run the whole-project scanner to uncover the largest architectural liabilities, hotspots, and duplicate patterns across the repository.

### 1. Run the Project Scanner

Execute [scan_project.py](./scripts/scan_project.py) from the target repository root:

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
# Full codebase scan (prioritizing top 10 hotspot files and functions)
python3 <skill-dir>/scripts/scan_project.py

# Focused scan on a target directory excluding tests
python3 <skill-dir>/scripts/scan_project.py <target_dir>/ --exclude-tests --top 10

# Markdown audit report for PRs or artifacts: save the output as refactoring_opportunities.md with your
# file-writing tool, not a shell `>` (Windows PowerShell 5.1 re-encodes redirected output)
python3 <skill-dir>/scripts/scan_project.py <target_dir>/ --exclude-tests --format markdown

# Programmatic JSON output for tool integration
python3 <skill-dir>/scripts/scan_project.py <target_dir>/ --format json

# Swift / iOS app, lenient on SwiftUI bodies, catching short view duplicates
python3 <skill-dir>/scripts/scan_project.py App/ --lang swift --exclude-tests --skip-view-builders --min-duplicate-lines 4

# React / Node project, JavaScript and TypeScript only
python3 <skill-dir>/scripts/scan_project.py src/ --lang js --exclude-tests
```

### 2. Metrics & Detection Capabilities

The project scanner computes multi-dimensional health metrics across every Python, Swift, JavaScript and TypeScript file:

| Metric | Target / Threshold | Why It Matters |
|---|---|---|
| **Function Length** | $\le 25$ lines (`--max-lines`) | Bloated functions almost always mix orchestration, business rules, and low-level data transformation. |
| **Cyclomatic Complexity (CC)** | $\le 8$ (`--max-complexity`) | Measures independent execution paths (`if`, `for`, `while`, `except`, `assert`, boolean operators). High CC indicates high bug risk and poor testability. |
| **Parameter Count** | $\le 6$ (`--max-params`) | Functions with 7+ parameters usually lack proper data models (e.g. dataclass / Pydantic) or perform multiple distinct actions. |
| **Duplicate Code Blocks** | $\ge 6$ lines (`--min-duplicate-lines`) | Uses normalized line-window hashing (ignoring comments/whitespace) to detect identical or near-identical logic duplicated across files. Byte-identical files (intentional copies of a shared helper) are folded into one entry with `(+N identical copies)` and are not reported as duplicates. |
| **Repeated Literal Collections** | 3+ string tuples | Identifies identical schema lists or constants repeated in multiple modules instead of a shared constant. |
| **Refactoring Priority Score** | Weighted composite score | Combines line violations, complexity overage, duplicate lines, and function count to rank files in order of refactoring urgency. |

### 3. Opportunity Prioritization Matrix

When evaluating scanner output, prioritize candidates using this decision matrix:

| Severity | Criteria | Characteristics | Recommended Action |
|---|---|---|---|
| **`high`** | Score > 100, CC > 15, Lines > 80 | High-churn business orchestrator, massive branching, difficult to test. | Full 3-stage SRP decomposition into dedicated domain services and helpers. |
| **`medium`** | Multi-file Clones ($\ge 10$ lines) | Identical logic duplicated across 2+ sibling modules or blueprints. | Extract shared utility or base service into a common module (Stage 3). |
| **`low`** | Lines 30–60, CC $\le 8$ | Leaf functions with linear procedural steps or formatting loops. | Inline helper extraction (pure predicates, formatting helpers). |
| **Ignore (not reported)** | Test fixtures, DB migrations | Repetitive test setups or auto-generated database migration scripts. | Exclude with `--exclude-tests` or `--exclude versions`. |

Report each candidate with this severity ([the shared scale](../skill-review/references/skill-rules.md); `critical` is reserved for code that is broken now, which a refactoring scan never shows). Within a severity, order by the Refactoring Priority Score.

---

## Stage 1: Diagnosis & Responsibility Audit

### 1. Run AST Line Count Profiling
Execute [measure_function_lengths.py](./scripts/measure_function_lengths.py) to inspect the target file:
```bash
python3 <skill-dir>/scripts/measure_function_lengths.py <target_file.py> --max-lines 25
```
Any function exceeding 25 lines is an immediate candidate for SRP review.

### 2. Identify the 4 Classic SRP Violations
Inspect flagged functions for mixed concerns:
- **Schema Hardcoding**: Does the function body embed hardcoded tuples of attribute names (e.g. `["school", "degree", "field_of_study"]`) in multiple branches instead of module-level schema constants?
- **Mixed Abstraction Levels**: Does the function orchestrate top-level entity processing while also performing raw string manipulation, regex matching, or null checks inline?
- **Dual-Type Branching**: Does the function contain parallel blocks like `if isinstance(item, dict): ... else: ...` where the same logical operations are duplicated with `.get()` vs `getattr()`?
- **Repetitive Filter/Clean Loops**: Does the function repeat similar loop patterns (e.g. checking placeholder tokens, stripping strings, pruning empty lists) across different entity sections?

---

## Stage 2: Single-Responsibility Extraction

Decompose bloated functions into atomic, single-purpose units. Each extracted function should ideally be **$\le 15$ lines**.

### Classification of Extracted Helpers

#### 1. Pure Predicates ($\le 5$ lines)
Extract boolean conditions into self-documenting functions:
```python
def _is_valid_text(value: Any) -> bool:
    """Check if a value is a non-empty string and not a placeholder."""
    return bool(value and isinstance(value, str) and not is_placeholder_text(value.strip()))
```

#### 2. Field Accessors / Adapters (10–15 lines)
When a function must handle both ORM models and dictionary payloads, do not duplicate business logic. Implement a lightweight uniform accessor:
```python
class _FieldAccessor:
    """Uniform accessor for either dictionary payloads or ORM model instances."""
    def __init__(self, target: Any):
        self._target = target
        self._is_dict = isinstance(target, dict)

    def get(self, field: str, default: Any = None) -> Any:
        return self._target.get(field, default) if self._is_dict else getattr(self._target, field, default)

    def set(self, field: str, value: Any) -> None:
        if self._is_dict:
            self._target[field] = value
        else:
            setattr(self._target, field, value)
```

#### 3. Domain Entity Transformers ($\le 15$ lines)
Isolate transformations for specific sub-entities (e.g., education, experience, project):
```python
def normalize_education_entry(entry: Any) -> Any:
    """Sanitizes education entry fields and clears placeholder values."""
    accessor = _FieldAccessor(entry)
    _blank_placeholder_fields(accessor, EDUCATION_FIELDS)
    return entry
```

#### 4. Orchestrators ($\le 25$ lines)
The top-level function delegates work cleanly without knowing the low-level field mutations:
```python
def sanitize_resume_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level orchestrator: delegates sanitization to domain-specific helpers."""
    if not isinstance(payload, dict):
        return payload

    _normalize_section(payload, "personal_info", normalize_personal_info)
    _normalize_list_section(payload, "education", normalize_education_entry)
    _normalize_list_section(payload, "experience", normalize_experience_entry)
    _normalize_list_section(payload, "projects", normalize_project_entry)
    return payload
```

---

## Stage 3: DRY Consolidation & Polymorphism

Once functions have single responsibilities, look across the helpers to eliminate structural duplication:

### 1. Unify Repeated Loops into General Primitives
If multiple entities blank out placeholder tokens over a list of fields, extract a shared helper:
```python
def _blank_placeholder_fields(accessor: _FieldAccessor, fields: tuple[str, ...]) -> None:
    for field in fields:
        val = accessor.get(field)
        if val and is_placeholder_text(str(val)):
            accessor.set(field, "")
```

### 2. Consolidate Collection Filtering
If descriptions, highlights, and bullet lists all filter non-empty or valid strings, share a single list comprehension:
```python
def _filter_valid_strings(items: Iterable[Any]) -> list[str]:
    return [str(item).strip() for item in items if _is_valid_text(item)]
```

### 3. Centralize Field Metadata
Declare entity field tuples once at module scope:
```python
PERSONAL_INFO_FIELDS = ("name", "email", "phone", "linkedin", "github", "location", "website")
EDUCATION_FIELDS = ("school", "degree", "field_of_study", "location", "start_date", "end_date", "gpa")
EXPERIENCE_FIELDS = ("title", "company", "location", "start_date", "end_date")
PROJECT_FIELDS = ("name", "role", "url", "start_date", "end_date")
```

---

## Refactoring Invariant Checklist

Before declaring the refactoring complete, verify:

- [ ] **Public Signatures Unchanged**: All existing public functions accept the exact same parameter types, names, and defaults.
- [ ] **Return Value Parity**: Functions return identical data structures (same keys, types, null vs empty string behavior).
- [ ] **Mutation Semantics**: If the original code modified input dictionaries or ORM instances in-place, the refactored code retains that behavior.
- [ ] **No Dead Code**: Obsolete helper branches and unused imports are pruned.
- [ ] **AST Threshold Met**: Re-running [measure_function_lengths.py](./scripts/measure_function_lengths.py) shows all functions under the target line count (e.g. $\le 25$).
- [ ] **100% Test Pass Rate**: Full unit and integration test suites pass without regression.

---

## Step-by-Step Execution Workflow

1. **Project Discovery & Target Triage (Stage 0)**:
   - Run `python3 <skill-dir>/scripts/scan_project.py <target_dir>/ --exclude-tests --top 10`.
   - Identify the top priority hotspot files (highest Refactoring Priority Score) or duplicate clone clusters.
   - Choose a target file or module with high business impact and test coverage.
2. **Baseline Assessment (Stage 1)**:
   - Run the repository's test suite (`pytest`, `npm test` or the project's test runner) to confirm current green state.
   - Run `python3 <skill-dir>/scripts/measure_function_lengths.py <target_file.py>`.
   - Audit function cyclomatic complexity and catalog distinct responsibilities.
3. **Design Helpers & Schemas (Stage 2)**:
   - Identify shared data structures (`dict` vs model).
   - Define module-level constants for schemas/field tuples.
   - Draft uniform accessors and pure boolean predicates.
4. **Refactor Iteratively (Stage 2)**:
   - Extract one helper at a time ($\le 15$ lines each).
   - Replace inline code in the target function with calls to the helper.
   - Reduce top-level functions to clean, high-level orchestrators ($\le 25$ lines).
   - Run tests immediately after each extraction.
5. **Consolidate Duplication (Stage 3)**:
   - Scan adjacent functions in the module or sibling modules identified by [scan_project.py](./scripts/scan_project.py).
   - Replace duplicate logic with the newly extracted shared helpers or base utilities.
   - Run tests.
6. **Final Audit & Verification**:
   - Re-run `python3 <skill-dir>/scripts/measure_function_lengths.py <target_file.py>`.
   - Re-run `python3 <skill-dir>/scripts/scan_project.py <target_directory>`.
   - Verify health score improvement and that all functions meet AST thresholds.
   - Run complete test suite to guarantee 100% backward compatibility and test stability.

---

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Run the same command with `python` or `py -3`. If neither works, ask the user to install Python 3. Never guess what the script would have output. |
| `Path '<path>' does not exist` / `Path not found` | Check the path from the current directory, or pass an absolute path. |
| The project isn't Python, Swift, JavaScript or TypeScript | Tell the user the scanners only read those languages. Apply the stages by hand. |
| `measure_function_lengths.py` exits 1 | That only means some functions are over `--max-lines`. Read the list; it isn't an error. |
| `Error parsing <file>` | The file has a syntax error or newer syntax than the running Python supports. Run it with the project's Python. |
| A JS/TS function's line range runs past its real end, or a function is missing | An apostrophe in JSX text or an unusual regex hid a bracket. Read the function in the file and judge it by hand; don't refactor on that number alone. |
| `No module named pytest` when running the tests | The suite may be unittest: run `python3 -m unittest discover -p 'test_*.py'` from the tests' folder. Ask the user before installing pytest. |
| A file shows `(+N identical copies)` | The copies are byte-identical, so they are counted once. If the repo keeps them in sync on purpose (each skill or package must stand alone), leave them; otherwise suggest one shared module. Change every copy together. |
| The project has no tests | Write characterization tests for the target function before extracting anything, or ask the user before refactoring untested code. |
| Tests fail after an extraction | Revert that one extraction with `git restore <file>`, then redo it smaller. Never change a test to fit the refactor. |
