"""Stage 8 — LLM-based summary and action item extraction.

Makes two separate calls to the configured Ollama model:
  1. Summary  → brief_summary, key_topics, decisions_made, open_questions
  2. Actions  → list of {title, description, assigned_to, due_date, priority, source_quote}

JSON output — markdown fences are stripped before parsing.

Environment variables
---------------------
MEETING_LLM_MODEL       Ollama model for meeting analysis  (default: qwen2.5:3b)
MEETING_LLM_TEMPERATURE Low temperature for structured output (default: 0.1)
"""

import json
import logging
import os
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

MEETING_LLM_MODEL = os.getenv("MEETING_LLM_MODEL", "qwen2.5:3b")
MEETING_LLM_TEMP  = float(os.getenv("MEETING_LLM_TEMPERATURE", "0.1"))


def _llm_complete(prompt: str, system: str) -> str:
    """Call the LLM using the ollama_adapter with the meeting-specific model."""
    import os as _os
    # Temporarily override LLM_MODEL so ollama_adapter uses the meeting model
    original = _os.environ.get("LLM_MODEL")
    _os.environ["LLM_MODEL"] = MEETING_LLM_MODEL
    try:
        from src.services.llm.ollama_adapter import complete
        return complete(prompt, system=system, temperature=MEETING_LLM_TEMP, max_tokens=2048)
    finally:
        if original is None:
            _os.environ.pop("LLM_MODEL", None)
        else:
            _os.environ["LLM_MODEL"] = original


def _strip_fences(text: str) -> str:
    """Remove ```json ... ``` or ``` ... ``` markdown fences."""
    text = text.strip()
    text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
    text = re.sub(r"\n?```$", "", text)
    return text.strip()


def _parse_json(raw: str, label: str) -> Any:
    try:
        return json.loads(_strip_fences(raw))
    except json.JSONDecodeError as exc:
        logger.warning("Failed to parse %s JSON: %s\nRaw:\n%s", label, exc, raw[:500])
        return None


def _build_transcript_text(full_text: str, max_chars: int = 12000) -> str:
    """Truncate transcript to fit LLM context window."""
    if len(full_text) <= max_chars:
        return full_text
    logger.info("Transcript truncated from %d to %d chars for LLM.", len(full_text), max_chars)
    return full_text[:max_chars] + "\n[... transcript truncated ...]"


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

_SUMMARY_SYSTEM = (
    "You are an expert meeting analyst. Analyse the provided meeting transcript and return "
    "a JSON object with exactly these keys:\n"
    "  brief_summary   (string, 3-5 sentences)\n"
    "  key_topics      (array of strings)\n"
    "  decisions_made  (array of strings)\n"
    "  open_questions  (array of strings)\n"
    "Return ONLY valid JSON — no markdown fences, no commentary."
)


def generate_summary(full_text: str) -> Optional[dict]:
    """Generate a meeting summary using the LLM.

    Returns dict with brief_summary, key_topics, decisions_made, open_questions,
    or None if the LLM call or JSON parsing fails.
    """
    transcript = _build_transcript_text(full_text)
    prompt = f"Meeting transcript:\n\n{transcript}\n\nProvide the JSON summary."

    logger.info("Requesting meeting summary from LLM (%s)...", MEETING_LLM_MODEL)
    raw = _llm_complete(prompt, _SUMMARY_SYSTEM)
    result = _parse_json(raw, "summary")

    if result is None:
        return None

    return {
        "brief_summary":   str(result.get("brief_summary", "")),
        "key_topics":      list(result.get("key_topics", [])),
        "decisions_made":  list(result.get("decisions_made", [])),
        "open_questions":  list(result.get("open_questions", [])),
    }


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

_ACTIONS_SYSTEM = (
    "You are an expert meeting analyst. Extract all action items from the meeting transcript. "
    "Return a JSON array where each element has these keys:\n"
    "  title          (string, concise action title)\n"
    "  description    (string or null, additional detail)\n"
    "  assigned_to    (string or null, person's name if mentioned)\n"
    "  due_date       (string or null, ISO date YYYY-MM-DD if mentioned)\n"
    "  priority       (string: low / medium / high / critical)\n"
    "  source_quote   (string, the exact quote that implies this action)\n"
    "Return ONLY the JSON array — no markdown fences, no commentary."
)


def extract_action_items(full_text: str) -> list:
    """Extract action items from the meeting transcript using the LLM.

    Returns a list of dicts (possibly empty). Never raises — returns [] on failure.
    """
    transcript = _build_transcript_text(full_text)
    prompt = f"Meeting transcript:\n\n{transcript}\n\nExtract all action items as a JSON array."

    logger.info("Extracting action items from LLM (%s)...", MEETING_LLM_MODEL)
    raw = _llm_complete(prompt, _ACTIONS_SYSTEM)
    result = _parse_json(raw, "action_items")

    if not isinstance(result, list):
        logger.warning("Action item extraction returned non-list: %s", type(result))
        return []

    return result
