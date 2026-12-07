# SMSGrid build contract — v1 (authoritative)

Project: an open-source rebuild of Microsoft SMS Organizer (retired 17 Jan 2027), as a self-hosted
Python web app. Repo root: `/home/ubuntu/projects/app`. Everything is MIT, no network calls at
runtime, no third-party Python deps except FastAPI/uvicorn.

Read this whole file before writing code. It is the interface both halves are built against. If
something here is wrong or impossible, say so in your report and pick the smallest deviation —
do not silently change a field name.

---

## 1. File ownership (strict — another agent is writing the other half in parallel)

**Backend owner (Worker A)** writes and owns ONLY:

```
smsgrid/__init__.py
smsgrid/__main__.py
smsgrid/config.py
smsgrid/db.py
smsgrid/rules.py
smsgrid/extract.py
smsgrid/store.py
smsgrid/api.py
smsgrid/service.py          # optional helper module
smsgrid/data/rules.json
smsgrid/data/seed.json
tests/__init__.py
tests/conftest.py
tests/test_rules.py
tests/test_extract.py
tests/test_api.py
tests/test_backup.py
scripts/selftest.py         # optional
```

**Frontend owner (Worker B)** writes and owns ONLY:

```
assets/index.html
assets/app.js
assets/style.css
assets/manifest.webmanifest
assets/sw.js
assets/icons/*              # generate inline SVG/PNG icons if needed
```

**Docs owner (Worker C)** writes and owns ONLY:

```
docs/FEATURES.md
docs/RULES.md
docs/ARCHITECTURE.md
scripts/run.sh
scripts/screenshot.sh
tests/test_acceptance.py
```

Do NOT edit `README.md`, `AGENTS.md`, `.venv/`, or anything outside your list. Do not run
`pip install` into the system python; the venv at `.venv/` already has fastapi, uvicorn, pytest,
httpx, jsonschema. Do not `git commit`, `git push`, `git checkout`, or create branches.

---

## 2. Runtime

- Python 3.14, `.venv/bin/python`. FastAPI + uvicorn only (+ stdlib). SQLite via stdlib
  `sqlite3` with `check_same_thread=False` and a lock, or a per-request connection — your call.
- Server: `python -m smsgrid serve --port 8099 --db <path>`; also `python -m smsgrid seed` and
  `python -m smsgrid selftest`.
- DB path: env `SMSGRID_DB`, default `~/.local/share/smsgrid/smsgrid.db`. Tests must use a temp DB
  (`SMSGRID_DB=$(mktemp -d)/t.db`) so the real one is never polluted.
- The API mounts static files from `assets/` at `/` (`StaticFiles(directory=assets, html=True)`)
  and the JSON API at `/api`. `/api/*` must be registered BEFORE the catch-all mount.
- Never 500 on bad input: validate and return 4xx with `{"detail": "..."}`.
- CORS: allow all origins (personal self-hosted app). Add `X-Request-Id` response header — cheap.

## 3. Data model (SQLite tables, snake_case everywhere)

```
threads(id INTEGER PK, address TEXT UNIQUE, name TEXT, last_at INTEGER, category TEXT,
        muted INTEGER DEFAULT 0, archived INTEGER DEFAULT 0, created_at INTEGER)
messages(id INTEGER PK, external_id TEXT UNIQUE, thread_id INTEGER, sender TEXT, body TEXT,
         received_at INTEGER, direction TEXT DEFAULT 'in', sim TEXT, category TEXT,
         confidence REAL, starred INTEGER DEFAULT 0, read INTEGER DEFAULT 0,
         archived INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0, raw_meta TEXT,
         created_at INTEGER)
codes(id PK, message_id INTEGER, code TEXT, purpose TEXT, expires_at INTEGER, used INTEGER DEFAULT 0)
transactions(id PK, message_id INTEGER, direction TEXT, amount REAL, currency TEXT, account TEXT,
             merchant TEXT, category TEXT, balance REAL, occurred_at INTEGER, raw TEXT)
reminders(id PK, message_id INTEGER, kind TEXT, title TEXT, due_at INTEGER, amount REAL,
          status TEXT DEFAULT 'pending', notes TEXT, created_at INTEGER)
deliveries(id PK, message_id INTEGER, courier TEXT, tracking_id TEXT, status TEXT, eta INTEGER,
           merchant TEXT)
user_rules(id PK, kind TEXT, pattern TEXT, category TEXT, weight REAL, created_at INTEGER)
settings(key TEXT PK, value TEXT)            -- JSON-encoded values
messages_fts  -- FTS5 virtual table over body/sender/thread name, kept in sync by triggers
```

