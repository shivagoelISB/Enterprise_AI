"""ChunkingOrchestrator — routes documents to the correct chunker and validates output."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.services.chunking.base import BaseChunker, ChunkingConfig, ValidationResult
from src.services.chunking.fallback import FallbackTokenChunker
from src.services.chunking.legal import LegalChunker
from src.services.chunking.meeting import MeetingChunker
from src.services.chunking.models import Chunk, DocType, Document, SourceType
from src.services.chunking.report import ReportChunker
from src.services.chunking.slides import SlideChunker
from src.services.chunking.spreadsheet import SpreadsheetChunker

logger = logging.getLogger(__name__)

_DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[3] / "config" / "chunking_policy.yaml"

# ── routing table ────────────────────────────────────────────────────

_DOC_TYPE_ROUTES: dict[DocType, type[BaseChunker]] = {
    DocType.POLICY: LegalChunker,
    DocType.CONTRACT: LegalChunker,
    DocType.TRANSCRIPT: MeetingChunker,
    DocType.SPREADSHEET: SpreadsheetChunker,
    DocType.SLIDES: SlideChunker,
    DocType.REPORT: ReportChunker,
    DocType.MEMO: ReportChunker,
    DocType.INTERNAL_COMMUNICATION: ReportChunker,
}

_SOURCE_TYPE_ROUTES: dict[SourceType, type[BaseChunker]] = {
    SourceType.XLSX: SpreadsheetChunker,
    SourceType.PPTX: SlideChunker,
    SourceType.TRANSCRIPT: MeetingChunker,
}


@dataclass
class ChunkingResult:
    """Aggregated output of one orchestrator run."""
    doc_id: str
    strategy_name: str
    chunks: list[Chunk]
    validation: ValidationResult
    elapsed_ms: float
    config: dict[str, Any] = field(default_factory=dict)


class ChunkingOrchestrator:
    """Accept a Document, route to the right chunker, return chunks + validation."""

    def __init__(
        self,
        policy_path: str | Path | None = None,
        config_override: ChunkingConfig | None = None,
    ):
        self._policy = self._load_policy(policy_path or _DEFAULT_POLICY_PATH)
        self._config_override = config_override

    # ── public API ───────────────────────────────────────────────────

    def process(self, document: Document, strategy_name: str | None = None) -> ChunkingResult:
        """Chunk a document and validate the result."""
        t0 = time.perf_counter()

        chunker = self._resolve_chunker(document, strategy_name)
        chunks = chunker.chunk(document)
        validation = chunker.validate(chunks)

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info(
            "Chunked %s with %s: %d chunks in %.1f ms",
            document.doc_id, chunker.name, len(chunks), elapsed,
        )
        return ChunkingResult(
            doc_id=document.doc_id,
            strategy_name=chunker.name,
            chunks=chunks,
            validation=validation,
            elapsed_ms=elapsed,
            config={
                "max_tokens": chunker.config.max_tokens,
                "min_tokens": chunker.config.min_tokens,
                "overlap_fraction": chunker.config.overlap_fraction,
            },
        )

    def process_batch(self, documents: list[Document]) -> list[ChunkingResult]:
        return [self.process(doc) for doc in documents]

    # ── routing ──────────────────────────────────────────────────────

    def _resolve_chunker(self, document: Document, strategy_name: str | None) -> BaseChunker:
        config = self._build_config(document)

        # Explicit override
        if strategy_name:
            cls = self._chunker_by_name(strategy_name)
            return cls(config)

        # Route by doc_type first, then source_type
        cls = _DOC_TYPE_ROUTES.get(document.doc_type)
        if cls is None:
            cls = _SOURCE_TYPE_ROUTES.get(document.source_type, FallbackTokenChunker)
        return cls(config)

    @staticmethod
    def _chunker_by_name(name: str) -> type[BaseChunker]:
        _MAP: dict[str, type[BaseChunker]] = {
            "legal": LegalChunker,
            "report": ReportChunker,
            "spreadsheet": SpreadsheetChunker,
            "slides": SlideChunker,
            "meeting": MeetingChunker,
            "fallback_token": FallbackTokenChunker,
        }
        cls = _MAP.get(name)
        if cls is None:
            raise ValueError(f"Unknown chunker: {name!r}. Available: {list(_MAP)}")
        return cls

    # ── config ───────────────────────────────────────────────────────

    def _build_config(self, document: Document) -> ChunkingConfig:
        if self._config_override:
            return self._config_override

        # Look up per-doc-type overrides from the YAML policy
        doc_key = document.doc_type.value
        overrides = self._policy.get("strategies", {}).get(doc_key, {})
        defaults = self._policy.get("defaults", {})

        return ChunkingConfig(
            max_tokens=overrides.get("max_tokens", defaults.get("max_tokens", 600)),
            min_tokens=overrides.get("min_tokens", defaults.get("min_tokens", 30)),
            overlap_fraction=overrides.get("overlap_fraction", defaults.get("overlap_fraction", 0.15)),
            respect_sentences=overrides.get("respect_sentences", defaults.get("respect_sentences", True)),
        )

    @staticmethod
    def _load_policy(path: str | Path) -> dict:
        path = Path(path)
        if path.exists():
            with open(path) as f:
                return yaml.safe_load(f) or {}
        logger.warning("Chunking policy not found at %s — using built-in defaults", path)
        return {}
