"""API tests: every route the UI actually calls, plus the contract's rules
(4xx not 500 on bad input, idempotent ingest, backup round-trip end to end).
"""

from __future__ import annotations

import pytest


# --------------------------------------------------------------------------
# health + shell
# --------------------------------------------------------------------------


def test_health_is_up(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body.get("ok") is True
    assert "version" in body


def test_request_id_header_is_set(client):
    assert "x-request-id" in {k.lower() for k in client.get("/api/health").headers}


# --------------------------------------------------------------------------
# messages: read
# --------------------------------------------------------------------------


def test_list_messages_returns_items_and_total(seeded_client):
    body = seeded_client.get("/api/messages").json()
    assert body["total"] > 60
    assert len(body["items"]) == min(50, body["total"])
    row = body["items"][0]
    for key in ("id", "sender", "body", "category", "received_at"):
        assert key in row


def test_filter_by_category(seeded_client):
    body = seeded_client.get("/api/messages", params={"category": "transaction"}).json()
    assert body["total"] > 0
    assert all(item["category"] == "transaction" for item in body["items"])


def test_filter_by_starred_and_unread(seeded_client):
    for param in ("starred", "unread"):
        body = seeded_client.get("/api/messages", params={param: "true"}).json()
        assert isinstance(body["total"], int)
        for item in body["items"]:
            if param == "starred":
                assert item["starred"] is True
            else:
                assert item["read"] is False


def test_pagination_does_not_overlap(seeded_client):
    first = seeded_client.get("/api/messages", params={"limit": 10, "offset": 0}).json()["items"]
    second = seeded_client.get("/api/messages", params={"limit": 10, "offset": 10}).json()["items"]
    assert {i["id"] for i in first}.isdisjoint({i["id"] for i in second})


def test_missing_message_is_404(client):
    assert client.get("/api/messages/999999").status_code == 404


# --------------------------------------------------------------------------
# messages: write
# --------------------------------------------------------------------------


def test_post_message_classifies_and_extracts(client):
    response = client.post(
        "/api/messages",
        json={"sender": "VM-HDFCBANK", "body": "Rs 700.00 debited from A/c XX4321. Avl Bal 5,000.00."},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["classification"]["category"] == "transaction"
    assert body["extracted"]["transaction"]["amount"] == 700.0
    assert body["duplicate"] is False


def test_replay_of_the_same_sms_is_a_duplicate(client):
    """The ingest path must be idempotent even when received_at is left to "now"."""
    payload = {"sender": "VM-ICICIBANK", "body": "Rs 42.00 debited from A/c XX1 at a shop."}
    first = client.post("/api/messages", json=payload)
    second = client.post("/api/messages", json=payload)
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["duplicate"] is True
    assert second.json()["message"]["id"] == first.json()["message"]["id"]


def test_bulk_ingest_counts_inserted_and_duplicates(client):
    rows = [
        {"sender": "AD-AMAZON", "body": "Your Amazon order #402 has shipped."},
        {"sender": "AD-AMAZON", "body": "Your Amazon order #402 has shipped."},
        {"sender": "AD-MYNTRA", "body": "FLAT 50% OFF. Use code SAVE50. Limited period offer."},
    ]
    body = client.post("/api/messages/bulk", json={"messages": rows}).json()
    assert body["inserted"] == 2
    assert body["duplicates"] == 1
    assert len(body["items"]) == 3


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"sender": "", "body": "x"},
        {"sender": "X", "body": ""},
        {"sender": "X", "body": "y", "direction": "sideways"},
    ],
)
def test_bad_ingest_is_4xx_not_500(client, payload):
    response = client.post("/api/messages", json=payload)
    assert 400 <= response.status_code < 500, response.text
    assert "detail" in response.json()


def test_patch_message_sets_starred(client):
    created = client.post("/api/messages", json={"sender": "X", "body": "hello there"}).json()
    message_id = created["message"]["id"]
    patched = client.patch(f"/api/messages/{message_id}", json={"starred": True})
    assert patched.status_code == 200
    assert patched.json()["message"]["starred"] is True


def test_delete_message_hides_it_from_list(client):
    created = client.post("/api/messages", json={"sender": "Y", "body": "delete me"}).json()
    message_id = created["message"]["id"]
    assert client.delete(f"/api/messages/{message_id}").status_code == 200
    assert client.get(f"/api/messages/{message_id}").status_code == 404
    listed = client.get("/api/messages").json()["items"]
    assert message_id not in {item["id"] for item in listed}


# --------------------------------------------------------------------------
# classify
# --------------------------------------------------------------------------


