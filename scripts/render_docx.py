"""
DOCX Generator — Enterprise AI Platform
Combines:
  - CLAUDE.md         → high-level project introduction + module/architecture narrative
  - assembled_docs/platform_docs.md → live infrastructure, schema, and workflow data

Output: output/platform_docs.docx

Usage:
    python scripts/render_docx.py
    make docx
"""

import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT      = Path(__file__).resolve().parent.parent
CLAUDE_MD      = REPO_ROOT / "CLAUDE.md"
PLATFORM_DOCS  = REPO_ROOT / "assembled_docs" / "platform_docs.md"
OUTPUT_DIR     = REPO_ROOT / "output"
OUTPUT_DOCX    = OUTPUT_DIR / "platform_docs.docx"

# ── colour palette (matching PPTX "Midnight Executive") ──────────────────────
NAVY   = "1E2761"
ICE    = "CADCFC"
DARK   = "1A1A2E"

# ── heading level map for markdown # → Word style ────────────────────────────
HEADING_STYLES = {1: "Heading 1", 2: "Heading 2", 3: "Heading 3", 4: "Heading 4"}


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _rgb(hex_str: str):
    from docx.shared import RGBColor
    h = hex_str.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _pt(n):
    from docx.shared import Pt
    return Pt(n)


def _set_heading_color(paragraph, hex_color: str):
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    rPr = paragraph.runs[0].element.get_or_add_rPr() if paragraph.runs else None
    if rPr is not None:
        color_el = OxmlElement("w:color")
        color_el.set(qn("w:val"), hex_color)
        rPr.append(color_el)


def _add_heading(doc, text: str, level: int):
    style = HEADING_STYLES.get(level, "Heading 3")
    p = doc.add_heading(text, level=level)
    p.style = doc.styles[style]
    # colour H1/H2 navy, H3 dark
    color = NAVY if level <= 2 else DARK
    for run in p.runs:
        run.font.color.rgb = _rgb(color)
    return p


def _add_paragraph(doc, text: str, bold: bool = False, italic: bool = False,
                    size: int = 11, color: str = DARK):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.size = _pt(size)
    run.font.color.rgb = _rgb(color)
    return p


def _add_table_from_md(doc, header_row: list[str], data_rows: list[list[str]]):
    """Add a styled Word table from parsed markdown table rows."""
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    n_cols = len(header_row)
    table = doc.add_table(rows=1 + len(data_rows), cols=n_cols)
    table.style = "Table Grid"

    # header row
    hdr_cells = table.rows[0].cells
    for i, text in enumerate(header_row):
        cell = hdr_cells[i]
        cell.text = text
        run = cell.paragraphs[0].runs[0]
        run.bold = True
        run.font.color.rgb = _rgb("FFFFFF")
        run.font.size = _pt(9)
        # navy background
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), NAVY)
        tcPr.append(shd)

    # data rows — alternating background
    for r_idx, row in enumerate(data_rows):
        row_cells = table.rows[r_idx + 1].cells
        bg = "F4F6FB" if r_idx % 2 == 0 else "FFFFFF"
        for c_idx, text in enumerate(row):
            cell = row_cells[c_idx]
            cell.text = text
            run = cell.paragraphs[0].runs[0] if cell.paragraphs[0].runs else cell.paragraphs[0].add_run(text)
            run.font.size = _pt(9)
            run.font.color.rgb = _rgb(DARK)
            tc = cell._tc
            tcPr = tc.get_or_add_tcPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), bg)
            tcPr.append(shd)

    doc.add_paragraph()  # spacing after table


def _add_code_block(doc, text: str):
    """Add a code/preformatted block with monospace font."""
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.name = "Courier New"
    run.font.size = _pt(8)
    run.font.color.rgb = _rgb(DARK)
    p.paragraph_format.left_indent = _pt(20)
    return p


# ─────────────────────────────────────────────────────────────────────────────
# Markdown table parser
# ─────────────────────────────────────────────────────────────────────────────

