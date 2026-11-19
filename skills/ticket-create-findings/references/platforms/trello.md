# Trello adapter

Uses the Trello connector tools. Trello labels are per-board colored tags, so the fingerprint goes in the **card description** instead (the last line of every body already reads `Fingerprint: vulnfp…`).

## Resolve the target once per run

1. `trelloReadBoard` `action: "get"`, `boardId: <trello.board>` (URL or ARI) gives the board ARI and its open lists.
2. Find the list whose name matches `trello.list` (use `trelloReadList` `list_by_board` if `listsHasMore`). Keep its ARI.

## Existing-ticket search

Per fingerprint, search open **and** archived cards on that board (closing or archiving a card is how people mark won't-fix):

```
trelloSearch  action: "search_cards"  query: "vulnfp…"                boardIds: [<board ARI>]
trelloSearch  action: "search_cards"  query: "vulnfp… is:archived"    boardIds: [<board ARI>]
```

A hit counts only if the card's description contains that exact fingerprint (search can match loosely).

## Create

```
trelloWriteCard
  action: "create"
  listId: <list ARI>
  name: <ticket.title>
  desc: <ticket.body>
  pos: "top"
```

Trello has no priority field. The severity is already in the title, so `priority_map` and `labels` are ignored. Report each card's URL from the response.
