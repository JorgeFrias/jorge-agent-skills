---
name: plan-grill-me
description: Interview the user about every aspect of their task until you reach a shared understanding. Walk down each branch of the design tree, resolving dependencies between decisions one-by-one.
---

# Plan: Grill Me

The user has requested that you interview them about every aspect of their task until you've reached a shared understanding. Walk down each branch of the design tree, resolving dependencies between decisions one-by-one. For each question, provide your recommended answer.

## Steps

1. List the open decisions in the task, in dependency order (decide what others depend on first).
2. For the next open decision, check if the codebase answers it. If it does, explore the codebase instead of asking.
3. Otherwise ask one question, with your recommended answer, using your interactive user-question tool (such as `ask_question` in Antigravity or `AskUserQuestion` in Claude Code).
4. Record the answer, and add any new decisions it opens.
5. Repeat from step 2 until no decisions are open, then summarize the agreed plan for the user to confirm.

## Error recovery

| Failure | Fix |
|---|---|
| No interactive question tool | Ask the question in plain text and wait for the reply. |
| The user says "you decide" or skips | Take your recommended answer, mark it as assumed in the summary, and move on. |
| An answer contradicts an earlier one | Point out the conflict, ask which one wins, and revisit the decisions that depended on the loser. |
| The user wants to stop early | Summarize what is decided and list the decisions still open. |
