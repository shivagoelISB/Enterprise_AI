"""Sample script to create a Milvus collection and insert vector data.

Run:
    python scripts/milvus_sample.py

This script connects to Milvus (default `localhost:19530`), creates a collection
with a float-vector field, and inserts a few rows.
"""

import os
import random

from pymilvus import (
    Collection,
    CollectionSchema,
    connections,
    DataType,
    FieldSchema,
    utility,
)


def main():
    host = os.getenv("MILVUS_HOST", "localhost")
    port = os.getenv("MILVUS_PORT", "19530")

    print(f"Connecting to Milvus at {host}:{port}...")
    connections.connect("default", host=host, port=port)

    collection_name = "sample_vectors"

    # Define the schema:
    # - id: auto-generated primary key
    # - embedding: 128-d float vector
    # - label: optional metadata string
    fields = [
        FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
        FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=128),
        FieldSchema(name="label", dtype=DataType.VARCHAR, max_length=256),
    ]

    schema = CollectionSchema(fields, description="Example vector collection")

    # Drop existing collection (for repeatable runs)
    if utility.has_collection(collection_name):
        print(f"Collection '{collection_name}' already exists; dropping it...")
        Collection(collection_name).drop()

    print(f"Creating collection '{collection_name}'...")
    collection = Collection(name=collection_name, schema=schema)

    # Create an index on the vector field (HNSW recommended)
    index_params = {
        "metric_type": "L2",
        "index_type": "HNSW",
        "params": {"M": 8, "efConstruction": 64},
    }
    collection.create_index(field_name="embedding", index_params=index_params)

    # Insert a handful of random vectors
    vectors = [[random.random() for _ in range(128)] for _ in range(5)]
    labels = ["item-1", "item-2", "item-3", "item-4", "item-5"]

    print("Inserting sample data...")
    collection.insert([vectors, labels])

    # Flush and load to make queryable
    collection.flush()
    collection.load()

    print("Inserted vector data. Collection is ready for search.")


if __name__ == "__main__":
    main()