def test_classify_does_not_write(client):
    before = client.get("/api/messages").json()["total"]
    body = client.post(
        "/api/classify",
        json={"sender": "AD-MYNTRA", "body": "FLAT 50% OFF. Use code SAVE50. Limited period offer."},
    ).json()
    assert body["category"] == "promotion"
    assert "extracted" in body
    assert client.get("/api/messages").json()["total"] == before


# --------------------------------------------------------------------------
# threads
# --------------------------------------------------------------------------


def test_thread_list_and_detail(seeded_client):
    threads = seeded_client.get("/api/threads").json()
    assert len(threads["items"]) > 0
    thread_id = threads["items"][0]["id"]
    detail = seeded_client.get(f"/api/threads/{thread_id}").json()
    assert detail["thread"]["id"] == thread_id
    assert isinstance(detail["messages"], list)


def test_thread_category_move_can_teach_a_rule(seeded_client):
    threads = seeded_client.get("/api/threads").json()["items"]
    thread_id = threads[0]["id"]
    body = seeded_client.patch(
        f"/api/threads/{thread_id}", json={"category": "spam", "create_rule": True}
    ).json()
    assert body["thread"]["category"] == "spam"


# --------------------------------------------------------------------------
# codes / ledger / reminders / orders
# --------------------------------------------------------------------------


def test_codes_are_listed_and_can_be_marked_used(seeded_client):
    body = seeded_client.get("/api/codes").json()
    assert len(body["items"]) > 0
    code_id = body["items"][0]["id"]
    marked = seeded_client.post(f"/api/codes/{code_id}/used")
    assert marked.status_code == 200
    assert marked.json()["ok"] is True
    active = seeded_client.get("/api/codes", params={"active": "true"}).json()["items"]
    assert code_id not in {c["id"] for c in active}


def test_active_code_filter_excludes_used(seeded_client):
    codes = seeded_client.get("/api/codes").json()["items"]
    seeded_client.post(f"/api/codes/{codes[0]['id']}/used")
    active = seeded_client.get("/api/codes", params={"active": "true"}).json()["items"]
    assert codes[0]["id"] not in {c["id"] for c in active}


def test_ledger_totals_are_internally_consistent(seeded_client):
    body = seeded_client.get("/api/ledger").json()
    summary = body["summary"]
    assert summary["count"] > 0
    assert summary["debit"] > 0
    net = (summary["credit"] or 0) - (summary["debit"] or 0)
    assert abs((summary["net"] or 0) - net) < 0.01
    assert isinstance(body["transactions"], list)


def test_merchant_rollup_counts_spend_only(seeded_client):
    """"Top merchants by spend" must not include incoming credits.

    A salary credit used to be summed into the merchant total, so the rollup
    could exceed the "Spent" KPI and the biggest "merchant" was whoever paid you.
    """
    body = seeded_client.get("/api/ledger").json()
    summary = body["summary"]
    merchants = body["by_merchant"]

    debits = [t for t in body["transactions"] if t["direction"] == "debit"]
    expected = round(sum(t["amount"] for t in debits), 2)

    for row in merchants:
        assert row["amount"] >= 0
        # each merchant's spend is the sum of only its debit rows
        own = round(sum(t["amount"] for t in debits if (t.get("merchant") or "Unknown") == row["name"]), 2)
        assert abs(row["amount"] - own) < 0.01, f"{row['name']}: {row['amount']} != {own}"

    # the rollup can never exceed total spend (it is limited to the top 12, so
    # equality is not guaranteed, but exceeding the KPI is always wrong)
    top12 = round(sum(r["amount"] for r in merchants), 2)
    assert top12 <= expected + 0.01, f"rollup {top12} exceeds spend {expected}"


def test_category_rollup_counts_spend_only(seeded_client):
    body = seeded_client.get("/api/ledger").json()
    debits = [t for t in body["transactions"] if t["direction"] == "debit"]
    for row in body["by_category"]:
        own = round(sum(t["amount"] for t in debits if t["category"] == row["name"]), 2)
        assert abs(row["amount"] - own) < 0.01, f"{row['name']}: {row['amount']} != {own}"
        assert row["amount"] > 0


def test_reminders_can_be_snoozed_and_done(seeded_client):
    items = seeded_client.get("/api/reminders").json()["items"]
    assert items
    reminder_id = items[0]["id"]
    snoozed = seeded_client.patch(
        f"/api/reminders/{reminder_id}", json={"snooze_minutes": 30}
    )
    assert snoozed.status_code == 200
    done = seeded_client.patch(f"/api/reminders/{reminder_id}", json={"status": "done"})
    assert done.status_code == 200
    assert done.json()["reminder"]["status"] == "done"