Timestamps: integer epoch **milliseconds** UTC. Money: REAL, currency default `"INR"`.
`direction` for messages: `"in"` | `"out"`. Categories (the canonical five):
`personal`, `transaction`, `order`, `promotion`, `spam`.

## 4. Classification contract (`smsgrid/rules.py`)

```python
classify(sender: str, body: str, user_rules: list[dict]) -> dict
# returns
{"category": "transaction", "confidence": 0.94, "scores": {"transaction": 7.0, ...},
 "evidence": [{"category": "transaction", "kind": "body", "pattern": "...", "weight": 3.0,
               "match": "debited"}, ...],
 "reason": "Sender VM-HDFCBANK matches a bank header"}
```

Rules live in `smsgrid/data/rules.json`:
```json
{"version": 1,
 "senders": [{"pattern": "^[A-Z]{2}-HDFCBANK$", "category": "transaction", "name": "HDFC Bank",
              "weight": 8}],
 "body":    [{"pattern": "\\b(debited|withdrawn)\\b", "category": "transaction", "weight": 3}],
 "negations": [{"pattern": "do not share", "category": "spam", "weight": -2}]}
```
Patterns are Python `re` (case-insensitive for body, exact-case-folded for senders). Evaluation:
sum weights per category; a sender match adds its weight plus a 2.0 bonus and sets confidence ≥0.9;
ties break in the order transaction > order > spam > promotion > personal; zero evidence → personal
with confidence 0.35. Confidence = min(0.99, 0.5 + 0.08 * margin + 0.02 * winning_score).
User rules are evaluated first with weight 9.0 and can override the shipped set.

## 5. Extraction contract (`smsgrid/extract.py`)

```python
extract(body: str, category: str) -> dict
# {"codes": [{"code": "483920", "purpose": "otp|login|payment|verification|other",
#             "expires_at": 1764..., "confidence": 0.9}],
#  "transaction": {"direction": "debit|credit", "amount": 2500.0, "currency": "INR",
#                  "account": "XX4321", "merchant": "Amazon", "category": "shopping",
#                  "balance": 120000.5, "occurred_at": 1764...} | None,
#  "reminder": {"kind": "bill|travel|delivery|appointment|custom", "title": "...",
#               "due_at": 1764..., "amount": 1200.0} | None,
#  "delivery": {"courier": "Blue Dart", "tracking_id": "...", "status": "out_for_delivery",
#               "eta": 1764..., "merchant": "Flipkart"} | None}
```

Requirements: OTP regex must handle `123456 is your OTP`, `OTP: 4839`, `use 987654 as your
verification code`, `do not share`; ignore 4-digit years/amounts and codes inside account numbers;
expiry default now+10min when not stated (`valid for 10 minutes`, `expires in 5 mins`).
Transactions must handle HDFC/ICICI/SBI/Axis/Kotak/Paytm/PhonePe/GPay styles, `Rs.1,250.00`,
`INR 500`, `₹499`, `debited ... A/c XX1234`, `credited to ...`, `avl bal`, `Avl Bal INR 12,345.67`,
UPI refs, and card spends. Merchant category mapping (swiggy/zomato→food, amazon/flipkart→shopping,
uber/ola/irctc→travel, jio/airtel→utilities, netflix/spotify→entertainment, salary→income, etc.).
Reminders: bills ("due on 15 Dec", "pay by", "autopay"), travel (PNR + train/flight/bus), delivery.
Dates: parse `15-12-2026`, `15 Dec 2026`, `Dec 15`, `tomorrow`, `today`, plus times. Never raise;
unknown → None.

## 6. HTTP API (all JSON, snake_case keys, prefix `/api`)

