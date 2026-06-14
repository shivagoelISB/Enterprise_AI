"""Abstract base class for all chunking strategies."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from src.services.chunking.models import Chunk, Document

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Outcome of chunk-level validation."""
    passed: bool = True
    checks: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, passed: bool, severity: str = "warning", details: str = ""):
        self.checks.append({
            "check_name": name,
            "passed": passed,
            "severity": severity,
            "details": details,
        })
        if not passed and severity == "error":
            self.passed = False


@dataclass
class ChunkingConfig:
    """Strategy-level tunables — loaded from YAML or passed directly."""
    max_tokens: int = 600
    min_tokens: int = 30
    overlap_fraction: float = 0.15
    respect_sentences: bool = True
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def overlap_tokens(self) -> int:
        return int(self.max_tokens * self.overlap_fraction)


class BaseChunker(ABC):
    """Contract every chunking strategy must satisfy."""

    name: str = "base"

    def __init__(self, config: ChunkingConfig | None = None):
        self.config = config or ChunkingConfig()

    @abstractmethod
    def chunk(self, document: Document) -> list[Chunk]:
        """Produce an ordered list of Chunks from *document*."""

    def validate(self, chunks: list[Chunk]) -> ValidationResult:
        """Run default structural checks.  Subclasses may extend."""
        from src.services.chunking.validation import run_default_checks
        return run_default_checks(chunks, self.config)
