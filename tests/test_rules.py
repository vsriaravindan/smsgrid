"""Classifier tests: sender table, body weights, negation, user-rule override."""

from __future__ import annotations

import pytest

from smsgrid import config, rules


# --------------------------------------------------------------------------
# sender header table
# --------------------------------------------------------------------------

BANK_SENDERS = [
    "VM-HDFCBANK",
    "VM-ICICIBANK",
    "VM-SBIINB",
    "VM-AXISBK",
    "VM-KOTAKB",
    "VM-YESBNK",
    "AD-PAYTM",
    "AD-PHONEPE",
    "AD-GPAY",
    "VM-ZERODHA",
]


@pytest.mark.parametrize("sender", BANK_SENDERS)
def test_bank_and_wallet_headers_are_transactions(sender):
    """A bare bank/wallet header with no body still classifies as transaction."""
    result = rules.classify(sender, "")
    assert result["category"] == "transaction", (sender, result)
    assert result["confidence"] >= 0.9, result


@pytest.mark.parametrize(
    "sender",
    ["AD-AMAZON", "AD-FLIPKART", "AD-SWIGGY", "AD-ZOMATO", "AD-UBER", "AD-OLACABS", "AD-IRCTC", "AD-INDIGO"],
)
def test_order_and_travel_headers(sender):
    result = rules.classify(sender, "")
    assert result["category"] == "order", (sender, result)
    assert result["confidence"] >= 0.9


@pytest.mark.parametrize(
    "sender",
    ["AD-BLUEDART", "AD-DELHIVERY", "AD-DTDC", "AD-EKART"],
)
def test_courier_headers_are_orders(sender):
    assert rules.classify(sender, "")["category"] == "order"


@pytest.mark.parametrize("sender", ["AD-JIO", "AD-AIRTEL", "AD-NETFLIX", "AD-HOTSTAR"])
def test_telecom_and_ott_headers_are_promotions(sender):
    assert rules.classify(sender, "")["category"] == "promotion"


@pytest.mark.parametrize("sender", ["+919845012345", "+919886745231", "9845012345"])
def test_personal_numbers(sender):
    result = rules.classify(sender, "")
    assert result["category"] == "personal", result


def test_two_letter_and_hyphen_sender_forms_both_match():
    """Both `VM-XXX` and `XX-XXXXXX` header shapes are covered."""
    assert rules.classify("VM-HDFCBANK", "")["category"] == "transaction"
    assert rules.classify("AD-AMAZON", "")["category"] == "order"


# --------------------------------------------------------------------------
# body evidence
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body,expected",
    [
        ("Rs 2,499 debited from A/c XX4321. Avl Bal 12,345.67", "transaction"),
        ("Rs 45,000 credited to your account by NEFT", "transaction"),
        ("Your card ending 4421 was used for a purchase of INR 499", "transaction"),
        ("EMI of Rs 4,200 debited via autopay mandate", "transaction"),
    ],
)
def test_money_bodies_are_transactions(body, expected):
    assert rules.classify("+919812345678", body)["category"] == expected


@pytest.mark.parametrize(
    "body",
    [
        "Your parcel is out for delivery today",
        "Tracking ID FMPC2041883210 dispatched from the hub",
        "Courier will reach you between 2 PM and 6 PM",
        "Your shipment has been delivered",
    ],
)
def test_delivery_bodies_are_orders(body):
    assert rules.classify("+919812345678", body)["category"] == "order"


@pytest.mark.parametrize(
    "body",
    [
        "FLAT 50% OFF on your next order. Use code SAVE50",
        "Mega sale ends tonight. Shop now and save up to 70%",
        "Limited period offer: extra 10% cashback. T&C apply",
    ],
)
def test_offer_bodies_are_promotions(body):
    assert rules.classify("+919812345678", body)["category"] == "promotion"


@pytest.mark.parametrize(
    "body",
    [
        "You have won Rs 25,00,000 in the lucky draw. Claim your prize now",
        "Your account will be blocked. Share OTP with our bank officer",
        "Urgent: complete KYC today or your account will be suspended",
    ],
)
def test_scam_bodies_are_spam(body):
    assert rules.classify("+919812345678", body)["category"] == "spam"


def test_negation_stops_legit_otp_warnings_from_reading_as_spam():
    """'do not share' appears in real bank OTPs; the negation must protect them."""
    result = rules.classify(
        "VM-HDFCBANK",
        "483920 is your OTP for NetBanking login. Valid for 10 mins. Do NOT share with anyone.",
    )
    assert result["category"] == "transaction", result
    assert result["scores"]["spam"] == 0.0
    assert any(e["kind"] == "negation" for e in result["evidence"])


