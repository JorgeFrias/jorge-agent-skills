---
name: code-analysis-structure
description: Analyze a project's folder structure and propose a feature-folder layout, where everything one feature needs (views, services, models, tests, docs) sits in one folder. Collects evidence with scripts (references, git co-change, names, entry points) for Swift, Python and Java, scores before and after, writes ARCHITECTURE-PROPOSAL.md, and can move files one feature at a time.
---

# Project Structure Analyzer (Feature Folders)

This skill reviews how a project is organized and proposes a structure built around **features**, not file kinds.

A layout by kind (`Views/`, `Services/`, `Models/`, `API/`) spreads one feature over many folders. To change checkout, an agent has to search `Views/` for the checkout views, `Services/` for the checkout service, `API/` for its endpoints and `docs/` for anything written about it, and it loads a lot of unrelated code along the way. In a feature-folder layout, that work happens in one folder, and everything in that folder is relevant.

This is the **single responsibility principle applied to folders**: big responsibilities split into smaller ones, and whatever can be isolated is isolated, like a library that knows nothing about the code around it. Isolation is not the goal in itself. Features may use each other's public types directly, with no wrappers around wrappers.

---

## Principles

1. **Group by feature first, by role second.** The top level of the app is features (`Checkout/`, `Profile/`, `Search/`) plus a small shared layer. Role folders (`Views/`, `Services/`) exist only inside a feature, and only once it is big enough to need them.
2. **One consumer, one home.** Anything used by a single feature lives inside that feature. Anything used by **two or more** features moves to a shared module (`Core/Networking`, `Core/Persistence`, `Shared/DesignSystem`). A shared module never depends on a feature.
3. **Direct imports, no ceremony.** A feature may import another feature's public entry (a screen it navigates to, a public service) directly. Heavy coupling between two features is a sign the boundary is wrong, so fix the boundary rather than adding a layer.
4. **Flat until it hurts.** A feature with up to about 8 files stays flat. Past that, split it by role, creating only the subfolders it needs (no empty `Models/`). A very large feature splits into sub-features before it splits by role.
5. **Tests follow language norms.** Python tests sit next to the feature (`<feature>/tests/`). Swift and Java keep their separate test target or `src/test/java`, mirrored exactly to the feature folders, so a feature's tests are always one predictable path away.
6. **Docs live where the code lives, and mostly in the code.** The *why* of a type (its purpose, its design decisions, its boundaries) belongs in its header comment. Markdown is for the high-level view: one project-level map, and a feature-level note only when the code can't carry it. A document about one feature belongs in that feature's folder, not in a global `docs/`.
7. **Measure, don't argue.** Every proposal is scored against the current layout. A restructuring that doesn't raise locality or cut places-per-feature is not worth the churn.

**Docs scope:** this skill *audits* documentation. It reports which docs belong to which feature and which types lack a header comment. It does not write or rewrite docs or comments.

---

## Companion Scripts

All dependency-free Python 3, in [scripts/](./scripts/):
- [collect_evidence.py](./scripts/collect_evidence.py) gathers grouping evidence. It decides nothing.
- [score_layout.py](./scripts/score_layout.py) scores a proposed move map against the current layout and flags rule violations.
- [apply_moves.py](./scripts/apply_moves.py) runs one feature's moves with `git mv`, only when asked (dry run by default).
- [source_facts.py](./scripts/source_facts.py) holds the per-language parsers. Swift parsing uses [swift_analyzer.py](./scripts/swift_analyzer.py), which is shared with `code-refactor-srp-dry` and `code-analysis-test-coverage`. Keep all copies identical.

In the commands below, replace `<skill-dir>` with the directory containing this `SKILL.md` (for example `~/.claude/skills/code-analysis-structure` in Claude Code or `~/.gemini/config/skills/code-analysis-structure` in Antigravity). Run them from the repository root and pass the project folder as `<root>`. Every path in the scripts' input and output is relative to `<root>`.

---

## Stage 0: Collect Evidence

