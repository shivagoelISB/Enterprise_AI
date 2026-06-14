"""Shared utilities — token counting, Arabic normalisation, sentence splitting."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

# ── token counting ───────────────────────────────────────────────────
# We try tiktoken (cl100k_base) first; fall back to whitespace * 1.33.

_ENCODER = None


def _get_encoder():
    global _ENCODER
    if _ENCODER is None:
        try:
            import tiktoken
            _ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _ENCODER = False          # sentinel: unavailable
    return _ENCODER


def count_tokens(text: str) -> int:
    enc = _get_encoder()
    if enc:
        return len(enc.encode(text))
    return int(len(text.split()) * 1.33)


# ── language detection (lightweight) ─────────────────────────────────

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def detect_language(text: str) -> str:
    """Return 'ar', 'en', or 'mixed' based on script ratios."""
    if not text:
        return "en"
    arabic_chars = len(_ARABIC_RE.findall(text))
    total = len(text.replace(" ", ""))
    if total == 0:
        return "en"
    ratio = arabic_chars / total
    if ratio > 0.6:
        return "ar"
    if ratio > 0.15:
        return "mixed"
    return "en"


# ── Arabic normalisation ─────────────────────────────────────────────

# Alef variants → bare Alef
_ALEF_MAP = str.maketrans({
    "\u0622": "\u0627",   # Alef with Madda
    "\u0623": "\u0627",   # Alef with Hamza Above
    "\u0625": "\u0627",   # Alef with Hamza Below
    "\u0671": "\u0627",   # Alef Wasla
})
# Teh-Marbuta → Heh
_TEH_MARBUTA = str.maketrans({"\u0629": "\u0647"})
# Tatweel (kashida) removal
_TATWEEL_RE = re.compile(r"\u0640")
# Diacritics (tashkeel)
_DIACRITICS_RE = re.compile(
    r"[\u064B-\u065F\u0670\u06D6-\u06DC\u06DF-\u06E4\u06E7\u06E8\u06EA-\u06ED]"
)


def normalize_arabic(text: str) -> str:
    """Normalize Arabic text for consistent matching.

    • Strips tashkeel (diacritics)
    • Normalises Alef variants
    • Normalises Teh-Marbuta → Heh
    • Removes Tatweel (kashida stretching)
    • NFC unicode normalisation
    """
    text = unicodedata.normalize("NFC", text)
    text = _DIACRITICS_RE.sub("", text)
    text = text.translate(_ALEF_MAP)
    text = text.translate(_TEH_MARBUTA)
    text = _TATWEEL_RE.sub("", text)
    return text


# ── sentence boundary detection ──────────────────────────────────────

# English sentence endings
_EN_SENT_RE = re.compile(
    r"(?<=[.!?])\s+(?=[A-Z\u0600-\u06FF])"
)
# Arabic sentence endings (period · semicolon · question/exclamation marks)
_AR_SENT_RE = re.compile(
    r"(?<=[.\u060C\u061B\u061F\u06D4!?])\s+"
)


def split_sentences(text: str) -> list[str]:
    """Split text into sentences, respecting Arabic and English punctuation."""
    # Merge both patterns
    splits: list[str] = []
    parts = _EN_SENT_RE.split(text)
    for part in parts:
        splits.extend(_AR_SENT_RE.split(part))
    # Remove empty
    return [s.strip() for s in splits if s.strip()]


# ── paragraph splitting ──────────────────────────────────────────────

_PARA_RE = re.compile(r"\n\s*\n")


def split_paragraphs(text: str) -> list[str]:
    return [p.strip() for p in _PARA_RE.split(text) if p.strip()]


# ── heading / clause regex patterns ──────────────────────────────────

# English legal headings
HEADING_EN_RE = re.compile(
    r"^(?:Section|Article|Part|Chapter|SECTION|ARTICLE|PART|CHAPTER)"
    r"\s+\d+[\.\:]?\s*",
    re.MULTILINE,
)

# English clause numbering: "1.", "1.2", "1.2.3", "(a)", "(i)"
CLAUSE_EN_RE = re.compile(
    r"^(\d+(?:\.\d+)*)[.\)]\s",
    re.MULTILINE,
)

# Arabic headings — common legal / policy patterns
HEADING_AR_RE = re.compile(
    r"^(?:"
    r"\u0627\u0644\u0645\u0627\u062F\u0629|"        # المادة (Article)
    r"\u0627\u0644\u0628\u0627\u0628|"                # الباب (Chapter)
    r"\u0627\u0644\u0641\u0635\u0644|"                # الفصل (Section)
    r"\u0627\u0644\u0628\u0646\u062F|"                # البند (Clause)
    r"\u0645\u0627\u062F\u0629|"                      # مادة
    r"\u0628\u0646\u062F|"                            # بند
    r"\u0641\u0635\u0644"                             # فصل
    r")\s+[\d\u0660-\u0669]+",                        # followed by digits
    re.MULTILINE,
)

# Arabic clause numbering (Eastern Arabic numerals supported)
CLAUSE_AR_RE = re.compile(
    r"^([\d\u0660-\u0669]+(?:[\.\-/][\d\u0660-\u0669]+)*)[.\)\u060C]\s",
    re.MULTILINE,
)

# Report-style headings (all-caps line, or short line ending with colon)
REPORT_HEADING_RE = re.compile(
    r"^(?:[A-Z\u0600-\u06FF][A-Z\u0600-\u06FF \t]{2,}|.{3,80}:\s*)$",
    re.MULTILINE,
)

# Page markers sometimes embedded in extracted text
PAGE_MARKER_RE = re.compile(
    r"(?:^|\n)\s*(?:Page|page|PAGE|صفحة)\s+(\d+)\s*(?:\n|$)"
)


# ── token-aware text splitting ───────────────────────────────────────

def split_text_by_tokens(
    text: str,
    max_tokens: int = 600,
    overlap_tokens: int = 90,
    respect_sentences: bool = True,
) -> list[tuple[str, int, int]]:
    """Split *text* into segments of up to *max_tokens* with overlap.

    Returns list of (segment_text, start_char_offset, end_char_offset).
    When *respect_sentences* is True the splitter tries to break on
    sentence boundaries rather than mid-sentence.
    """
    if count_tokens(text) <= max_tokens:
        return [(text, 0, len(text))]

    units = split_sentences(text) if respect_sentences else text.split()
    # If sentence splitting yields a single oversized unit, fall back to words
    if len(units) == 1 and count_tokens(units[0]) > max_tokens:
        units = text.split()
    segments: list[tuple[str, int, int]] = []
    buf: list[str] = []
    buf_tokens = 0
    seg_start = 0
    cursor = 0

    for unit in units:
        unit_tok = count_tokens(unit)
        # single unit exceeds max — force-split on whitespace
        if unit_tok > max_tokens:
            if buf:
                seg_text = " ".join(buf)
                segments.append((seg_text, seg_start, seg_start + len(seg_text)))
            words = unit.split()
            sub_buf: list[str] = []
            sub_tok = 0
            sub_start = cursor
            for w in words:
                wt = count_tokens(w)
                if sub_tok + wt > max_tokens and sub_buf:
                    seg_text = " ".join(sub_buf)
                    segments.append((seg_text, sub_start, sub_start + len(seg_text)))
                    # overlap
                    keep = max(1, int(len(sub_buf) * (overlap_tokens / max(sub_tok, 1))))
                    sub_buf = sub_buf[-keep:]
                    sub_tok = count_tokens(" ".join(sub_buf))
                    sub_start = cursor - len(" ".join(sub_buf))
                sub_buf.append(w)
                sub_tok += wt
                cursor += len(w) + 1
            if sub_buf:
                seg_text = " ".join(sub_buf)
                segments.append((seg_text, sub_start, sub_start + len(seg_text)))
            buf = []
            buf_tokens = 0
            seg_start = cursor
            continue

        # Check actual joined token count (individual counts don't sum linearly)
        candidate = " ".join(buf + [unit]) if buf else unit
        actual_tok = count_tokens(candidate)
        if actual_tok > max_tokens and buf:
            seg_text = " ".join(buf)
            segments.append((seg_text, seg_start, seg_start + len(seg_text)))
            # keep overlap worth of tokens from tail
            keep = []
            keep_tok = 0
            for b in reversed(buf):
                bt = count_tokens(b)
                if keep_tok + bt > overlap_tokens:
                    break
                keep.insert(0, b)
                keep_tok += bt
            buf = keep
            buf_tokens = count_tokens(" ".join(buf)) if buf else 0
            seg_start = cursor - len(" ".join(buf)) if buf else cursor

        buf.append(unit)
        buf_tokens = count_tokens(" ".join(buf))
        cursor += len(unit) + 1

    if buf:
        seg_text = " ".join(buf)
        segments.append((seg_text, seg_start, seg_start + len(seg_text)))

    return segments


def find_page_for_offset(pages: list[tuple[int, int]], offset: int) -> Optional[int]:
    """Return 1-based page number for a character offset."""
    for i, (start, end) in enumerate(pages):
        if start <= offset < end:
            return i + 1
    return None
