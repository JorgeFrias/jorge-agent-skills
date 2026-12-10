---
name: code-analysis-test-coverage
description: Analyze test coverage across codebases, diagnose untested functions, branches, and failure modes, and propose structured testing schemas including happy path, integration, and edge cases.
---

# Test Coverage & Testing Schema Analyzer

This skill guides the agent in systematically diagnosing test coverage gaps, unexercised decision branches, missing error handling paths, and absent edge cases across Python and Swift codebases, and architecting robust, structured testing schemas.

The core objective is to move beyond superficial **line-coverage vanity metrics** to achieve **deep behavioral specification, branch completeness, edge-case resilience, and descriptive, self-documenting test suites**.

---

## The Testing Philosophy

1. **Multi-Dimensional Coverage Over Line Vanity**: Line coverage alone is deceptive—executing a line during a happy path does not verify decision branches, error states, or boundary limits. True quality requires auditing **function coverage, branch/decision coverage, and assertion sharpness**.
2. **Descriptive Names & Concise Rationale**: Every test name must tell a complete story:
   `test_<unit_or_action>_<scenario_or_input>_<expected_outcome>`
   Every test or parameterized case should feature a concise single-line `# Why: ...` comment explaining the boundary, invariant, or contract being protected.
3. **The 4-Tier Testing Schema**: Every non-trivial function or route requires a balanced testing schema:
   - **Tier 1 (Happy Path)**: Canonical inputs verifying core specifications and return contracts.
   - **Tier 2 (Error & Exception Paths)**: Negative inputs asserting exact `pytest.raises(...)` exceptions or HTTP 4xx/5xx status codes.
   - **Tier 3 (Edge Cases & Boundaries)**: Extremes ($0, \pm 1$, limits), `None`, empty strings `""`, whitespace, and empty collections.
   - **Tier 4 (Parameterized Matrices)**: Data-driven `@pytest.mark.parametrize` matrices covering equivalence partitions.
4. **Behavioral Invariants Over Internal Mocking**: Test observable behavior, data transformations, and contract agreements. Mock external I/O boundaries (networks, SMTP, payment gateways), but avoid mocking internal plumbing.
5. **Continuous Regression Anchoring**: Run tests before modifying logic, after each test extraction, and after refactoring to ensure 100% test suite stability.

---

## The 4-Stage Testing Improvement Cycle

```mermaid
graph TD
    subgraph Stage 0: Codebase-Wide Coverage & Inventory Audit
        P1[Run scan_test_coverage.py] --> P2[Map Production Code to Test Files]
        P2 --> P3[Measure Function, Branch & Assertion Ratios]
        P3 --> P4[Rank Hotspots by Test Deficit Score - TDS]
    end

    subgraph Stage 1: In-Depth Gap Diagnosis
        P4 --> A[Select Target Module or Endpoint]
        A --> B[Catalog Decision Guards & None Checks]
        B --> C[Identify Unexercised Raises & Error States]
    end

    subgraph Stage 2: Testing Schema Architecture
        C --> D[Run propose_test_schema.py]
        D --> E[Architect 4-Tier Schema: Happy, Error, Boundary, Matrix]
        E --> F[Generate Descriptive Names & Concise Why Comments]
    end

    subgraph Stage 3: Suite Fortification & Verification
        F --> G[Implement Tests with Strict Assertions]
        G --> H[Verify Mock Boundaries & Fixture Hygiene]
        H --> I[Run pytest Suite - Zero Regressions]
        I --> J[Re-run Scanner to Quantify TDS Drop]
    end
```

---

## Companion Scripts

This skill bundles two AST analysis utilities inside its own directory:
- [scan_test_coverage.py](./scripts/scan_test_coverage.py) — codebase-wide coverage & Test Deficit Score scanner (**Python and Swift**)
- [propose_test_schema.py](./scripts/propose_test_schema.py) — 4-tier testing schema generator (**Python and Swift**)

