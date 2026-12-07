# SMSGrid — an open-source rebuild of Microsoft SMS Organizer

**The problem.** From 2017 to 2026 Microsoft shipped *SMS Organizer*: an Android SMS app built by
Microsoft Garage in India that sorted messages into Personal / Transactions / Promotions, pulled
OTPs out of notifications, built a passbook out of bank SMS, and set reminders from train, flight
and bill texts. It never got an update after September 2024, Microsoft told users it was sunsetting,
and the app stops working on **17 January 2027**. Nothing comparable shipped in its place — Google
Messages still buries bank alerts under promotional SMS.

**This repo** is that app, rebuilt from scratch on open-source parts, as a self-hosted web
application with an offline-capable UI. It keeps the ideas worth keeping (on-device style
classification, one-tap codes, passbook, reminders) and adds what the original never had: a real
ledger, search, explainable rules you can edit, encrypted backups, and an HTTP API you can drive
from anything.

## Quick start

```bash
cd /home/ubuntu/projects/app
./scripts/run.sh                 # creates .venv if needed, starts on http://127.0.0.1:8099
open http://127.0.0.1:8099
```

Testing:

```bash
.venv/bin/python -m pytest -q            # unit + API tests
.venv/bin/python -m smsgrid selftest     # end-to-end check of the pipeline
```

## What it does

| Feature | Where |
| --- | --- |
| 5-way auto-sorting (Personal, Transactions, Orders, Promotions, Spam) with confidence + reasons | `smsgrid/rules.py`, `/api/classify` |
| Conversation view, per-thread category moves that **teach the ruleset** | `/api/threads/{id}` |
| One-tap OTP codes with expiry countdown and copy | `/api/codes` |
| Passbook built from bank SMS: debits, credits, balances, merchant rollups | `/api/ledger` |
| Bill + travel reminders auto-extracted from text, snooze/done | `/api/reminders` |
| Delivery tracking states parsed from courier SMS | `/api/orders` |
| Full-text search (SQLite FTS5) over every message | `/api/search` |
| Sender blocking, promotional auto-clean, per-category notification policy | `/api/settings` |
| Explainable rule editor + dry-run any text against the ruleset | `/api/rules`, `/api/classify` |
| Encrypted export/restore (AES-GCM + scrypt) | `/api/backup` |
| Installable PWA, offline shell, dark/light, keyboard shortcuts | `assets/` |

## How classification works

Everything is local. Two cheap layers, no network calls, no model files:

1. **Sender identity** — regex table of bank/courier/telecom/promo headers (`VM-HDFCBANK`,
   `AD-AMAZON`, `JD-FLPKRT`). A sender match is high-confidence and wins over body keywords.
2. **Body evidence** — weighted regex for money movement, delivery words, offer language, spam
   markers, with negation for words like "do not share".

Scores are summed; the winning category is returned with its score, margin, and the matched
evidence, so the UI can show *why*. Corrections from the UI are persisted as user rules that are
evaluated before the shipped ones. `docs/RULES.md` documents the format.

## Layout

```
smsgrid/            Python package — API, rules engine, storage, rendering
  data/rules.json   the shipped classifier
  data/seed.json    demo inbox (Indian bank / courier / promo / spam messages)
assets/             static UI: app.js, style.css, icons
tests/              pytest suite (rules, extraction, API, backup)
docs/               FEATURES.md (what SMS Organizer did), RULES.md, ARCHITECTURE.md
scripts/            run.sh, screenshot.sh
```

## Non-goals / honest limits

- No real SMS radio: this is the organizer engine plus UI. On a phone you'd wire it to a
  `BroadcastReceiver` for `SMS_DELIVER` and, on Linux, to ModemManager — see `docs/ARCHITECTURE.md`
  for the two integration points that were designed for that.
- MMS/picture messages are not parsed.
- Extraction is tuned for Indian bank/courier/UPI formats, matching the original app's audience;
  rules for other regions are just data.

## License

MIT. The name "SMS Organizer" and any Microsoft marks belong to Microsoft; this is an independent
clean-room implementation of the publicly documented feature set.
