# Vector Database Selection: Why Milvus
### Enterprise AI Platform — Technology Decision Document

---

## Context

The Enterprise AI Platform requires a vector store to power two distinct semantic search workloads:

| Workload | Collection | Embedding Model | Dimensions |
|---|---|---|---|
| Document RAG (PDF/DOCX/XLSX) | `document_chunks` | paraphrase-multilingual-MiniLM-L12-v2 | 384-dim |
| Meeting Intelligence transcripts | `meeting_transcript_chunks` | BAAI/bge-large-en-v1.5 | 1024-dim |

**Hard constraints that shaped the decision:**

- **Air-gapped / on-premise only** — no cloud-managed services; all components must run inside an isolated Docker network with no runtime internet access
- **Fully self-hostable** — must run as a Docker container today, Kubernetes-ready tomorrow
- **Two independent collections with different dimensions** — must support isolation between workloads
- **Production-grade at enterprise scale** — millions of document chunks, thousands of meeting segments
- **Apache 2.0 or equivalent open license** — no per-seat or usage-based licensing fees
- **Admin UI included** — operators must be able to inspect, query, and manage vector data without writing code

---

## Candidates Evaluated

Six alternatives were assessed against these constraints.

---

### 1. pgvector (PostgreSQL Extension)

**What it is:** A PostgreSQL extension that adds vector column types and approximate nearest-neighbour (ANN) search via `ivfflat` and `hnsw` indexes.

**Strengths:**
- Already have PostgreSQL in the stack — zero additional infrastructure
- SQL interface familiar to every developer
- ACID transactions, JOINs with relational data
- Lightweight, no new service to operate

**Weaknesses:**
- Not purpose-built for vector search — vector capability is a bolt-on
- Performance degrades significantly beyond ~5M vectors on a single node
- No distributed/sharding mode — single-machine only
- Only two index types (ivfflat, hnsw); no GPU acceleration
- Memory and query latency are inferior to dedicated vector stores at scale
- Cannot support two independent collections with different dimensions without schema workarounds
- No native admin UI for vector data management

**Verdict:** Suitable for prototyping or small datasets. Not viable for enterprise-scale multi-collection workloads. PostgreSQL stays as the relational store; vector search deserves a dedicated system.

---

### 2. Qdrant

**What it is:** A Rust-based vector database with REST and gRPC APIs, HNSW indexing by default, and payload-based filtering.

**Strengths:**
- Excellent single-node performance (Rust memory efficiency)
- Clean REST API and Python SDK
- On-premise capable, Docker image available
- Good filtering on metadata payloads
- Active development, growing community

**Weaknesses:**
- Single-node storage (local disk); distributed mode is newer and less battle-tested
- No built-in separation of storage and compute layers — not designed for the etcd + object-store architecture
- Smaller enterprise production reference base than Milvus
- No included admin UI (Attu equivalent)
- Does not reuse MinIO (already in the stack) as its storage backend

**Verdict:** Strong candidate for single-node deployments. Lost on the distributed architecture requirement and lack of native MinIO/etcd integration — adding Qdrant would mean running a parallel storage layer rather than reusing infrastructure already present.

---

### 3. Weaviate

**What it is:** An open-source vector database with built-in hybrid search (BM25 + vector), GraphQL API, and a module system for LLM integrations.

**Strengths:**
- Hybrid search built in (vector + keyword in one query)
- Multi-tenancy support
- On-premise capable
- Module ecosystem for direct LLM/embedding integrations

**Weaknesses:**
- Higher memory footprint than alternatives
- GraphQL API adds learning curve; REST support is secondary
- Module-based LLM integrations assume internet access — contrary to the air-gapped requirement
- Hybrid search role duplicates Elasticsearch, which is already providing BM25/keyword search in the stack
- More complex operational model; modules must be pre-configured for offline use

**Verdict:** Weaviate's selling point (built-in hybrid search) is neutralised by already having Elasticsearch for keyword search. Combining both in Weaviate would collapse a clean separation of concerns. The air-gapped module story adds friction.

---

### 4. Chroma

**What it is:** A lightweight, Python-native vector database designed for LLM application development.

**Strengths:**
- Extremely simple API — ideal for prototyping
- Minimal infrastructure footprint
- Good Python/LangChain/LlamaIndex integration

**Weaknesses:**
- Not designed for production enterprise scale
- No native distributed or clustered mode
- No built-in admin UI
- Persistence and reliability features are limited compared to alternatives
- Community-edition only; limited enterprise support story
- Not suitable for millions of vectors with SLA requirements

**Verdict:** Excellent for development and demos. Not in scope for a production enterprise deployment requiring multi-collection support, high availability, and operational tooling.

---

### 5. FAISS (Facebook AI Similarity Search)

**What it is:** A C++/Python library for efficient similarity search and clustering of dense vectors, originally developed by Meta.

**Strengths:**
- Fastest raw ANN search of any option (battle-tested by Meta, Google, etc.)
- Widest range of index types (IVF, HNSW, PQ, ScaNN variants)
- GPU-accelerated search
- Extensively benchmarked

**Weaknesses:**
- A **library**, not a database — no persistence layer, no REST API, no clustering
- No multi-tenancy, no access control
- No admin UI
- Requires significant custom engineering to make production-ready (serialisation, serving, replication)
- Every capability beyond raw search must be built and maintained by the team