| Method | Path | Body / params | Response |
| --- | --- | --- | --- |
| GET | `/api/health` | – | `{"ok":true,"version":"1.0.0","counts":{"messages":n,"threads":n,...}}` |
| GET | `/api/messages` | `category,sender,q,starred,unread,limit=50,offset=0,thread_id` | `{"items":[Message],"total":n}` |
| POST | `/api/messages` | `{"sender","body","received_at"?,"sim"?,"direction"?,"external_id"?}` | `{"message":Message,"thread":Thread,"classification":{...},"extracted":{...},"duplicate":false}` |
| POST | `/api/messages/bulk` | `{"messages":[...]}` | `{"inserted":n,"duplicates":n,"items":[...]}` |
| GET | `/api/messages/{id}` | – | `{"message":Message,"thread":Thread}` |
| PATCH | `/api/messages/{id}` | any of `category,starred,read,archived,blocked,deleted` | `{"message":Message}` |
| DELETE | `/api/messages/{id}` | – | `{"ok":true}` |
| GET | `/api/threads` | `category,limit` | `{"items":[Thread with last_message, unread_count, message_count]}` |
| GET | `/api/threads/{id}` | – | `{"thread":Thread,"messages":[Message]}` |
| PATCH | `/api/threads/{id}` | `category,name,muted,archived` | `{"thread":Thread,"rule_created":{...}\|null}` |
| POST | `/api/classify` | `{"sender","body","apply_user_rules"?:true}` | classification + extracted |
| GET | `/api/codes` | `active=true` | `{"items":[Code with message snippet, sender, thread_id]}` |
| POST | `/api/codes/{id}/used` | – | `{"ok":true}` |
| GET | `/api/ledger` | `from,to,account,limit` | `{"summary":{"debit":x,"credit":y,"net":z,"count":n},"by_merchant":[{"name","amount","count"}],"by_category":[...],"transactions":[Txn]}` |
| GET | `/api/reminders` | `status` | `{"items":[Reminder]}` |
| PATCH | `/api/reminders/{id}` | `{"status":"done\|pending","snooze_minutes":60}` | `{"reminder":...}` |
| GET | `/api/orders` | – | `{"items":[Delivery with message snippet]}` |
| GET | `/api/search` | `q,limit=50` | `{"items":[Message with thread name],"total":n,"took_ms":f}` |
| GET | `/api/stats` | – | `{"by_category":{...},"unread":n,"starred":n,"top_senders":[...],"daily":[{"day":"2026-12-01","count":n}],"money":{"month_debit":x,...}}` |
| GET/POST | `/api/blocklist` | POST `{"address"}` | `{"items":[addr]}` |
| DELETE | `/api/blocklist/{address}` | – | `{"ok":true}` |
| GET | `/api/rules` | – | `{"shipped":{senders,body},"user":[UserRule],"counts":{...}}` |
| POST | `/api/rules` | `{"kind","pattern","category","weight"?}` | `{"rule":UserRule}` |
| DELETE | `/api/rules/{id}` | – | `{"ok":true}` |
| GET/PUT | `/api/settings` | `{"notifications":{"personal":true,...},"auto_clean_days":0,"quiet_hours":[22,7],"theme":"system","density":"comfortable"}` | settings object |
| POST | `/api/backup/export` | `{"password"}` | `{"file":".smsgrid-backup","bytes":n,"sha256":"...","download_url":"/api/backup/download"}` |
| GET | `/api/backup/download` | – | file download (last export) |
| POST | `/api/backup/import` | `{"password","path"}` or `{"password","content_b64"}` | `{"imported":{"messages":n,...}}` |
| GET | `/api/export/csv` | – | CSV download of messages |
| POST | `/api/dev/seed` | `{"force":false}` | `{"seeded":n,"messages":n}` — loads `seed.json`, idempotent |
| POST | `/api/dev/reset` | `{"confirm":"RESET"}` | `{"ok":true}` — wipes all rows, keeps schema + settings |

Error shape: `{"detail": "message"}` with 400/404/409/422. Round floats to 2dp in responses.

**Message object**: `{id, thread_id, sender, thread_name, body, received_at, direction, sim,
category, confidence, starred, read, archived, blocked, has_code, amount}`.
**Thread object**: `{id, address, name, category, last_at, unread_count, message_count, muted,
archived, last_message:{body,received_at,category}}`.
**Code object**: `{id, code, purpose, expires_at, used, message_id, thread_id, sender, snippet,
active}`.
**Txn object**: `{id, direction, amount, currency, account, merchant, category, balance,
occurred_at, message_id}`.
**Reminder object**: `{id, kind, title, due_at, amount, status, notes, message_id, sender}`.

## 7. Seed data (`smsgrid/data/seed.json`)

