"""SpreadsheetChunker — turns tabular data into retrieval-friendly text chunks.

Each logical table block is converted to text rows with sheet/header context
repeated so every chunk is self-contained for retrieval.

Two output formats are supported (selected via SPREADSHEET_CHUNK_FORMAT env):
  - "natural" (default): row label + comma-joined "<col>: <val>" prose. Reads
    like a sentence so BM25 and dense retrievers match queries like
    "current account balance 2023" against the row's actual values.
  - "kv" (legacy): "Sheet=X | Header=Value | ..." pipe-delimited form. Kept
    for backwards compatibility with any consumer that parses the old format.
"""

from __future__ import annotations

import logging
import os
import re

from src.services.chunking.base import BaseChunker, ChunkingConfig
from src.services.chunking.models import Chunk, ChunkType, Document, TableBlock
from src.services.chunking.utils import count_tokens, detect_language, normalize_arabic

logger = logging.getLogger(__name__)

CHUNK_FORMAT = os.getenv("SPREADSHEET_CHUNK_FORMAT", "natural").lower()

_YEAR_RE = re.compile(r"^(19|20)\d{2}")


def _is_numeric(s: str) -> bool:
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
    return bool(_YEAR_RE.match(s.strip()))


def _table_rows_to_text(table: TableBlock) -> list[tuple[str, int, int]]:
    """Pipe-delimited (legacy) format: 'Sheet=X | Header=Value | ...'."""
    headers = table.headers
    lines: list[tuple[str, int, int]] = []
    for i, row in enumerate(table.rows):
        parts: list[str] = []
        if table.sheet_name:
            parts.append(f"Sheet={table.sheet_name}")
        for h, v in zip(headers, row):
            h_s, v_s = h.strip(), v.strip() if isinstance(v, str) else str(v).strip()
            if not h_s and not v_s:
                continue
            if not v_s:
                continue
            if h_s:
                parts.append(f"{h_s}={v_s}")
            else:
                parts.append(v_s)
        for v in row[len(headers):]:
            v_s = v.strip() if isinstance(v, str) else str(v).strip()
            if v_s:
                parts.append(v_s)
        if len(parts) > 1 or (len(parts) == 1 and not parts[0].startswith("Sheet=")):
            lines.append((" | ".join(parts), table.start_row + i, table.start_row + i + 1))
    return lines


def _table_rows_to_text_natural(
    table: TableBlock,
    doc_title: str | None = None,
) -> list[tuple[str, int, int]]:
    """Natural-language format — one prose sentence per row.

    Picks the first non-numeric header column as the row's "label" column
    (e.g. 'Items', 'Indicator'); emits 'In <doc>, sheet "<sheet>": <label> —
    <Col1>: <val1>; <Col2>: <val2>; ...'.

    For headerless tables or tables where no clear label column exists, falls
    back to listing all (header, value) pairs without a leading label.
    """
    headers = [h.strip() if isinstance(h, str) else str(h).strip() for h in table.headers]

    # Pick the row-label column: first non-empty header that isn't a year
    # token or a pure number (those are data columns).
    label_col_idx: int | None = None
    for i, h in enumerate(headers):
        if h and not _is_year_like(h) and not _is_numeric(h):
            label_col_idx = i
            break

    # Document/sheet context appears at the start of every row so chunks
    # carry their provenance into the index.
    sheet_part = f'sheet "{table.sheet_name}"' if table.sheet_name else ""
    doc_part = doc_title or ""
    if doc_part and sheet_part:
        context = f"In {doc_part}, {sheet_part}"
    elif doc_part:
        context = f"In {doc_part}"
    elif sheet_part:
        context = f"In {sheet_part}"
    else:
        context = ""

    lines: list[tuple[str, int, int]] = []
    for i, row in enumerate(table.rows):
        # Materialise cells as strings.
        cells = [c.strip() if isinstance(c, str) else (str(c).strip() if c is not None else "") for c in row]

        if label_col_idx is not None and label_col_idx < len(cells):
            label = cells[label_col_idx]
            data_idxs = [j for j in range(len(cells)) if j != label_col_idx]
        else:
            label = ""
            data_idxs = list(range(len(cells)))

        pairs: list[str] = []
        for j in data_idxs:
            val = cells[j]
            if not val:
                continue
            header = headers[j] if j < len(headers) else ""
            if header:
                pairs.append(f"{header}: {val}")
            else:
                pairs.append(val)

        if not pairs and not label:
            continue

        # Compose the row sentence.
        body = "; ".join(pairs) if pairs else ""
        if label and body:
            sentence = f"{label} — {body}."
        elif label:
            sentence = f"{label}."
        else:
            sentence = f"{body}."

        text = f"{context}: {sentence}" if context else sentence
        lines.append((text, table.start_row + i, table.start_row + i + 1))
    return lines


