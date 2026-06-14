"""Adapter — bridges existing extractors (PDF/Excel) to the new chunking framework.

Converts raw file bytes into a chunking.Document with StructureMetadata,
and converts legacy DocumentChunk lists into the old flat format for
backward compatibility.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import asdict
from typing import Any

from src.multimodal.documents.excel_extractor import extract_chunks_from_excel
from src.multimodal.documents.pdf_extractor import extract_chunks_from_pdf
from src.services.chunking.models import (
    DocType,
    Document,
    SourceType,
    StructureMetadata,
    TableBlock,
)
from src.services.chunking.utils import detect_language

logger = logging.getLogger(__name__)

# ── doc-type inference ───────────────────────────────────────────────

_LEGAL_KEYWORDS = {
    "policy", "regulation", "compliance", "cybersecurity", "framework",
    "law", "act", "ordinance", "decree", "guideline",
    # Arabic
    "\u0646\u0638\u0627\u0645",      # نظام (system/regulation)
    "\u0633\u064A\u0627\u0633\u0629",  # سياسة (policy)
    "\u0644\u0627\u0626\u062D\u0629",  # لائحة (regulation)
    "\u0642\u0627\u0646\u0648\u0646",  # قانون (law)
}

_REPORT_KEYWORDS = {
    "report", "bulletin", "statistical", "quarterly", "annual",
    "indicators", "survey", "analysis",
    # Arabic
    "\u062A\u0642\u0631\u064A\u0631",      # تقرير (report)
    "\u0625\u062D\u0635\u0627\u0626\u064A",# إحصائي (statistical)
    "\u0646\u0634\u0631\u0629",             # نشرة (bulletin)
    "\u0645\u0624\u0634\u0631\u0627\u062A", # مؤشرات (indicators)
}


def infer_doc_type(filename: str, text_sample: str = "") -> DocType:
    """Infer document type from filename and content sample."""
    lower = filename.lower()
    combined = lower + " " + text_sample[:500].lower()

    if lower.endswith(".xlsx"):
        return DocType.SPREADSHEET
    if lower.endswith(".pptx"):
        return DocType.SLIDES

    if any(kw in combined for kw in _LEGAL_KEYWORDS):
        return DocType.POLICY
    if any(kw in combined for kw in _REPORT_KEYWORDS):
        return DocType.REPORT
    return DocType.REPORT  # default for PDFs


def infer_source_type(filename: str) -> SourceType:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {
        "pdf": SourceType.PDF,
        "docx": SourceType.DOCX,
        "xlsx": SourceType.XLSX,
        "pptx": SourceType.PPTX,
        "txt": SourceType.TXT,
    }.get(ext, SourceType.PDF)


# ── extract + build Document ─────────────────────────────────────────

def extract_to_document(minio_key: str, file_bytes: bytes) -> Document:
    """Extract text from a file and return a structured Document for chunking.

    Uses the existing PDF/Excel extractors to get raw text, then wraps it
    in the new Document model with inferred metadata.
    """
    ext = "." + minio_key.rsplit(".", 1)[-1].lower() if "." in minio_key else ""

    if ext == ".xlsx":
        return _build_excel_document(minio_key, file_bytes)
    return _build_pdf_document(minio_key, file_bytes)


def _build_pdf_document(minio_key: str, file_bytes: bytes) -> Document:
    """Build a Document from a PDF by extracting full text with page offsets."""
    legacy_chunks = extract_chunks_from_pdf(file_bytes, minio_key)
    if not legacy_chunks:
        return Document(
            doc_id=minio_key,
            source_type=SourceType.PDF,
            doc_type=DocType.REPORT,
            title=minio_key.rsplit("/", 1)[-1],
            language="en",
            text="",
        )

    # Reconstruct full text and page boundaries
    full_text_parts: list[str] = []
    pages: list[tuple[int, int]] = []
    current_offset = 0

    # Group chunks by page_num to build page boundaries
    page_chunks: dict[int, list[str]] = {}
    for c in legacy_chunks:
        page_chunks.setdefault(c.page_num, []).append(c.text)

    for page_num in sorted(page_chunks.keys()):
        page_text = "\n".join(page_chunks[page_num])
        start = current_offset
        full_text_parts.append(page_text)
        current_offset += len(page_text) + 1  # +1 for \n between pages
        pages.append((start, current_offset - 1))

    full_text = "\n".join(full_text_parts)
    lang = detect_language(full_text[:2000])
    doc_type = infer_doc_type(minio_key, full_text[:1000])

    return Document(
        doc_id=minio_key,
        source_type=SourceType.PDF,
        doc_type=doc_type,
        title=minio_key.rsplit("/", 1)[-1],
        language=lang,
        text=full_text,
        structure=StructureMetadata(pages=pages),
    )


_YEAR_RE = re.compile(r"^(19|20)\d{2}")


def _is_numeric_cell(s: str) -> bool:
    """True if s parses as a number (tolerates commas, percent, parens-as-negative)."""
    if not s:
        return False
    cleaned = s.replace(",", "").replace("%", "").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        float(cleaned)
        return True
    except ValueError:
        return False


def _is_year_like(s: str) -> bool:
    """True for cells like '2023', '2023 (Prel.)', '2023/22' — year tokens
    are numeric but act as column labels in financial reports."""
    return bool(_YEAR_RE.match(s.strip()))


def _is_label_cell(s: str) -> bool:
    """Header-row cells are non-numeric strings, OR year-like tokens that act
    as column labels even though they parse as numbers."""
    if not s:
        return False
    return _is_year_like(s) or not _is_numeric_cell(s)


def _detect_header_row_index(rows: list[list[str]]) -> int:
    """Return the index of the row most likely to contain column headers.

    Real-world spreadsheets often prefix the header with a title row
    ("Table 5.6 — Balance of Payments"), a units row ("(Rial Omani Million)"),
    or blank rows. Treating row 0 as the header in those files destroys the
    column-to-value association for every downstream chunk.

    A candidate row qualifies as a header when:
      - it has ≥3 non-empty cells (rules out merged title/units rows)
      - ≥70% of its cells look like labels (non-numeric or year-like)
      - its cells are not all identical (rules out merged title rows)

    Among qualifying candidates, score by label count, distinct values,
    short average label length, and whether the row below looks like
    pure-numeric data. Falls back to 0 when nothing qualifies, so simple
    xlsx files where row 0 is already the header are unaffected.
    """
    if not rows:
        return 0

    best_idx, best_score = 0, -1
    horizon = min(10, max(1, len(rows) // 2))

    for idx in range(horizon):
        non_empty = [c.strip() for c in rows[idx] if c and c.strip()]
        if len(non_empty) < 3:
            continue
        if len(set(non_empty)) <= 1:
            continue  # merged title row repeated across cells

        labels = [c for c in non_empty if _is_label_cell(c)]
        if len(labels) / len(non_empty) < 0.7:
            continue  # mostly numeric → data row, not header

        avg_len = sum(len(c) for c in labels) / len(labels)
        score = len(labels) + len(set(non_empty))
        if avg_len < 25:
            score += 3

        # Strong signal: next row is pure numeric data (excluding year tokens)
        if idx + 1 < len(rows):
            next_non_empty = [c.strip() for c in rows[idx + 1] if c and c.strip()]
            pure_numeric = sum(
                1 for c in next_non_empty
                if _is_numeric_cell(c) and not _is_year_like(c)
            )
            if pure_numeric >= 2:
                score += 5

        if score > best_score:
            best_idx, best_score = idx, score

    return best_idx


def _build_excel_document(minio_key: str, file_bytes: bytes) -> Document:
    """Build a Document from an Excel file with table structure metadata.

    Reads the workbook directly with openpyxl to get clean sheet names,
    header rows, and data rows — instead of relying on the pre-chunked
    legacy extractor output which loses table structure.
    """
    import io
    import openpyxl
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except (InvalidFileException, Exception) as exc:
        logger.warning("Cannot open Excel file '%s': %s — falling back to legacy", minio_key, exc)
        return _build_excel_document_fallback(minio_key, file_bytes)

    tables: list[TableBlock] = []
    full_text_parts: list[str] = []

    for sheet_idx, sheet_name in enumerate(wb.sheetnames):
        ws = wb[sheet_name]
        rows_raw: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) if c is not None else "" for c in row]
            # Skip fully empty rows
            if any(c.strip() for c in cells):
                rows_raw.append(cells)

        if not rows_raw:
            continue

        # Detect the actual header row — financial reports often prefix it
        # with title/units rows that destroy column-to-value associations.
        hdr_idx = _detect_header_row_index(rows_raw)
        headers = [h.strip() for h in rows_raw[hdr_idx]]
        data_rows = [r for r in rows_raw[hdr_idx + 1:]]

        tables.append(TableBlock(
            sheet_name=sheet_name,
            headers=headers,
            rows=data_rows,
            start_row=0,
            end_row=len(data_rows),
        ))

        # Build full text for this sheet
        sheet_text = f"Sheet: {sheet_name}\n" + "\n".join(
            "\t".join(r) for r in rows_raw
        )
        full_text_parts.append(sheet_text)

    wb.close()

    full_text = "\n\n".join(full_text_parts)
    lang = detect_language(full_text[:2000])

    return Document(
        doc_id=minio_key,
        source_type=SourceType.XLSX,
        doc_type=DocType.SPREADSHEET,
        title=minio_key.rsplit("/", 1)[-1],
        language=lang,
        text=full_text,
        structure=StructureMetadata(tables=tables),
    )


def _build_excel_document_fallback(minio_key: str, file_bytes: bytes) -> Document:
    """Fallback: use legacy extractor output when openpyxl direct read fails."""
    legacy_chunks = extract_chunks_from_excel(file_bytes, minio_key)
    full_text = "\n\n".join(c.text for c in legacy_chunks) if legacy_chunks else ""
    lang = detect_language(full_text[:2000]) if full_text else "en"
    return Document(
        doc_id=minio_key,
        source_type=SourceType.XLSX,
        doc_type=DocType.SPREADSHEET,
        title=minio_key.rsplit("/", 1)[-1],
        language=lang,
        text=full_text,
    )


# ── new chunks → legacy format ───────────────────────────────────────

def chunks_to_legacy_format(chunks) -> list[dict]:
    """Convert new Chunk objects to the dict format expected by Milvus/ES adapters."""
    return [
        {
            "chunk_id": c.chunk_id,
            "doc_id": c.doc_id,
            "page_num": c.page_no or 0,
            "source": "text",
            "text": c.text,
        }
        for c in chunks
    ]
