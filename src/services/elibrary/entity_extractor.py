"""Zero-shot Named Entity Recognition using GLiNER.

GLiNER (Generalist and Lightweight model for NER) performs span-level NER
without any task-specific training.  The multilingual variant supports Arabic,
English, and 30+ other languages — matching the document corpus.

Models:
  - Arabic-dominant text: NAMAA-Space/gliner_arabic-v2.1
  - Other/mixed text:    urchade/gliner_multi-v2.1
  Both can point to pre-downloaded local paths via environment variables.

Advantages over LLM extraction:
  - Dedicated NER model — far more precise than a general LLM
  - Runs on the full entity-dense portion of the document (first 10k chars)
  - Consistent span detection — won't hallucinate entities not in the text
  - Multilingual out of the box (Arabic + English ✓)
  - Fast inference (~100–300ms per document)

Graceful degradation:
  If the model is unavailable (first boot before download, air-gapped prod),
  the function returns [] — the caller handles it as "no entities detected".
"""

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]

_GLINER_ARABIC_REPO = "NAMAA-Space/gliner_arabic-v2.1"
_GLINER_MULTI_REPO = "urchade/gliner_multi-v2.1"

_GLINER_ARABIC_MODEL = os.getenv("GLINER_ARABIC_MODEL", f"/models/{_GLINER_ARABIC_REPO}")
_GLINER_MULTI_MODEL = os.getenv(
    "GLINER_MULTI_MODEL",
    os.getenv("GLINER_MODEL", f"/models/{_GLINER_MULTI_REPO}"),
)
_GLINER_MAX_CHARS = int(os.getenv("GLINER_MAX_CHARS", "2000"))
_GLINER_THRESHOLD = float(os.getenv("GLINER_THRESHOLD", "0.5"))
_GLINER_ENABLED = os.getenv("GLINER_ENABLED", "true").lower() == "true"
_GLINER_ARABIC_RATIO_THRESHOLD = float(os.getenv("GLINER_ARABIC_RATIO_THRESHOLD", "0.20"))

# Entity types relevant to an enterprise document corpus
_ENTITY_LABELS = [
    "person",
    "organization",
    "location",
    "date",
    "regulation",
    "law",
    "product",
    "currency",
]

_ner_models: dict[str, object] = {}
_ner_unavailable: set[str] = set()


def _arabic_ratio(text: str) -> float:
    if not text:
        return 0.0
    arabic = sum(1 for char in text if "\u0600" <= char <= "\u06ff")
    return arabic / len(text)


def _select_model_name(text: str) -> str:
    if _arabic_ratio(text) > _GLINER_ARABIC_RATIO_THRESHOLD:
        return _resolve_model_name(_GLINER_ARABIC_MODEL, _GLINER_ARABIC_REPO)
    return _resolve_model_name(_GLINER_MULTI_MODEL, _GLINER_MULTI_REPO)


def _resolve_model_name(configured_name: str, fallback_repo: str) -> str:
    configured_path = Path(configured_name)
    if configured_path.exists():
        return configured_name
    if configured_name.startswith("/models/"):
        repo_local_path = ROOT / "models" / configured_name.removeprefix("/models/")
        if repo_local_path.exists():
            logger.info(
                "Resolved container GLiNER model path '%s' to local path '%s'.",
                configured_name,
                repo_local_path,
            )
            return str(repo_local_path)
    if configured_name.startswith("/"):
        logger.warning(
            "Configured GLiNER model path '%s' does not exist; falling back to '%s'.",
            configured_name,
            fallback_repo,
        )
        return fallback_repo
    return configured_name


def _get_model(model_name: str):
    if not _GLINER_ENABLED or model_name in _ner_unavailable:
        return None
    if model_name not in _ner_models:
        try:
            from gliner import GLiNER
            logger.info("Loading GLiNER model '%s'...", model_name)
            _ner_models[model_name] = GLiNER.from_pretrained(model_name)
            logger.info("GLiNER model ready.")
        except Exception as exc:
            _ner_unavailable.add(model_name)
            logger.warning(
                "GLiNER unavailable; entity extraction will be skipped for this process. "
                "Pre-download '%s' or set GLINER_ENABLED=false to silence this. Error: %s",
                model_name,
                exc,
            )
            return None
    return _ner_models[model_name]


def extract_entities(text: str) -> list[str]:
    """Extract named entities from document text.

    Runs on the first GLINER_MAX_CHARS characters (entity density is highest
    in opening sections — title, parties, dates, signatories).

    Args:
        text: Full document text.

    Returns:
        Deduplicated list of entity strings. Empty list on failure.
    """
    if not text or not text.strip():
        return []

    excerpt = text[:_GLINER_MAX_CHARS]

    try:
        model_name = _select_model_name(excerpt)
        model = _get_model(model_name)
        if model is None:
            return []
        raw = model.predict_entities(excerpt, _ENTITY_LABELS, threshold=_GLINER_THRESHOLD)

        seen: set[str] = set()
        result: list[str] = []
        for span in raw:
            entity_text = span["text"].strip()
            if entity_text and entity_text not in seen and len(entity_text) > 1:
                seen.add(entity_text)
                result.append(entity_text)

        return result

    except Exception as exc:
        logger.debug("GLiNER extraction failed: %s", exc, exc_info=True)
        return []
