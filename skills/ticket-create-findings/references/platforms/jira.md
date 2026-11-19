# Jira adapter

Uses the Atlassian connector tools. `cloudId` is `jira.site` from the config.

## Existing-ticket search

The fingerprint is stored as a **label**, which is an exact match (description text search in JQL is fuzzy). Batch up to ~50 fingerprints per query:

```
searchJiraIssuesUsingJql
  cloudId: <jira.site>
  jql: project = "<jira.project_key>" AND labels in ("vulnfp…", "vulnfp…")
  fields: ["labels", "status"]
```

Any issue in any status, Done and Won't Do included, counts as existing. Collect the `vulnfp…` labels from the results.

## Create

```
createJiraIssue
  cloudId: <jira.site>
  projectKey: <jira.project_key>
  issueTypeName: <jira.issue_type>
  summary: <ticket.title>
  description: <ticket.body>
  contentFormat: markdown
  additional_fields: {
    "labels": [<config labels>..., "<ticket.fingerprint>"],
    "priority": {"name": "<priority_map[severity]>"}
  }
```

If creation fails because the priority name doesn't exist in that project's scheme, retry once without `priority` and mention it in the summary. Link: `https://<site>/browse/<key>`.

## First-time setup check

`getVisibleJiraProjects` confirms the project key; `getJiraProjectIssueTypesMetadata` confirms the issue type exists.
