# GitHub Issues adapter

Uses the `gh` CLI (authenticated with `gh auth login`); it works even when the GitHub connector is down. The fingerprint lives in the issue **body** (one label per finding would clutter the repo's labels).

## First-time setup check

```bash
gh auth status
gh repo view <github.repo> --json name
```

Create any configured labels that don't exist yet (`gh label create security --color B60205`) only with the user's yes, on the first interactive run.

## Existing-ticket search

```bash
gh issue list -R <github.repo> --state all --search "vulnfp… in:body" --json number,url,state --limit 5
```

Any issue, open or closed, counts as existing.

## Create

Write the body to a temp file so markdown and backticks survive the shell:

```bash
gh issue create -R <github.repo> --title "<ticket.title>" --body-file <tmpfile> \
  --label security --label "<priority_map[severity]>"
```

Pass a `--label` for each configured label, plus the priority label if `priority_map` is set and that label exists. The command prints the issue URL.
