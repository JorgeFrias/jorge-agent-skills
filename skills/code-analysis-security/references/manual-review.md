# Manual Review Questions

Scanners match patterns. They don't know who should own a record or what a customer paid for, so these problems only show up when you read the code. Answer all five questions, every time.

For each one: list the entry points it applies to (routes, handlers, jobs, webhooks), then follow the code from the request to the data and look for the missing check. Cite `path:line` for what you read. A check in the UI is not a check: the server must make it.

| Question id | Ask | Read | It is a finding when |
|---|---|---|---|
| `data-ownership` | Can one user reach another user's data? | Every route that takes an id, file name or key; list and export routes; uploads and downloads; stored credentials for outside services | The query or path uses the id from the request without also filtering by the signed-in user or their organization. |
| `paid-features` | Can someone get a paid feature without paying? | Checkout, payment webhooks, plan and trial changes, the code that decides what a plan allows | The plan, price or payment status comes from the client; a webhook's signature isn't checked or its event can be replayed; a paid route doesn't check the plan on the server. |
| `token-verification` | Is every token's signature checked, and are its claims safe to trust? | Sessions, JWTs, sign-in with other providers, invitation and reset links, service-to-service calls | A token is decoded without verifying its signature, issuer, audience and expiry; or an account is matched by an e-mail address nobody verified. |
| `access-revocation` | Does a password change end all access? | Password change and reset, sign-out, account disable, refresh tokens, API keys | Older sessions, refresh tokens or API keys still work afterwards. |
| `rate-limits` | Do costly routes have limits? | Sign-in, reset and code checks; e-mail and SMS sending; AI or other paid API calls; uploads, exports and searches | One caller can repeat it without a limit per user or per address, or a size limit is missing. |

## Before you call it a finding

- Look for the check in shared places first: middleware, decorators, base classes, database policies, the proxy config. Say where you looked.
- Write down the steps an attacker takes, in one or two lines. If you can't, it isn't a finding yet: put the doubt in the answer instead.
- Read only. Don't send requests to a running system unless the user asks for that.

## review.json

Write `<root>/.security-scan/review.json`:

```json
{
  "answers": {
    "data-ownership": "1 finding. Checked all 14 routes in api/routes/.",
    "paid-features": "ok: the plan is read from the database in api/billing.py:40, and the webhook signature is checked at api/webhooks.py:22.",
    "token-verification": "ok: api/auth.py:18 verifies signature, audience and expiry.",
    "access-revocation": "not checked: sessions live in an outside service whose settings are not in this repository.",
    "rate-limits": "not applicable: a command line tool with no server."
  },
  "findings": [
    {
      "question": "data-ownership",
      "file": "api/routes/invoices.py",
      "line": 31,
      "symbol": "get_invoice",
      "severity": "high",
      "title": "Any signed-in user can read any invoice",
      "description": "get_invoice loads the invoice by the id in the URL and never compares its owner with the signed-in user, so changing the number returns another customer's invoice.",
      "fix": "Filter the query by the signed-in user's organization id and return 404 when nothing matches."
    }
  ]
}
```

- **`answers`** needs all five ids. Start each with `ok`, `N findings`, `not checked` or `not applicable`, then say what you read or why not.
- **`symbol`** is the function, class or route that lacks the check, exactly as the code spells it. The fingerprint is built from the question, file and symbol, so a different spelling next time files a second ticket. If `findings.json` from an earlier run or an existing ticket has the same problem, reuse its symbol.
- **`line`** is optional. With `--base`, also set `"origin"`: `branch` if the branch added the problem, `existing` if it was already there.
- If a scanner already reported the problem, name its fingerprint in the answer and don't add it again.
- One finding per question, file and symbol. Never put a secret value in any field.
