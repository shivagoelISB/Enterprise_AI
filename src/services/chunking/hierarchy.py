"""Hierarchical chunking — micro chunks → section groups → summaries.

Three levels:
  Level 1 (Micro):    500–800 token chunks for search/retrieval/RAG (existing)
  Level 2 (Macro):    Section-level groups with summaries for section understanding
  Level 3 (Document): Full document summary from merged section summaries

The grouping layer is deterministic (no LLM needed).
The summarization layer calls the LLM and is optional / async-friendly.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from src.services.chunking.models import Chunk, ChunkType, DocType, Document

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Data models
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class SectionGroup:
    """A macro-level group of micro chunks belonging to the same section."""
    group_id: str
    doc_id: str
    label: str                          # section title, clause range, slide range, speaker
    doc_type: DocType
    chunks: list[Chunk] = field(default_factory=list)
    summary: str = ""                   # filled by summarization step
    token_count: int = 0                # total tokens across micro chunks

    @property
    def combined_text(self) -> str:
        return "\n\n".join(c.text for c in self.chunks)


@dataclass
class HierarchicalResult:
    """Full hierarchical output for one document."""
    doc_id: str
    doc_type: DocType
    micro_chunks: list[Chunk]           # Level 1 — for search
    section_groups: list[SectionGroup]  # Level 2 — for section summarisation
    document_summary: str = ""          # Level 3 — full document summary


# ═══════════════════════════════════════════════════════════════════════
# Grouping layer (deterministic, no LLM)
# ═══════════════════════════════════════════════════════════════════════

def group_chunks(chunks: list[Chunk], document: Document) -> list[SectionGroup]:
    """Group micro chunks into macro sections based on document type.

    Routing:
      - Legal (policy/contract): group by clause_id prefix or section_title
      - Report/memo:             group by section_title
      - Spreadsheet:             group by sheet_name
      - Slides:                  group by slide_no ranges
      - Meeting:                 group by speaker or topic windows
      - Fallback:                group by page_no or fixed-size windows
    """
    dt = document.doc_type

    if dt in (DocType.POLICY, DocType.CONTRACT):
        return _group_legal(chunks, document)
    if dt in (DocType.REPORT, DocType.MEMO, DocType.INTERNAL_COMMUNICATION):
        return _group_by_section(chunks, document)
    if dt == DocType.SPREADSHEET:
        return _group_by_sheet(chunks, document)
    if dt == DocType.SLIDES:
        return _group_slides(chunks, document)
    if dt == DocType.TRANSCRIPT:
        return _group_meeting(chunks, document)

    return _group_by_page_or_window(chunks, document)


# ── Legal: group by top-level clause ─────────────────────────────────

def _group_legal(chunks: list[Chunk], document: Document) -> list[SectionGroup]:
    """Group by top-level clause (e.g. clause '3.1' and '3.2' under '3')."""
    groups: dict[str, SectionGroup] = {}

    for c in chunks:
        # Derive top-level key from clause_id or section_title
        if c.clause_id:
            key = c.clause_id.split(".")[0]  # "3.2.1" → "3"
            label = f"Clause {key}"
        elif c.section_title:
            key = c.section_title
            label = c.section_title
        else:
            key = "__preamble__"
            label = "Preamble"

        if key not in groups:
            groups[key] = SectionGroup(
                group_id=f"{document.doc_id}::g:{key}",
                doc_id=document.doc_id,
                label=label,
                doc_type=document.doc_type,
            )
        groups[key].chunks.append(c)
        groups[key].token_count += c.token_count

    return list(groups.values())


# ── Report/memo: group by section_title ──────────────────────────────

def _group_by_section(chunks: list[Chunk], document: Document) -> list[SectionGroup]:
    groups: dict[str, SectionGroup] = {}
    untitled_idx = 0

    for c in chunks:
        key = c.section_title or f"__section_{untitled_idx}__"
        if c.section_title is None:
            # Keep consecutive untitled chunks in the same group
            if not groups or list(groups.keys())[-1].startswith("__section_"):
                pass  # reuse current untitled key
            else:
                untitled_idx += 1
                key = f"__section_{untitled_idx}__"

        label = c.section_title or f"Section {untitled_idx + 1}"

        if key not in groups:
            groups[key] = SectionGroup(
                group_id=f"{document.doc_id}::g:{len(groups)}",
                doc_id=document.doc_id,
                label=label,
                doc_type=document.doc_type,
            )
        groups[key].chunks.append(c)
        groups[key].token_count += c.token_count

    return list(groups.values())


# ── Spreadsheet: group by sheet_name ─────────────────────────────────

def _group_by_sheet(chunks: list[Chunk], document: Document) -> list[SectionGroup]:
    groups: dict[str, SectionGroup] = {}

    for c in chunks:
        key = c.sheet_name or "default"
        if key not in groups:
            groups[key] = SectionGroup(
                group_id=f"{document.doc_id}::g:{key}",
                doc_id=document.doc_id,
                label=f"Sheet: {key}",
                doc_type=document.doc_type,
            )
        groups[key].chunks.append(c)
        groups[key].token_count += c.token_count

    return list(groups.values())


# ── Slides: group consecutive slides (3–5 per group) ────────────────

def _group_slides(chunks: list[Chunk], document: Document, group_size: int = 4) -> list[SectionGroup]:
    groups: list[SectionGroup] = []
    buf: list[Chunk] = []

    for c in chunks:
        buf.append(c)
        if len(buf) >= group_size:
            groups.append(_make_slide_group(buf, document, len(groups)))
            buf = []
    if buf:
        groups.append(_make_slide_group(buf, document, len(groups)))
    return groups


def _make_slide_group(chunks: list[Chunk], document: Document, idx: int) -> SectionGroup:
    slide_nums = [c.slide_no for c in chunks if c.slide_no is not None]
    label = f"Slides {min(slide_nums)}–{max(slide_nums)}" if slide_nums else f"Slide group {idx + 1}"
    return SectionGroup(
        group_id=f"{document.doc_id}::g:{idx}",
        doc_id=document.doc_id,
        label=label,
        doc_type=document.doc_type,
        chunks=chunks,
        token_count=sum(c.token_count for c in chunks),
    )


# ── Meeting: group by speaker or topic windows ──────────────────────

def _group_meeting(chunks: list[Chunk], document: Document) -> list[SectionGroup]:
    """Group meeting chunks into topic windows.

    Heuristic: a new topic group starts when the speaker changes after
    a gap of ≥3 chunks by the same speaker, or every ~5 chunks.
    """
    groups: list[SectionGroup] = []
    buf: list[Chunk] = []

    for c in chunks:
        if len(buf) >= 5:
            groups.append(_make_meeting_group(buf, document, len(groups)))
            buf = []
        buf.append(c)

    if buf:
        groups.append(_make_meeting_group(buf, document, len(groups)))
    return groups


def _make_meeting_group(chunks: list[Chunk], document: Document, idx: int) -> SectionGroup:
    speakers = list(dict.fromkeys(c.speaker for c in chunks if c.speaker))
    times = [c.start_time_ms for c in chunks if c.start_time_ms is not None]
    label_parts = []
    if speakers:
        label_parts.append(", ".join(speakers[:3]))
    if times:
        start_s = min(times) // 1000
        label_parts.append(f"@{start_s // 60}:{start_s % 60:02d}")
    label = " ".join(label_parts) or f"Topic {idx + 1}"

    return SectionGroup(
        group_id=f"{document.doc_id}::g:{idx}",
        doc_id=document.doc_id,
        label=label,
        doc_type=document.doc_type,
        chunks=chunks,
        token_count=sum(c.token_count for c in chunks),
    )


# ── Fallback: group by page or fixed windows ────────────────────────

def _group_by_page_or_window(chunks: list[Chunk], document: Document, window: int = 5) -> list[SectionGroup]:
    # Try page-based grouping first
    page_groups: dict[int, list[Chunk]] = {}
    for c in chunks:
        pg = c.page_no or 0
        page_groups.setdefault(pg, []).append(c)

    if len(page_groups) > 1:
        groups = []
        for pg in sorted(page_groups):
            grp_chunks = page_groups[pg]
            groups.append(SectionGroup(
                group_id=f"{document.doc_id}::g:p{pg}",
                doc_id=document.doc_id,
                label=f"Page {pg}" if pg > 0 else "Preamble",
                doc_type=document.doc_type,
                chunks=grp_chunks,
                token_count=sum(c.token_count for c in grp_chunks),
            ))
        return groups

    # Fixed-size windows
    groups = []
    for i in range(0, len(chunks), window):
        batch = chunks[i:i + window]
        groups.append(SectionGroup(
            group_id=f"{document.doc_id}::g:{i // window}",
            doc_id=document.doc_id,
            label=f"Section {i // window + 1}",
            doc_type=document.doc_type,
            chunks=batch,
            token_count=sum(c.token_count for c in batch),
        ))
    return groups


# ═══════════════════════════════════════════════════════════════════════
# Summarization layer (LLM-powered)
# ═══════════════════════════════════════════════════════════════════════

# ── Prompts by document type ─────────────────────────────────────────

_SYSTEM_PROMPT = (
    "You are a precise enterprise document analyst. "
    "Produce clear, factual summaries. Preserve key numbers, dates, "
    "names, and decisions. Use the same language as the input text. "
    "If the text is in Arabic, respond in Arabic."
)

_SECTION_PROMPTS: dict[DocType, str] = {
    DocType.POLICY: (
        "Summarize this legal/policy section. Highlight:\n"
        "- Key obligations and requirements\n"
        "- Definitions introduced\n"
        "- Compliance deadlines or thresholds\n"
        "Keep the summary concise (3-5 sentences).\n\n{text}"
    ),
    DocType.CONTRACT: (
        "Summarize this contract section. Highlight:\n"
        "- Parties' obligations\n"
        "- Key terms and conditions\n"
        "- Penalties or remedies\n"
        "Keep the summary concise (3-5 sentences).\n\n{text}"
    ),
    DocType.REPORT: (
        "Summarize this report section. Highlight:\n"
        "- Key findings and data points\n"
        "- Trends or changes noted\n"
        "- Recommendations if any\n"
        "Keep the summary concise (3-5 sentences).\n\n{text}"
    ),
    DocType.MEMO: (
        "Summarize this memo section. Highlight the main message, "
        "action items, and decisions. Keep concise (2-4 sentences).\n\n{text}"
    ),
    DocType.SPREADSHEET: (
        "Summarize the key data in this table. Highlight:\n"
        "- Notable trends or outliers\n"
        "- Key totals or aggregates\n"
        "- Period covered\n"
        "Keep the summary concise (3-5 sentences).\n\n{text}"
    ),
    DocType.SLIDES: (
        "Summarize the key points from these slides. "
        "Highlight the main message of each slide. "
        "Keep concise (2-4 sentences).\n\n{text}"
    ),
    DocType.TRANSCRIPT: (
        "Summarize this meeting segment. Highlight:\n"
        "- Topics discussed\n"
        "- Decisions made\n"
        "- Action items assigned\n"
        "Keep the summary concise (3-5 sentences).\n\n{text}"
    ),
}

_DOCUMENT_PROMPT = (
    "Below are section summaries of a {doc_type} document titled '{title}'.\n"
    "Create a comprehensive executive summary that:\n"
    "- Captures the overall purpose and scope\n"
    "- Highlights the most important points from each section\n"
    "- Notes key numbers, dates, and decisions\n"
    "- Is 5-10 sentences long\n"
    "Use the same language as the section summaries.\n\n"
    "SECTION SUMMARIES:\n{sections}"
)

_FALLBACK_SECTION_PROMPT = (
    "Summarize the following text concisely (3-5 sentences). "
    "Preserve key facts, numbers, and names.\n\n{text}"
)


def summarize_sections(
    groups: list[SectionGroup],
    doc_type: DocType,
    llm_fn=None,
) -> list[SectionGroup]:
    """Summarize each section group using the LLM.

    Args:
        groups:   Section groups with micro chunks.
        doc_type: Document type for prompt selection.
        llm_fn:   Callable(prompt, system) -> str.  Defaults to Ollama adapter.

    Returns:
        Same groups with .summary populated.
    """
    if llm_fn is None:
        llm_fn = _default_llm

    prompt_template = _SECTION_PROMPTS.get(doc_type, _FALLBACK_SECTION_PROMPT)

    for group in groups:
        if not group.chunks:
            continue
        text = group.combined_text
        # Truncate if extremely long (LLM context limit safety)
        if len(text) > 12000:
            text = text[:12000] + "\n\n[... truncated for summarization ...]"

        prompt = prompt_template.format(text=text)
        try:
            group.summary = llm_fn(prompt, _SYSTEM_PROMPT)
            logger.debug("Summarized group '%s': %d chars", group.label, len(group.summary))
        except Exception as exc:
            logger.warning("Failed to summarize group '%s': %s", group.label, exc)
            group.summary = ""

    return groups


def summarize_document(
    groups: list[SectionGroup],
    document: Document,
    llm_fn=None,
) -> str:
    """Produce a document-level summary from section summaries.

    Requires that summarize_sections() has been called first.
    """
    if llm_fn is None:
        llm_fn = _default_llm

    section_texts = []
    for g in groups:
        if g.summary:
            section_texts.append(f"[{g.label}]\n{g.summary}")

    if not section_texts:
        logger.warning("No section summaries available for %s — skipping document summary", document.doc_id)
        return ""

    sections_block = "\n\n".join(section_texts)
    # Truncate if too long
    if len(sections_block) > 10000:
        sections_block = sections_block[:10000] + "\n\n[... truncated ...]"

    prompt = _DOCUMENT_PROMPT.format(
        doc_type=document.doc_type.value,
        title=document.title,
        sections=sections_block,
    )
    try:
        return llm_fn(prompt, _SYSTEM_PROMPT)
    except Exception as exc:
        logger.warning("Failed to create document summary for %s: %s", document.doc_id, exc)
        return ""


def _default_llm(prompt: str, system: str) -> str:
    """Default LLM call via the Ollama adapter."""
    from src.services.llm.ollama_adapter import complete
    return complete(prompt, system=system, temperature=0.1, max_tokens=512)


# ═══════════════════════════════════════════════════════════════════════
# Full hierarchical pipeline
# ═══════════════════════════════════════════════════════════════════════

def build_hierarchy(
    chunks: list[Chunk],
    document: Document,
    summarize: bool = True,
    llm_fn=None,
) -> HierarchicalResult:
    """Run the full hierarchical pipeline: group → summarize → document summary.

    Args:
        chunks:     Level 1 micro chunks (from the chunking orchestrator).
        document:   The source document.
        summarize:  If True, call the LLM for section and document summaries.
                    If False, only build the grouping (no LLM calls).
        llm_fn:     Optional custom LLM callable.

    Returns:
        HierarchicalResult with all three levels populated.
    """
    # Level 2: Group micro chunks into sections
    section_groups = group_chunks(chunks, document)
    logger.info(
        "Grouped %d micro chunks into %d sections for %s",
        len(chunks), len(section_groups), document.doc_id,
    )

    doc_summary = ""
    if summarize:
        # Level 2 summaries
        summarize_sections(section_groups, document.doc_type, llm_fn=llm_fn)

        # Level 3: Document summary
        doc_summary = summarize_document(section_groups, document, llm_fn=llm_fn)
        logger.info("Document summary for %s: %d chars", document.doc_id, len(doc_summary))

    return HierarchicalResult(
        doc_id=document.doc_id,
        doc_type=document.doc_type,
        micro_chunks=chunks,
        section_groups=section_groups,
        document_summary=doc_summary,
    )
