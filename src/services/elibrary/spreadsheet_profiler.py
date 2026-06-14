"""Spreadsheet profiler — generates a human-readable statistical description
from an Excel file using openpyxl directly (no pandas version dependency).

Instead of sending raw tab-separated numbers to the LLM, this module produces
a structured textual profile:

  - Sheet names and dimensions
  - Detected column headers
  - Date range when time-series data is present
  - Numeric column statistics (min, max, mean)
  - Row count and data density

The profile string (~300–1 500 chars) is passed to the LLM summarisation
prompt so it can produce a meaningful summary for purely numerical spreadsheets.
"""

import io
import logging
import re
import statistics
from datetime import datetime, date
from typing import Optional

import openpyxl

logger = logging.getLogger(__name__)

_MAX_SHEETS       = 8    # cap to avoid runaway on huge workbooks
_MAX_NUMERIC_COLS = 6    # max numeric columns to profile per sheet
_HEADER_SCAN_ROWS = 5    # rows scanned when looking for a header row


def _is_numeric(value) -> bool:
    if isinstance(value, (int, float)) and value == value:  # excludes NaN
        return True
    if isinstance(value, str):
        try:
            float(value.replace(",", "").replace("%", ""))
            return True
        except ValueError:
            return False
    return False


def _is_date_like(value) -> bool:
    return isinstance(value, (datetime, date))


def _format_num(n: float) -> str:
    if abs(n) >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if abs(n) >= 1_000:
        return f"{n/1_000:.1f}K"
    return f"{n:.2f}"


def _find_header_row(rows: list[tuple]) -> int:
    """Return the 0-based index of the most likely header row."""
    for i, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        non_null = [c for c in row if c is not None]
        if not non_null:
            continue
        str_ratio = sum(1 for c in non_null if isinstance(c, str)) / len(non_null)
        if str_ratio >= 0.5:
            return i
    return 0


def _profile_sheet(sheet_name: str, ws) -> str:
    """Build a text profile for one worksheet using openpyxl."""
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return f'Sheet "{sheet_name}": empty'

    # Detect header row
    header_idx = _find_header_row(rows)
    header = [str(c).strip() if c is not None else "" for c in rows[header_idx]]
    data_rows = rows[header_idx + 1:]
    n_data = sum(1 for r in data_rows if any(c is not None for c in r))

    col_count = len(header)
    col_labels = [h for h in header if h and h.lower() not in ("none", "nan", "")]

    lines = [f'Sheet "{sheet_name}": {n_data} data rows × {col_count} columns']
    if col_labels:
        display = col_labels[:12]
        suffix = "…" if len(col_labels) > 12 else ""
        lines.append(f'  Columns: {", ".join(display)}{suffix}')

    # Date range detection
    dates = []
    for row in data_rows:
        for cell in row:
            if _is_date_like(cell):
                dates.append(cell)
    if dates:
        mn = min(dates)
        mx = max(dates)
        fmt = "%Y-%m" if isinstance(mn, datetime) else "%Y"
        lines.append(f'  Date range: {mn.strftime(fmt)} → {mx.strftime(fmt)}')

    # Numeric column stats (column by column)
    numeric_profiles = []
    for col_idx, col_name in enumerate(header):
        if len(numeric_profiles) >= _MAX_NUMERIC_COLS:
            break
        col_name = str(col_name).strip() if col_name else f"Col{col_idx}"
        if not col_name or col_name.lower() in ("none", "nan", ""):
            continue
        values = []
        for row in data_rows:
            if col_idx < len(row):
                cell = row[col_idx]
                if _is_numeric(cell):
                    try:
                        values.append(float(str(cell).replace(",", "").replace("%", "")))
                    except ValueError:
                        pass
        if len(values) < 2:
            continue
        mn, mx, avg = min(values), max(values), statistics.mean(values)
        numeric_profiles.append(
            f'{col_name[:30]}: min={_format_num(mn)}, max={_format_num(mx)}, avg={_format_num(avg)}'
        )

    if numeric_profiles:
        lines.append("  Key metrics:")
        for p in numeric_profiles:
            lines.append(f"    • {p}")

    return "\n".join(lines)


def profile_excel(excel_bytes: bytes, filename: str = "") -> str:
    """Return a textual statistical profile of an Excel workbook.

    Uses openpyxl directly — no pandas version dependency.

    Args:
        excel_bytes: Raw .xlsx file content.
        filename:    Original filename for context.

    Returns:
        A compact multi-line string describing workbook structure and key
        statistics. Returns empty string on failure.
    """
    try:
        wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), read_only=True, data_only=True)
        sheet_names = wb.sheetnames[:_MAX_SHEETS]

        header = f"Spreadsheet: {filename}" if filename else "Spreadsheet"
        if len(wb.sheetnames) > _MAX_SHEETS:
            header += f" ({len(wb.sheetnames)} sheets total, profiling first {_MAX_SHEETS})"

        sheet_profiles = []
        for name in sheet_names:
            try:
                ws = wb[name]
                sheet_profiles.append(_profile_sheet(name, ws))
            except Exception as exc:
                logger.debug("Could not profile sheet '%s': %s", name, exc)
                sheet_profiles.append(f'Sheet "{name}": could not parse')

        wb.close()
        return header + "\n\n" + "\n\n".join(sheet_profiles)

    except Exception as exc:
        logger.warning("Spreadsheet profiling failed for '%s': %s", filename, exc)
        return ""


def is_numeric_heavy(chunk_texts: list[str]) -> bool:
    """Return True if >70% of tokens are numeric — used as a heuristic to
    decide whether to invoke the profiler instead of sending raw text to LLM."""
    if not chunk_texts:
        return False
    combined = " ".join(chunk_texts)
    tokens = combined.split()
    if not tokens:
        return False
    numeric_count = sum(
        1 for t in tokens
        if re.sub(r"[,.\-+%()$]", "", t).isnumeric()
    )
    return numeric_count / len(tokens) > 0.70
