# Architecture

```
┌──────────────────────────── browser (PWA, offline shell) ────────────────────────────┐
│  assets/index.html · app.js · style.css · sw.js                                      │
│  hash routing: #/  #/c/<id>  #/codes  #/money  #/reminders  #/orders  #/rules  #/…   │
└───────────────────────────────────┬──────────────────────────────────────────────────┘
                                    │ same-origin fetch, JSON
┌───────────────────────────────────▼──────────────────────────────────────────────────┐
│  smsgrid/api.py — FastAPI                                                            │
│    /api/messages /threads /codes /ledger /reminders /orders /search /stats /rules …   │
├──────────────────────────────────────────────────────────────────────────────────────┤
│  service.ingest()      rules.classify()      extract.extract()      store.*          │
│    dedupe + thread        evidence weights       codes, money,        aggregations    │
│    write + side rows      → category+why         reminders, courier   (ledger, stats) │
├──────────────────────────────────────────────────────────────────────────────────────┤
│  db.py — SQLite (WAL)                                                                │
│    threads · messages · codes · transactions · reminders · deliveries · user_rules    │
│    settings · messages_fts (FTS5, trigger-synced)                                    │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## Why this shape

**SQLite, not Postgres.** The original app was a single phone with a local database. The replacement
should be runnable by one person on a Raspberry Pi, a laptop, or a VPS with no daemon to babysit.
SQLite in WAL mode handles this write profile (a handful of SMS per minute) with room to spare, and
`messages_fts` gives real ranked search for free. Everything is one file you can copy.

**Evidence-based rules, not a model.** `rules.classify()` sums weighted regexes per category and
returns the evidence that produced the score. This makes the classifier:
- **auditable** — the UI can show "matched sender `VM-HDFCBANK` (+8) and `debited` (+3)";
- **correctable** — a user rule is evaluated first with weight 9 and wins, so one "move to
  Personal" click permanently fixes a sender;
- **free to run** — no model file, no inference cost, works on any Python;
- **portable** — new regions/languages are a data edit in `smsgrid/data/rules.json`, not a retrain.

The trade is accuracy on unusual phrasing. That is the right trade for a product whose maintainer
may walk away: a fix is a JSON line a user can add in the UI, not a model retrain nobody will do.

**Ingest is a pipeline of pure functions.** `ingest(sender, body)` → classify → extract → write
message, thread, codes, transaction, reminder, delivery rows in one transaction. Every step is a
pure function over strings, so the whole pipeline is unit-testable without a server, and a new
message source only has to produce `(sender, body, received_at)`.

## Two integration points for a real phone

The web app has no radio. To make this a complete SMS client, only two seams matter — both were
kept narrow on purpose:

1. **Inbound.** Anything that can POST to `/api/messages` is a valid source: an Android
   `BroadcastReceiver` for `android.provider.Telephony.SMS_RECEIVED`, a Termux script reading the
   SMS provider, or a Linux box running **ModemManager** (`mmcli -m 0 --messaging-list-sms`,
   `--messaging-get-sms`) with a small poller. The API is idempotent on `external_id`, so a bridge
   can replay without creating duplicates.
2. **Outbound.** Messages with `direction: "out"` are stored and render right-aligned; actually
   sending is the bridge's job (`mmcli --messaging-create-sms` / Android `SmsManager`). The UI never
   pretends to have sent anything it didn't.

This is the honest boundary: the organizer is the valuable, hard part (classification, extraction,
ledger, reminders), and it is complete and testable here. The radio is device-specific glue.

## Storage details

- Timestamps are integer **epoch milliseconds** UTC everywhere, converted at the edge.
- `messages.external_id` is the dedupe key (`UNIQUE`); a bridge or bulk import can be replayed.
- `messages_fts` is an FTS5 external-content-style table kept in sync by `AFTER INSERT/UPDATE/DELETE`
  triggers, so search can never drift from the messages table.
- Threads are keyed on the normalised sender address; the display name is learned from the seed or a
  user rename, and `PATCH /api/threads/{id}` with a category writes a `user_rules` row.

## Backup format

`POST /api/backup/export {password}` serialises all tables to JSON, compresses, and encrypts with
**AES-256-GCM**, key derived by **scrypt** (n=2^14, r=8, p=1) with a random 16-byte salt and 12-byte
nonce; the file is `salt|nonce|ciphertext|tag`. Import derives the same key, fails closed on a wrong
password (GCM tag check), and restores in one transaction. It is a file, not a cloud account — you
choose where it lands.

## Failure behaviour

- Ingest never 500s on a malformed message: classification/extraction run in a per-message guard and
  unknown fields are simply absent.
- The UI treats every fetch failure as a toast + preserved previous state, never a blank pane.
- `assets/` is mounted with `check_dir=False` so a missing frontend can never stop the API from
  serving. (During development the two halves land independently.)