def _format_rows(table: TableBlock, doc_title: str | None) -> list[tuple[str, int, int]]:
    """Dispatch row formatter based on SPREADSHEET_CHUNK_FORMAT env."""
    if CHUNK_FORMAT == "kv":
        return _table_rows_to_text(table)
    return _table_rows_to_text_natural(table, doc_title=doc_title)


class SpreadsheetChunker(BaseChunker):
    name = "spreadsheet"

    def chunk(self, document: Document) -> list[Chunk]:
        tables = document.structure.tables
        if not tables:
            # If no pre-parsed tables, treat entire text as a single table block
            tables = [self._text_to_table(document)]

        chunks: list[Chunk] = []
        idx = 0
        for table in tables:
            row_lines = _format_rows(table, doc_title=document.title)
            if not row_lines:
                continue

            buf: list[str] = []
            buf_tokens = 0
            buf_row_start = table.start_row

            for line_text, row_start, row_end in row_lines:
                line_tok = count_tokens(line_text)

                if buf_tokens + line_tok > self.config.max_tokens and buf:
                    chunks.append(self._make_chunk(
                        document, idx, "\n".join(buf),
                        table, buf_row_start, row_start,
                    ))
                    idx += 1
                    buf = []
                    buf_tokens = 0
                    buf_row_start = row_start

                buf.append(line_text)
                buf_tokens += line_tok

            if buf:
                chunks.append(self._make_chunk(
                    document, idx, "\n".join(buf),
                    table, buf_row_start, row_lines[-1][2],
                ))
                idx += 1

        return chunks

    # ── helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _text_to_table(document: Document) -> TableBlock:
        """Best-effort parse of raw text that looks like TSV/CSV rows."""
        lines = document.text.strip().splitlines()
        if not lines:
            return TableBlock()
        # Heuristic: first line is header
        sep = "\t" if "\t" in lines[0] else ","
        headers = [h.strip() for h in lines[0].split(sep)]
        rows = [[c.strip() for c in line.split(sep)] for line in lines[1:] if line.strip()]
        return TableBlock(
            sheet_name=document.metadata.get("sheet_name"),
            headers=headers,
            rows=rows,
            start_row=0,
            end_row=len(rows),
        )

    def _make_chunk(
        self,
        document: Document,
        idx: int,
        text: str,
        table: TableBlock,
        row_start: int,
        row_end: int,
    ) -> Chunk:
        lang = detect_language(text)
        original = text if lang in ("ar", "mixed") else None
        if lang in ("ar", "mixed"):
            text = normalize_arabic(text)

        return Chunk(
            chunk_id=Chunk.make_id(document.doc_id, idx),
            doc_id=document.doc_id,
            chunk_type=ChunkType.TABLE,
            text=text,
            token_count=count_tokens(text),
            language=lang,
            start_offset=row_start,
            end_offset=row_end,
            sheet_name=table.sheet_name,
            original_text=original,
        )
