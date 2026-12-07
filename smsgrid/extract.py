"""Entity extraction from Indian transactional SMS.

``extract(body, category)`` returns a dict with the four entity families the
contract defines — codes, transaction, reminder, delivery.  It never raises:
every detector is individually guarded and an unexpected failure degrades that
one family to ``None``, because one malformed SMS must never take down ingest.

Design notes
------------
* Amounts are chosen by proximity to the debit/credit verb, and any amount that
  belongs to an ``Avl Bal`` clause is excluded from the transaction amount (it
  is the balance, not the movement).
* 4–8 digit codes are only accepted next to OTP-ish language, so years, amounts,
  reference numbers and account-number tails don't leak into the code list.
* Dates accept the Indian SMS conventions (dd-mm-yyyy, 15 Dec 2026, Dec 15,
  tomorrow) and are interpreted as UTC for determinism; the app is day-granular.
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

log = logging.getLogger("smsgrid.extract")

# --------------------------------------------------------------------------
# shared regex helpers
# --------------------------------------------------------------------------

MONEY = r"(?:₹|\brs\b\.?|\binr\b|\brupees\b)"
_AMT = r"([0-9]{1,3}(?:,[0-9]{2,3})*(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)"

MONEY_RE = re.compile(rf"(?:₹|(?<![a-z])rs\.?\s*|(?<![a-z])inr\s*|(?<![a-z])rupees\s*){_AMT}", re.I)
BARE_AMOUNT_RE = re.compile(rf"(?<![\w.]){_AMT}(?![\w.])")

BALANCE_RE = re.compile(
    rf"(?:avl|avail(?:able)?|closing|updated|current)\s*(?:\.)?\s*(?:bal(?:ance)?)[^0-9₹]{{0,24}}"
    rf"(?:{MONEY}\s*)?{_AMT}",
    re.I,
)
BALANCE_SHORT_RE = re.compile(rf"\bbal(?:ance)?\s*[:=]?\s*(?:{MONEY}\s*)?{_AMT}", re.I)

DEBIT_WORDS = re.compile(
    r"\b(debited|debit|withdrawn|withdrawal|spent|paid|payment of|purchase[sd]?|"
    r"transferred|transfer of|sent|deducted|charged|dr\b)",
    re.I,
)
CREDIT_WORDS = re.compile(
    r"\b(credited|credit|received|deposited|refund(?:ed)?|reversed|cashback|"
    r"salary|cr\b|added to)",
    re.I,
)

ACCOUNT_RE = re.compile(
    r"\b(?:a/?c|acc(?:ount)?|card|cc)\s*(?:no\.?|number)?\s*[:#]?\s*"
    r"(?:ending\s*(?:with\s*)?|xx+|\*+|\.\.\.?)*\s*([0-9]{2,4}|[xX*]{2,6}[0-9]{2,4})\b",
    re.I,
)
CARD_ENDING_RE = re.compile(r"\b(?:card|cc)\s*(?:no\.?)?\s*(?:ending\s*(?:with\s*)?|xx+|\*+)\s*([0-9]{4})\b", re.I)

VPA_RE = re.compile(r"\b([a-z0-9][a-z0-9._\-]{1,30})@([a-z]{2,20})\b", re.I)
UPI_INFO_RE = re.compile(r"\bUPI\s*/\s*[A-Z0-9]+\s*/\s*[A-Z0-9]+\s*/\s*([A-Za-z0-9 _\-]{2,40})", re.I)
AT_MERCHANT_RE = re.compile(
    r"\b(?:at|to|towards|from)\s+((?:[A-Z][A-Za-z0-9&.'\-]*)(?:\s+[A-Z][A-Za-z0-9&.'\-]*){0,3})"
)
TXN_REF_RE = re.compile(r"\b(?:txn|ref|rrn|utr|upi)\s*(?:id|no\.?|ref)?\s*[:#]?\s*([A-Z0-9]{8,24})", re.I)
PNR_RE = re.compile(r"\b(?:pnr|pnp)\s*(?:no\.?|number|:)?\s*([0-9]{8,12}|[A-Z]{2,3}[0-9]{6,8})\b", re.I)

# --------------------------------------------------------------------------
# dates
# --------------------------------------------------------------------------

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

D_MY_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]({_MONTH_ALT})\.?[\s,\-/.]*(\d{{4}})\b", re.I)
# "01-Dec-26" — two-digit years appear constantly in bank SMS; restrict to
# 19xx/20xx-sized prefixes and refuse to swallow a clock time ("20 Dec 19:20").
D_MY_YY_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]({_MONTH_ALT})\.?[\s,\-/.]*((?:19|20)\d{{2}}|\d{{2}})(?![\d:])",
    re.I,
)
MY_D_RE = re.compile(rf"\b({_MONTH_ALT})\.?[\s\-/.]*(\d{{1,2}})(?:st|nd|rd|th)?[\s,\-/.]*(\d{{4}})?\b", re.I)
# "20 Dec at 19:20", "due 5th Jan" — day+month with no year at all.
D_MY_BARE_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]?({_MONTH_ALT})\b", re.I)
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b")
RELATIVE_RE = re.compile(r"\b(today|tonight|tomorrow|tmrw|day after tomorrow)\b", re.I)
TIME_RE = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\b", re.I)
TIME_HRS_RE = re.compile(r"\b(\d{1,2}):(\d{2})\s*(?:hrs|h|hr)?\b", re.I)


def _mk(y: int, mo: int, d: int, hh: int = 9, mm: int = 0) -> int | None:
    try:
        return int(datetime(y, mo, d, hh, mm, tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return None


def _resolve_year(month: int, day: int, now: datetime, bias: str = "future") -> int:
    """Year-less dates: the next occurrence for bills (future), the last one for
    transactions (a bank SMS always describes the past)."""
    year = now.year
    try:
        candidate = datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return year
    if bias == "past":
        if candidate.date() > now.date():
            year -= 1
        return year
    if candidate.date() < now.date() - timedelta(days=1):
        year += 1
    return year


def _find_time(text: str, after: int, window: int = 48) -> tuple[int, int] | None:
    chunk = text[after : after + window]
    m = TIME_HRS_RE.search(chunk)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh < 24 and 0 <= mm < 60:
            return hh, mm
    for m in TIME_RE.finditer(chunk):
        hh = int(m.group(1))
        mm = int(m.group(2) or 0)
        mer = (m.group(3) or "").lower().replace(".", "")
        if mer == "pm" and hh < 12:
            hh += 12
        elif mer == "am" and hh == 12:
            hh = 0
        elif not mer and not (0 <= hh <= 23):
            continue
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    return None


def parse_date(text: str, now: datetime | None = None, bias: str = "future") -> int | None:
    """First date mentioned in ``text`` as epoch ms, or None.

    ``bias`` picks the year for year-less dates: "future" for due dates,
    "past" for transaction timestamps.
    """
    if not text:
        return None
    now = now or datetime.now(timezone.utc)

    m = NUMERIC_DATE_RE.search(text)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = int(y) + (2000 if len(y) == 2 else 0)
        if a > 12 and b <= 12:  # dd-mm-yyyy
            day, month = a, b
        elif b > 12 and a <= 12:  # mm-dd-yyyy (rare, but seen in exports)
            day, month = b, a
        else:
            day, month = a, b  # Indian default is dd-mm
        tm = _find_time(text, m.end())
        hh, mm = tm if tm else (9, 0)
        return _mk(year, month, day, hh, mm)

    for regex, order in ((D_MY_RE, "dmy"), (D_MY_YY_RE, "dmy"), (MY_D_RE, "mdy")):
        m = regex.search(text)
        if not m:
            continue
        if order == "dmy":
            day, month_word, year = int(m.group(1)), m.group(2), m.group(3)
        else:
            month_word, day, year = m.group(1), int(m.group(2)), m.group(3)
        month = _MONTHS.get(month_word.lower())
        if not month:
            continue
        if year and len(str(year)) == 2:
            resolved = 2000 + int(year) if int(year) < 70 else 1900 + int(year)
        elif year:
            resolved = int(year)
        else:
            resolved = _resolve_year(month, day, now, bias)
        tm = _find_time(text, m.end())
        hh, mm = tm if tm else (9, 0)
        return _mk(resolved, month, day, hh, mm)

    m = D_MY_BARE_RE.search(text)
    if m:
        day, month_word = int(m.group(1)), m.group(2)
        month = _MONTHS.get(month_word.lower())
        if month:
            resolved = _resolve_year(month, day, now, bias)
            tm = _find_time(text, m.end())
            hh, mm = tm if tm else (9, 0)
            return _mk(resolved, month, day, hh, mm)

    m = RELATIVE_RE.search(text)
    if m:
        word = m.group(1).lower()
        base = now
        if word in ("tomorrow", "tmrw"):
            base = now + timedelta(days=1)
        elif word == "day after tomorrow":
            base = now + timedelta(days=2)
        tm = _find_time(text, m.end())
        hh, mm = tm if tm else (9, 0)
        return _mk(base.year, base.month, base.day, hh, mm)

    return None


def parse_duration_ms(text: str) -> int | None:
    """'valid for 10 minutes' / 'expires in 5 mins' / 'valid for 2 hrs'."""
    m = re.search(r"\b(?:valid(?:\s+for)?|expir(?:es|y|ing)|within)\s*(?:in|:)?\s*"
                  r"(\d{1,3})\s*(sec(?:ond)?s?|min(?:ute)?s?|hrs?|hours?)\b", text, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        if unit.startswith("sec"):
            return n * 1000
        if unit.startswith("min"):
            return n * 60_000
        return n * 3_600_000
    return None


# --------------------------------------------------------------------------
# codes / OTPs
# --------------------------------------------------------------------------

_OTP_CONTEXT = re.compile(
    r"\b(?:otp|o\.t\.p|one[\s-]?time[\s-]?(?:pass(?:word|code)?|password)|"
    r"verification code|verification number|security code|passcode|auth(?:entication)? code|"
    r"code)\b",
    re.I,
)
_CODE_RE = re.compile(r"(?<![\d])([0-9]{4,8})(?![\d])")
_PURPOSE_LOGIN = re.compile(r"\b(?:log\s?in|login|sign\s?in|signin|account access|net\s?banking)\b", re.I)
_PURPOSE_PAYMENT = re.compile(r"\b(?:payment|pay|transaction|txn|upi|card|debit|transfer|mandate)\b", re.I)
_PURPOSE_VERIFY = re.compile(r"\b(?:verif(?:y|ication)|kyc|confirm|registration|register|activate)\b", re.I)

_YEAR_LIKE = {str(y) for y in range(1990, 2101)}


def _code_is_plausible(token: str, text: str, start: int, end: int) -> bool:
    if token in _YEAR_LIKE:
        return False
    before = text[max(0, start - 6) : start]
    after = text[end : end + 4]
    if re.search(r"(?:₹|rs\.?|inr)\s*$", before, re.I):
        return False  # amount
    if re.match(r"^[.,]\d{2}\b", after):
        return False  # money with decimals
    if re.search(r"(?:a/c|acc(?:ount)?|card|xx|\*)\s*$", before, re.I):
        return False  # account tail
    return True


def extract_codes(body: str, now_ms: int | None = None, category: str | None = None) -> list[dict]:
    """OTP-ish codes with purpose and expiry.  Scam messages are skipped."""
    if not body or category == "spam":
        return []
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    contexts = [m for m in _OTP_CONTEXT.finditer(body)]
    if not contexts:
        return []

    duration = parse_duration_ms(body)
    found: list[dict] = []
    seen: set[str] = set()

    for ctx in contexts:
        # look just after the keyword first ("OTP: 4839", "OTP is 483920"),
        # then a short window before ("123456 is your OTP").
        windows = [(ctx.end(), min(len(body), ctx.end() + 40)), (max(0, ctx.start() - 40), ctx.start())]
        for win_start, win_end in windows:
            chunk = body[win_start:win_end]
            for m in _CODE_RE.finditer(chunk):
                token = m.group(1)
                abs_start, abs_end = win_start + m.start(1), win_start + m.end(1)
                if not _code_is_plausible(token, body, abs_start, abs_end):
                    continue
                # a bare "code" keyword is weaker: require the token to be close
                if ctx.group(0).lower() == "code" and len(token) not in (4, 6):
                    continue
                if token in seen:
                    continue
                seen.add(token)
                purpose = "otp"
                window_text = body[max(0, ctx.start() - 80) : min(len(body), ctx.end() + 80)]
                if _PURPOSE_LOGIN.search(window_text):
                    purpose = "login"
                elif _PURPOSE_PAYMENT.search(window_text):
                    purpose = "payment"
                elif _PURPOSE_VERIFY.search(window_text):
                    purpose = "verification"
                expires = None
                if duration:
                    expires = now_ms + duration
                else:
                    near = body[ctx.end() : ctx.end() + 120]
                    ts = _valid_until_clock(near, now_ms)
                    expires = ts if ts else now_ms + 10 * 60_000
                found.append(
                    {
                        "code": token,
                        "purpose": purpose,
                        "expires_at": expires,
                        "confidence": 0.95 if len(token) == 6 else 0.85,
                    }
                )
                break
            if found and found[-1]["code"] in seen:
                break

    return found[:2]


def _valid_until_clock(text: str, now_ms: int) -> int | None:
    """'valid till 9:45 pm' → today/tomorrow at that clock time."""
    m = re.search(r"\b(?:valid\s*(?:till|until|upto|up to)|expires?\s*(?:at|by))\s*"
                  r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", text, re.I)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    mer = (m.group(3) or "").lower()
    if mer == "pm" and hh < 12:
        hh += 12
    elif mer == "am" and hh == 12:
        hh = 0
    now = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target < now:
        target += timedelta(days=1)
    return int(target.timestamp() * 1000)


# --------------------------------------------------------------------------
# transactions
# --------------------------------------------------------------------------

MERCHANT_CATEGORIES: dict[str, str] = {
    "swiggy": "food", "zomato": "food", "dominos": "food", "domino": "food", "eatfit": "food",
    "box8": "food", "blinkit": "food", "zepto": "food", "bigbasket": "food", "instamart": "food",
    "starbucks": "food", "kfc": "food", "mcdonald": "food", "cafe": "food", "restaurant": "food",
    "amazon": "shopping", "flipkart": "shopping", "myntra": "shopping", "ajio": "shopping",
    "nykaa": "shopping", "meesho": "shopping", "snapdeal": "shopping", "tatacliq": "shopping",
    "croma": "shopping", "reliance": "shopping", "ikea": "shopping", "decathlon": "shopping",
    "uber": "travel", "ola": "travel", "rapido": "travel", "irctc": "travel", "indigo": "travel",
    "airindia": "travel", "vistara": "travel", "spicejet": "travel", "redbus": "travel",
    "makemytrip": "travel", "goibibo": "travel", "cleartrip": "travel", "akasa": "travel",
    "jio": "utilities", "airtel": "utilities", "vodafone": "utilities", "vi ": "utilities",
    "bsnl": "utilities", "bescom": "utilities", "electricity": "utilities", "gas": "utilities",
    "water bill": "utilities", "broadband": "utilities", "act fibernet": "utilities",
    "netflix": "entertainment", "hotstar": "entertainment", "spotify": "entertainment",
    "prime video": "entertainment", "sonyliv": "entertainment", "zee5": "entertainment",
    "bookmyshow": "entertainment", "pvr": "entertainment", "inox": "entertainment",
    "salary": "income", "interest": "income", "dividend": "income", "refund": "income",
    "apollo": "health", "pharmeasy": "health", "1mg": "health", "practo": "health",
    "hospital": "health", "pharmacy": "health", "cult": "health",
    "byju": "education", "unacademy": "education", "coursera": "education", "udemy": "education",
    "school": "education", "college": "education",
    "hp": "fuel", "indian oil": "fuel", "iocl": "fuel", "bpcl": "fuel", "shell": "fuel",
    "petrol": "fuel", "fuel": "fuel",
    "zerodha": "transfer", "groww": "transfer", "upstox": "transfer", "mutual fund": "transfer",
    "sip": "transfer", "nps": "transfer", "ppf": "transfer",
    "atm": "cash", "cash withdrawal": "cash",
}


def _money_value(token: str) -> float | None:
    try:
        return round(float(token.replace(",", "")), 2)
    except ValueError:
        return None


def merchant_category(name: str | None) -> str:
    if not name:
        return "other"
    low = name.lower()
    for key, category in MERCHANT_CATEGORIES.items():
        if key in low:
            return category
    return "other"


def _balance_spans(body: str) -> list[tuple[int, int]]:
    return [m.span() for m in BALANCE_RE.finditer(body)] + [m.span() for m in BALANCE_SHORT_RE.finditer(body)]


def _pick_amount(body: str, verb_span: tuple[int, int]) -> float | None:
    """Money value closest to the direction verb, ignoring balance clauses."""
    blocked = _balance_spans(body)
    candidates: list[tuple[int, float]] = []
    for m in MONEY_RE.finditer(body):
        value = _money_value(m.group(1))
        if value is None:
            continue
        start, end = m.span()
        if any(bs <= start < be or bs < end <= be for bs, be in blocked):
            continue
        candidates.append((start, value))
    if not candidates:
        return None
    verb_start, verb_end = verb_span
    # prefer the first amount at/after the verb, else the nearest before it
    after = [c for c in candidates if c[0] >= verb_start]
    if after:
        return min(after, key=lambda c: c[0])[1]
    return max(candidates, key=lambda c: c[0])[1]


def _extract_account(body: str) -> str | None:
    m = CARD_ENDING_RE.search(body)
    if m:
        return f"XX{m.group(1)}"
    m = ACCOUNT_RE.search(body)
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(1))
    if len(digits) < 2:
        return None
    tail = digits[-4:]
    return f"XX{tail}"


_MERCHANT_STOP = {
    "your", "the", "a", "an", "this", "that", "account", "a/c", "ac", "card", "on", "via",
    "for", "from", "to", "at", "today", "avl", "bal", "balance", "by", "using", "towards",
    "you", "and", "with", "has", "have", "been", "is", "was", "successfully", "now",
    "ending", "no", "number", "no.",
}


def _clean_merchant(name: str | None) -> str | None:
    """Trim a merchant candidate down to something a human would recognise."""
    if not name:
        return None
    name = re.sub(r"[^A-Za-z0-9&.'\-\s]", " ", name)
    words = [w for w in name.split() if w]
    while words and words[-1].lower().strip(".") in _MERCHANT_STOP:
        words.pop()
    while words and words[0].lower().strip(".") in _MERCHANT_STOP:
        words.pop(0)
    words = words[:3]
    if not words:
        return None
    joined = " ".join(words).strip(" .-")
    if len(joined) < 2:
        return None
    if re.fullmatch(r"[xX*\d]+", joined):
        return None
    return _tidy_merchant(joined)


def _extract_merchant(body: str) -> str | None:
    m = UPI_INFO_RE.search(body)
    if m:
        name = _clean_merchant(m.group(1))
        if name:
            return name
    m = re.search(r"\b(?:to|towards)\s+(?:vpa\s+|upi\s+id\s+)?([a-z0-9][a-z0-9._\-]{1,30})@([a-z]{2,20})\b",
                  body, re.I)
    if m:
        name = _clean_merchant(m.group(1).replace(".", " ").replace("_", " "))
        if name:
            return name
    m = VPA_RE.search(body)
    if m:
        name = _clean_merchant(m.group(1).replace(".", " ").replace("_", " "))
        if name:
            return name
    for m in AT_MERCHANT_RE.finditer(body):
        name = _clean_merchant(m.group(1))
        if name:
            return name
    return None


def _tidy_merchant(name: str) -> str:
    name = re.sub(r"\s+", " ", name).strip(" .,-/")
    if name.isupper() and len(name) > 3:
        return name.title()
    if name.islower() and len(name) > 2:
        return name.title()
    return name[:60]


def extract_transaction(body: str, now_ms: int | None = None) -> dict | None:
    """Debit/credit event with amount, account, merchant, balance, category."""
    if not body:
        return None
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    debit = DEBIT_WORDS.search(body)
    credit = CREDIT_WORDS.search(body)
    if not debit and not credit:
        return None
    if debit and credit:
        # "Rs 500 debited... Rs 500 credited" happens on reversals; earliest wins.
        direction = "debit" if debit.start() <= credit.start() else "credit"
        verb = debit if direction == "debit" else credit
    else:
        direction = "debit" if debit else "credit"
        verb = debit or credit
    assert verb is not None

    amount = _pick_amount(body, verb.span())
    if amount is None:
        # "sent Rs.500" style already covered; a bare number after 'paid 500' is not
        # safe to guess, so bail rather than invent a transaction.
        return None
    if amount <= 0:
        return None

    balance = None
    bm = BALANCE_RE.search(body) or BALANCE_SHORT_RE.search(body)
    if bm:
        balance = _money_value(bm.group(1))

    merchant = _extract_merchant(body)
    account = _extract_account(body)
    category = merchant_category(merchant)
    if direction == "credit" and category == "other":
        if re.search(r"\b(?:salary|payroll)\b", body, re.I):
            category = "income"
        elif re.search(r"\b(?:refund|reversal|cashback)\b", body, re.I):
            category = "income"
        else:
            category = "transfer"
    if direction == "debit" and category == "other":
        category = "transfer" if re.search(r"\b(?:upi|imps|neft|rtgs|transfer)\b", body, re.I) else "other"

    occurred = parse_date(body, bias="past") or now_ms
    ref = TXN_REF_RE.search(body)
    return {
        "direction": direction,
        "amount": amount,
        "currency": "INR",
        "account": account,
        "merchant": merchant,
        "category": category,
        "balance": balance,
        "occurred_at": occurred,
        "ref": ref.group(1) if ref else None,
        "raw": body[:500],
    }


# --------------------------------------------------------------------------
# reminders
# --------------------------------------------------------------------------

BILL_WORDS = re.compile(
    r"\b(?:due(?:\s+on|\s+by|\s+date)?|pay\s+by|last\s+date|payment\s+due|autopay|auto-?debit|"
    r"bill\s+of|bill\s+amount|minimum\s+due|total\s+due|statement\s+due|recharge\s+due|"
    r"installment\s+due|emi\s+due|premium\s+due)\b",
    re.I,
)
TRAVEL_WORDS = re.compile(r"\b(?:pnr|train|flight|bus|boarding|departure|arrival|coach|seat|e-?ticket)\b", re.I)
APPT_WORDS = re.compile(r"\b(?:appointment|consultation|slot|booking\s+(?:confirmed|for)|doctor|"
                        r"demo|meeting|visit\s+scheduled)\b", re.I)


def extract_reminder(body: str, now_ms: int | None = None) -> dict | None:
    """Bill / travel / delivery / appointment reminder, only when a due date exists."""
    if not body:
        return None
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    due = None
    kind = None
    title = None

    if BILL_WORDS.search(body):
        kind = "bill"
        due = parse_date(body)
        if due is None:
            m = re.search(r"\b(?:in|within)\s+(\d{1,2})\s*(?:days?|hrs?|hours?)\b", body, re.I)
            if m:
                due = now_ms + int(m.group(1)) * (86_400_000 if "d" in m.group(0).lower() else 3_600_000)
        amount = None
        moneys = list(MONEY_RE.finditer(body))
        if moneys:
            amount = _money_value(moneys[0].group(1))
        issuer = _bill_issuer(body)
        title = f"{issuer or 'Bill'} payment" if issuer else "Bill payment"
        if amount:
            title += f" — ₹{amount:,.0f}"
        return {
            "kind": "bill",
            "title": title[:120],
            "due_at": due,
            "amount": amount,
            "notes": body[:200],
        }

    if TRAVEL_WORDS.search(body):
        pnr = PNR_RE.search(body)
        due = parse_date(body)
        if pnr or due:
            kind = "travel"
            carrier = _travel_carrier(body)
            title_bits = [carrier or "Travel"]
            if pnr:
                title_bits.append(f"PNR {pnr.group(1)}")
            title = " · ".join(title_bits)
            amount = None
            moneys = list(MONEY_RE.finditer(body))
            if moneys:
                amount = _money_value(moneys[0].group(1))
            return {
                "kind": "travel",
                "title": title[:120],
                "due_at": due,
                "amount": amount,
                "notes": body[:200],
                "pnr": pnr.group(1) if pnr else None,
            }

    if APPT_WORDS.search(body):
        due = parse_date(body)
        if due:
            return {
                "kind": "appointment",
                "title": _first_sentence(body)[:120] or "Appointment",
                "due_at": due,
                "amount": None,
                "notes": body[:200],
            }

    _ = (kind, title)  # kind/title only annotated for readability above
    return None


def _bill_issuer(body: str) -> str | None:
    m = re.search(r"\b(?:your\s+)?([A-Z][A-Za-z&]{2,20}(?:\s+[A-Z][A-Za-z&]{2,20})?)\s+"
                  r"(?:credit\s+card|card|bill|statement)\b", body)
    if m and m.group(1).lower() not in {"the", "your", "total", "minimum"}:
        return m.group(1)
    return None


def _travel_carrier(body: str) -> str | None:
    m = re.search(r"\b(train|flight|bus|indigo|air india|vistara|spicejet|akasa|irctc|"
                  r"redbus|makemytrip)\b", body, re.I)
    return m.group(1).title() if m else None


def _first_sentence(body: str) -> str:
    return re.split(r"[.\n]", body.strip(), maxsplit=1)[0]


# --------------------------------------------------------------------------
# deliveries
# --------------------------------------------------------------------------

COURIERS = (
    ("Blue Dart", r"blue\s?dart|\bbd\b"),
    ("Delhivery", r"delhivery"),
    ("DTDC", r"dtdc"),
    ("Ekart", r"ekart"),
    ("XpressBees", r"xpress\s?bees"),
    ("Shadowfax", r"shadowfax"),
    ("India Post", r"india\s?post|speed\s?post"),
    ("FedEx", r"fed\s?ex"),
    ("DHL", r"\bdhl\b"),
    ("Aramex", r"aramex"),
    ("Ecom Express", r"ecom\s?express"),
)

STATUS_PATTERNS = (
    ("delivered", r"\b(?:is\s+)?delivered\b|\bdelivered\s+(?:to|at)\b|\bhas\s+been\s+delivered\b"),
    ("out_for_delivery", r"\bout\s+for\s+delivery\b|\barriving\s+today\b|\bwill\s+be\s+delivered\s+today\b"),
    ("attempted", r"\bdelivery\s+attempt\b|\battempted\s+delivery\b|\bnot\s+available\s+at\s+the\s+address\b"),
    ("rto", r"\brto\b|\breturn(?:ing)?\s+to\s+(?:origin|seller|shipper)\b"),
    ("picked_up", r"\bpicked\s+up\b|\bcollected\s+from\b"),
    ("in_transit", r"\bin\s+transit\b|\bdispatched\b|\bshipped\b|\bhas\s+left\b|\breached\b|"
                   r"\bat\s+(?:the\s+)?(?:hub|facility|sorting)\b"),
    ("ordered", r"\border\s+(?:placed|confirmed)\b|\bconfirmed\s+your\s+order\b|\bpacked\b"),
)

TRACKING_RE = re.compile(
    r"\b(?:awb|tracking|consignment|docket|shipment|order)\s*(?:no\.?|id|number|#)?\s*[:#]?\s*"
    r"([A-Z0-9][A-Z0-9\-]{7,22})\b",
    re.I,
)
TRACKING_BARE_RE = re.compile(r"\b(?:FMPC|FMPP|AWB|DLV)[A-Z0-9]{6,16}\b")


def extract_delivery(body: str, now_ms: int | None = None) -> dict | None:
    """Courier, tracking id, status and ETA when the SMS is about a parcel."""
    if not body:
        return None
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)

    courier = None
    for name, pattern in COURIERS:
        if re.search(pattern, body, re.I):
            courier = name
            break

    status = None
    for name, pattern in STATUS_PATTERNS:
        if re.search(pattern, body, re.I):
            status = name
            break

    tracking = None
    m = TRACKING_RE.search(body)
    if m:
        candidate = m.group(1).strip("-")
        if not re.fullmatch(r"\d{1,6}", candidate):
            tracking = candidate
    if not tracking:
        m = TRACKING_BARE_RE.search(body)
        if m:
            tracking = m.group(0)

    if not courier and not (tracking and status):
        return None
    if not status and not tracking:
        return None

    eta = parse_date(body) if status != "delivered" else None
    merchant = _delivery_merchant(body)
    return {
        "courier": courier,
        "tracking_id": tracking,
        "status": status or "in_transit",
        "eta": eta,
        "merchant": merchant,
    }


def _delivery_merchant(body: str) -> str | None:
    m = re.search(r"\b(?:from|for|of)\s+([A-Z][A-Za-z0-9&.'\-]{2,20})", body)
    if m:
        name = m.group(1)
        if name.lower() not in {"the", "your", "order", "delivery"}:
            return _tidy_merchant(name)
    m = re.search(r"\b(amazon|flipkart|myntra|ajio|meesho|nykaa|snapdeal|tatacliq|croma|"
                  r"reliance|ikea|decathlon|swiggy|zomato|blinkit|zepto|bigbasket)\b", body, re.I)
    if m:
        return _tidy_merchant(m.group(1))
    return None


# --------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------


def empty() -> dict:
    return {"codes": [], "transaction": None, "reminder": None, "delivery": None}


def extract(body: str, category: str = "personal", now_ms: int | None = None) -> dict:
    """All entities in one message.  Never raises."""
    result = empty()
    if not body:
        return result
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    lowered = body.lower()

    try:
        result["codes"] = extract_codes(body, now_ms, category)
    except Exception:  # pragma: no cover - defensive
        log.exception("code extraction failed")

    if category not in ("spam",):
        try:
            result["transaction"] = extract_transaction(body, now_ms)
        except Exception:  # pragma: no cover
            log.exception("transaction extraction failed")

        try:
            result["delivery"] = extract_delivery(body, now_ms)
        except Exception:  # pragma: no cover
            log.exception("delivery extraction failed")

        try:
            result["reminder"] = extract_reminder(body, now_ms)
        except Exception:  # pragma: no cover
            log.exception("reminder extraction failed")

    # A delivery SMS is also a reminder-worthy event, but only if it has an ETA
    # and is not already delivered; the API writes both rows independently.
    _ = lowered
    return result


def _days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def describe(entities: dict) -> str:
    """One-line human summary (used by selftest logging)."""
    bits: list[str] = []
    for code in entities.get("codes") or []:
        bits.append(f"code {code['code']} ({code['purpose']})")
    txn = entities.get("transaction")
    if txn:
        bits.append(f"{txn['direction']} ₹{txn['amount']:,.2f} {txn.get('merchant') or ''}".strip())
    rem = entities.get("reminder")
    if rem:
        bits.append(f"reminder {rem['kind']}: {rem['title']}")
    dlv = entities.get("delivery")
    if dlv:
        bits.append(f"delivery {dlv.get('courier') or ''} {dlv.get('status')}".strip())
    return "; ".join(bits) or "nothing extracted"


__all__: list[Any] = [
    "extract",
    "extract_codes",
    "extract_transaction",
    "extract_reminder",
    "extract_delivery",
    "parse_date",
    "parse_duration_ms",
    "merchant_category",
    "describe",
]
