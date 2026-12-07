"""The classifier: weighted evidence → category + confidence + why.

Two layers, as documented in README/docs/RULES.md:

1. sender identity — a regex table of bank / courier / brand headers,
2. body evidence — weighted patterns for money, shipments, offers, spam, chat,
   with negations for phrasing that *looks* like a signal but is not
   ("do not share this OTP" is what a real bank says).

User rules are evaluated first and override: if any user rule matches, its
category wins outright.  That is the whole point of letting the UI teach the
ruleset — a correction must beat the shipped table, not merely compete with it.
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from typing import Any, Iterable

from . import config

log = logging.getLogger("smsgrid.rules")

SENDER_BONUS = 2.0
USER_RULE_WEIGHT = 9.0
USER_RULE_CONFIDENCE = 0.94
EMPTY_CONFIDENCE = 0.35


class _Compiled:
    __slots__ = ("pattern", "category", "weight", "name", "kind", "raw")

    def __init__(self, raw: dict, kind: str) -> None:
        self.raw = raw
        self.kind = kind
        self.pattern = re.compile(raw["pattern"], re.IGNORECASE)
        self.category = raw["category"]
        self.weight = float(raw.get("weight", 1.0))
        self.name = raw.get("name")


def _compile_all(items: Iterable[dict], kind: str) -> list[_Compiled]:
    out: list[_Compiled] = []
    for raw in items:
        try:
            out.append(_Compiled(raw, kind))
        except (KeyError, re.error) as exc:  # a broken rule must not kill the app
            log.warning("skipping bad %s rule %r: %s", kind, raw, exc)
    return out


@lru_cache(maxsize=1)
def _load(path_str: str) -> tuple[list[_Compiled], list[_Compiled], list[_Compiled]]:
    data = json.loads(open(path_str, encoding="utf-8").read())
    return (
        _compile_all(data.get("senders", []), "sender"),
        _compile_all(data.get("body", []), "body"),
        _compile_all(data.get("negations", []), "negation"),
    )


def load_rules(path: str | None = None):
    """Return (senders, body, negations) compiled once per rules file."""
    target = path or str(config.rules_file())
    return _load(target)


def clear_cache() -> None:
    _load.cache_clear()


def shipped_counts(path: str | None = None) -> dict:
    senders, body, negations = load_rules(path)
    by_cat: dict[str, int] = {}
    for rule in (*senders, *body):
        by_cat[rule.category] = by_cat.get(rule.category, 0) + 1
    return {
        "senders": len(senders),
        "body": len(body),
        "negations": len(negations),
        "by_category": by_cat,
    }


def shipped_summary(path: str | None = None) -> dict:
    """The shipped ruleset as plain JSON-friendly dicts (for GET /api/rules)."""
    senders, body, negations = load_rules(path)
    version = 1
    try:
        version = json.loads(open(path or config.rules_file(), encoding="utf-8").read()).get(
            "version", 1
        )
    except (OSError, ValueError):
        pass
    return {
        "version": version,
        "senders": [r.raw for r in senders],
        "body": [r.raw for r in body],
        "negations": [r.raw for r in negations],
        "counts": shipped_counts(path),
    }


def _user_rules_compiled(user_rules: list[dict] | None) -> list[_Compiled]:
    if not user_rules:
        return []
    out: list[_Compiled] = []
    for raw in user_rules:
        try:
            category = raw["category"]
            if category not in config.CATEGORIES:
                log.warning("user rule with unknown category %r ignored", category)
                continue
            item = {
                "pattern": raw["pattern"],
                "category": category,
                "weight": float(raw.get("weight") or USER_RULE_WEIGHT),
                "name": raw.get("name") or "user rule",
            }
            out.append(_Compiled(item, raw.get("kind", "body")))
        except (KeyError, re.error, TypeError, ValueError) as exc:
            log.warning("skipping bad user rule %r: %s", raw, exc)
    return out


def _winner(scores: dict[str, float]) -> str:
    """Highest score, ties broken by the contract order."""
    best = None
    best_score = None
    for category in config.TIE_ORDER:
        score = scores.get(category, 0.0)
        if best is None or score > best_score:  # strict > keeps TIE_ORDER priority
            best, best_score = category, score
    return best or "personal"


def classify(sender: str, body: str, user_rules: list[dict] | None = None) -> dict:
    """Classify one message.  Never raises; empty input → personal @ 0.35."""
    sender = (sender or "").strip()
    body = body or ""

    senders, body_rules, negations = load_rules()
    scores: dict[str, float] = {c: 0.0 for c in config.CATEGORIES}
    evidence: list[dict] = []
    reasons: list[str] = []

    # ---- layer 0: user rules (highest authority) -------------------------
    user_matches: list[_Compiled] = []
    for rule in _user_rules_compiled(user_rules):
        target = sender if rule.kind == "sender" else body
        match = rule.pattern.search(target)
        if not match:
            continue
        weight = rule.weight if rule.weight else USER_RULE_WEIGHT
        scores[rule.category] += weight + (SENDER_BONUS if rule.kind == "sender" else 0.0)
        user_matches.append(rule)
        evidence.append(
            {
                "category": rule.category,
                "kind": f"user_{rule.kind}",
                "pattern": rule.pattern.pattern,
                "weight": round(weight, 2),
                "match": match.group(0)[:80],
            }
        )
        reasons.append(f"User rule /{rule.pattern.pattern}/ → {rule.category}")

    # ---- layer 1: sender identity ---------------------------------------
    sender_category = None
    for rule in senders:
        match = rule.pattern.search(sender)
        if not match:
            continue
        scores[rule.category] += rule.weight + SENDER_BONUS
        evidence.append(
            {
                "category": rule.category,
                "kind": "sender",
                "pattern": rule.pattern.pattern,
                "weight": round(rule.weight, 2),
                "match": match.group(0)[:80],
            }
        )
        label = rule.name or rule.category
        reasons.append(f"Sender {sender} matches a {rule.category} header ({label})")
        if sender_category is None:
            sender_category = rule.category
        break  # first (most specific) sender rule wins

    # ---- layer 2: body evidence -----------------------------------------
    for rule in body_rules:
        match = rule.pattern.search(body)
        if not match:
            continue
        scores[rule.category] += rule.weight
        evidence.append(
            {
                "category": rule.category,
                "kind": "body",
                "pattern": rule.pattern.pattern,
                "weight": round(rule.weight, 2),
                "match": match.group(0)[:80],
            }
        )

    for rule in negations:
        match = rule.pattern.search(body)
        if not match:
            continue
        scores[rule.category] += rule.weight  # negative weight
        evidence.append(
            {
                "category": rule.category,
                "kind": "negation",
                "pattern": rule.pattern.pattern,
                "weight": round(rule.weight, 2),
                "match": match.group(0)[:80],
            }
        )

    for category, score in list(scores.items()):
        if score < 0:
            scores[category] = 0.0

    # ---- decide ---------------------------------------------------------
    if user_matches:
        # A user correction overrides whatever the shipped table thinks.
        winner = _winner({r.category: r.weight for r in user_matches})
        if scores.get(winner, 0.0) <= 0:
            scores[winner] = USER_RULE_WEIGHT
        confidence = USER_RULE_CONFIDENCE
        reason = "; ".join(reasons[:3])
    elif any(scores.values()):
        winner = _winner(scores)
        ranked = sorted(scores.values(), reverse=True)
        margin = ranked[0] - (ranked[1] if len(ranked) > 1 else 0.0)
        confidence = min(0.99, 0.5 + 0.08 * margin + 0.02 * scores[winner])
        if sender_category == winner:
            confidence = max(confidence, 0.9)
        reason = "; ".join(reasons) if reasons else f"Body weights favour {winner}"
    else:
        winner = "personal"
        confidence = EMPTY_CONFIDENCE
        reason = "No sender or body evidence — treated as personal"

    return {
        "category": winner,
        "confidence": round(min(0.99, max(0.0, confidence)), 4),
        "scores": {k: round(v, 3) for k, v in scores.items()},
        "evidence": evidence,
        "reason": reason,
    }


def explain(sender: str, body: str, user_rules: list[dict] | None = None) -> dict:
    """classify() plus the extracted entities — the shape /api/classify returns."""
    from .extract import extract

    result = classify(sender, body, user_rules)
    result["extracted"] = extract(body, result["category"])
    return result


def patterns_for(category: str) -> list[dict[str, Any]]:
    senders, body, _ = load_rules()
    return [r.raw for r in (*senders, *body) if r.category == category]