Swift files are parsed by the dependency-free [swift_coverage.py](./scripts/swift_coverage.py) and [swift_analyzer.py](./scripts/swift_analyzer.py) (shared with `code-refactor-srp-dry` and `code-analysis-structure`; keep all copies identical). Swift notes:
- **Units**: `func`, `init`, `subscript` and computed properties of types, plus top-level functions. Local functions and `deinit` are left out.
- **Tests**: XCTest `test*` methods (`XCTAssert*`, `XCTFail`, `XCTUnwrap`; `XCTAssertThrowsError` is the error-path test) and Swift Testing `@Test` functions (`#expect`, `#require`; `#expect(throws:)` is the error-path test, `@Test(arguments: ...)` is the parametrized matrix that clears `[MISSING_EDGE_CASES]`).
- **Test discovery**: without `--tests-dir`, any `*Tests.swift` / `*Test.swift` file or file inside a `*Tests/` folder (`MyAppTests/`, `MyAppUITests/`, SwiftPM `Tests/`) under the working directory or target. Run from the repository root. Discovery never descends into `.claude/` or into a folder with its own `.git` (agent worktrees, other clones, submodules), whose copies would multiply every test count; pass `--tests-dir` to pin the location exactly.
- **Matching**: camelCase names (`testDiscountedThrowsWhenEmpty`), calls and member access (`sut.total`), and for `init`, construction of the type (`Cart(...)`).
- **Guards**: optional binding (`if let`/`guard let`), `== nil`, `.isEmpty`, `== 0`, `== ""`, and spaced `<`, `<=`, `>`, `>=` (generic `<T>` is ignored). `throw` statements are the raises.
- Use `--lang swift` to skip other languages and `--skip-view-builders` to leave SwiftUI `body` and other `some View` builders out (they are usually covered by UI or snapshot tests).
- **Schema generation**: for a `.swift` file, `propose_test_schema.py` emits Swift Testing code (`@Test`, `#expect`, `@Test(arguments:)`) by default, or XCTest with `--swift-style xctest` (the matrix becomes a loop over a case table). Calls use the real argument labels, `try`/`await` as the signature requires, `Type(...)` for `init` and plain member access for computed properties. Values it can't know are Xcode placeholders (`<#Int#>`, `<#Cart instance#>`), which Xcode highlights so you can tab through and fill them. `@testable import` uses `--module`, or a guess from the layout: SwiftPM `Sources/<Target>/`, the folder named like the `.xcodeproj` beside it (`App/PasswordManager.xcodeproj` + `App/PasswordManager/...` gives `PasswordManager`), else the folder next to any `.xcodeproj`. `--function` accepts `name` or `Type.name`.
- **Private members** are never proposed: `@testable import` reaches `internal`, not `private`, so they are tested through their callers.
- **Functions without arguments** (`returnAllCards()`, computed properties) get a state-based plan instead of input-based tiers: populated state, an unreadable entry, empty state, and a matrix whose rows build instances through `@Sendable` closures (`{ @Sendable in <#Database empty#> }`), so class types work under Swift 6.

Python notes:
- **Test discovery**: without `--tests-dir`, `tests/`, `test/`, `api/tests/` and `Scripts/tests/` under the working directory, plus every `test_*.py` / `*_test.py` file (and any file in a `tests/` or `test/` folder) under the target, so tests kept beside the code are found.
- **Matching**: a test counts for a function when it calls it as `module.func()`, or when it imports the function's module (or is named `test_<module>.py`, or imports no scanned module and sits in the same folder) and either calls `func()` or is named `test_<func>...`. A test name alone never credits a same-named function in another module, and calls on imported modules (`os.walk()`, `ast.walk()`) never resolve to a local function.
- **pytest and unittest**: both are read. `self.assert*` calls count as assertions, `self.assertRaises` / `pytest.raises` as the error-path test, and `self.subTest` / `@pytest.mark.parametrize` as the case matrix.

In the commands below, replace `<skill-dir>` with the directory containing this `SKILL.md` (for example, `~/.claude/skills/code-analysis-test-coverage` in Claude Code or `~/.gemini/config/skills/code-analysis-test-coverage` in Antigravity).