def test_body_weights_are_summed_and_reported():
    result = rules.classify("+919812345678", "Rs 500 debited. Avl Bal 1000. UPI ref 123456789")
    assert result["scores"]["transaction"] >= 6.0
    assert len(result["evidence"]) >= 2
    assert all({"category", "kind", "pattern", "weight", "match"} <= set(e) for e in result["evidence"])


# --------------------------------------------------------------------------
# confidence, ties, degenerate input
# --------------------------------------------------------------------------


def test_empty_input_is_personal_at_035():
    result = rules.classify("", "")
    assert result["category"] == "personal"
    assert result["confidence"] == pytest.approx(0.35)
    assert result["evidence"] == []


def test_confidence_is_bounded_and_monotone_in_margin():
    weak = rules.classify("+919812345678", "Rs 100 debited")
    strong = rules.classify(
        "+919812345678",
        "Rs 2,499 debited from A/c XX4321. Avl Bal 12,345. UPI ref 812345678. Card 4421 spent",
    )
    assert 0.0 <= weak["confidence"] <= 0.99
    assert strong["confidence"] >= weak["confidence"]
    assert strong["confidence"] <= 0.99


def test_sender_match_forces_confidence_above_ninety_percent():
    result = rules.classify("VM-HDFCBANK", "random unrelated text about nothing at all")
    assert result["category"] == "transaction"
    assert result["confidence"] >= 0.9


def test_tie_break_order_prefers_transaction_then_order_then_spam():
    """Equal scores resolve in the documented order."""
    scores = {"transaction": 3.0, "promotion": 3.0}
    assert rules._winner(scores) == "transaction"
    assert rules._winner({"order": 2.0, "spam": 2.0}) == "order"
    assert rules._winner({"spam": 1.0, "promotion": 1.0}) == "spam"
    assert rules._winner({"promotion": 1.0, "personal": 1.0}) == "promotion"


def test_unknown_garbage_is_not_spam_by_default():
    assert rules.classify("+919812345678", "blah blah nothing to see")["category"] == "personal"


# --------------------------------------------------------------------------
# user rules
# --------------------------------------------------------------------------


def test_user_rule_overrides_shipped_sender_table():
    body = "Rs 500 debited from A/c XX1234"
    baseline = rules.classify("VM-HDFCBANK", body)
    assert baseline["category"] == "transaction"

    user_rules = [{"kind": "sender", "pattern": "^VM-HDFCBANK$", "category": "personal", "weight": 9}]
    overridden = rules.classify("VM-HDFCBANK", body, user_rules)
    assert overridden["category"] == "personal", overridden
    assert any(e["kind"] == "user_sender" for e in overridden["evidence"])
    assert "User rule" in overridden["reason"]


def test_user_body_rule_also_overrides():
    user_rules = [{"kind": "body", "pattern": "swiggy", "category": "promotion", "weight": 9}]
    result = rules.classify("+919812345678", "Your swiggy order is confirmed", user_rules)
    assert result["category"] == "promotion"


def test_invalid_user_rule_is_ignored_not_fatal():
    user_rules = [
        {"kind": "body", "pattern": "([unclosed", "category": "spam", "weight": 9},
        {"kind": "body", "pattern": "nonsense", "category": "not-a-category", "weight": 9},
    ]
    result = rules.classify("VM-HDFCBANK", "Rs 10 debited")
    assert result["category"] == "transaction"


# --------------------------------------------------------------------------
# ruleset loading
# --------------------------------------------------------------------------


def test_shipped_ruleset_covers_the_required_brands():
    summary = rules.shipped_summary()
    blob = " ".join(r["pattern"] for r in summary["senders"])
    for brand in (
        "HDFC", "ICICI", "SBI", "AXIS", "KOTAK", "YES", "PAYTM", "PHONEPE", "GPAY",
        "AMAZON", "FLIPKART", "SWIGGY", "ZOMATO", "UBER", "OLA", "IRCTC", "INDIGO",
        "DELHIVERY", "BLUEDART", "EKART", "JIO", "AIRTEL", "NETFLIX", "HOTSTAR", "ZERODHA",
    ):
        assert brand in blob, brand


def test_ruleset_counts_are_healthy():
    counts = rules.shipped_counts()
    assert counts["senders"] >= 25
    assert counts["body"] >= 20
    assert counts["negations"] >= 2
    assert set(counts["by_category"]) <= set(config.CATEGORIES)


def test_every_shipped_pattern_compiles():
    summary = rules.shipped_summary()
    import re

    for group in ("senders", "body", "negations"):
        for rule in summary[group]:
            re.compile(rule["pattern"])


def test_classify_result_shape_matches_contract():
    result = rules.classify("VM-HDFCBANK", "Rs 500 debited")
    assert set(result) >= {"category", "confidence", "scores", "evidence", "reason"}
    assert result["category"] in config.CATEGORIES
    assert isinstance(result["scores"], dict)
    assert set(result["scores"]) == set(config.CATEGORIES)
