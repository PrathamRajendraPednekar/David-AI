"""Detects content that must not move to another provider without permission.

This is a pattern check, so it can miss things. It errs towards "sensitive": a false
positive only means the fallback provider needs the user's approval.
"""
import re

_SENSITIVE = re.compile(
    r"[\w.+-]+@[\w-]+\.\w+"                       # email address
    r"|(?<![\w.])\+?\d(?:[\s\-()]*\d){8,}"        # phone, card, account and ID numbers
    r"|\b(?:sk|gsk|ghp|AIza)[-_A-Za-z0-9]{16,}"   # API keys
    r"|\b(?:password|passcode|passwd|otp|cvv|pin (?:code|number)|api key|secret key|private key"
    r"|aadhaa?r|pan card|passport|ssn|social security|bank account|account number"
    r"|(?:credit|debit) card|medical|diagnos\w*|prescription|salary|confidential)\b",
    re.IGNORECASE)


def is_sensitive(*texts: str) -> bool:
    return any(_SENSITIVE.search(t or "") for t in texts)
