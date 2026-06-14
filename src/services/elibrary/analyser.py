"""E-Library document analyser — classification and full-document summarisation.

Two-phase enrichment per document:

  Phase 1 — Classification  (single-pass, first 6 000 chars)
    Returns: doc_type, keywords, entities, sensitivity_level as JSON.
    Uses a short excerpt because classification doesn't need the full doc —
    the opening pages carry the most signal.

  Phase 2 — Summarisation  (full document coverage)
    Strategy selected by document length:

    STUFF   (≤ STUFF_MAX_CHARS ≈ 60 000 chars / ~15k tokens)
      Sends the entire extracted text in one call.
      Best quality — model sees everything at once.

    REFINE  (> STUFF_MAX_CHARS)
      Iterative: summarise the first section, then for each subsequent
      section feed (running_summary + next_section) → updated summary.
      More coherent than map-reduce because context accumulates.
      Capped at REFINE_MAX_STEPS iterations.

Environment variables
---------------------
DOC_LLM_MODEL           Ollama model for enrichment  (default: qwen2.5:3b)
DOC_LLM_TEMPERATURE     Temperature                  (default: 0.1)
DOC_ANALYSIS_ENABLED    Toggle LLM enrichment        (default: true)
STUFF_MAX_CHARS         Stuff/refine threshold       (default: 60000)
REFINE_SECTION_CHARS    Characters per refine step   (default: 4000)
REFINE_MAX_STEPS        Maximum refine iterations    (default: 10)
"""

import hashlib
import json
import logging
import os
import re
import time
from typing import Optional, Union

logger = logging.getLogger(__name__)

DOC_LLM_MODEL    = os.getenv("DOC_LLM_MODEL",         "qwen2.5:3b")
DOC_LLM_TEMP     = float(os.getenv("DOC_LLM_TEMPERATURE", "0.1"))
ANALYSIS_ENABLED = os.getenv("DOC_ANALYSIS_ENABLED",  "true").lower() == "true"

_CLASSIFICATION_CHARS = 6_000
# qwen2.5:3b context window is ~4096 tokens ≈ 12 000 chars.
# Keep stuff strategy only for short docs; push longer ones to refine.
_STUFF_MAX_CHARS      = int(os.getenv("STUFF_MAX_CHARS",        "12000"))
_REFINE_SECTION_CHARS = int(os.getenv("REFINE_SECTION_CHARS",   "3000"))
_REFINE_MAX_STEPS     = int(os.getenv("REFINE_MAX_STEPS",       "15"))


# ---------------------------------------------------------------------------
# LLM helper
# ---------------------------------------------------------------------------

def _llm(
    prompt: str,
    system: str,
    max_tokens: int = 512,
    *,
    task_type: str,
    run_id: str | None = None,
    language: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
    metadata: dict | None = None,
) -> str:
    original = os.environ.get("LLM_MODEL")
    os.environ["LLM_MODEL"] = DOC_LLM_MODEL
    started = time.perf_counter()
    try:
        from src.services.llm.ollama_adapter import complete
        result = complete(prompt, system=system, temperature=DOC_LLM_TEMP, max_tokens=max_tokens)
        _log_llm_event(
            task_type=task_type,
            prompt=prompt,
            output=result,
            run_id=run_id,
            language=language,
            document_id=document_id,
            minio_key=minio_key,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=True,
            metadata=metadata,
        )
        return result
    except Exception as exc:
        _log_llm_event(
            task_type=task_type,
            prompt=prompt,
            output=None,
            run_id=run_id,
            language=language,
            document_id=document_id,
            minio_key=minio_key,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=False,
            error_message=str(exc),
            metadata=metadata,
        )
        raise
    finally:
        if original is None:
            os.environ.pop("LLM_MODEL", None)
        else:
            os.environ["LLM_MODEL"] = original


