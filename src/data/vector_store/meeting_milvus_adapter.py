"""Milvus adapter — stores meeting transcript chunk embeddings.

Collection schema
-----------------
  id             INT64         primary key (auto-increment)
  chunk_id       VARCHAR(255)  matches transcript_segments.chunk_id
  meeting_id     VARCHAR(255)  source meeting
  speaker_label  VARCHAR(100)  e.g. SPEAKER_00
  start_time_ms  INT64         segment start in milliseconds
  end_time_ms    INT64         segment end in milliseconds
  text           VARCHAR(65535) segment text (stored for retrieval)
  embedding      FLOAT_VECTOR(1024)  BAAI/bge-large-en-v1.5

Index: HNSW with COSINE similarity.
"""

import logging
import os
from typing import List

from pymilvus import (
    Collection,
    CollectionSchema,
    DataType,
    FieldSchema,
    connections,
    utility,
)

logger = logging.getLogger(__name__)

MILVUS_HOST = os.getenv("MILVUS_HOST", "localhost")
MILVUS_PORT = os.getenv("MILVUS_PORT", "19530")
COLLECTION_NAME = "meeting_transcript_chunks"
EMBEDDING_DIM = 1024


def connect() -> None:
    connections.connect("default", host=MILVUS_HOST, port=MILVUS_PORT)
    logger.info("Connected to Milvus at %s:%s", MILVUS_HOST, MILVUS_PORT)


def _build_schema() -> CollectionSchema:
    fields = [
        FieldSchema(name="id",            dtype=DataType.INT64,       is_primary=True, auto_id=True),
        FieldSchema(name="chunk_id",      dtype=DataType.VARCHAR,     max_length=255),
        FieldSchema(name="meeting_id",    dtype=DataType.VARCHAR,     max_length=255),
        FieldSchema(name="speaker_label", dtype=DataType.VARCHAR,     max_length=100),
        FieldSchema(name="start_time_ms", dtype=DataType.INT64),
        FieldSchema(name="end_time_ms",   dtype=DataType.INT64),
        FieldSchema(name="text",          dtype=DataType.VARCHAR,     max_length=65535),
        FieldSchema(name="embedding",     dtype=DataType.FLOAT_VECTOR, dim=EMBEDDING_DIM),
    ]
    return CollectionSchema(fields, description="Meeting transcript chunk embeddings")


def ensure_collection(drop_existing: bool = False) -> Collection:
    """Return the collection, creating it if necessary.

    Args:
        drop_existing: If True, drop and recreate the collection (full re-index).
    """
    if utility.has_collection(COLLECTION_NAME):
        if drop_existing:
            logger.info("Dropping existing collection '%s'...", COLLECTION_NAME)
            utility.drop_collection(COLLECTION_NAME)
        else:
            return Collection(COLLECTION_NAME)

    logger.info("Creating Milvus collection '%s'...", COLLECTION_NAME)
    collection = Collection(name=COLLECTION_NAME, schema=_build_schema())
    collection.create_index(
        field_name="embedding",
        index_params={
            "metric_type": "COSINE",
            "index_type": "HNSW",
            "params": {"M": 16, "efConstruction": 200},
        },
    )
    logger.info("Collection '%s' created.", COLLECTION_NAME)
    return collection


def insert_embeddings(chunks_data: List[dict], drop_existing: bool = False) -> None:
    """Insert transcript chunk embeddings into Milvus.

    Args:
        chunks_data:   List of dicts with keys:
                       chunk_id, meeting_id, speaker_label,
                       start_time_ms, end_time_ms, text, embedding
        drop_existing: Recreate the collection before inserting.
    """
    collection = ensure_collection(drop_existing=drop_existing)

    data = [
        [d["chunk_id"]      for d in chunks_data],
        [d["meeting_id"]    for d in chunks_data],
        [d["speaker_label"] for d in chunks_data],
        [d["start_time_ms"] for d in chunks_data],
        [d["end_time_ms"]   for d in chunks_data],
        [d["text"][:65535]  for d in chunks_data],  # guard max_length
        [d["embedding"]     for d in chunks_data],
    ]
    collection.insert(data)
    collection.flush()
    logger.info("Inserted %d vectors into '%s'.", len(chunks_data), COLLECTION_NAME)


def search(
    query_embedding: List[float],
    top_k: int = 10,
    meeting_id: str | None = None,
) -> List[dict]:
    """Search for similar transcript chunks.

    Args:
        query_embedding: Embedding vector of the query (dim=1024).
        top_k:           Number of results to return.
        meeting_id:      Optional filter to restrict search to one meeting.

    Returns:
        List of dicts with chunk_id, meeting_id, speaker_label,
        start_time_ms, end_time_ms, text, score.
    """
    collection = ensure_collection()
    collection.load()

    expr = f'meeting_id == "{meeting_id}"' if meeting_id else None

    results = collection.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"ef": 64}},
        limit=top_k,
        expr=expr,
        output_fields=["chunk_id", "meeting_id", "speaker_label", "start_time_ms", "end_time_ms", "text"],
    )

    hits = []
    for hit in results[0]:
        hits.append({
            "chunk_id":      hit.entity.get("chunk_id"),
            "meeting_id":    hit.entity.get("meeting_id"),
            "speaker_label": hit.entity.get("speaker_label"),
            "start_time_ms": hit.entity.get("start_time_ms"),
            "end_time_ms":   hit.entity.get("end_time_ms"),
            "text":          hit.entity.get("text"),
            "score":         hit.score,
        })
    return hits