On Windows, run these commands with `python` (or `py -3`) instead of `python3`.

```bash
# Readable evidence plus the full JSON for scoring
python3 <skill-dir>/scripts/collect_evidence.py <root> --output .code-analysis-structure/evidence.json

# One language, more rows per section, no git history
python3 <skill-dir>/scripts/collect_evidence.py <root> --lang swift --top 40 --no-git
```

What it reports:

| Evidence | How | What it tells you |
|---|---|---|
| **References** | Swift: type names used in code, resolved to the declaring file. Java: package, imports, wildcards. Python: `import`/`from` (relative included). Comments and strings never count. | Which files can't work without each other. The strongest structural signal. |
| **Git co-change** | Pairs of files committed together (`count`, and `strength` = count / changes of the less-changed file). Merges and bulk commits (>40 source files) are skipped. | What changes together *in practice*. It catches links that references miss (a view and the API it calls through a protocol). |
| **Name groups** | Leading feature word of file names, with role words removed (`CheckoutView`, `CheckoutService`, `test_checkout_api` → `checkout`). Groups spread over several folders are listed first. | Features the team already named. A weak signal alone; confirm it with references or co-change. |
| **Entry points** | `@main`/`App`, view controllers, `*Screen`/`*Coordinator`/`*Flow` types; FastAPI/Flask/Click routes, `__main__`; Spring controllers, `main()`, Android activities. | Natural roots of features. |
| **Kind folders** | `Views/`, `Services/`, `Models/`, `Networking/`, `Utils/`... and the feature words found inside each. | What has to be split up. |
| **Folder locality** | For each folder: references that stay inside it versus references going out. | Low locality means the folder isn't a real unit. |
| **Docs** | For each markdown file: which source files its text names. A file counts by its name with extension (`report.py`) or a code-like name (`CartView`, `collect_evidence`); a name that is also a plain word (`report`) counts only as code (`` `report` ``, `report(`). | Where each doc belongs. |
| **Header audit** | Public types without a comment right above them (attributes skipped); Python classes without a docstring. | Where the code doesn't explain itself yet. |
| **Ambiguous names** | A type declared in several files that can't be resolved by folder. | These edges are dropped, never guessed. Check them by hand. |

Discovery skips build output, dependency folders (`Pods`, `node_modules`, `.venv`...), hidden folders such as `.claude/`, Xcode bundles, and any folder with its own `.git` (agent worktrees, submodules), whose copies would double every count.

---

## Stage 1: Decide the Features (agent judgment)

The scripts collect the evidence and you decide the boundaries. Work through these steps:

1. **Find the roots.** Start from entry points and the main screens, routes or commands. Each user-facing capability is a feature candidate.
2. **Grow each feature along the evidence.** Add files the root references, then their references, as long as nothing else uses them. Use co-change to confirm and to catch links that references miss.
3. **Name features in the product's language** (`Checkout`, `Onboarding`, `Billing`), never by layer (`UI`, `Logic`).
4. **Apply the shared rule.** A file used by 2+ features goes to a shared module named by capability (`Core/Networking`, `Core/Storage`, `Shared/DesignSystem`), not to `Utils/`. A file used by one feature goes into it, even if it currently sits in `Shared/`.
5. **Watch the edges.** If two candidate features reference each other heavily or keep co-changing, they are probably one feature, or a shared piece is hiding between them.
6. **Leave app-wide wiring at the top.** The app entry, dependency container, root navigation and app config stay at the top level, outside the features.
7. **When the evidence is thin or conflicting** (few references, no git history, generic names), ask the user what the product's main areas are instead of guessing.

---

## Stage 2: Write the Move Map and Score It

Write the proposal as a move map (JSON). Paths are relative to `<root>`. Files the map doesn't mention stay where they are. A key ending in `/` moves a whole folder. An exact file entry overrides a folder entry.

