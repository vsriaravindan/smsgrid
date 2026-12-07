# What Microsoft SMS Organizer was — evidence file

This is the research behind SMSGrid: what the original app did, where the facts come from, and what
we carried over, dropped, or added. Every claim is either sourced below or marked as a design
decision of ours.

## Timeline (sourced)

| When | What |
| --- | --- |
| 2017 | Launched in India, built as a **Microsoft Garage** project out of Hyderabad. |
| 2019 (May–Aug) | Expanded beyond India to the **US, UK and Australia**, initially via a limited early-access programme ("The early access programme is currently full"). |
| Sept 2024 | **Last update.** |
| 19–20 May 2026 | Users start receiving an in-app notification: *"SMS Organizer is sunsetting…"*. No public date in the notification; tapping "Tap to learn more" often just opened the app. |
| 17 Jan 2027 | Retirement date shown in the in-app notice. No blog post or official statement accompanied it. |
| 2026 | Still >1M Play Store installs, rated ~4.5. Readers' poll of 519 users: 86% said it was still their preferred SMS app. |

Sources: Android Authority (2026-05-20), PiunikaWeb (2026-05-19), TechMesto (2026-05-19),
Beebom (2026-10-08), Google Play listing, YourStory (2019-05-31), Android Central (2019-08-20),
Logic Inbox comparison page (2026-12-04, an independent competitor — treated as a claim, not
gospel).

## The feature set, as documented

### Sorting

- Automatic **on-device machine-learning classification** into **Personal / Transactions /
  Promotions**, plus **Starred** and **Blocked** views — the tabs at the top of the Messages screen,
  each with an unread count. Later builds added **Orders** and treated **Spam** as its own lane
  (competitor documentation of the retirement notice lists Personal, Transactions, Orders,
  Promotions, Spam).
- Filter to **unread only**.
- **Move a conversation to another category** (the app then stops misfiling that sender).
- **Block a sender**; blocked messages go to a Blocked folder and never notify.
- Microsoft's own statement on the model (via Android Central, 2019): on-device text classification
  into personal/promotional/transactional, with a second model identifying *actionable* transactional
  messages and parsing fields out of them for reminders. "None of the SMS content is ever uploaded
  to the cloud."

### Codes / OTPs

- OTPs were rendered **in the notification and in the list as a highlighted, copyable code** — the
  thing Beebom's writer says Google Messages still doesn't do.
- **Auto-delete OTP messages older than three days** (an option, alongside 1 week / 1 month / 1 year
  retention rules for promotional and blocked messages).

### Money (the "Finance" tab)

- Bank and wallet SMS parsed into a **passbook**: amount, direction, remaining balance, per-account
  and per-card views.
- Statements/balance view lockable behind **PIN / pattern / password**.
- Transaction amounts highlighted **in the notification**, not just in the app.

### Reminders

- Automatic reminders extracted from SMS for **trains, flights, buses, movies, hotel reservations,
  doctor appointments, bill payments**, plus **custom** reminders.
- Reminder cards showed **actionable fields** — for a flight: date, time and PNR; for a credit card
  bill: due date and total due.
- "Smart assist": buttons to check flight status, web check-in, pay the bill, book a cab.
- **Forward a bill to a contact** so they get reminded to pay.

### Delivery

- Courier/delivery status surfaced (competitor coverage counts 10 delivery states; the original was
  simpler — "out for delivery"-class status text near the message).

### Messaging

- **Reply from the notification drawer.**
- **Voice-to-text composition.**
- **Swipe gestures** (Outlook-style): default left = mark read, right = Move To; configurable.
- **Signature**, custom **ringtones**, **font size**, **unread filtering**.
- **Dark theme** ("Midnight"), and seven themes in total; multiple Indian languages (Hindi,
  Gujarati, Marathi, Tamil, Telugu) plus English.
- **Dual-SIM** support in later builds.

### Data

- **Google Drive backup** — manual, daily, weekly or monthly; restore on reinstall/new device.
  Off by default. Messages themselves live in Android's shared SMS store, not in the app, so
  switching apps loses nothing.
- "Works offline" — all classification and parsing ran on device.

### Offers

- An **Offers Hub** (added ~Dec 2018) that crawled your inbox to infer the services and product
  categories you transact in and surfaced relevant coupons (Swiggy, Zomato, Paytm, Myntra, Goibibo,
  BookMyShow, Faasos…). This is the one feature that was advertising-adjacent, and the one nobody
  is sad to lose.

### Known problems at the end

- No updates after Sept 2024, so it drifted: **push notifications stopped working for a while**
  (later patched), general bugginess, and the migration prompt in the sunset notice did nothing.

## What SMSGrid keeps, drops, and adds

**Kept (parity):** 5-way auto-sorting with unread counts; unread-only filter; starred; blocked;
move-a-thread-to-a-category that teaches the classifier; OTP highlighted with one-tap copy; OTP
auto-delete policy; passbook from bank SMS with balances and per-account views; reminders for bills,
travel and appointments with extracted fields; delivery status; reply composition; dark theme;
font/density; notification policy per category; auto-clean retention rules; encrypted
backup/restore; offline operation; zero network calls.

**Dropped and why:**

- *Offers Hub / ad targeting* — it required crawling your inbox to profile you for advertisers,
  which contradicts the product's own privacy premise. Rules still classify promotional SMS so they
  can be silenced; they are never monetised.
- *Google Drive-specific backup* — replaced with a portable **encrypted file** you can put anywhere
  (Drive, phone storage, your own disk). Same capability, no cloud dependency.
- *Voice-to-text, signatures, ringtones, per-SIM send* — these are Android shell features; the web
  app has no radio and no microphone pipeline. The ingestion API is where a future Android bridge
  would attach (see `ARCHITECTURE.md`).
- *Regional languages* — the UI is English-only; the classifier is data-driven so other-language
  rules are a JSON edit, not a rewrite.

**Added (things the original never had):**

1. **Explainable classification.** Every decision returns its evidence: which sender pattern and
   which body patterns fired, with weights and a margin. The old app was a black box ("why is this
   in Promotions?").
2. **A real rule editor + dry-run tester.** Fix a miscategorisation by writing or editing a rule and
   testing any text against the whole ruleset before saving.
3. **Full-text search** (SQLite FTS5) across bodies, senders and thread names — the original had no
   search box worth the name.
4. **A ledger with rollups**: by merchant, by category, by month, with 14-day and monthly trends and
   CSV export. The original passbook showed a list; it didn't aggregate.
5. **Analytics** — volume by day, top senders, spend this month, unread/starred KPIs.
6. **HTTP API + import/export** — nothing else can push messages in or pull them out. This makes the
   engine usable from a phone bridge, a router running ModemManager, or a script.
7. **Self-hosted and multi-device** — one SQLite file, served anywhere; the original was one phone.
8. **PWA install and offline shell**, so it behaves like an app when installed.
9. **Erase-everything / seed-demo controls** — legal/GDPR-shaped data controls from day one.

## Design decisions (ours, not sourced)

- Categories are `personal, transaction, order, promotion, spam`. "Transactions" is plural in the
  original UI; the API uses singular for consistency, the UI label stays "Transactions".
- Classification is a weighted regex evidence model, not a trained classifier. Rationale: it is
  auditable, instantly correctable by a user rule, has zero model file weight, and cannot leak.
  The original's ML was on-device too; this trades a few accuracy points for explainability and
  maintenance cost, which is the right trade for a dead-app replacement that must outlive its
  maintainers.
- Money is stored as REAL with 2dp rounding in responses. For a personal ledger this is fine; a
  financial product would use integer minor units.
