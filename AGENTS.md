# Writing Skills in This Repo

Rules for adding or changing a skill. Most come from Uber's write-up on running 5,000+ skills ("How Uber Evals 1 Million Agent Skill Invocations a Month", Nov 2026) and from what broke here. `scripts/lint_skills.py` enforces the ones marked **(lint)**. CI runs it, plus each skill's script tests, on every push.

## 1. Before you write

- **Check that it doesn't exist already.** Extend an existing skill instead of adding a near-duplicate. Two skills that match the same request make the agent guess (`code-review-branch` was folded into `code-review` for this reason).
- **One skill, one workflow.** If it does two jobs, make two skills.

## 2. Shape

- Folder `skills/<domain>-<category>[-<specialization>]/`. Frontmatter `name` matches the folder **(lint)**.
- **Only standard frontmatter:** `name`, `description`, and optionally `license`, `compatibility`, `metadata`, `allowed-tools`. Not `model`, `context`, `agent` or other client-only fields: only Claude Code reads them, and the Agent Skills validator rejects them.
- **`description` says what the skill does and when to use it, in 400 characters or fewer** **(lint warns)**. It is loaded in every session, so every character costs every session.
- **Body under 500 lines** **(lint)**. Move detail into `references/` files that the step needing them reads.
- **Agent-agnostic:** relative paths to bundled files (`./scripts/...`, `<skill-dir>`), no client-only syntax such as `` !`cmd` ``, and client tool names only as examples ("such as `AskUserQuestion` in Claude Code").

## 3. Steps

- **Numbered steps, one objective each** **(lint)**. Each step gives a concrete command or action and says how to check its result before the next step.
- **An `## Error recovery` section with a table of failures and their fixes** **(lint)**. Name real failures: the script's actual error messages, missing tools, empty input. "Try again" doesn't count. Include the rules that prevent damage: what never to do when something fails.

## 4. Code over the model

- **Steps that never vary go in a script** under `scripts/`, not in instructions for the model to follow. Code is cheaper, faster and testable.
- **Every `scripts/` folder has `test_*.py` files covering its scripts** (stdlib `unittest`, run from that folder) **(lint, per folder)**. CI runs them. Add a test for each new script, even though the linter only checks that the folder has one.
- **Skills stand alone once installed**, so a shared helper is copied into each skill that uses it. The copies must stay byte-identical **(lint)**: change all of them together.

## 5. Cheaper models for mechanical work

When a step is mechanical and produces large output (a diff, scanner results), hand it to a subagent on a small model. The output then stays out of the main conversation.

1. Add `agents/<name>.md` (Claude Code format) with `model: haiku` and the fewest `tools` it needs. It returns only a short result, and never makes changes the skill didn't ask for.
2. In the skill, delegate in plain words, with a fallback: "If a subagent named `<name>` exists (possibly prefixed with a plugin name), hand it the job and present its result as is; don't redo its work. Otherwise do the steps yourself."
3. Add an error-recovery row for the subagent failing: do the steps yourself.
4. Keep judgment steps (triage, review, design) on the main model.

Example: `git-commit-message` hands off to `agents/commit-writer.md`. Codex, Antigravity and OpenCode need their own copy of each subagent in their own format; until those are generated, the fallback covers them.

## 6. How skills report

Every skill reports the same way, so a reader, or another skill, knows where to look.

**The chat report, in this order:**

1. **Outcome first**: one or two sentences answering the request, with numbers, not adjectives ("2 high findings; 1 blocks merge", "8/8 pass").
2. **Scope**: what was examined (branch and base, folders, tools run), and **every check that was skipped or failed**. A skipped check must never read as "nothing found".
3. **Findings, most severe first.** Each one gives: severity, `path:line` (or a line range), a short title, why it matters here (impact, not the rule's generic text), and the concrete fix.
4. **Next step**: the decision or action left to the user. Offer actions (file tickets, apply the fix); don't take them unasked.
5. **Limits**: what wasn't checked or verified, in one line.

**One severity scale for findings**, the same one `findings.json` uses:

| Severity | Means |
|---|---|
| `critical` | Broken or exploitable now: data loss, security hole, crash. Stop and fix it first. |
| `high` | Likely to cause bugs, outages or real risk. Fix before merging or shipping. |
| `medium` | Worth fixing; real cost if left (missing tests on complex logic, slow paths). |
| `low` | Polish: naming, small duplication, docs. |

Praise and strengths go in their own short section, not on the scale. A skill can rank work by extra measures (scores, return on effort), but it shows the severity too.

**Files a skill writes:**
- **Machine-readable findings** follow the `findings.json` contract in `ticket-create-findings`, so tickets can be filed from any skill.
- **Working output** goes in a dot folder named after the skill area that ignores itself with its own `.gitignore` (for example `.security-scan/`), so the repo's `.gitignore` stays untouched.
- **A proposal meant for review** goes at the repository root as `UPPER-CASE.md` (for example `ARCHITECTURE-PROPOSAL.md`).
- **Scripts offer `--format text|markdown|json`**: text for the agent, markdown for people, JSON for other tools.

**Unattended runs** (scheduled, no one to ask) end with a summary of what was created, skipped, held back and failed, and never ask questions.

**Style:** plain words, short sentences, `path:line` references, severity written as a word (an emoji alone is not a signal), and no secret values ever.

## 7. Test it in a real run

Lint passing isn't enough. Run the skill in a fresh, headless session, with the repo loaded as a plugin so an installed copy can't get in the way:

```bash
claude -p "/<skill-name>" --plugin-dir "<repo>" --allowedTools "Bash(git *)" "Read" "Agent" --output-format stream-json --verbose > run.jsonl
```

- **Check the trajectory, not only the answer:** did it call the right scripts, subagents and tools, in the right order? Did it skip work it was told not to repeat?
- **Check cost:** the `result` event's `total_cost_usd` and `modelUsage`. Compare before and after any change meant to save cost; one of Uber's changes saved nothing.
- **Run it in a clean folder** (a throwaway repo in a temp folder) to catch dependencies on your own machine.
- **Every failure you find becomes a fix plus an error-recovery row**, or a test case for the skill's scripts.

## 8. Ship and maintain

1. `python3 scripts/lint_skills.py` passes.
2. Add the skill to the table in `README.md`.
3. Commit, push, and re-run `./install.sh` if a skill or agent was added, renamed or removed. It skips, with a warning, any name already taken by a real folder in `~/.claude/skills/`. Move that folder away; otherwise the old copy keeps loading.
4. **Retire skills that stop paying off.** As models improve, a skill can stop helping. Run real prompts with and without it, and drop or shorten it if the answers without it are as good.
