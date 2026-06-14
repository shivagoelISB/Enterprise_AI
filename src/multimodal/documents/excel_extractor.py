"""Excel (.xlsx) text extraction for the document ingestion pipeline.

Each worksheet is treated as a "page". Rows are converted to readable text
by joining cell values with tab separators, with the sheet name as a header.
Empty rows and sheets are skipped.

Dependencies: openpyxl (already in requirements.txt)
"""

import logging
from dataclasses import dataclass
from typing import List

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

logger = logging.getLogger(__name__)


@dataclass
class DocumentChunk:
    doc_id: str
    chunk_id: str
    page_num: int     # sheet index (0-based)
    text: str
    source: str       # always "text" for Excel


def _rows_to_text(sheet) -> str:
    """Convert all non-empty rows in a sheet to a readable text block."""
    lines = []
    for row in sheet.iter_rows(values_only=True):
        cells = [str(c) if c is not None else "" for c in row]
        line = "\t".join(cells).strip()
        if line.replace("\t", "").strip():
            lines.append(line)
    return "\n".join(lines)


def _split_text(text: str, chunk_size: int, overlap: int) -> List[str]:
    """Split text into word-based chunks with overlap."""
    words = text.split()
    if not words:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(words):
        end = min(start + chunk_size, len(words))
        chunks.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start += chunk_size - overlap
    return chunks


def extract_chunks_from_excel(
    excel_bytes: bytes,
    doc_id: str,
    chunk_size: int = 500,
    overlap: int = 50,
) -> List[DocumentChunk]:
    """Return all text chunks extracted from an Excel byte string.

    Args:
        excel_bytes: Raw .xlsx content.
        doc_id:      Identifier for the document (e.g. MinIO object name).
        chunk_size:  Number of words per chunk.
        overlap:     Number of words shared between consecutive chunks.

    Returns:
        List of DocumentChunk objects ready for embedding and indexing.
    """
    import io
    chunks: List[DocumentChunk] = []

    try:
        wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), read_only=True, data_only=True)
    except InvalidFileException as exc:
        logger.error("Cannot open Excel file '%s': %s", doc_id, exc)
        return chunks

    for sheet_idx, sheet_name in enumerate(wb.sheetnames):
        ws = wb[sheet_name]
        raw_text = f"Sheet: {sheet_name}\n{_rows_to_text(ws)}"

        if not raw_text.strip():
            continue

        for seg_idx, segment in enumerate(_split_text(raw_text, chunk_size, overlap)):
            chunks.append(DocumentChunk(
                doc_id=doc_id,
                chunk_id=f"{doc_id}::s{sheet_idx}::t{seg_idx}",
                page_num=sheet_idx,
                text=segment,
                source="text",
            ))

    wb.close()
    logger.info("Extracted %d chunks from Excel '%s' (%d sheets)", len(chunks), doc_id, len(wb.sheetnames))
    return chunks