```json
{
  "feature_roots": ["MyApp/Features"],
  "shared_roots": ["MyApp/Core"],
  "moves": {
    "MyApp/Views/CheckoutView.swift": "MyApp/Features/Checkout/CheckoutView.swift",
    "MyApp/ViewModels/CheckoutViewModel.swift": "MyApp/Features/Checkout/CheckoutViewModel.swift",
    "MyApp/Services/CheckoutService.swift": "MyApp/Features/Checkout/CheckoutService.swift",
    "MyApp/Networking/": "MyApp/Core/Networking/",
    "MyAppTests/CheckoutServiceTests.swift": "MyAppTests/Features/Checkout/CheckoutServiceTests.swift",
    "docs/checkout-flow.md": "MyApp/Features/Checkout/checkout-flow.md"
  }
}
```

Each direct child of a feature root is one feature. Each direct child of a shared root is one shared module, and files placed directly in the shared root form a module named after the root.

```bash
python3 <skill-dir>/scripts/score_layout.py <root> --map move_map.json --evidence .code-analysis-structure/evidence.json
python3 <skill-dir>/scripts/score_layout.py <root> --map move_map.json --format markdown   # for the proposal
python3 <skill-dir>/scripts/score_layout.py <root> --map move_map.json --threshold 10      # flat-size limit
```

### Metrics (before → after)

| Metric | Meaning | Aim |
|---|---|---|
| **Reference locality** | Share of reference weight whose two files are in the same unit (a feature, a shared module, or the same folder outside both). | Up, clearly. |
| **Co-change locality** | The same for git co-change pairs. | Up. |
| **Places per feature** | Average number of units holding one feature's files. `Views/` + `ViewModels/` + `Services/` is 3. | 1 |
| **Cohesion** (per feature) | References inside the feature / (inside + to or from other features). References to shared modules don't count against it. | Above 70% |

### Flags

| Flag | Meaning | Usual fix |
|---|---|---|
| `[USED_BY_OTHER_FEATURES]` | A feature file used by other features. | Move it to a shared module, unless it is the feature's public entry (marked when it is an entry point). |
| `[SINGLE_CONSUMER]` | A shared module used by one feature or none. | Move it into that feature, or check whether it is dead code. |
| `[HEAVY_COUPLING]` | Feature cohesion under 50%. | Merge the two features, or extract the shared piece between them. |
| `[FLAT_TOO_BIG]` | More than `--threshold` files flat in a feature. | Split by role: `Views/`, `Services/`, `API/`, `Models/` (only the ones needed). |
| `[PREMATURE_SUBFOLDERS]` | Role subfolders (`Views/`, `Services/`, `Models/`...) in a feature with `--threshold` files or fewer. Sub-feature folders don't count. | Flatten it. |
| `[KIND_BUCKET_REMAINS]` | A `Views/`-style folder still outside every feature and shared root. | Finish distributing it. |
| `[UNASSIGNED]` | Production files outside every feature and shared root. | Assign them, or confirm they are app-level wiring. |
| Problems | Two files moved to the same path, or a source that doesn't exist. | Fix the map. The script exits 1 on collisions. |

The score also suggests a path for every test (following the language norm) and for every doc whose mentions are at least 60% about one feature. Docs that spread across features are cross-cutting and stay at a higher level. `README`, `SKILL`, `index`, `AGENTS` and `CLAUDE` docs are never moved, and no doc is suggested onto a path that already exists. Add the suggestions you accept to the move map.

**Iterate.** Adjust the map and re-score until locality has risen clearly, places per feature is near 1, and every flag is either fixed or consciously accepted with a reason.

---

## Stage 3: Write `ARCHITECTURE-PROPOSAL.md`

Write the proposal to `ARCHITECTURE-PROPOSAL.md` at the repository root, since the change affects the whole project, and save the move map beside it (`architecture-move-map.json`) so execution and later re-scoring use the same plan. Structure:

1. **Summary**: the problem in the current layout, and the before → after metrics table (from `--format markdown`).
2. **Proposed tree**: the folder tree with file counts (from the score output), and one line per feature saying what it owns.
3. **Shared layer**: each shared module, what it holds and which features use it.
4. **Decisions and trade-offs**: why each boundary sits where it does, every accepted flag with its reason, and what was deliberately left at the top level.
5. **Tests**: where each feature's tests go.
6. **Docs audit**: docs to move beside their feature, docs that stay cross-cutting, and the count of types without a header comment per feature, worst first. Report this only: don't write the comments.
7. **Execution plan**: the phases, one feature or shared module per phase, shared modules first (features depend on them), with the checks to run after each.
8. **Progress log**: filled in during Stage 4.

Stop here unless the user asks to execute.

---

## Stage 4: Execute One Phase at a Time (opt-in)

Only when the user asks. One feature or shared module per phase, with a build and the tests run in between.

```bash
python3 <skill-dir>/scripts/apply_moves.py <root> --map architecture-move-map.json --list
python3 <skill-dir>/scripts/apply_moves.py <root> --map architecture-move-map.json --shared MyApp/Core/Networking
python3 <skill-dir>/scripts/apply_moves.py <root> --map architecture-move-map.json --feature Checkout --execute
```

- **Dry run first.** Without `--execute` it only prints the moves, the Xcode project type and the follow-up edits.
- **Xcode.** If `project.pbxproj` uses synchronized folders (Xcode 16 `PBXFileSystemSynchronizedRootGroup`), or the project is SwiftPM-only, `git mv` is enough. With classic groups the script refuses to execute and lists the moves to make in Xcode's navigator. Never edit `project.pbxproj` by hand. Suggest converting groups to folders (right-click a group > Convert to Folder) if the user wants future moves to be plain file moves.
- **Follow-up edits** the script lists but doesn't make: Python imports of renamed modules, Java `package` declarations and imports, Swift files that changed target folder. Make them, then build and test.
- **After each phase:** build, run the tests, commit the phase on its own, re-run `score_layout.py` to confirm the metrics moved as planned, and add a line to the progress log in `ARCHITECTURE-PROPOSAL.md`.
- Stop at the first failing build or test and fix it before the next phase.

---

## Error recovery

| Failure | Fix |
|---|---|
| `python3` isn't found, or opens the Microsoft Store (Windows) | Run the same command with `python` or `py -3`. If neither works, ask the user to install Python 3. Never guess what the script would have output. |
| `collect_evidence.py` says `Unknown language(s)` | Pass only `swift`, `python` or `java` to `--lang`. For another language, tell the user it isn't supported and stop. |
| `Not a directory: <root>` | Pass the project root, not a file. |
| No git history, or a shallow clone | Re-run with `--no-git`, say that co-change evidence is missing, and lean on references and names. |
| Evidence is thin or conflicting | Ask the user for the product's main areas (Stage 1, rule 7) instead of guessing. |
| `apply_moves.py` refuses to execute (classic Xcode groups) | Give the user its list of moves to make in Xcode's navigator, or suggest Convert to Folder. Never edit `project.pbxproj`. |
| The build or tests fail after a phase | Stop. Fix the imports or paths that phase broke, or revert it with `git restore --staged --worktree .`, before starting the next phase. |
| A doc is suggested for a feature it only names in passing | Mentions are counted from text. Read the doc; leave it where it is if it is about the whole project, and drop the suggestion from the move map. |
| The after-score didn't improve | Revisit the move map's shared modules and flagged files before writing the proposal. |

---

## Checklist

- [ ] Evidence collected, and ambiguous names checked by hand.
- [ ] Features named in the product's language; app-level wiring left at the top.
- [ ] Every file used by 2+ features is in a shared module; every shared module has 2+ feature consumers.
- [ ] No shared module depends on a feature.
- [ ] Features are flat at or below the threshold and split by role above it.
- [ ] Tests mirror the features (Swift/Java) or sit in them (Python).
- [ ] Reference locality is clearly up; places per feature is near 1; remaining flags are justified in the proposal.
- [ ] `ARCHITECTURE-PROPOSAL.md` and the move map are written; nothing is moved unless the user asked.