**Verdict:** FAISS powers many vector databases internally (including Milvus). Using it directly would require building the database layer ourselves. That is not a technology selection — it is a project in itself.

---

### 6. OpenSearch (with k-NN plugin)

**What it is:** The AWS-led fork of Elasticsearch with a k-NN vector search plugin that uses FAISS and NMSLIB under the hood.

**Strengths:**
- Combines full-text BM25 and vector search in one system
- Familiar query DSL for teams with Elasticsearch experience
- On-premise capable, Docker image available
- Hybrid search in a single query

**Weaknesses:**
- Vector search is an add-on to a text search engine, not a first-class citizen
- Higher memory footprint than purpose-built vector stores when running both workloads
- kNN performance is measurably inferior to dedicated vector databases at scale
- The stack already uses **Elasticsearch** (not OpenSearch) — migrating to OpenSearch to gain k-NN would be a net regression on text search without a proportional gain on vector search
- Conflating the vector store and keyword search roles reduces independent scaling flexibility

**Verdict:** Interesting if starting from scratch with no existing Elasticsearch commitment. Not viable here — it would require replacing Elasticsearch rather than complementing it, and vector performance would be a downgrade.

---

## Decision Matrix

| Criterion | pgvector | Qdrant | Weaviate | Chroma | FAISS | OpenSearch | **Milvus** |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| On-premise / air-gapped | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Docker-native deployment | ✅ | ✅ | ✅ | ✅ | ❌ | ✅ | ✅ |
| Multiple independent collections | ⚠️ | ✅ | ✅ | ✅ | ❌ | ⚠️ | ✅ |
| Production scale (10M+ vectors) | ❌ | ⚠️ | ⚠️ | ❌ | ✅ | ⚠️ | ✅ |
| Distributed / horizontally scalable | ❌ | ⚠️ | ✅ | ❌ | ❌ | ✅ | ✅ |
| Reuses MinIO (already in stack) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| Reuses etcd (already in stack) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| Admin UI included | ❌ | ❌ | ✅ | ❌ | ❌ | ✅ | ✅ (Attu) |
| Apache 2.0 / OSS license | ✅ | ✅ | ✅ | ✅ | MIT | Apache 2 | ✅ |
| GPU acceleration | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ | ✅ |
| Complementary to Elasticsearch | ✅ | ✅ | ❌ | ✅ | ✅ | ❌ | ✅ |
| Enterprise production references | ⚠️ | ⚠️ | ⚠️ | ❌ | ✅ | ✅ | ✅ |

✅ Full support &nbsp;|&nbsp; ⚠️ Partial / caveats &nbsp;|&nbsp; ❌ Not supported

---

## Why Milvus

### 1. Purpose-built architecture at the right scale
Milvus was designed from the ground up for billion-scale vector search. Its architecture separates compute (query nodes), metadata (etcd), and object storage (MinIO) into independent layers — each already present in the Enterprise AI Platform stack. No additional infrastructure is introduced.

### 2. Reuses infrastructure already in the stack
Milvus uses **etcd** for metadata and **MinIO** for persistent segment storage. Both are already running as first-class services. Choosing Milvus adds one container (`milvus`) while reusing two (`etcd`, `minio`) — lower operational surface area than any other candidate.

### 3. Two independent collections with different dimensions
The platform requires `document_chunks` (384-dim) and `meeting_transcript_chunks` (1024-dim) as fully isolated collections with different index configurations. Milvus handles this natively. pgvector requires schema hacks; FAISS has no collection concept at all.

### 4. Clean separation of concerns in the hybrid search architecture
The hybrid search pipeline combines:
- **Milvus** → semantic / dense vector search
- **Elasticsearch** → keyword / BM25 / full-text search

Milvus does one thing — vector retrieval — and does it well. This keeps both systems independently tunable and scalable without coupling their configurations or resource pools.

### 5. Admin UI (Attu) out of the box
Attu provides a visual interface for inspecting collections, running vector queries, monitoring index health, and managing partitions — essential for platform operators who are not writing Python. No equivalent is bundled with Qdrant or pgvector.

### 6. GPU acceleration path
When the platform moves to GPU-enabled hardware (Nebula HPC, production), Milvus supports GPU-accelerated index building and search. This upgrade requires no application code changes — only a Milvus configuration flag.

### 7. License and enterprise maturity
Milvus is Apache 2.0 licensed with no usage restrictions. It is the vector store behind production deployments at Alibaba, WeChat, Shopee, and others at billion-vector scale. The managed cloud variant (Zilliz) confirms commercial backing without creating a dependency.

---

## Summary

> Milvus was selected because it is the only candidate that is **purpose-built for vector search at enterprise scale**, **runs entirely on-premise with no runtime internet access**, **reuses infrastructure already deployed** (etcd, MinIO), **supports two independent collections with different embedding dimensions**, and **includes an admin UI** (Attu) — all under an Apache 2.0 license.

---

*Document prepared for the Enterprise AI Platform architecture review.*
*Refer to `CLAUDE.md` and `Project_Files/High Level design Diagram.png` for full architecture context.*
