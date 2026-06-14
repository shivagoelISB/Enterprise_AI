"""Elasticsearch adapter — indexes meeting transcript chunks for keyword / BM25 search.

Index mapping
-------------
  chunk_id      keyword   exact-match lookup / join key
  meeting_id    keyword   filter by meeting
  speaker_label keyword   filter by speaker
  start_time_ms integer   time-range filters
  end_time_ms   integer   time-range filters
  text          text      full-text (BM25) search with English analyser
  lang          keyword   detected language code
"""

import logging
import os
from typing import List

from elasticsearch import Elasticsearch, helpers

logger = logging.getLogger(__name__)

ES_URL = os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")
INDEX_NAME = "meeting_chunks"

_INDEX_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id":      {"type": "keyword"},
            "meeting_id":    {"type": "keyword"},
            "speaker_label": {"type": "keyword"},
            "start_time_ms": {"type": "integer"},
            "end_time_ms":   {"type": "integer"},
            "text": {
                "type":     "text",
                "analyzer": "english",
            },
            "lang": {"type": "keyword"},
        }
    },
    "settings": {
        "number_of_shards":   1,
        "number_of_replicas": 0,
    },
}


def get_client() -> Elasticsearch:
    return Elasticsearch(ES_URL)


def ensure_index(drop_existing: bool = False) -> None:
    es = get_client()
    if es.indices.exists(index=INDEX_NAME):
        if drop_existing:
            logger.info("Deleting existing index '%s'...", INDEX_NAME)
            es.indices.delete(index=INDEX_NAME)
        else:
            return
    logger.info("Creating Elasticsearch index '%s'...", INDEX_NAME)
    es.indices.create(index=INDEX_NAME, body=_INDEX_MAPPING)


def _detect_language(text: str) -> str:
    """Return 'ar' if the text is predominantly Arabic, else 'en'."""
    arabic_chars = sum(1 for ch in text if "\u0600" <= ch <= "\u06ff")
    return "ar" if arabic_chars / max(len(text), 1) > 0.3 else "en"


def index_chunks(chunks_data: List[dict], drop_existing: bool = False) -> None:
    """Bulk-index transcript chunk documents into Elasticsearch.

    Args:
        chunks_data:   List of dicts with keys:
                       chunk_id, meeting_id, speaker_label,
                       start_time_ms, end_time_ms, text
        drop_existing: Recreate the index before inserting.
    """
    ensure_index(drop_existing=drop_existing)
    es = get_client()

    actions = [
        {
            "_index": INDEX_NAME,
            "_id": chunk["chunk_id"],
            "_source": {
                "chunk_id":      chunk["chunk_id"],
                "meeting_id":    chunk["meeting_id"],
                "speaker_label": chunk["speaker_label"],
                "start_time_ms": chunk["start_time_ms"],
                "end_time_ms":   chunk["end_time_ms"],
                "text":          chunk["text"],
                "lang":          _detect_language(chunk["text"]),
            },
        }
        for chunk in chunks_data
    ]

    success, errors = helpers.bulk(es, actions, raise_on_error=False)
    if errors:
        logger.warning("Elasticsearch bulk index had %d errors.", len(errors))
    logger.info("Indexed %d transcript chunks into '%s'.", success, INDEX_NAME)


def search(
    query: str,
    meeting_id: str | None = None,
    speaker_label: str | None = None,
    top_k: int = 10,
) -> List[dict]:
    """Full-text search over transcript chunks.

    Args:
        query:         Free-text query string.
        meeting_id:    Optional filter to a single meeting.
        speaker_label: Optional filter to a single speaker.
        top_k:         Maximum number of results.

    Returns:
        List of dicts with chunk_id, meeting_id, speaker_label,
        start_time_ms, end_time_ms, text, score.
    """
    es = get_client()

    filters = []
    if meeting_id:
        filters.append({"term": {"meeting_id": meeting_id}})
    if speaker_label:
        filters.append({"term": {"speaker_label": speaker_label}})

    body = {
        "size": top_k,
        "query": {
            "bool": {
                "must":   [{"match": {"text": query}}],
                "filter": filters,
            }
        },
    }

    resp = es.search(index=INDEX_NAME, body=body)
    return [
        {
            "chunk_id":      hit["_source"]["chunk_id"],
            "meeting_id":    hit["_source"]["meeting_id"],
            "speaker_label": hit["_source"]["speaker_label"],
            "start_time_ms": hit["_source"]["start_time_ms"],
            "end_time_ms":   hit["_source"]["end_time_ms"],
            "text":          hit["_source"]["text"],
            "score":         hit["_score"],
        }
        for hit in resp["hits"]["hits"]
    ]