def _parse_md_table(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """Extract header and data rows from markdown table lines."""
    def _split(line: str) -> list[str]:
        return [c.strip() for c in line.strip().strip("|").split("|")]

    header = _split(lines[0])
    # lines[1] is the separator — skip
    data = [_split(l) for l in lines[2:] if l.strip() and not l.strip().startswith("|--")]
    return header, data


# ─────────────────────────────────────────────────────────────────────────────
# Section 1: Introduction from CLAUDE.md
# ─────────────────────────────────────────────────────────────────────────────

def _add_introduction(doc):
    if not CLAUDE_MD.exists():
        _add_paragraph(doc, "CLAUDE.md not found — introduction unavailable.", italic=True)
        return

    raw = CLAUDE_MD.read_text()
    lines = raw.splitlines()

    _add_heading(doc, "Project Introduction", level=1)

    # Extract Overview paragraph
    in_overview = False
    overview_lines: list[str] = []
    for line in lines:
        if line.strip() == "## Overview":
            in_overview = True
            continue
        if in_overview:
            if line.startswith("## "):
                break
            overview_lines.append(line)

    overview_text = " ".join(l.strip() for l in overview_lines if l.strip())
    if overview_text:
        _add_paragraph(doc, overview_text, size=11)
        doc.add_paragraph()

    # Architecture Layers — each layer becomes a subsection
    _add_heading(doc, "Architecture Layers", level=2)

    in_arch = False
    current_layer_title = ""
    current_layer_lines: list[str] = []

    for line in lines:
        if line.strip() == "## Architecture Layers":
            in_arch = True
            continue
        if in_arch and line.startswith("## ") and "Architecture" not in line:
            break
        if not in_arch:
            continue

        if line.startswith("### "):
            # flush previous layer
            if current_layer_title:
                _add_heading(doc, current_layer_title, level=3)
                text = " ".join(l.strip("- ").strip() for l in current_layer_lines if l.strip())
                if text:
                    _add_paragraph(doc, text, size=10)
            current_layer_title = line.lstrip("# ").strip()
            current_layer_lines = []
        elif line.strip():
            current_layer_lines.append(line)

    # flush last layer
    if current_layer_title:
        _add_heading(doc, current_layer_title, level=3)
        text = " ".join(l.strip("- ").strip() for l in current_layer_lines if l.strip())
        if text:
            _add_paragraph(doc, text, size=10)

    doc.add_paragraph()

    # Key Design Principles
    _add_heading(doc, "Key Design Principles", level=2)
    in_principles = False
    for line in lines:
        if line.strip() == "## Key Design Principles":
            in_principles = True
            continue
        if in_principles:
            if line.startswith("## "):
                break
            if line.strip().startswith("- **"):
                # bold principle name + description
                match = re.match(r"- \*\*(.+?)\*\*[:：]?\s*(.*)", line)
                if match:
                    title, desc = match.group(1), match.group(2)
                    p = doc.add_paragraph()
                    run_title = p.add_run(f"{title}: ")
                    run_title.bold = True
                    run_title.font.color.rgb = _rgb(NAVY)
                    run_title.font.size = _pt(10)
                    if desc:
                        run_desc = p.add_run(desc)
                        run_desc.font.size = _pt(10)
                        run_desc.font.color.rgb = _rgb(DARK)

    doc.add_paragraph()

    # Platform Modules (described in CLAUDE.md project structure comments)
    _add_heading(doc, "Platform Modules", level=2)
    modules = [
        (
            "AI Search Intelligence",
            "Hybrid semantic and keyword search combining Milvus (vector embeddings, 384-dim) "
            "and Elasticsearch (BM25 full-text). Supports Arabic and English queries with "
            "per-chunk language detection and configurable semantic weighting.",
        ),
        (
            "AI E-Library",
            "Multimodal document management supporting PDF, DOCX, and XLSX ingestion. "
            "Includes OCR with Arabic pack (Tesseract), RBAC-controlled document access, "
            "and a MinIO-backed object store. Documents are registered in PostgreSQL with "
            "full audit trails.",
        ),
        (
            "Meeting Intelligence",
            "Audio transcription and multilingual processing pipeline leveraging SpeechBrain "
            "for speech recognition and CAMeL Tools for Arabic morphological analysis. "
            "Extracts action items and produces structured meeting summaries.",
        ),
    ]
    for title, desc in modules:
        _add_heading(doc, title, level=3)
        _add_paragraph(doc, desc, size=10)
        doc.add_paragraph()


# ─────────────────────────────────────────────────────────────────────────────
# Section 2: Infrastructure & Schema from platform_docs.md
# ─────────────────────────────────────────────────────────────────────────────

def _add_platform_docs(doc):
    if not PLATFORM_DOCS.exists():
        _add_paragraph(
            doc,
            "assembled_docs/platform_docs.md not found — run 'make assemble' first.",
            italic=True,
        )
        return

    raw = PLATFORM_DOCS.read_text()
    lines = raw.splitlines()

    _add_heading(doc, "Infrastructure & Live Data", level=1)

    i = 0
    in_code_block = False
    code_lines: list[str] = []

    while i < len(lines):
        line = lines[i]

        # skip the generated header block (first 5 lines)
        if i < 5 and line.startswith("#"):
            i += 1
            continue

        # code fences
        if line.strip().startswith("```"):
            if in_code_block:
                _add_code_block(doc, "\n".join(code_lines))
                code_lines = []
                in_code_block = False
            else:
                in_code_block = True
            i += 1
            continue
        if in_code_block:
            code_lines.append(line)
            i += 1
            continue

        # headings (skip H1 — we provide our own section heading)
        if line.startswith("# ") and not line.startswith("## "):
            i += 1
            continue
        if line.startswith("## "):
            _add_heading(doc, line.lstrip("# ").strip(), level=2)
            i += 1
            continue
        if line.startswith("### "):
            _add_heading(doc, line.lstrip("# ").strip(), level=3)
            i += 1
            continue
        if line.startswith("#### "):
            _add_heading(doc, line.lstrip("# ").strip(), level=4)
            i += 1
            continue

        # markdown tables — collect all rows then render
        if line.strip().startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|--"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i])
                i += 1
            if len(table_lines) >= 2:
                try:
                    header, data = _parse_md_table(table_lines)
                    if header and any(r for r in data if any(c for c in r)):
                        _add_table_from_md(doc, header, data)
                except Exception:
                    for tl in table_lines:
                        _add_paragraph(doc, tl, size=9)
            continue

        # horizontal rules → page-break-like spacing
        if line.strip() == "---":
            doc.add_paragraph()
            i += 1
            continue

        # placeholder lines (⚠️)
        if "⚠️" in line:
            _add_paragraph(doc, line.strip().lstrip("> "), italic=True, size=10, color="888888")
            i += 1
            continue

        # blockquotes (> text)
        if line.startswith("> "):
            _add_paragraph(doc, line[2:].strip(), italic=True, size=9, color="555555")
            i += 1
            continue

        # bold key-value lines (**Key:** value)
        if line.strip().startswith("**") and ":**" in line:
            p = doc.add_paragraph()
            match = re.match(r"\*\*(.+?)\*\*:?\s*(.*)", line.strip())
            if match:
                run_key = p.add_run(match.group(1) + ": ")
                run_key.bold = True
                run_key.font.size = _pt(10)
                run_key.font.color.rgb = _rgb(NAVY)
                if match.group(2):
                    run_val = p.add_run(match.group(2))
                    run_val.font.size = _pt(10)
                    run_val.font.color.rgb = _rgb(DARK)
            i += 1
            continue

        # bullet points
        if line.strip().startswith("• ") or line.strip().startswith("- "):
            text = line.strip().lstrip("•- ").strip()
            p = doc.add_paragraph(style="List Bullet")
            run = p.add_run(text)
            run.font.size = _pt(10)
            run.font.color.rgb = _rgb(DARK)
            i += 1
            continue

        # plain text (non-empty)
        stripped = line.strip()
        if stripped:
            _add_paragraph(doc, stripped, size=10)

        i += 1


# ─────────────────────────────────────────────────────────────────────────────
# Section 3: Development guide from CLAUDE.md
# ─────────────────────────────────────────────────────────────────────────────

def _add_development_guide(doc):
    if not CLAUDE_MD.exists():
        return

    raw = CLAUDE_MD.read_text()
    lines = raw.splitlines()

    _add_heading(doc, "Running Locally", level=1)

    in_running = False
    code_lines: list[str] = []
    in_code = False

    for line in lines:
        if line.strip() == "## Running Locally":
            in_running = True
            continue
        if in_running and line.startswith("## "):
            break
        if not in_running:
            continue

        if line.strip().startswith("```"):
            if in_code:
                _add_code_block(doc, "\n".join(code_lines))
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue

        if line.strip():
            _add_paragraph(doc, line.strip(), size=10)

    # Container services table from CLAUDE.md
    _add_heading(doc, "Container Services Reference", level=1)

    in_table_section = False
    table_lines: list[str] = []

    for line in lines:
        if line.strip() == "## Container Services":
            in_table_section = True
            continue
        if in_table_section and line.startswith("## "):
            break
        if not in_table_section:
            continue

        if line.strip().startswith("|"):
            table_lines.append(line)

    if len(table_lines) >= 2:
        try:
            header, data = _parse_md_table(table_lines)
            _add_table_from_md(doc, header, data)
        except Exception:
            pass

    # Development notes
    _add_heading(doc, "Development Notes", level=1)
    in_notes = False
    for line in lines:
        if line.strip() == "## Development Notes":
            in_notes = True
            continue
        if in_notes and line.startswith("## "):
            break
        if not in_notes:
            continue
        if line.strip().startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            run = p.add_run(line.strip()[2:])
            run.font.size = _pt(10)
            run.font.color.rgb = _rgb(DARK)


# ─────────────────────────────────────────────────────────────────────────────
# Title page
# ─────────────────────────────────────────────────────────────────────────────

def _add_title_page(doc):
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc.add_paragraph()
    doc.add_paragraph()
    doc.add_paragraph()

    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title_p.add_run("Enterprise AI Platform")
    run.bold = True
    run.font.size = Pt(28)
    run.font.color.rgb = _rgb(NAVY)

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = sub_p.add_run("Architecture, Infrastructure & Capabilities")
    run.font.size = Pt(16)
    run.font.color.rgb = _rgb(DARK)

    doc.add_paragraph()
    date_p = doc.add_paragraph()
    date_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = date_p.add_run(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}")
    run.font.size = Pt(11)
    run.font.color.rgb = _rgb("888888")
    run.italic = True

    doc.add_page_break()


# ─────────────────────────────────────────────────────────────────────────────
# Document styles
# ─────────────────────────────────────────────────────────────────────────────

def _apply_styles(doc):
    from docx.shared import Pt
    from docx.oxml.ns import qn

    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    for level, style_name in HEADING_STYLES.items():
        try:
            h_style = doc.styles[style_name]
            h_style.font.name = "Calibri"
            sizes = {1: 20, 2: 16, 3: 13, 4: 11}
            h_style.font.size = Pt(sizes[level])
            h_style.font.bold = True
        except Exception:
            pass

    # page margins
    from docx.oxml import OxmlElement
    section = doc.sections[0]
    from docx.shared import Inches
    section.left_margin   = Inches(1.0)
    section.right_margin  = Inches(1.0)
    section.top_margin    = Inches(1.0)
    section.bottom_margin = Inches(1.0)


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main():
    try:
        from docx import Document
    except ImportError:
        print("ERROR: python-docx not installed — pip install python-docx", file=sys.stderr)
        sys.exit(1)

    if not PLATFORM_DOCS.exists():
        print(
            "WARNING: assembled_docs/platform_docs.md not found — "
            "run 'make assemble' first to generate it.",
            file=sys.stderr,
        )

    OUTPUT_DIR.mkdir(exist_ok=True)
    doc = Document()
    _apply_styles(doc)

    _add_title_page(doc)
    _add_introduction(doc)
    doc.add_page_break()
    _add_platform_docs(doc)
    doc.add_page_break()
    _add_development_guide(doc)

    doc.save(OUTPUT_DOCX)
    print(f"render_docx: OK → {OUTPUT_DOCX}")


if __name__ == "__main__":
    main()
