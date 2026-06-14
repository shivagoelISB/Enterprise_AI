"""PII detection and redaction for both inbound queries and outbound LLM responses.

Covers
------
- US Social Security Numbers
- Email addresses
- US and international phone numbers
- Saudi / GCC 10-digit national IDs  (starts with 1 = citizen, 2 = resident)
- Saudi IBAN  (SA + 22 alphanumeric chars)
- Generic IBAN  (2-letter country code + 2 digits + up to 30 alphanumeric)
- Credit / debit card numbers  (Visa, Mastercard, Amex, Discover)
- Passport numbers  (1-2 letters + 6-9 digits)
- International phone numbers  (+country-code format)

Usage
-----
    from src.services.pii.scanner import scan, redact, contains_pii

    safe_text, matches = redact(llm_answer)
    if matches:
        logger.warning("Redacted %d PII match(es) from response", len(matches))

    is_clean = contains_pii(user_query)   # True  → PII present
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PIIMatch:
    category: str   # human-readable label
    start: int      # character offset in the original string
    end: int
    matched: str    # the exact substring that was matched


# ---------------------------------------------------------------------------
# Pattern registry  (order matters — more specific patterns first)
# ---------------------------------------------------------------------------

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # US SSN — 123-45-6789
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),

    # Credit / debit cards — no spaces / dashes, 13-16 digits
    # Visa (4…), Mastercard (51-55…), Amex (34/37…), Discover (6011/65…)
    (
        "credit_card",
        re.compile(
            r"\b(?:"
            r"4\d{12}(?:\d{3})?"            # Visa 13 or 16
            r"|5[1-5]\d{14}"                # Mastercard
            r"|3[47]\d{13}"                 # Amex
            r"|6(?:011|5\d{2})\d{12}"       # Discover
            r")\b"
        ),
    ),

    # Saudi IBAN — SA followed by 22 alphanumeric chars
    ("iban_sa", re.compile(r"\bSA\d{2}[A-Z0-9]{18}\b", re.IGNORECASE)),

    # Generic IBAN — 2 alpha + 2 digit + up to 30 alphanumeric (15-34 chars total)
    (
        "iban",
        re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", re.IGNORECASE),
    ),

    # Saudi / GCC national ID — exactly 10 digits, starts with 1 (citizen) or 2 (resident)
    # Requires non-digit boundary on both sides to avoid matching phone fragments.
    ("national_id_sa", re.compile(r"(?<!\d)[12]\d{9}(?!\d)")),

    # Passport number — 1-2 letters then 6-9 digits  (generic international format)
    ("passport", re.compile(r"\b[A-Z]{1,2}\d{6,9}\b")),

    # International phone  +966 50 123 4567 / +1-800-555-0199
    (
        "phone_intl",
        re.compile(r"\+\d{1,3}[-.\s]?\(?\d{1,4}\)?[-.\s]?\d{1,4}[-.\s]?\d{1,9}(?!\d)"),
    ),

    # US phone  (800) 555-0199 / 800-555-0199 / 800.555.0199
    (
        "phone_us",
        re.compile(
            r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"
        ),
    ),

    # Email address
    (
        "email",
        re.compile(
            r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b",
            re.IGNORECASE,
        ),
    ),
]

_REDACT_PLACEHOLDER = "[REDACTED:{category}]"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def scan(text: str) -> list[PIIMatch]:
    """Return all PII matches found in *text*, in order of appearance.

    When patterns overlap, the first (higher-priority) match wins and the
    overlapping region is skipped for subsequent patterns.
    """
    if not text:
        return []

    matches: list[PIIMatch] = []
    # Track which character positions are already claimed by an earlier match
    claimed: set[int] = set()

    for category, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            span = set(range(m.start(), m.end()))
            if span & claimed:
                continue  # overlaps an existing match — skip
            claimed |= span
            matches.append(
                PIIMatch(
                    category=category,
                    start=m.start(),
                    end=m.end(),
                    matched=m.group(),
                )
            )

    # Return in document order
    matches.sort(key=lambda x: x.start)
    return matches


def redact(text: str) -> tuple[str, list[PIIMatch]]:
    """Replace all PII occurrences in *text* with ``[REDACTED:<category>]``.

    Returns:
        (redacted_text, list_of_PIIMatch)  — the match list is empty when no
        PII was found, in which case ``redacted_text == text``.
    """
    matches = scan(text)
    if not matches:
        return text, []

    parts: list[str] = []
    cursor = 0
    for m in matches:
        parts.append(text[cursor : m.start])
        parts.append(_REDACT_PLACEHOLDER.format(category=m.category))
        cursor = m.end
    parts.append(text[cursor:])

    return "".join(parts), matches


def contains_pii(text: str) -> bool:
    """Return True if *text* contains at least one PII pattern match."""
    for _, pattern in _PATTERNS:
        if pattern.search(text):
            return True
    return False
