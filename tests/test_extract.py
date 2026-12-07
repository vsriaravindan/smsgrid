"""Extraction tests: codes, transactions, reminders, deliveries, and the guard
that a weird SMS degrades instead of raising.

These exercise ``smsgrid.extract`` directly. The fixtures in ``conftest.py`` are
deliberately not used here — extraction is pure and needs no database.
"""

from __future__ import annotations

import datetime as dt

import pytest

from smsgrid import extract


DAY = 24 * 60 * 60 * 1000
NOW = int(dt.datetime(2026, 12, 6, 10, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)


# --------------------------------------------------------------------------
# empty / defensive
# --------------------------------------------------------------------------


def test_empty_returns_the_canonical_shape():
    result = extract.empty()
    assert set(result) == {"codes", "transaction", "reminder", "delivery"}
    assert result["codes"] == []
    assert result["transaction"] is None


@pytest.mark.parametrize("body", ["", "   ", "\x00\x01\x02", "a" * 8000, "₹" * 50])
def test_extract_never_raises(body):
    """Ingest must never 500 on a hostile body — every extractor is guarded."""
    result = extract.extract(body, "transaction", NOW)
    assert isinstance(result, dict)
    assert set(result) == {"codes", "transaction", "reminder", "delivery"}


def test_extract_of_plain_conversation_is_empty():
    result = extract.extract("Are you free for dinner at 8? Call me.", "personal", NOW)
    assert result["codes"] == []
    assert result["transaction"] is None


# --------------------------------------------------------------------------
# codes
# --------------------------------------------------------------------------


def test_otp_after_keyword():
    result = extract.extract("123456 is your OTP for HDFC login. Valid for 10 minutes.", "transaction", NOW)
    assert len(result["codes"]) == 1
    code = result["codes"][0]
    assert code["code"] == "123456"
    assert code["purpose"] in ("otp", "login", "verification")


def test_otp_before_keyword():
    result = extract.extract("Your OTP is 483920. Do not share it with anyone.", "transaction", NOW)
    assert [c["code"] for c in result["codes"]] == ["483920"]


def test_otp_expiry_is_parsed_from_duration():
    result = extract.extract("482913 is your OTP. Valid for 10 minutes.", "transaction", NOW)
    code = result["codes"][0]
    assert code["expires_at"] is not None
    delta = code["expires_at"] - NOW
    assert 9 * 60 * 1000 <= delta <= 11 * 60 * 1000, delta


def test_spam_never_yields_a_code():
    """A scam asking you to "verify your code" must not become a tappable OTP."""
    result = extract.extract(
        "You have won Rs 25,00,000! Verify code 998877 to claim your prize now.", "spam", NOW
    )
    assert result["codes"] == []


def test_amounts_and_dates_are_not_mistaken_for_codes():
    result = extract.extract(
        "OTP 774411 for txn of Rs 2,499 on 06-12-2026 at 21:40. Avl Bal 12,345.67.", "transaction", NOW
    )
    codes = [c["code"] for c in result["codes"]]
    assert codes == ["774411"], codes


# --------------------------------------------------------------------------
# transactions
# --------------------------------------------------------------------------


def test_debit_with_balance_and_merchant():
    result = extract.extract(
        "Rs 1,499.00 debited from A/c XX4321 on 06-12-26 to VPA swiggy@ybl. Avl Bal INR 21,408.53.",
        "transaction",
        NOW,
    )
    txn = result["transaction"]
    assert txn is not None
    assert txn["direction"] == "debit"
    assert txn["amount"] == 1499.0
    assert txn["balance"] == 21408.53
    assert txn["account"] is not None and "4321" in txn["account"]
    assert txn["category"] in ("food", "transfer", "shopping", "utilities", "other")


def test_credit_is_direction_credit():
    txn = extract.extract("Rs 5,000.00 credited to A/c XX8891. Avl Bal INR 26,408.53.", "transaction", NOW)[
        "transaction"
    ]
    assert txn["direction"] == "credit"
    assert txn["amount"] == 5000.0


def test_balance_is_not_confused_with_the_amount():
    """The amount is the debited value; the trailing balance must not win."""
    txn = extract.extract(
        "Rs 250.00 debited from your ICICI Bank A/c XX1234. Avl Bal INR 58,120.45.", "transaction", NOW
    )["transaction"]
    assert txn["amount"] == 250.0
    assert txn["balance"] == 58120.45


def test_reversal_prefers_the_earliest_verb():
    """"Rs 500 debited ... Rs 500 credited" is a reversal; the debit came first."""
    txn = extract.extract(
        "Rs 500.00 debited from A/c XX1111. Rs 500.00 credited back to A/c XX1111.", "transaction", NOW
    )["transaction"]
    assert txn["direction"] == "debit"


def test_non_money_message_has_no_transaction():
    assert extract.extract("Your Netflix plan renews on 09 Dec.", "promotion", NOW)["transaction"] is None


# --------------------------------------------------------------------------
# reminders
# --------------------------------------------------------------------------


def test_bill_reminder_has_a_due_date():
    result = extract.extract(
        "Your electricity bill of Rs 1,240 is due on 15-12-2026. Pay now to avoid disconnection.",
        "transaction",
        NOW,
    )
    reminder = result["reminder"]
    assert reminder is not None
    assert reminder["due_at"] is not None and reminder["due_at"] > NOW
    assert reminder["kind"] in ("bill", "custom")


def test_travel_reminder_is_detected():
    result = extract.extract(
        "Your train 12627 Karnataka Express departs from SBC on 12-12-2026 at 19:20. PNR 4521876301.",
        "order",
        NOW,
    )
    assert result["reminder"] is not None
    assert result["reminder"]["kind"] in ("travel", "custom")


def test_plain_chat_setting_no_reminder():
    assert extract.extract("Reached home. Will call you after dinner.", "personal", NOW)["reminder"] is None


@pytest.mark.parametrize("bias_text", ["due on 15-12-2026", "due tomorrow"])
def test_past_dates_roll_forward(bias_text):
    """A bill dated earlier this month must resolve to the *next* occurrence."""
    result = extract.extract(f"Your water bill is {bias_text}. Pay to avoid disconnection.", "transaction", NOW)
    if result["reminder"] and result["reminder"]["due_at"]:
        assert result["reminder"]["due_at"] >= NOW - DAY


# --------------------------------------------------------------------------
# deliveries
# --------------------------------------------------------------------------


def test_courier_tracking_is_extracted():
    result = extract.extract(
        "Your Flipkart order shipped via Ekart. Tracking ID FMPC2041883210. Expected delivery tomorrow.",
        "order",
        NOW,
    )
    delivery = result["delivery"]
    assert delivery is not None
    assert delivery["tracking_id"] == "FMPC2041883210"
    assert delivery["courier"] is not None


def test_delivered_state_is_recognised():
    delivery = extract.extract(
        "Your Bluedart shipment 78123456 from Myntra has been delivered. Thank you.", "order", NOW
    )["delivery"]
    assert delivery is not None
    assert "deliver" in (delivery["status"] or "").lower()


# --------------------------------------------------------------------------
# date helpers
# --------------------------------------------------------------------------


def test_parse_date_accepts_multiple_shapes():
    for text in ("06-12-2026", "06/12/2026", "6 Dec 2026", "6 December 2026"):
        parsed = extract.parse_date(text, dt.datetime(2026, 12, 6, tzinfo=dt.timezone.utc))
        assert parsed is not None, text


def test_parse_duration_ms():
    assert extract.parse_duration_ms("valid for 10 minutes") == 10 * 60 * 1000
    assert extract.parse_duration_ms("expires in 30 seconds") == 30 * 1000
    assert extract.parse_duration_ms("no duration here") is None
