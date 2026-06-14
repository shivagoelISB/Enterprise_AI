"""Milvus adapter — stores document chunk embeddings.

Collection schema
-----------------
  id          INT64        primary key (auto-assigned)
  chunk_id    VARCHAR(512) unique chunk identifier
  doc_id      VARCHAR(512) source document name
  page_num    INT64        0-based page index
  source      VARCHAR(32)  "text" or "ocr"
  text        VARCHAR(65535) chunk text (stored for retrieval)
  embedding   FLOAT_VECTOR(384)

Index: HNSW with COSINE similarity (good for normalised sentence embeddings).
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
COLLECTION_NAME = "document_chunks"
EMBEDDING_DIM = 384


def connect() -> None:
    connections.connect("default", host=MILVUS_HOST, port=MILVUS_PORT)
    logger.info("Connected to Milvus at %s:%s", MILVUS_HOST, MILVUS_PORT)


def _build_schema() -> CollectionSchema:
    fields = [
        FieldSchema(name="id",        dtype=DataType.INT64,         is_primary=True, auto_id=True),
        FieldSchema(name="chunk_id",  dtype=DataType.VARCHAR,        max_length=512),
        FieldSchema(name="doc_id",    dtype=DataType.VARCHAR,        max_length=512),
        FieldSchema(name="page_num",  dtype=DataType.INT64),
        FieldSchema(name="source",    dtype=DataType.VARCHAR,        max_length=32),
        FieldSchema(name="text",      dtype=DataType.VARCHAR,        max_length=65535),
        FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR,   dim=EMBEDDING_DIM),
    ]
    return CollectionSchema(fields, description="Document chunk embeddings")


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
    """Insert chunk embeddings into Milvus.

    Args:
        chunks_data:   List of dicts with keys:
                       chunk_id, doc_id, page_num, source, text, embedding
        drop_existing: Recreate the collection before inserting.
    """
    collection = ensure_collection(drop_existing=drop_existing)

    data = [
        [d["chunk_id"]  for d in chunks_data],
        [d["doc_id"]    for d in chunks_data],
        [d["page_num"]  for d in chunks_data],
        [d["source"]    for d in chunks_data],
        [d["text"][:65535] for d in chunks_data],  # guard max_length
        [d["embedding"] for d in chunks_data],
    ]
    collection.insert(data)
    logger.info("Inserted %d vectors into Milvus.", len(chunks_data))