---

## Stage 0: Project-Wide Coverage & Opportunity Triage

Before writing or refactoring tests for an individual file, run the whole-codebase scanner to uncover the largest untested liabilities, unexercised branches, and highest-risk surfaces across the repository.

### 1. Run the Codebase Scanner

Execute [scan_test_coverage.py](./scripts/scan_test_coverage.py) from the target repository root:

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
# Full codebase scan (prioritizing top 10 test deficit hotspots)
python3 <skill-dir>/scripts/scan_test_coverage.py <target_dir>/ --top 10

# Scan with explicit test directory mapping
python3 <skill-dir>/scripts/scan_test_coverage.py <target_dir>/ --tests-dir <tests_dir> --top 15

# Markdown audit report for PRs, issues, or artifacts: save the output as test_coverage_audit.md with your
# file-writing tool, not a shell `>` (Windows PowerShell 5.1 re-encodes redirected output)
python3 <skill-dir>/scripts/scan_test_coverage.py <target_dir>/ --format markdown

# Programmatic JSON output for tool integration
python3 <skill-dir>/scripts/scan_test_coverage.py <target_dir>/ --format json

# Swift: reconcile with Xcode's executed coverage
xcodebuild test -scheme <Scheme> -destination '<destination>' -enableCodeCoverage YES -resultBundlePath build/Tests.xcresult
python3 <skill-dir>/scripts/scan_test_coverage.py MyApp/ --lang swift --skip-view-builders --xcresult build/Tests.xcresult

# Swift / iOS app (run from the repo root so sibling MyAppTests/ is found)
python3 <skill-dir>/scripts/scan_test_coverage.py MyApp/ --lang swift --skip-view-builders --top 15
```

### Credit Through Callers & Executed Coverage

Static matching only sees what a test calls directly, so after matching the scanner credits functions reached from tested functions (transitively, resolving calls conservatively: same type, then same file, then a project-wide unique name):
- `[COVERED_VIA_CALLERS]`: no direct test, but a tested caller reaches it; the report lists the callers (`via: ...`) and the function inherits their tests.
- `[NO_DIRECT_TEST]`: added when such a function is not private (Swift `private`/`fileprivate`, Python `_name`); it is capped at `PARTIALLY_TESTED` because public API deserves its own test. Private helpers can reach `TESTED` this way, since callers are the only way to test them.

For Swift, pass `--xcresult <bundle.xcresult>` (from a run with code coverage on, or the JSON from `xcrun xccov view --report --json`) to reconcile with what actually ran:
- `[EXECUTED_ONLY]`: the tests executed it but no test targets it; status rises from `UNTESTED` to `PARTIALLY_TESTED`.
- `[NOT_EXECUTED]`: static matching claimed a test, but the run executed 0% of it; status drops to `UNTESTED`.
- Executed line coverage also lowers the Test Deficit Score, and the report shows it per hotspot.

For Python, measure what the tests executed with `coverage.py` when it is installed, or the standard library `trace` module when it isn't, and compare the missed lines with the hotspots by hand (the scanner reads only Xcode coverage):

```bash
# coverage.py (pip install coverage); use `-m pytest` instead of `-m unittest discover` for pytest suites
python3 -m coverage run --branch -m unittest discover -p 'test_*.py'
python3 -m coverage report -m