def _log_llm_event(
    *,
    task_type: str,
    prompt: str,
    output: str | None,
    latency_ms: int,
    success: bool,
    run_id: str | None = None,
    language: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
    error_message: str | None = None,
    metadata: dict | None = None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type=task_type,
            provider=os.getenv("LLM_PROVIDER", "ollama"),
            model_name=DOC_LLM_MODEL,
            run_id=run_id,
            language=language,
            document_id=document_id,
            minio_key=minio_key,
            input_text=prompt,
            output_text=output,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("LLM event logging failed", exc_info=True)


# ---------------------------------------------------------------------------
# Content hash
# ---------------------------------------------------------------------------

def compute_content_hash(text: str) -> str:
    """SHA-256 of normalised document text for exact-duplicate detection."""
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Phase 1 — Classification
# ---------------------------------------------------------------------------

_CLASSIFICATION_SYSTEM = """\
You are an expert document analyst for an enterprise knowledge management system.
Analyse the provided document excerpt and return a JSON object with exactly these two keys:

  "doc_type"          : one of ["policy","report","contract","memo","spreadsheet","slides","other"]
  "sensitivity_level" : one of ["public","internal","confidential","restricted"]

doc_type guidance:
  policy      — regulations, guidelines, frameworks, standards, compliance rules
  report      — financial/statistical/operational reports, bulletins, surveys
  contract    — agreements, MOUs, NDAs, vendor contracts, legal documents
  memo        — internal communications, announcements, circulars
  spreadsheet — data tables, financial models, budgets
  slides      — presentations, pitch decks
  other       — anything that does not fit the above

sensitivity_level guidance:
  public       — publicly available or press-release content
  internal     — general internal use, no personal data
  confidential — contains personal data, financial details, or restricted business info
  restricted   — legally privileged, top-secret, or highly sensitive personal data

Return ONLY valid JSON — no markdown fences, no commentary."""


def _classify(
    text: str,
    filename: str = "",
    *,
    run_id: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> dict:
    excerpt = text[:_CLASSIFICATION_CHARS]
    hint = f"Filename: {filename}\n\n" if filename else ""
    raw = _llm(
        f"{hint}Document:\n\n{excerpt}\n\nReturn JSON.",
        _CLASSIFICATION_SYSTEM,
        max_tokens=128,
        task_type="classification",
        run_id=run_id,
        language="ar" if _is_arabic_dominant(text) else "en",
        document_id=document_id,
        minio_key=minio_key or filename or None,
        metadata={"strategy": "classification_excerpt", "filename": filename},
    )
    parsed = _parse_json(raw, "classification")
    return parsed if isinstance(parsed, dict) else {}


# ---------------------------------------------------------------------------
# Phase 2 — Summarisation
# ---------------------------------------------------------------------------

_STUFF_SYSTEM = """\
You are summarising an enterprise document for a knowledge management system.
Read the full document text provided and write a clear, informative summary of 4-6 sentences.
Your summary must cover:
  - The document's purpose and type
  - Key findings, decisions, or content
  - Any important conclusions, recommendations, or outcomes
The document may be in Arabic or English — understand it fully but always write your summary in English.
Return only the summary text — no JSON, no bullet points, no preamble."""

_STUFF_ARABIC_SYSTEM = """\
IMPORTANT: YOU MUST WRITE YOUR ENTIRE RESPONSE IN ENGLISH ONLY. DO NOT USE ARABIC SCRIPT.

You are summarising an Arabic enterprise document for a knowledge management system.
The source text may be in Arabic — read and understand it, then produce an English-language summary.
Your summary must cover:
  - The document's purpose and subject matter
  - Key findings, policy decisions, or content areas
  - Any important conclusions, targets, or recommendations

OUTPUT RULES (strictly enforced):
  - Write 4-6 sentences in English
  - Zero Arabic characters in your response
  - No JSON, no bullet points, no preamble"""

_STUFF_NUMERIC_SYSTEM = """\
You are summarising a statistical or financial spreadsheet for an enterprise knowledge management system.
You will be given a structured profile of the spreadsheet — sheet names, column headers, value ranges, and date coverage.
Write a clear 3-5 sentence English summary that covers:
  - What this dataset measures or tracks
  - The time period or scope covered
  - The scale and range of the key figures
  - Any notable context about the data source or subject
Return only the summary text — no JSON, no bullet points, no preamble."""

_REFINE_INIT_SYSTEM = """\
IMPORTANT: WRITE YOUR ENTIRE RESPONSE IN ENGLISH ONLY. DO NOT USE ARABIC SCRIPT.

You are summarising the opening section of a longer enterprise document.
The source text may be in Arabic — understand it fully, then write 3-4 English sentences covering
what this document is about and what the opening section contains.
Return only the English summary text — no JSON, no bullet points, no Arabic characters."""

_REFINE_UPDATE_SYSTEM = """\
IMPORTANT: WRITE YOUR ENTIRE RESPONSE IN ENGLISH ONLY. DO NOT USE ARABIC SCRIPT.

You are building a running English summary of an enterprise document section by section.
The source text may be in Arabic — understand it fully, then write in English only.
Update the current summary to incorporate the most important new information from the new section.
Keep the summary to 4-6 sentences total — remove outdated detail if needed.
Return only the updated English summary text — no JSON, no bullet points, no Arabic characters."""


# ---------------------------------------------------------------------------
# Content-type detection
# ---------------------------------------------------------------------------

def _arabic_ratio(text: str) -> float:
    """Fraction of characters that are Arabic script (U+0600–U+06FF)."""
    if not text:
        return 0.0
    arabic = sum(1 for c in text if '؀' <= c <= 'ۿ')
    return arabic / len(text)


def _text_quality_score(text: str) -> float:
    """Fraction of alphanumeric characters — proxy for extraction quality.

    Very low scores (<0.15) indicate garbled OCR or binary garbage.
    """
    if not text:
        return 0.0
    alnum = sum(1 for c in text if c.isalnum())
    return alnum / len(text)


def _is_arabic_dominant(text: str, threshold: float = 0.20) -> bool:
    return _arabic_ratio(text) >= threshold


def _split_sections(text: str, section_size: int) -> list[str]:
    """Split text into sections of ~section_size chars, preferring sentence boundaries."""
    sections, start = [], 0
    while start < len(text):
        end = min(start + section_size, len(text))
        if end < len(text):
            boundary = text.rfind('. ', max(start, end - 300), end)
            if boundary != -1:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            sections.append(chunk)
        start = end
    return sections


def _summarise_stuff(
    full_text: str,
    filename: str = "",
    system_override: Optional[str] = None,
    *,
    run_id: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> Optional[str]:
    """Single-call summarisation — full document in one prompt."""
    system = system_override or (
        _STUFF_ARABIC_SYSTEM if _is_arabic_dominant(full_text) else _STUFF_SYSTEM
    )
    hint = f"Filename: {filename}\n\n" if filename else ""
    try:
        result = _llm(
            f"{hint}Document text:\n\n{full_text}",
            system,
            max_tokens=200,
            task_type="summarization",
            run_id=run_id,
            language="ar" if _is_arabic_dominant(full_text) else "en",
            document_id=document_id,
            minio_key=minio_key or filename or None,
            metadata={"strategy": "stuff", "filename": filename},
        )
        return result.strip() or None
    except Exception as exc:
        logger.warning("Stuff summarisation failed for '%s': %s", filename, exc)
        return None


def _summarise_refine(
    full_text: str,
    filename: str = "",
    *,
    run_id: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> Optional[str]:
    """Iterative refine summarisation — accumulates context section by section."""
    sections = _split_sections(full_text, _REFINE_SECTION_CHARS)
    sections = sections[:_REFINE_MAX_STEPS]

    logger.info(
        "Refine summarisation for '%s': %d section(s) over %d chars",
        filename or "unknown", len(sections), len(full_text),
    )

    # Initial summary from the first section
    try:
        hint = f"Filename: {filename}\n\n" if filename else ""
        summary = _llm(
            f"{hint}Opening section:\n\n{sections[0]}",
            _REFINE_INIT_SYSTEM,
            max_tokens=160,
            task_type="summarization",
            run_id=run_id,
            language="ar" if _is_arabic_dominant(full_text) else "en",
            document_id=document_id,
            minio_key=minio_key or filename or None,
            metadata={
                "strategy": "refine",
                "refine_step": 1,
                "refine_total_steps": len(sections),
                "filename": filename,
            },
        ).strip()
    except Exception as exc:
        logger.warning("Refine init failed for '%s': %s", filename, exc)
        return None

    # Refine through remaining sections
    for i, section in enumerate(sections[1:], start=2):
        try:
            prompt = (
                f"Current summary:\n{summary}\n\n"
                f"Section {i} of {len(sections)}:\n{section}\n\n"
                f"Write the updated summary."
            )
            updated = _llm(
                prompt,
                _REFINE_UPDATE_SYSTEM,
                max_tokens=160,
                task_type="summarization",
                run_id=run_id,
                language="ar" if _is_arabic_dominant(section) else "en",
                document_id=document_id,
                minio_key=minio_key or filename or None,
                metadata={
                    "strategy": "refine",
                    "refine_step": i,
                    "refine_total_steps": len(sections),
                    "filename": filename,
                },
            ).strip()
            if updated:
                summary = updated
                logger.debug("Refined through section %d/%d.", i, len(sections))
        except Exception as exc:
            logger.warning("Refine step %d failed for '%s': %s — keeping previous summary.", i, filename, exc)

    return summary or None


def _summarise(
    full_text: str,
    filename: str = "",
    numeric_profile: Optional[str] = None,
    *,
    run_id: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> Optional[str]:
    """Route to the correct summarisation strategy based on content and length.

    Priority:
      1. numeric_profile provided → use it directly with the numeric prompt
      2. Text quality too low (<15% alphanumeric) → return None (garbled OCR)
      3. Short doc (≤ STUFF_MAX_CHARS) → stuff strategy
      4. Long doc → refine strategy
    """
    if not full_text or not full_text.strip():
        return None

    # 1. Numeric spreadsheet profile path
    if numeric_profile:
        logger.info("Summarising '%s' via NUMERIC PROFILE strategy.", filename or "unknown")
        hint = f"Filename: {filename}\n\n" if filename else ""
        try:
            result = _llm(
                f"{hint}Spreadsheet profile:\n\n{numeric_profile}",
                _STUFF_NUMERIC_SYSTEM,
                max_tokens=512,
                task_type="summarization",
                run_id=run_id,
                language="en",
                document_id=document_id,
                minio_key=minio_key or filename or None,
                metadata={"strategy": "numeric_profile", "filename": filename},
            )
            return result.strip() or None
        except Exception as exc:
            logger.warning("Numeric profile summarisation failed for '%s': %s", filename, exc)
            return None

    # 2. Text quality gate — garbled OCR or binary garbage
    quality = _text_quality_score(full_text)
    if quality < 0.15:
        logger.warning(
            "Text quality too low for '%s' (%.2f) — skipping summarisation.",
            filename or "unknown", quality,
        )
        return None

    is_arabic = _is_arabic_dominant(full_text)
    strategy_tag = "ARABIC " if is_arabic else ""

    # 3. Stuff strategy — full document in one call
    if len(full_text) <= _STUFF_MAX_CHARS:
        logger.info(
            "Summarising '%s' via %sSTUFF strategy (%d chars).",
            filename or "unknown", strategy_tag, len(full_text),
        )
        return _summarise_stuff(
            full_text,
            filename,
            run_id=run_id,
            document_id=document_id,
            minio_key=minio_key,
        )

    # 4. Refine strategy — iterative for long documents
    logger.info(
        "Summarising '%s' via %sREFINE strategy (%d chars, threshold=%d).",
        filename or "unknown", strategy_tag, len(full_text), _STUFF_MAX_CHARS,
    )
    return _summarise_refine(
        full_text,
        filename,
        run_id=run_id,
        document_id=document_id,
        minio_key=minio_key,
    )


# ---------------------------------------------------------------------------
# JSON parsing (classification phase)
# ---------------------------------------------------------------------------

def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"\n?```$", "", text)
    return text.strip()


def _try_close_json(text: str) -> str:
    open_braces   = text.count("{") - text.count("}")
    open_brackets = text.count("[") - text.count("]")
    text = re.sub(r',\s*$', '', text.rstrip())
    text += "]" * max(open_brackets, 0)
    text += "}" * max(open_braces, 0)
    return text


def _regex_extract(raw: str) -> Optional[dict]:
    result = {}
    m = re.search(r'"doc_type"\s*:\s*"([^"]+)"', raw)
    if m: result["doc_type"] = m.group(1)
    m = re.search(r'"sensitivity_level"\s*:\s*"([^"]+)"', raw)
    if m: result["sensitivity_level"] = m.group(1)
    return result if result else None


def _parse_json(raw: str, label: str) -> Optional[dict]:
    cleaned = _strip_fences(raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    try:
        result = json.loads(_try_close_json(cleaned))
        logger.debug("Recovered truncated %s JSON via auto-close.", label)
        return result
    except json.JSONDecodeError:
        pass
    result = _regex_extract(cleaned)
    if result:
        logger.debug("Recovered %s fields via regex fallback: %s", label, list(result.keys()))
        return result
    logger.warning("Could not parse %s JSON. Raw: %.300s", label, raw)
    return None


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------

def _keywords_from_profile(profile: str) -> list[str]:
    """Extract keyword terms from a spreadsheet profile string.

    Pulls sheet names and column header words as keywords, filtering out
    generic filler words.  Returns up to 10 terms.
    """
    import re as _re
    stopwords = {"sheet", "none", "nan", "total", "null", "true", "false", "no", "yes"}
    candidates = []
    for line in profile.splitlines():
        # Sheet name lines: Sheet "Money Supply": ...
        m = _re.search(r'Sheet "([^"]+)"', line)
        if m:
            candidates.append(m.group(1).strip())
        # Column lines: Columns: Year, M1, M2 ...
        if "Columns:" in line:
            cols = line.split("Columns:", 1)[1].split(",")
            candidates.extend(c.strip().rstrip("…") for c in cols)
        # Bullet metric lines: • ColumnName: ...
        if "•" in line:
            part = line.split("•", 1)[1].split(":")[0].strip()
            if part:
                candidates.append(part)

    seen, result = set(), []
    for term in candidates:
        term = term.strip()
        if term and term.lower() not in stopwords and term not in seen and len(term) > 1:
            seen.add(term)
            result.append(term)
        if len(result) >= 10:
            break
    return result


def _valid_doc_type(v) -> str:
    valid = {"policy", "report", "contract", "memo", "spreadsheet", "slides", "other"}
    s = str(v).lower().strip() if v else ""
    return s if s in valid else "other"


def _valid_sensitivity(v) -> str:
    valid = {"public", "internal", "confidential", "restricted"}
    s = str(v).lower().strip() if v else ""
    return s if s in valid else "internal"


def _clean_list(v) -> list:
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if x and str(x).strip()]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def analyse_document(
    text_or_chunks: Union[str, list[str]],
    filename: str = "",
    numeric_profile: Optional[str] = None,
    *,
    run_id: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> dict:
    """Enrich a document with classification + full-document summarisation.

    Accepts either:
      - list[str]  chunk texts from the ingestion pipeline (preferred — full coverage)
      - str        pre-joined text (legacy / rerun script usage)

    Optional:
      - numeric_profile: pre-built spreadsheet profile string from spreadsheet_profiler.
        When provided, summarisation uses the numeric profile prompt instead of
        sending raw numbers to the LLM.

    Returns dict: doc_type, brief_summary, keywords, entities, sensitivity_level.
    Always returns safe defaults on failure so ingestion is never interrupted.
    """
    defaults = {
        "doc_type": "other",
        "brief_summary": None,
        "keywords": [],
        "entities": [],
        "sensitivity_level": "internal",
    }

    if not ANALYSIS_ENABLED:
        return defaults

    # Normalise input to a single string
    if isinstance(text_or_chunks, list):
        full_text = " ".join(c.strip() for c in text_or_chunks if c and c.strip())
    else:
        full_text = text_or_chunks or ""

    if not full_text.strip() and not numeric_profile:
        return defaults

    try:
        from src.services.elibrary.keyword_extractor import extract_keywords
        from src.services.elibrary.entity_extractor import extract_entities

        # --- Numeric spreadsheet fast path ---
        if numeric_profile:
            logger.info(
                "Numeric spreadsheet fast-path for '%s' — skipping LLM classification.",
                filename or "unknown",
            )
            keywords = _keywords_from_profile(numeric_profile)
            entities = extract_entities(numeric_profile)
            summary  = _summarise(
                full_text,
                filename,
                numeric_profile=numeric_profile,
                run_id=run_id,
                document_id=document_id,
                minio_key=minio_key,
            )
            return {
                "doc_type":          "spreadsheet",
                "brief_summary":     summary,
                "keywords":          keywords,
                "entities":          entities,
                "sensitivity_level": "internal",
            }

        # --- Standard path: one step at a time ---

        logger.info(
            "Step 1/4 — Classifying '%s' (%d chars, arabic=%.0f%%)...",
            filename or "unknown", len(full_text), _arabic_ratio(full_text) * 100,
        )
        cls = _classify(
            full_text,
            filename,
            run_id=run_id,
            document_id=document_id,
            minio_key=minio_key,
        )

        logger.info("Step 2/4 — Extracting keywords via KeyBERT for '%s'...", filename or "unknown")
        keywords = extract_keywords(full_text)

        logger.info("Step 3/4 — Extracting entities via GLiNER for '%s'...", filename or "unknown")
        entities = extract_entities(full_text)

        logger.info("Step 4/4 — Summarising '%s'...", filename or "unknown")
        summary = _summarise(
            full_text,
            filename,
            run_id=run_id,
            document_id=document_id,
            minio_key=minio_key,
        )

        return {
            "doc_type":          _valid_doc_type(cls.get("doc_type")),
            "brief_summary":     summary,
            "keywords":          keywords,
            "entities":          entities,
            "sensitivity_level": _valid_sensitivity(cls.get("sensitivity_level")),
        }

    except Exception as exc:
        logger.warning("Document analysis failed for '%s': %s", filename, exc)
        return defaults