def test_orders_have_tracking_ids(seeded_client):
    items = seeded_client.get("/api/orders").json()["items"]
    assert items
    assert any(item.get("tracking_id") for item in items)


# --------------------------------------------------------------------------
# search + stats
# --------------------------------------------------------------------------


def test_search_requires_a_query(client):
    assert client.get("/api/search", params={"q": ""}).status_code == 400


def test_search_finds_bank_text(seeded_client):
    body = seeded_client.get("/api/search", params={"q": "debited"}).json()
    assert body["total"] > 0
    assert "took_ms" in body


def test_stats_match_the_message_list(seeded_client):
    stats = seeded_client.get("/api/stats").json()
    total = seeded_client.get("/api/messages").json()["total"]
    assert sum(stats["by_category"].values()) == total
    assert len(stats["daily"]) == 14


# --------------------------------------------------------------------------
# blocklist + rules
# --------------------------------------------------------------------------


def test_blocklist_roundtrip(seeded_client):
    assert seeded_client.post("/api/blocklist", json={"address": "AD-SPAMCO"}).status_code in (200, 201)
    listed = seeded_client.get("/api/blocklist").json()
    assert "AD-SPAMCO" in listed.get("blocklist", listed.get("items", []))
    assert seeded_client.delete("/api/blocklist/AD-SPAMCO").status_code == 200


def test_user_rule_overrides_the_classifier(seeded_client):
    seeded_client.post(
        "/api/rules", json={"kind": "body", "pattern": "Your Swiggy order", "category": "order", "weight": 9}
    )
    result = seeded_client.post(
        "/api/classify", json={"sender": "AD-SWIGGY", "body": "Your Swiggy order is on the way."}
    ).json()
    assert result["category"] == "order"


# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------


def test_settings_read_and_write(seeded_client):
    original = seeded_client.get("/api/settings")
    assert original.status_code == 200
    patched = seeded_client.put("/api/settings", json={"theme": "dark", "auto_clean_days": 30})
    assert patched.status_code == 200
    body = patched.json()
    settings = body.get("settings", body)
    assert settings["theme"] == "dark"
    assert settings["auto_clean_days"] == 30


# --------------------------------------------------------------------------
# backup / import / csv
# --------------------------------------------------------------------------


def test_backup_export_download_and_import(client):
    for i in range(3):
        client.post("/api/messages", json={"sender": f"VM-BANK{i}", "body": f"Rs {100 + i}.00 debited."})
    before = client.get("/api/messages").json()["total"]

    exported = client.post("/api/backup/export", json={"password": "pw123456"})
    assert exported.status_code == 200
    download = client.get("/api/backup/download")
    assert download.status_code == 200
    assert len(download.content) > 500

    client.post("/api/dev/reset", json={"confirm": "RESET"})
    assert client.get("/api/messages").json()["total"] == 0

    imported = client.post(
        "/api/backup/import",
        json={"password": "pw123456", "content_b64": __import__("base64").b64encode(download.content).decode()},
    )
    assert imported.status_code == 200
    assert client.get("/api/messages").json()["total"] == before


def test_backup_import_with_wrong_password_is_400(client):
    client.post("/api/messages", json={"sender": "X", "body": "one message"})
    client.post("/api/backup/export", json={"password": "rightpass"})
    blob = client.get("/api/backup/download").content
    response = client.post(
        "/api/backup/import",
        json={"password": "wrongpass", "content_b64": __import__("base64").b64encode(blob).decode()},
    )
    assert response.status_code == 400
    assert "password" in response.json()["detail"].lower()


def test_backup_import_of_garbage_is_400(client):
    response = client.post(
        "/api/backup/import", json={"password": "x", "content_b64": __import__("base64").b64encode(b"nope").decode()}
    )
    assert response.status_code == 400


def test_csv_export_has_a_header(seeded_client):
    response = seeded_client.get("/api/export/csv")
    assert response.status_code == 200
    first = response.text.splitlines()[0].lower()
    assert "sender" in first and "body" in first


# --------------------------------------------------------------------------
# dev routes
# --------------------------------------------------------------------------


def test_dev_seed_is_idempotent(seeded_client):
    before = seeded_client.get("/api/messages").json()["total"]
    seeded_client.post("/api/dev/seed", json={"force": False})
    assert seeded_client.get("/api/messages").json()["total"] == before


def test_dev_reset_requires_confirmation(seeded_client):
    assert seeded_client.post("/api/dev/reset", json={"confirm": ""}).status_code == 400
    assert seeded_client.post("/api/dev/reset", json={"confirm": "RESET"}).status_code == 200
    assert seeded_client.get("/api/messages").json()["total"] == 0