# No coverage.py: the stdlib trace module writes <module>.cover files marking unexecuted lines with >>>>>>
python3 -m trace --count --missing --summary -C .trace-coverage --module unittest discover -p 'test_*.py'
```

The `trace` summary also lists standard-library modules; read only the project's. A function the scanner marks `TESTED` whose lines show as missed is matched by name only: treat it as `UNTESTED`. Delete `.trace-coverage/` afterwards.

### 2. Metrics & Detection Capabilities

The coverage scanner computes multi-dimensional quality metrics across every production file:

| Metric | Target / Threshold | Why It Matters |
|---|---|---|
| **Function Test Ratio** | $\ge 85\%$ | Measures the proportion of production functions and route endpoints with at least one dedicated test. |
| **Branch Points** | Tested $\ge 80\%$ | Decision points (`if`, `elif`, `match`, `for`, `while`, `try/except`, `raise`, `BoolOp`). High branch volume with low assertions represents high bug risk. |
| **Assertion Density** | $\ge 2.0$ asserts/branch | Tests that run code without verifying assertions provide vanity coverage without regression safety. |
| **Raised Exception Contracts** | $100\%$ checked | Every explicit `raise` in production code must have a corresponding test checking `pytest.raises`. |
| **Test Deficit Score (TDS)** | Lower is better | Weighted composite score combining Cyclomatic Complexity, line count, unexercised branches, and domain criticality (auth, billing, routes score higher). |

### 3. Hotspot Prioritization Decision Matrix

When evaluating scanner output, prioritize candidates using this decision matrix:

| Severity | Criteria | Characteristics | Recommended Action |
|---|---|---|---|
| **`high`** | Score $> 80$, Status: `UNTESTED`, Routes / Auth / Billing | Public attack surfaces, money/access logic with zero tests. | Full 4-tier testing schema architecture (Stage 2). |
| **`medium`** | Multi-branch functions with `[MONO_FIXTURE]` or `[MISSING_ERROR_PATH]` | Tested with only 1 scalar input; untested exception paths. | Parameterized `@pytest.mark.parametrize` matrix and error contract tests. |
| **`low`** | Leaf functions with `[MISSING_EDGE_CASES]` | Missing boundary value tests ($0, \pm 1$, `None`, empty string). | Add targeted boundary & null-safety unit tests. |
| **Ignore (not reported)** | Simple getters, dataclass boilerplate, DB migrations | Pure data containers or generated code. | Exclude or maintain baseline regression test. |

Report each candidate with this severity ([the shared scale](../skill-review/references/skill-rules.md); `critical` is reserved for code that is broken now, which a coverage scan never shows). Within a severity, order by the Test Deficit Score.

---

## Stage 1: Diagnosis & Path Audit

### 1. Identify Blindspots on Target Module

Run [propose_test_schema.py](./scripts/propose_test_schema.py) on the target module to inspect its parameters, branch guards, and raises:

```bash
python3 <skill-dir>/scripts/propose_test_schema.py --file <target_file.py> --format text

# Swift: one method, as Swift Testing (default) or XCTest
python3 <skill-dir>/scripts/propose_test_schema.py --file MyApp/Models/Cart.swift --function Cart.discounted --format code
python3 <skill-dir>/scripts/propose_test_schema.py --file MyApp/Models/Cart.swift --swift-style xctest --module MyApp
```

### 2. Inspect the 5 Classic Test Blindspots
- **Untested Raises (`[MISSING_ERROR_PATH]`)**: Production code raises `ValueError`, `KeyError`, or `Unauthorized`, but the test suite contains no `pytest.raises` checks.
- **Null & Missing Value Gaps (`[MISSING_EDGE_CASES]`)**: Code checks `if val is None:` or `if not items:`, but tests only pass populated, valid structures.
- **Boundary & Off-by-One Omissions**: Code uses `<`, `<=`, `>`, `>=`, or `len(...)`, but tests do not probe exact boundary values ($0, \text{max}, \text{max}+1$).
- **Mono-Fixture Bias (`[MONO_FIXTURE]`)**: A function with multiple decision branches is tested with only a single happy-path fixture.
- **Superficial Assertions (`[LOW_ASSERTION_DENSITY]`)**: Tests execute a route or function, but only assert `assert response.status_code == 200` without asserting the response body, state mutations, or database records.

---

## Stage 2: Testing Schema Architecture

Decompose testing requirements into the standardized **4-Tier Schema Framework**.

### Descriptive Naming & Concise "Why" Comments Rules

All tests must follow this naming convention:
```
test_<function_or_endpoint>_<scenario_or_input>_<expected_outcome>
```
Each test or parameterized case must feature a single-line `# Why: ...` comment explaining the rationale:

```python
def test_slugify_converts_symbols_and_consecutive_spaces_to_hyphens():
    # Why: Invariant: punctuation and repeated whitespace must collapse into single URL-safe hyphens.
    result = StringUtils.slugify("Hello, World! 10 Tips & Tricks...")
    assert result == "hello-world-10-tips-tricks"
```

### The 4-Tier Schema Structure

#### Tier 1: Core Functional & Happy Path Specifications
Verify standard behavior with canonical inputs:
```python
def test_create_user_returns_user_dict_with_hashed_password():
    # Why: Core contract: valid email/password creates an active account without exposing raw password.
    user = create_user("dev@example.com", "secure-pass-123")
    assert user["email"] == "dev@example.com"
    assert user["password"] != "secure-pass-123"
    assert user["is_active"] is True
```

#### Tier 2: Error & Exception Handling Contracts
Verify rejection and exact exception contracts:
```python
def test_create_user_raises_value_error_when_email_malformed():
    # Why: Defensive contract: reject unparseable email strings before invoking database transactions.
    with pytest.raises(ValueError, match="Invalid email format"):
        create_user("not-an-email", "valid-pass-123")
```

#### Tier 3: Edge Cases & Boundary Values
Verify nulls, empty collections, zero, and boundary limits:
```python
def test_sanitize_scalar_returns_none_when_input_is_whitespace_or_none():
    # Why: Boundary: whitespace-only strings must normalize to None to prevent empty database rows.
    assert StringUtils.sanitize_frontmatter_scalar(None) is None
    assert StringUtils.sanitize_frontmatter_scalar("   \n\t  ") is None
```

The examples use pytest. For a unittest suite, write the same tiers as `unittest.TestCase` methods: `self.assertEqual` for Tier 1, `with self.assertRaises(ValueError):` (or `assertRaisesRegex`) for Tier 2, and a loop over a case table with `with self.subTest(case=...):` for Tier 4. Match the style the project already uses; never mix both in one file.

#### Tier 4: Parameterized Equivalence Matrices
Consolidate multi-branch testing into clean, data-driven tables:
```python
@pytest.mark.parametrize(
    "raw_input, expected_slug",
    [
        # Why: Nominal valid alphanumeric string
        pytest.param("Simple Title", "simple-title", id="nominal_alphanumeric"),
        # Why: Boundary: multiple consecutive punctuation symbols must not produce double hyphens
        pytest.param("Title... With & Symbols!", "title-with-symbols", id="consecutive_symbols"),
        # Why: Boundary: leading and trailing spaces must be stripped cleanly
        pytest.param("   Padded Title   ", "padded-title", id="padded_whitespace"),
    ],
)
def test_slugify_parameterized_equivalence_matrix(raw_input, expected_slug):
    # Why: Matrix: validates symbol replacement and trimming across character equivalence partitions.
    assert StringUtils.slugify(raw_input) == expected_slug
```

---

## Stage 3: Fortification & Test Suite Hardening

### 1. Generate Schema Code for Target
Generate ready-to-paste boilerplate:
```bash
python3 <skill-dir>/scripts/propose_test_schema.py --file <target_file.py> --function <func> --format code
```

### 2. Mock Boundary Discipline
- **Mock external networks & third-party APIs**: Always mock HTTP calls, SMTP servers, and external AI providers (OpenAI, Anthropic, Gemini).
- **Verify inputs to mocks**: Do not just check `mock.assert_called_once()`; check `mock.assert_called_once_with(expected_payload)`.
- **Clean teardown**: Use `monkeypatch` or pytest fixtures with automatic teardown to avoid test cross-pollution.

---

## Test Quality & Invariant Checklist

Before declaring testing work complete, verify:

