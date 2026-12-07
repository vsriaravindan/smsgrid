# Rule format

`rules.json` is the shipped classifier. User rules are the same idea, stored in the DB and applied
first. Everything is a weighted regular expression: the classifier sums weights per category and
picks the winner. Nothing here is trained; it is all inspectable.

```json
{
  "version": 1,
  "senders": [
    { "pattern": "^[A-Z]{2}-HDFCBANK$", "category": "transaction",
      "name": "HDFC Bank", "weight": 8 }
  ],
  "body": [
    { "pattern": "\\b(debited|withdrawn|spent)\\b", "category": "transaction", "weight": 3 }
  ],
  "negations": [
    { "pattern": "do not share", "category": "spam", "weight": -2 }
  ]
}
```

## Fields

| Field | Meaning |
| --- | --- |
| `pattern` | Python `re` pattern. Senders match case-insensitively against the whole address. |
| `category` | One of `personal`, `transaction`, `order`, `promotion`, `spam`. |
| `weight` | Evidence strength. Sender hits typically 6–9, body hits 2–4, noise 1. |
| `name` | Sender rules only: display name taught to the thread. |

## Scoring

1. Start every category at 0.
2. A sender pattern that matches adds `weight + 2.0` bonus to its category and raises the confidence
   floor to 0.9 — sender identity is the strongest signal, because `VM-HDFCBANK` cannot be anything
   but a bank alert.
3. Body patterns add their weight to their category.
4. Negations subtract (or add to spam), e.g. "do not share this OTP" should not look like a
   personal message.
5. Ties break in the order `transaction > order > spam > promotion > personal`.
6. No evidence at all → `personal`, confidence 0.35.
7. `confidence = min(0.99, 0.5 + 0.08 * margin + 0.02 * winning_score)`.

User rules are evaluated **before** the shipped set with weight **9.0**. A single user rule
therefore outranks any combination of body evidence, which is what "move this sender to Personal"
should mean. Delete the rule to restore shipped behaviour.

## Writing good rules

- Anchor sender patterns: `^[A-Z]{2}-ICICIBANK$` not `ICICI` (which would also hit a personal SMS
  mentioning the bank).
- Prefer one discriminating word over many vague ones: `\bAvl\s*Bal\b` is worth more than
  `bank|account|money`.
- Use word boundaries. `\\botp\\b` will not match "prototype".
- Amount patterns must tolerate Indian formatting: `(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d{1,2})?)`.
- Keep body weights ≤ 4. If you find yourself writing weight 8 body rules, the real fix is a
  sender rule.

## Testing a rule

`POST /api/classify {"sender": "...", "body": "..."}` runs the full pipeline (including user rules)
and returns `category`, `confidence`, `scores`, the matched `evidence`, and the extracted codes /
transaction / reminder / delivery. The Rules page exposes this as a live tester — paste any SMS,
see exactly why it lands where it does. Do that before saving.
