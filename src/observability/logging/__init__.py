"""Structured JSON logging configuration.

Configures the root logger to emit newline-delimited JSON to stdout AND
ship rag_query / rag_query_stream records directly to Elasticsearch so
they are searchable in Kibana without needing Filebeat.

Call configure_logging() once at application startup (main.py).
"""

import json
import logging
import os
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# JSON formatter — used for stdout
# ---------------------------------------------------------------------------

class _JsonFormatter(logging.Formatter):
    """Emit each log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level":     record.levelname,
            "logger":    record.name,
            "message":   record.getMessage(),
        }

        skip = logging.LogRecord.__dict__.keys() | {
            "message", "asctime", "args", "exc_info", "exc_text",
            "stack_info", "msg", "levelno", "pathname", "filename",
            "module", "funcName", "created", "msecs", "relativeCreated",
            "thread", "threadName", "processName", "process", "taskName",
        }
        for key, value in record.__dict__.items():
            if key not in skip:
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Elasticsearch handler — ships rag_query records directly to ES
# ---------------------------------------------------------------------------

class _ElasticsearchHandler(logging.Handler):
    """Send RAG query log records directly to Elasticsearch.

    Only forwards records whose message is 'rag_query' or 'rag_query_stream'
    to avoid flooding ES with framework-level logs.
    """

    _RAG_MESSAGES = {"rag_query", "rag_query_stream"}

    def __init__(self, es_url: str, index_prefix: str = "enterprise-ai-logs") -> None:
        super().__init__()
        self._index_prefix = index_prefix
        self._es = None
        try:
            from elasticsearch import Elasticsearch
            self._es = Elasticsearch(es_url)
            logging.getLogger(__name__).info(
                "Elasticsearch log handler initialised — index: %s-*", index_prefix
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Elasticsearch log handler init failed (%s) — ES logging disabled", exc
            )

    def emit(self, record: logging.LogRecord) -> None:
        if self._es is None:
            return
        if record.getMessage() not in self._RAG_MESSAGES:
            return

        skip = logging.LogRecord.__dict__.keys() | {
            "message", "asctime", "args", "exc_info", "exc_text",
            "stack_info", "msg", "levelno", "pathname", "filename",
            "module", "funcName", "created", "msecs", "relativeCreated",
            "thread", "threadName", "processName", "process", "taskName",
        }

        doc: dict = {
            "@timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level":      record.levelname,
            "logger":     record.name,
            "message":    record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in skip:
                doc[key] = value

        today = datetime.now(tz=timezone.utc).strftime("%Y.%m.%d")
        index  = f"{self._index_prefix}-{today}"

        try:
            self._es.index(index=index, document=doc)
        except Exception:
            self.handleError(record)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def configure_logging() -> None:
    """Set up root logger. Call once at startup.

    Adds two handlers:
      1. StreamHandler (stdout) — JSON-formatted, all levels
      2. _ElasticsearchHandler — rag_query records only, direct to ES
    """
    level  = os.getenv("LOG_LEVEL", "INFO").upper()
    es_url = os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")

    stdout_handler = logging.StreamHandler()
    stdout_handler.setFormatter(_JsonFormatter())

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(stdout_handler)
    root.addHandler(_ElasticsearchHandler(es_url))