- [ ] **Descriptive Naming**: Every test follows `test_<unit>_<scenario>_<expected>`.
- [ ] **Concise "Why" Comments**: Every test has a single-line comment stating the invariant, boundary, or contract being protected.
- [ ] **All 4 Tiers Covered**: Happy path, error contracts, edge cases/boundaries, and parameterized matrices are represented.
- [ ] **Deterministic Execution**: Tests produce identical results regardless of execution order or random seed.
- [ ] **Zero Test Pollution**: Tests clean up temporary files, database rows, and mocked environment variables.
- [ ] **Strict Assertions**: Assertions verify exact return values, dictionary keys, or error messages rather than vague truthiness (`assert x is not None`).
- [ ] **TDS Reduction**: Re-running [scan_test_coverage.py](./scripts/scan_test_coverage.py) confirms a drop in Test Deficit Score for the target file.
- [ ] **100% Test Pass Rate**: Full test suite runs clean using the repository's configured test runner (e.g. `pytest`).

---

## Step-by-Step Execution Workflow

1. **Codebase Discovery & Hotspot Ranking (Stage 0)**:
   - Run `python3 <skill-dir>/scripts/scan_test_coverage.py <target_dir>/ --top 10`.
   - Identify top deficit functions (highest TDS) or modules with `[UNTESTED]` / `[MISSING_ERROR_PATH]`.
2. **Target Diagnosis (Stage 1)**:
   - Inspect target function or module.
   - Run `python3 <skill-dir>/scripts/propose_test_schema.py --file <file.py> --function <func> --format text`.
   - Identify unhandled branch guards, boundary comparisons, and exception raises.
3. **Architect Testing Schema (Stage 2)**:
   - Generate schema blueprint code:
     `python3 <skill-dir>/scripts/propose_test_schema.py --file <file.py> --function <func> --format code`.
   - Ensure descriptive test names and concise `# Why:` comments are applied.
4. **Implement & Fortify Tests (Stage 3)**:
   - Add tests to the corresponding test file in the project's test suite (e.g. `tests/test_<module>.py`).
   - Run tests using the repository's Python environment: `pytest`, or `python3 -m unittest discover -p 'test_*.py'` for unittest suites (or when pytest isn't installed). For Swift `xcodebuild test -scheme <Scheme> -destination '<destination>'` / `swift test`.
5. **Final Audit & Verification**:
   - Re-run [scan_test_coverage.py](./scripts/scan_test_coverage.py) on the modified module to confirm deficit score reduction.
   - Run full unit test suite to guarantee 100% test pass rate and backward stability.

---

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Run the same command with `python` or `py -3`. If neither works, ask the user to install Python 3. Never guess what the script would have output. |
| The project isn't Python or Swift | Tell the user only Python and Swift are scanned. Apply the 4-tier schema by hand. |
| Every function shows `[UNTESTED]` | The tests weren't found. Re-run with `--tests-dir <tests_dir>`, or for Swift run from the repo root so the sibling `MyAppTests/` is found. |
| A Python function shows `TESTED` but a test only shares its name | Matching is static. Measure executed coverage with `coverage.py` or `python3 -m trace` (Stage 0) and trust the executed lines. |
| `No module named pytest` | The suite may be unittest: run `python3 -m unittest discover -p 'test_*.py'`. If the tests use pytest features, ask the user before installing it. |
| `No module named coverage` | Use the stdlib fallback: `python3 -m trace --count --missing --summary -C .trace-coverage --module unittest discover -p 'test_*.py'`. Never install packages unasked. |
| `Error reading --xcresult` | Check the bundle path exists and came from a test run with coverage on. Otherwise drop `--xcresult` and say executed coverage is missing. |
| `propose_test_schema.py`: `Error parsing file` | The file has a syntax error or newer syntax than the running Python supports. Run it with the project's Python, or fix the syntax first. |
| `No matching functions found` | Check the `--function` spelling (`Type.method` for Swift methods), or drop `--function` to list them all. |
| A new test fails | Decide if the test or the code is wrong. Fix the test only when it states the wrong contract; otherwise report the bug to the user. Never weaken an assertion to make it pass. |