60–90 realistic messages with ISO-8601 `received_at` strings (the loader converts to ms), spread
over the last 30 days, senders from: HDFCBANK, ICICIBANK, SBIINB, AXISBK, KOTAKB, PAYTM, PHONEPE,
GPAY, AMAZON, FLIPKART, MYNTRA, SWIGGY, ZOMATO, UBER, OLA, IRCTC, INDIGO, BLUEDART, DELHIVERY,
DTDC, EKART, JIO, AIRTEL, VI, NETFLIX, HOTSTAR, ZERODHA, plus pure personal numbers (+9198…),
a couple of spam senders, and a few outbound replies. Bodies must be genuine-looking Indian
transactional SMS with real amounts, A/c masks, UPI refs, OTPs, delivery statuses, bill dues, PNRs,
offers, and 3–4 spam/scam messages. Seed must be idempotent (`python -m smsgrid seed` twice → same
counts) and must NOT run automatically on server start.

## 8. UI contract (`assets/`)

Vanilla ES2022, no build step, no CDN, no framework. Single-page app with hash routing.
Consumes exactly the API above, same-origin, so use relative `/api/...`.

Routes: `#/` inbox, `#/c/<id>` conversation, `#/codes`, `#/money`, `#/reminders`, `#/orders`,
`#/rules`, `#/settings`, `#/search?q=`.

Required UI (all of it, not a subset):

1. Left rail: product mark "SMSGrid", category nav with live counts (All, Personal, Transactions,
   Orders, Promotions, Spam, Starred, Codes, Money, Reminders, Orders/Tracking, Rules, Settings),
   unread badges, collapse on mobile into a bottom tab bar + hamburger drawer.
2. List pane: search box (debounced, hits `/api/search`), filter chips, sender avatar with
   deterministic color from address hash, thread name, snippet, relative time, category chip,
   star toggle, unread dot, OTP pill showing the code, amount pill for money messages.
3. Reading pane: thread bubbles (in/out, right-aligned outbound), per-message actions (copy, star,
   move to category, block, delete), "why this category" popover showing evidence from
   `/api/classify`, OTP card with copy + countdown, transaction card (amount, merchant, balance).
4. Codes page: all active codes, big monospace digits, one-tap copy, countdown, "mark used",
   auto-expire styling, filter by purpose.
5. Money page: KPI cards (spent this month, received, net, count), 14-day bar chart (inline SVG,
   no library), category donut or bars, merchant top list, transaction table with filters + CSV
   link.
6. Reminders page: grouped Today / This week / Later, bill cards with amount + due date, travel
   cards with PNR, snooze (1h/1d) and complete actions.
7. Orders page: delivery timeline card per parcel with status stepper.
8. Rules page: shipped rule counts, editable user rules table, add-rule form, live tester textarea
   that posts to `/api/classify` and renders category + evidence.
9. Settings page: per-category notification toggles, auto-clean promo after N days, quiet hours,
   day, theme (system/light/dark), density, blocklist manager, backup export (password → download),
   import, CSV export, "load demo data" (`POST /api/dev/seed`) and "erase everything"
   (`POST /api/dev/reset` with confirm).
10. Chrome: top bar with search + command button, toast stack, skeleton loaders, empty states with
    action, keyboard shortcuts (`/` search, `j`/`k` navigate, `e` archive, `s` star, `g i` inbox,
    `?` help modal, `Esc` close), focus-visible rings, reduced-motion support, ARIA labels.
11. PWA: manifest (name SMSGrid, theme #0F6CBD, icons), service worker caching the shell,
    offline banner, install prompt handling.
12. Visual quality bar: Fluent-inspired but not a clone — 8pt spacing scale, one accent, category
    colors, soft elevation, 1px hairline borders, 12px radius, tabular numerals for money,
    dark mode that is actually designed (not inverted), responsive at 390 / 768 / 1024 / 1440.
    No emoji as icons — inline SVG sprite. Every interactive control has hover/active/disabled.

## 9. Acceptance criteria (master will check all of these)

- `./.venv/bin/python -m pytest -q` green, no network, runs in <60 s.
- `python -m smsgrid selftest` prints a passing end-to-end summary (seed → classify → extract →
  ledger totals → search → backup round-trip).
- Server boots on 8099, `GET /api/health` 200, static UI loads with zero console errors.
- Every route above returns the documented shape for seeded data (JS client must not throw).
- Screenshot at 1440×900 and 390×844 of: inbox, conversation, codes, money, reminders, rules.
  Master takes these; you just must make them look right — check your own work in a browser if you
  can (`ORCA_BROWSER_EXECUTABLE` is set, headless chromium works).
- No TODO/FIXME left in shipped paths, no `print()` debugging spam in the server request path.

## 10. Reporting

Report: files written (paths), what you verified and the exact command output, what you deviated
from in this contract and why, and what you did not finish. Do not claim "tests pass" without
pasting the summary line.
