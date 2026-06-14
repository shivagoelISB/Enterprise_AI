"""Elasticsearch adapter — indexes document chunks for keyword / BM25 search.

Index mapping
-------------
  chunk_id  keyword   exact-match lookup
  doc_id    keyword   filter by document
  page_num  integer   filter by page
  source    keyword   "text" | "ocr"
  text      text      full-text (BM25) search with English analyser
  keywords  keyword[] top keywords extracted from the chunk text

Keyword extraction uses word frequency after removing common English stopwords.
Elasticsearch's BM25 engine then ranks documents on retrieval.
"""

import logging
import os
from typing import List

from elasticsearch import Elasticsearch, helpers

logger = logging.getLogger(__name__)

ES_URL = os.getenv("ELASTICSEARCH_URL", "http://localhost:9200")
INDEX_NAME = "document_chunks"

_STOPWORDS = frozenset({
    # English
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "this", "that", "these", "those",
    "it", "its", "as", "so", "if", "not", "no", "we", "you", "he", "she",
    "they", "i", "my", "your", "our", "their", "his", "her", "which",
    "who", "what", "when", "where", "how", "all", "any", "each", "more",
    "also", "about", "up", "out", "than", "then", "into", "over", "after",
    # Arabic common stopwords
    "في", "من", "إلى", "على", "أن", "مع", "هذا", "هذه", "التي", "الذي",
    "وقد", "كان", "كانت", "يكون", "قد", "لا", "ما", "وما", "عن", "أو",
    "وهو", "وهي", "أي", "بين", "حيث", "إذا", "ثم", "لم", "لن", "كل",
    "هو", "هي", "هم", "نحن", "أنت", "أنا", "كما", "بما", "لما", "مما",
    "وكان", "وكانت", "التي", "الذين", "حتى", "بعد", "قبل", "خلال",
})

_INDEX_MAPPING = {
    "mappings": {
        "properties": {
            "chunk_id": {"type": "keyword"},
            "doc_id":   {"type": "keyword"},
            "page_num": {"type": "integer"},
            "source":   {"type": "keyword"},
            "lang":     {"type": "keyword"},
            # Multi-field: arabic analyzer + english analyzer searched together
            "text": {
                "type": "text",
                "analyzer": "arabic",
                "fields": {
                    "en": {"type": "text", "analyzer": "english"},
                },
            },
            "keywords": {"type": "keyword"},
        }
    },
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,
    },
}


_es: Elasticsearch | None = None


def get_client() -> Elasticsearch:
    global _es
    if _es is None:
        _es = Elasticsearch(ES_URL)
    return _es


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


def detect_language(text: str) -> str:
    """Return 'ar' if the text is predominantly Arabic, else 'en'."""
    arabic_chars = sum(1 for ch in text if "\u0600" <= ch <= "\u06ff")
    return "ar" if arabic_chars / max(len(text), 1) > 0.3 else "en"


def extract_keywords(text: str, top_n: int = 20) -> List[str]:
    """Return top-N keywords by frequency after stopword removal."""
    freq: dict[str, int] = {}
    for raw_word in text.split():
        word = raw_word.lower().strip(".,;:!?\"'()[]{}-_/\\")
        if word.isalpha() and len(word) > 2 and word not in _STOPWORDS:
            freq[word] = freq.get(word, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:top_n]]


def index_chunks(chunks_data: List[dict], drop_existing: bool = False) -> None:
    """Bulk-index chunk documents into Elasticsearch.

    Args:
        chunks_data:   List of dicts with keys:
                       chunk_id, doc_id, page_num, source, text
        drop_existing: Recreate the index before inserting.
    """
    ensure_index(drop_existing=drop_existing)
    es = get_client()

    actions = [
        {
            "_index": INDEX_NAME,
            "_id": chunk["chunk_id"],
            "_source": {
                "chunk_id": chunk["chunk_id"],
                "doc_id":   chunk["doc_id"],
                "page_num": chunk["page_num"],
                "source":   chunk["source"],
                "lang":     chunk.get("lang") or detect_language(chunk["text"]),
                "text":     chunk["text"],
                "keywords": extract_keywords(chunk["text"]),
            },
        }
        for chunk in chunks_data
    ]

    success, errors = helpers.bulk(es, actions, raise_on_error=False)
    if errors:
        logger.warning("Elasticsearch bulk index had %d errors.", len(errors))
    logger.info("Indexed %d chunks into Elasticsearch.", success)
