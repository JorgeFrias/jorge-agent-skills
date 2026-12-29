# Running `.agent-checks/` in CI

The checker is two plain Python files in the repository, so CI needs Python 3.10 or later and nothing else. With `--fail-on-findings` it exits 1 on a violation that isn't in the baseline (without the flag it only lists them), and 2 if the rules file is broken.

## GitHub Actions

Add this step to the job that already lints. If there is none, save it as `.github/workflows/agent-checks.yml`:

```yaml
name: agent-checks
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  agent-checks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python3 .agent-checks/check_rules.py --format text --fail-on-findings
```

Use the action versions the repository's other workflows use, and its default branch name.

## Anywhere else

Run the same command in any CI, a pre-commit hook or a `Makefile`:

```bash
python3 .agent-checks/check_rules.py --format text --fail-on-findings
```
