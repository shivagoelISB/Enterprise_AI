"""Build a knowledge graph from local files or MinIO documents.

Examples:
    python scripts/knowledge_graph_builder.py data/example.pdf
    python scripts/knowledge_graph_builder.py data/ --recursive
    python scripts/knowledge_graph_builder.py --from-minio --prefix evaluation_En --limit 5
    python scripts/knowledge_graph_builder.py --from-minio --relations auto  # uses REBEL for English
    python scripts/knowledge_graph_builder.py --from-minio --prefix evaluation_En --export-neo4j

The MinIO defaults match the rest of this project:
    endpoint: localhost:9000
    bucket:   enterprise-ai-docs
    auth:     MINIO_ROOT_USER / MINIO_ROOT_PASSWORD from .env
"""

from __future__ import annotations

import argparse
import os
import re
import json
import logging
import tempfile
import urllib.parse
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")
logger = logging.getLogger(__name__)

load_dotenv()

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.asset_lineage_relationships import infer_entity_relationship  # noqa: E402

_DEFAULT_GLINER_MODEL = "models/urchade/gliner_multi-v2.1"
_DEFAULT_REBEL_MODEL = "models/Babelscape/rebel-large"
_GLINER_MODEL = os.getenv("GLINER_MULTI_MODEL", os.getenv("GLINER_MODEL", _DEFAULT_GLINER_MODEL))
_GLINER_LOCAL_FILES_ONLY = os.getenv("GLINER_LOCAL_FILES_ONLY", "true").lower() == "true"
_REBEL_MODEL = os.getenv("REBEL_MODEL", _DEFAULT_REBEL_MODEL)
_REBEL_LOCAL_FILES_ONLY = os.getenv("REBEL_LOCAL_FILES_ONLY", "true").lower() == "true"


_DEVICE = None


def _get_device() -> str:
    global _DEVICE
    if _DEVICE is not None:
        return _DEVICE
    try:
        import torch

        _DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        _DEVICE = "cpu"
    logger.info("Using device: %s", _DEVICE)
    return _DEVICE

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".xlsx",
    ".xls",
    ".txt",
    ".md",
    ".png",
    ".jpg",
    ".jpeg",
    ".tiff",
    ".bmp",
}

ASSET_NODE_COLORS = {
    "document": "#4e79a7",
    "meeting": "#f28e2b",
    "speaker": "#76b7b2",
    "action_item": "#edc948",
    "decision": "#b07aa1",
    "topic": "#59a14f",
    "location": "#9c755f",
}


# ── Text extraction ──────────────────────────────────────────────────────────

def _is_arabic_heavy(text: str, threshold: float = 0.15) -> bool:
    if not text:
        return False
    arabic = sum(1 for c in text if "؀" <= c <= "ۿ")
    return arabic / len(text) >= threshold


def extract_text_from_pdf(path: str) -> str:
    """Extract text from PDF.

    Uses pypdf, which is already part of this project. If the PDF has no text
    layer, an optional EasyOCR/pdf2image fallback is attempted when installed.
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(path)
        texts = [(page.extract_text() or "").strip() for page in reader.pages]
        joined = "\n\n".join(text for text in texts if text)
        if len(joined.strip()) > 50:
            return joined
    except Exception as exc:
        logger.warning("pypdf extraction failed for %s: %s", path, exc)

    try:
        from pdf2image import convert_from_path
        import easyocr
    except ImportError:
        logger.warning(
            "%s has little/no text layer. Install pdf2image + easyocr + poppler for scanned PDF OCR.",
            path,
        )
        return ""

    texts = []
    ocr_reader = None
    logger.info("Running optional OCR fallback for scanned PDF: %s", path)
    for page_num, image in enumerate(convert_from_path(path, dpi=200), 1):
        if ocr_reader is None:
            ocr_reader = easyocr.Reader(["ar", "en"], gpu=(_get_device() == "cuda"))
        logger.info("OCR page %d...", page_num)
        result = ocr_reader.readtext(image, detail=0)
        texts.append(" ".join(result))

    return "\n\n".join(texts)


def extract_text_from_docx(path: str) -> str:
    from docx import Document
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())


def extract_text_from_excel(path: str) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    parts = []
    for sheet in wb.sheetnames:
        ws = wb[sheet]
        rows = []
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) for c in row if c is not None and str(c).strip()]
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            parts.append(f"[Sheet: {sheet}]\n" + "\n".join(rows))
    return "\n\n".join(parts)


def extract_text_from_image(path: str) -> str:
    from PIL import Image
    import pytesseract

    return pytesseract.image_to_string(Image.open(path), lang="ara+eng")


def extract_text_from_plaintext(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def extract_text(path: str) -> str:
    """Dispatch to the right extractor based on file extension."""
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return extract_text_from_pdf(path)
    elif ext == ".docx":
        return extract_text_from_docx(path)
    elif ext in (".xlsx", ".xls"):
        return extract_text_from_excel(path)
    elif ext in (".txt", ".md"):
        return extract_text_from_plaintext(path)
    elif ext in (".png", ".jpg", ".jpeg", ".tiff", ".bmp"):
        return extract_text_from_image(path)
    else:
        raise ValueError(f"Unsupported file type: {ext}")


def detect_language(text: str) -> str:
    if _is_arabic_heavy(text):
        return "ar"
    try:
        from langdetect import LangDetectException, detect

        return detect(text[:2000])
    except ImportError:
        return "en"
    except LangDetectException:
        return "en"


# ── Cell 4: Entity extraction (GLiNER multilingual) ─────────────────────────

_ENTITY_LABELS = [
    "person",
    "organization",
    "location",
    "date",
    "regulation",
    "law",
    "product",
    "money",
    "event",
    "technology",
]

_ENTITY_COLORS = {
    "person":       "#4e79a7",
    "organization": "#f28e2b",
    "location":     "#59a14f",
    "date":         "#76b7b2",
    "regulation":   "#edc948",
    "law":          "#b07aa1",
    "product":      "#ff9da7",
    "money":        "#9c755f",
    "event":        "#bab0ac",
    "technology":   "#e15759",
}

_gliner_model = None


def resolve_local_model_path(configured_name: str) -> str:
    """Resolve host/container model references to repo-local paths when present."""
    configured_path = Path(configured_name).expanduser()
    if configured_path.exists():
        return str(configured_path)

    if configured_name.startswith("/models/"):
        repo_local_path = ROOT / "models" / configured_name.removeprefix("/models/")
        if repo_local_path.exists():
            logger.info(
                "Resolved container model path '%s' to local path '%s'.",
                configured_name,
                repo_local_path,
            )
            return str(repo_local_path)

    repo_relative_path = ROOT / configured_name
    if repo_relative_path.exists():
        return str(repo_relative_path)

    return configured_name


def configure_gliner_model(model_name: str, local_files_only: bool = True) -> None:
    global _GLINER_MODEL, _GLINER_LOCAL_FILES_ONLY, _gliner_model
    _GLINER_MODEL = model_name
    _GLINER_LOCAL_FILES_ONLY = local_files_only
    _gliner_model = None


def configure_rebel_model(model_name: str, local_files_only: bool = True) -> None:
    global _REBEL_MODEL, _REBEL_LOCAL_FILES_ONLY, _rebel_tokenizer, _rebel_model
    _REBEL_MODEL = model_name
    _REBEL_LOCAL_FILES_ONLY = local_files_only
    _rebel_tokenizer = None
    _rebel_model = None


def _get_gliner():
    global _gliner_model
    if _gliner_model is None:
        from gliner import GLiNER

        model_name = resolve_local_model_path(_GLINER_MODEL)
        logger.info("Loading GLiNER model from '%s'...", model_name)
        _gliner_model = GLiNER.from_pretrained(
            model_name,
            local_files_only=_GLINER_LOCAL_FILES_ONLY,
        )
        logger.info("GLiNER ready.")
    return _gliner_model


def extract_entities(text: str, chunk_size: int = 2000) -> list[dict]:
    """Extract entities in chunks to stay within GLiNER token limits."""
    model = _get_gliner()
    all_entities = []
    seen = set()

    for i in range(0, len(text), chunk_size):
        chunk = text[i : i + chunk_size]
        try:
            spans = model.predict_entities(chunk, _ENTITY_LABELS, threshold=0.45)
            for span in spans:
                key = (span["text"].strip().lower(), span["label"])
                if key not in seen and len(span["text"].strip()) > 1:
                    seen.add(key)
                    all_entities.append({
                        "text":  span["text"].strip(),
                        "label": span["label"],
                    })
        except Exception as e:
            logger.warning("GLiNER chunk failed: %s", e)

    return all_entities


# ── Cell 5: Relation extraction ─────────────────────────────────────────────

_rebel_tokenizer = None
_rebel_model = None


def _get_rebel():
    global _rebel_tokenizer, _rebel_model
    if _rebel_model is None:
        from transformers import AutoTokenizer, AutoModelForSeq2SeqLM

        model_name = resolve_local_model_path(_REBEL_MODEL)
        logger.info("Loading REBEL relation extraction model from '%s'...", model_name)
        _rebel_tokenizer = AutoTokenizer.from_pretrained(
            model_name,
            local_files_only=_REBEL_LOCAL_FILES_ONLY,
        )
        _rebel_model = AutoModelForSeq2SeqLM.from_pretrained(
            model_name,
            local_files_only=_REBEL_LOCAL_FILES_ONLY,
        ).to(_get_device())
        logger.info("REBEL ready.")
    return _rebel_tokenizer, _rebel_model


def _parse_rebel_output(text: str) -> list[tuple[str, str, str]]:
    """Parse REBEL's special triplet format into (subject, relation, object)."""
    triples = []
    subject = ""
    relation = ""
    object_ = ""
    current = None

    clean_text = text.replace("<s>", "").replace("</s>", "").replace("<pad>", "")
    for token in clean_text.split():
        if token == "<triplet>":
            if subject and relation and object_:
                triples.append((subject.strip(), relation.strip(), object_.strip()))
            subject = ""
            relation = ""
            object_ = ""
            current = "subject"
        elif token == "<subj>":
            if subject and relation and object_:
                triples.append((subject.strip(), relation.strip(), object_.strip()))
            object_ = ""
            relation = ""
            current = "object"
        elif token == "<obj>":
            relation = ""
            current = "relation"
        else:
            if current == "subject":
                subject += f" {token}"
            elif current == "object":
                object_ += f" {token}"
            elif current == "relation":
                relation += f" {token}"

    if subject and relation and object_:
        triples.append((subject.strip(), relation.strip(), object_.strip()))
    return [(s, r, o) for s, r, o in triples if s and r and o]


def extract_relations_rebel(text: str, chunk_size: int = 512) -> list[tuple[str, str, str]]:
    """Use REBEL to extract (subject, relation, object) triples from English text."""
    tokenizer, model = _get_rebel()
    all_triples = []

    # Split into sentence-aware chunks
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunk, chunk_len = [], 0
    chunks = []
    for sent in sentences:
        words = len(sent.split())
        if chunk_len + words > chunk_size and chunk:
            chunks.append(" ".join(chunk))
            chunk, chunk_len = [sent], words
        else:
            chunk.append(sent)
            chunk_len += words
    if chunk:
        chunks.append(" ".join(chunk))

    for c in chunks:
        try:
            inputs = tokenizer(c, return_tensors="pt", truncation=True,
                               max_length=512).to(_get_device())
            outputs = model.generate(
                **inputs,
                max_length=512,
                num_beams=3,
                num_return_sequences=1,
            )
            decoded = tokenizer.decode(outputs[0], skip_special_tokens=False)
            all_triples.extend(_parse_rebel_output(decoded))
        except Exception as e:
            logger.warning("REBEL chunk failed: %s", e)

    return all_triples


def extract_relations_cooccurrence(
    text: str, entities: list[dict], window: int = 150
) -> list[tuple[str, str, str]]:
    """Fallback: connect entities that co-occur within a character window."""
    triples = []
    entity_lookup = {e["text"]: e for e in entities}
    entity_texts = list(entity_lookup.keys())

    sentences = re.split(r"[.!?\n]+", text)
    for sent in sentences:
        sent_ents = [e for e in entity_texts if e.lower() in sent.lower()]
        for i in range(len(sent_ents)):
            for j in range(i + 1, len(sent_ents)):
                if abs(sent.lower().find(sent_ents[i].lower()) -
                       sent.lower().find(sent_ents[j].lower())) <= window:
                    relation = infer_entity_relationship(
                        entity_lookup[sent_ents[i]],
                        entity_lookup[sent_ents[j]],
                        sent,
                    )
                    triples.append((sent_ents[i], relation, sent_ents[j]))

    # Deduplicate
    seen = set()
    result = []
    for t in triples:
        key = tuple(sorted([t[0].lower(), t[2].lower()])) + (t[1],)
        if key not in seen:
            seen.add(key)
            result.append(t)
    return result


def extract_relations(
    text: str, entities: list[dict], lang: str
) -> list[tuple[str, str, str]]:
    """Use REBEL for English; co-occurrence for Arabic."""
    if lang == "ar" or _is_arabic_heavy(text):
        logger.info("Arabic text — using co-occurrence relation extraction.")
        return extract_relations_cooccurrence(text, entities)
    else:
        logger.info("English text — using REBEL relation extraction.")
        triples = extract_relations_rebel(text)
        # Supplement with co-occurrence for any uncovered pairs
        triples += extract_relations_cooccurrence(text, entities)
        # Deduplicate
        seen = set()
        result = []
        for t in triples:
            key = (t[0].lower(), t[1].lower(), t[2].lower())
            if key not in seen:
                seen.add(key)
                result.append(t)
        return result


# ── Cell 6: Graph construction ──────────────────────────────────────────────

def build_graph(
    all_entities: list[dict],
    all_triples: list[tuple[str, str, str]],
    entity_to_doc: dict[str, list[str]],
    asset_lineage_edges: list[dict[str, Any]] | None = None,
) -> Any:
    try:
        import networkx as nx
    except ImportError as exc:
        raise RuntimeError("networkx is required to build the graph. Install it with: pip install networkx") from exc

    G = nx.MultiDiGraph()

    for entity in all_entities:
        G.add_node(
            entity["text"],
            label=entity["label"],
            color=_ENTITY_COLORS.get(entity["label"], "#aaaaaa"),
            docs=", ".join(entity_to_doc.get(entity["text"], [])),
        )

    # Add relation edges
    for subj, rel, obj in all_triples:
        if subj in G.nodes and obj in G.nodes:
            G.add_edge(subj, obj, title=rel, label=rel, edge_type="extracted_relation")
        else:
            # Add nodes for entities found only in triples (REBEL may find new ones)
            for n in [subj, obj]:
                if n not in G.nodes:
                    G.add_node(n, label="unknown", color="#cccccc", docs="", node_type="entity")
            G.add_edge(subj, obj, title=rel, label=rel, edge_type="extracted_relation")

    for edge in asset_lineage_edges or []:
        source_node = asset_node_id(edge["source_asset_type"], edge["source_asset_id"])
        target_node = asset_node_id(edge["target_asset_type"], edge["target_asset_id"])
        ensure_asset_node(G, edge["source_asset_type"], edge["source_asset_id"], edge.get("source_title"))
        ensure_asset_node(G, edge["target_asset_type"], edge["target_asset_id"], edge.get("target_title"))
        relationship_type = edge.get("relationship_type") or "related_to"
        G.add_edge(
            source_node,
            target_node,
            title=edge_title(edge),
            label=relationship_type,
            edge_type="asset_lineage",
            relationship_type=relationship_type,
            composite_relationship_score=edge.get("composite_relationship_score"),
            evidence_confidence_score=edge.get("evidence_confidence_score"),
            semantic_similarity_score=edge.get("semantic_similarity_score"),
            cooccurrence_count=edge.get("cooccurrence_count"),
            cooccurrence_score=edge.get("cooccurrence_score"),
            relationship_type_weight=edge.get("relationship_type_weight"),
            context_match_score=edge.get("context_match_score"),
            evidence_text=edge.get("evidence_text"),
            evidence_source=edge.get("evidence_source"),
            extraction_method=edge.get("extraction_method"),
            extraction_model=edge.get("extraction_model"),
            extraction_version=edge.get("extraction_version"),
            properties=edge.get("properties") or {},
        )
        add_asset_shared_entity_links(G, source_node, target_node, edge.get("properties") or {})

    return G


def asset_node_id(asset_type: str, asset_id: str) -> str:
    return f"{asset_type}:{asset_id}"


def ensure_asset_node(G: Any, asset_type: str, asset_id: str, title: str | None = None) -> None:
    node_id = asset_node_id(asset_type, asset_id)
    if node_id in G.nodes:
        return
    G.add_node(
        node_id,
        label=asset_type,
        title=title or node_id,
        docs="",
        node_type="asset",
        asset_type=asset_type,
        asset_id=str(asset_id),
        color=ASSET_NODE_COLORS.get(asset_type, "#bab0ac"),
    )


def add_asset_shared_entity_links(G: Any, source_node: str, target_node: str, properties: dict[str, Any]) -> None:
    shared_entities = properties.get("shared_entities") or []
    if not isinstance(shared_entities, list):
        return
    for entity in shared_entities:
        if not isinstance(entity, str) or not entity.strip():
            continue
        entity_node = find_entity_node(G, entity.strip())
        if entity_node is None:
            entity_node = entity.strip()
            G.add_node(
                entity_node,
                label="entity",
                title=f"<b>{entity_node}</b><br>Type: shared asset-lineage entity",
                docs="",
                node_type="entity",
                color="#aaaaaa",
            )
        for asset_node in (source_node, target_node):
            G.add_edge(
                asset_node,
                entity_node,
                title="Mentioned in asset lineage evidence",
                label="mentions",
                edge_type="asset_entity_mention",
            )


def find_entity_node(G: Any, entity_text: str) -> str | None:
    folded = entity_text.casefold()
    for node, data in G.nodes(data=True):
        if str(node).casefold() == folded and data.get("node_type") != "asset":
            return str(node)
    return None


def edge_title(edge: dict[str, Any]) -> str:
    parts = [f"<b>{edge.get('relationship_type', 'related_to')}</b>"]
    score_labels = [
        ("Composite", edge.get("composite_relationship_score")),
        ("Evidence confidence", edge.get("evidence_confidence_score")),
        ("Semantic similarity", edge.get("semantic_similarity_score")),
        ("Co-occurrence count", edge.get("cooccurrence_count")),
        ("Co-occurrence score", edge.get("cooccurrence_score")),
        ("Relationship weight", edge.get("relationship_type_weight")),
        ("Context match", edge.get("context_match_score")),
    ]
    for label, value in score_labels:
        if value is not None:
            parts.append(f"{label}: {value}")
    if edge.get("evidence_text"):
        parts.append(f"Evidence: {edge['evidence_text']}")
    return "<br>".join(parts)


def visualize_graph(G: Any, output_path: str):
    try:
        from pyvis.network import Network
    except ImportError:
        logger.warning("pyvis is not installed; skipping HTML graph output.")
        return None

    net = Network(
        height="850px",
        width="100%",
        directed=True,
        notebook=False,
        bgcolor="#1a1a2e",
        font_color="white",
    )
    net.barnes_hut(gravity=-8000, central_gravity=0.3, spring_length=200)

    for node, data in G.nodes(data=True):
        title = data.get("title")
        if not title:
            title = f"<b>{node}</b><br>Type: {data.get('label','?')}<br>Docs: {data.get('docs','')}"
        net.add_node(
            node,
            label=str(data.get("title") or node),
            title=title,
            color=data.get("color", "#aaaaaa"),
            size=20 + 5 * G.degree(node),
            font={"size": 14, "color": "white"},
        )

    for src, dst, data in G.edges(data=True):
        net.add_edge(
            src, dst,
            title=data.get("title", ""),
            label=data.get("label", ""),
            arrows="to",
            color={"color": "#888888", "highlight": "#ffffff"},
        )

    net.set_options("""
    {
      "edges": { "font": { "size": 10, "color": "#cccccc" }, "smooth": { "type": "curvedCW", "roundness": 0.2 } },
      "interaction": { "hover": true, "navigationButtons": true, "keyboard": true },
      "physics": { "enabled": true, "stabilization": { "iterations": 200 } }
    }
    """)

    net.save_graph(output_path)
    logger.info("Graph saved to %s", output_path)
    return output_path


def export_graph_json(G: Any, output_path: str):
    data = {
        "nodes": [
            {"id": n, **json_safe_dict(d)}
            for n, d in G.nodes(data=True)
        ],
        "edges": [
            {"source": u, "target": v, "relation": d.get("label", ""), **json_safe_dict(d)}
            for u, v, d in G.edges(data=True)
        ],
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    logger.info("Graph JSON saved to %s", output_path)


def json_safe_dict(value: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def export_graph_neo4j(
    G: Any,
    uri: str,
    user: str,
    password: str,
    database: str = "neo4j",
    clear: bool = False,
) -> None:
    """Persist the generated graph to Neo4j.

    Nodes are stored with label `Entity`. Relationships use a stable
    `RELATED_TO` type and keep the extracted relation text as a property.
    """
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:
        raise RuntimeError("neo4j is required for --export-neo4j. Install it with: pip install neo4j") from exc

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        with driver.session(database=database) as session:
            session.run(
                """
                CREATE CONSTRAINT entity_name_unique IF NOT EXISTS
                FOR (e:Entity) REQUIRE e.name IS UNIQUE
                """
            )
            if clear:
                logger.info("Clearing existing Neo4j Entity graph before export.")
                session.run("MATCH (e:Entity) DETACH DELETE e")

            node_rows = [
                {
                    "name": node,
                    "type": data.get("label", "unknown"),
                    "docs": data.get("docs", ""),
                    "title": data.get("title", node),
                    "node_type": data.get("node_type", "entity"),
                    "asset_type": data.get("asset_type"),
                    "asset_id": data.get("asset_id"),
                    "color": data.get("color", "#aaaaaa"),
                }
                for node, data in G.nodes(data=True)
            ]
            if node_rows:
                session.run(
                    """
                    UNWIND $rows AS row
                    MERGE (e:Entity {name: row.name})
                    SET e.type = row.type,
                        e.docs = row.docs,
                        e.title = row.title,
                        e.node_type = row.node_type,
                        e.asset_type = row.asset_type,
                        e.asset_id = row.asset_id,
                        e.color = row.color,
                        e.updated_at = datetime()
                    """,
                    rows=node_rows,
                )

            edge_rows = [
                {
                    "source": src,
                    "target": dst,
                    "relation": data.get("label", "") or data.get("title", ""),
                    "edge_type": data.get("edge_type", "extracted_relation"),
                    "relationship_type": data.get("relationship_type", data.get("label", "")),
                    "composite_relationship_score": data.get("composite_relationship_score"),
                    "evidence_confidence_score": data.get("evidence_confidence_score"),
                    "semantic_similarity_score": data.get("semantic_similarity_score"),
                    "cooccurrence_count": data.get("cooccurrence_count"),
                    "cooccurrence_score": data.get("cooccurrence_score"),
                    "relationship_type_weight": data.get("relationship_type_weight"),
                    "context_match_score": data.get("context_match_score"),
                    "evidence_text": data.get("evidence_text"),
                    "evidence_source": data.get("evidence_source"),
                    "extraction_method": data.get("extraction_method"),
                    "extraction_model": data.get("extraction_model"),
                    "extraction_version": data.get("extraction_version"),
                    "properties_json": json.dumps(data.get("properties") or {}, ensure_ascii=False, default=str),
                }
                for src, dst, data in G.edges(data=True)
            ]
            if edge_rows:
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (source:Entity {name: row.source})
                    MATCH (target:Entity {name: row.target})
                    MERGE (source)-[r:RELATED_TO {relation: row.relation}]->(target)
                    SET r.edge_type = row.edge_type,
                        r.relationship_type = row.relationship_type,
                        r.composite_relationship_score = row.composite_relationship_score,
                        r.evidence_confidence_score = row.evidence_confidence_score,
                        r.semantic_similarity_score = row.semantic_similarity_score,
                        r.cooccurrence_count = row.cooccurrence_count,
                        r.cooccurrence_score = row.cooccurrence_score,
                        r.relationship_type_weight = row.relationship_type_weight,
                        r.context_match_score = row.context_match_score,
                        r.evidence_text = row.evidence_text,
                        r.evidence_source = row.evidence_source,
                        r.extraction_method = row.extraction_method,
                        r.extraction_model = row.extraction_model,
                        r.extraction_version = row.extraction_version,
                        r.properties_json = row.properties_json,
                        r.updated_at = datetime()
                    """,
                    rows=edge_rows,
                )
    finally:
        driver.close()

    logger.info(
        "Graph exported to Neo4j at %s (%d nodes, %d edges)",
        uri,
        G.number_of_nodes(),
        G.number_of_edges(),
    )


# ── Input discovery ──────────────────────────────────────────────────────────


def _is_supported_file(path: Path | str) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def collect_local_files(paths: list[str], recursive: bool = False) -> list[tuple[str, str]]:
    selected: list[tuple[str, str]] = []
    for raw_path in paths:
        path = Path(raw_path).expanduser()
        if path.is_file():
            if _is_supported_file(path):
                selected.append((path.name, str(path)))
            else:
                logger.warning("Skipping unsupported file: %s", path)
        elif path.is_dir():
            iterator = path.rglob("*") if recursive else path.iterdir()
            for child in sorted(iterator):
                if child.is_file() and _is_supported_file(child):
                    selected.append((str(child.relative_to(path)), str(child)))
        else:
            logger.warning("Skipping missing path: %s", path)
    return selected


def get_minio_client(args: argparse.Namespace):
    from minio import Minio

    return Minio(
        args.minio_endpoint,
        access_key=args.minio_access_key,
        secret_key=args.minio_secret_key,
        secure=args.minio_secure,
    )


def list_minio_files(args: argparse.Namespace, client: Any) -> list[str]:
    if args.minio_key:
        return [key for key in args.minio_key if _is_supported_file(key)]

    objects = client.list_objects(args.bucket, prefix=args.prefix or "", recursive=True)
    keys: list[str] = []
    for obj in objects:
        key = obj.object_name
        if not key or key.endswith("/") or not _is_supported_file(key):
            continue
        keys.append(key)
        if args.limit and len(keys) >= args.limit:
            break
    return keys


def minio_download_path(download_dir: Path, object_key: str) -> Path:
    safe_parts = [part for part in Path(object_key).parts if part not in ("", ".", "..")]
    if not safe_parts:
        raise ValueError(f"Invalid MinIO object key: {object_key!r}")
    return download_dir.joinpath(*safe_parts)


def download_minio_files(args: argparse.Namespace, download_dir: Path) -> list[tuple[str, str]]:
    client = get_minio_client(args)
    keys = list_minio_files(args, client)
    if not keys:
        return []

    saved_paths: list[tuple[str, str]] = []
    for key in keys:
        destination = minio_download_path(download_dir, key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Downloading MinIO object: %s/%s", args.bucket, key)
        client.fget_object(args.bucket, key, str(destination))
        saved_paths.append((key, str(destination)))
    return saved_paths


# ── Asset lineage input ──────────────────────────────────────────────────────

def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]

    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def load_asset_lineage_edges(
    database_url: str,
    min_composite_score: float | None = None,
    run_id: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Load asset_lineage rows that should become graph edges."""
    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:
        raise RuntimeError("sqlalchemy is required to load asset_lineage edges.") from exc

    clauses = []
    params: dict[str, Any] = {}
    if min_composite_score is not None:
        clauses.append("composite_relationship_score >= :min_composite_score")
        params["min_composite_score"] = min_composite_score
    if run_id:
        clauses.append("properties ->> 'run_id' = :run_id")
        params["run_id"] = run_id

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit_sql = "LIMIT :limit" if limit is not None else ""
    if limit is not None:
        params["limit"] = limit

    query = text(
        f"""
        SELECT
            source_asset_type,
            source_asset_id,
            target_asset_type,
            target_asset_id,
            relationship_type,
            composite_relationship_score,
            evidence_confidence_score,
            semantic_similarity_score,
            cooccurrence_count,
            cooccurrence_score,
            relationship_type_weight,
            context_match_score,
            evidence_text,
            evidence_source,
            extraction_method,
            extraction_model,
            extraction_version,
            properties
        FROM asset_lineage
        {where_sql}
        ORDER BY composite_relationship_score DESC NULLS LAST, created_at DESC
        {limit_sql}
        """
    )

    engine = create_engine(database_url, pool_pre_ping=True)
    with engine.connect() as connection:
        rows = [dict(row._mapping) for row in connection.execute(query, params)]

    for row in rows:
        properties = row.get("properties") or {}
        row["properties"] = properties
        row["source_title"] = lineage_asset_title(
            row["source_asset_type"],
            row["source_asset_id"],
            properties,
        )
        row["target_title"] = lineage_asset_title(
            row["target_asset_type"],
            row["target_asset_id"],
            properties,
        )
    return rows


def lineage_asset_title(asset_type: str, asset_id: str, properties: dict[str, Any]) -> str:
    if asset_type == "document":
        return str(properties.get("document_title") or properties.get("document_minio_key") or asset_id)
    if asset_type == "meeting":
        return str(properties.get("meeting_title") or properties.get("meeting_minio_key") or asset_id)
    return str(properties.get("title") or asset_id)


# ── Main pipeline ────────────────────────────────────────────────────────────

def run(
    input_files: list[tuple[str, str]],
    output_dir: str,
    relation_mode: str = "cooccurrence",
    asset_lineage_edges: list[dict[str, Any]] | None = None,
    export_neo4j: bool = False,
    neo4j_uri: str = "bolt://localhost:7687",
    neo4j_user: str = "neo4j",
    neo4j_password: str | None = None,
    neo4j_database: str = "neo4j",
    neo4j_clear: bool = False,
):
    """
    Main entry point.

    Args:
        input_files: List of (display_name, local_path) pairs.
        output_dir: Where to save outputs.
        relation_mode: auto, rebel, or cooccurrence.
        asset_lineage_edges: Optional Postgres asset_lineage rows to add as graph edges.
        export_neo4j: Persist the graph to Neo4j in addition to HTML/JSON.

    Returns:
        nx.MultiDiGraph
    """
    if not input_files and not asset_lineage_edges:
        print("No input files found.")
        return None

    os.makedirs(output_dir, exist_ok=True)

    all_entities: list[dict] = []
    all_triples: list[tuple[str, str, str]] = []
    entity_to_doc: dict[str, list[str]] = {}
    doc_summaries = []

    for fname, path in input_files:
        print(f"\n{'─'*60}")
        print(f"Processing: {fname}")
        print("─" * 60)

        # 1. Extract text
        try:
            text = extract_text(path)
        except Exception as e:
            print(f"  ERROR extracting text: {e}")
            continue

        if not text.strip():
            print("  No text extracted — skipping.")
            continue

        lang = detect_language(text)
        print(f"  Language: {lang} | Characters: {len(text):,}")

        # 2. Extract entities
        print("  Extracting entities...")
        entities = extract_entities(text)
        print(f"  Found {len(entities)} entities.")

        for e in entities:
            entity_to_doc.setdefault(e["text"], []).append(fname)
        all_entities.extend(entities)

        # 3. Extract relations
        print("  Extracting relations...")
        if relation_mode == "cooccurrence":
            triples = extract_relations_cooccurrence(text, entities)
        elif relation_mode == "rebel":
            triples = extract_relations_rebel(text)
        else:
            triples = extract_relations(text, entities, lang)
        print(f"  Found {len(triples)} relations.")
        all_triples.extend(triples)

        doc_summaries.append({
            "file": fname,
            "lang": lang,
            "chars": len(text),
            "entities": len(entities),
            "relations": len(triples),
        })

    # Deduplicate entities across documents
    seen_ents = set()
    unique_entities = []
    for e in all_entities:
        key = (e["text"].lower(), e["label"])
        if key not in seen_ents:
            seen_ents.add(key)
            unique_entities.append(e)

    print(f"\n{'═'*60}")
    print(f"Total unique entities : {len(unique_entities)}")
    print(f"Total relations       : {len(all_triples)}")
    print(f"Asset lineage edges   : {len(asset_lineage_edges or [])}")
    print("═" * 60)

    # 4. Build graph
    print("\nBuilding knowledge graph...")
    G = build_graph(unique_entities, all_triples, entity_to_doc, asset_lineage_edges)
    print(f"Graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

    # 5. Visualize
    html_path = os.path.join(output_dir, "knowledge_graph.html")
    json_path = os.path.join(output_dir, "knowledge_graph.json")
    visualize_graph(G, html_path)
    export_graph_json(G, json_path)
    if export_neo4j:
        if not neo4j_password:
            raise RuntimeError("Neo4j password is required. Set NEO4J_PASSWORD or pass --neo4j-password.")
        export_graph_neo4j(
            G,
            uri=neo4j_uri,
            user=neo4j_user,
            password=neo4j_password,
            database=neo4j_database,
            clear=neo4j_clear,
        )

    # Print summary table
    print("\n── Document Summary ─────────────────────────────────────")
    print(f"{'File':<45} {'Lang':>5} {'Entities':>9} {'Relations':>10}")
    print("─" * 72)
    for s in doc_summaries:
        print(f"{s['file'][:44]:<45} {s['lang']:>5} {s['entities']:>9} {s['relations']:>10}")

    return G


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a knowledge graph from documents.")
    parser.add_argument(
        "paths",
        nargs="*",
        help="Local files or directories to process. Omit when using --from-minio.",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Recursively read local directory inputs.",
    )
    parser.add_argument(
        "--output-dir",
        default="output/knowledge_graph",
        help="Directory for knowledge_graph.json and knowledge_graph.html.",
    )
    parser.add_argument(
        "--relations",
        choices=("auto", "rebel", "cooccurrence"),
        default="rebel",
        help="Relation extraction mode. Use rebel for English, cooccurrence for Arabic, or auto to decide based on language detection.",
    )
    parser.add_argument(
        "--gliner-model",
        default=_GLINER_MODEL,
        help=(
            "GLiNER model path. Defaults to GLINER_MULTI_MODEL, GLINER_MODEL, "
            "or models/urchade/gliner_multi-v2.1."
        ),
    )
    parser.add_argument(
        "--allow-remote-models",
        action="store_true",
        help="Allow GLiNER to fetch from Hugging Face if the configured model is not local.",
    )
    parser.add_argument(
        "--rebel-model",
        default=_REBEL_MODEL,
        help="REBEL model path. Defaults to REBEL_MODEL or models/Babelscape/rebel-large.",
    )
    parser.add_argument(
        "--allow-remote-rebel",
        action="store_true",
        help="Allow REBEL to fetch from Hugging Face if the configured model is not local.",
    )
    parser.add_argument(
        "--from-minio",
        action="store_true",
        help="Read supported files from MinIO instead of local paths.",
    )
    parser.add_argument(
        "--bucket",
        default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"),
        help="MinIO bucket to process.",
    )
    parser.add_argument(
        "--prefix",
        "--folder",
        dest="prefix",
        default=None,
        help="Optional MinIO object-key prefix/folder to process.",
    )
    parser.add_argument(
        "--minio-key",
        action="append",
        default=[],
        help="Specific MinIO object key to process. Can be passed multiple times.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of MinIO objects to process.",
    )
    parser.add_argument(
        "--minio-endpoint",
        default=os.getenv("MINIO_ENDPOINT", "localhost:9000"),
        help="MinIO endpoint, usually host:port.",
    )
    parser.add_argument(
        "--minio-access-key",
        default=os.getenv("MINIO_ROOT_USER", "admin"),
    )
    parser.add_argument(
        "--minio-secret-key",
        default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"),
    )
    parser.add_argument(
        "--minio-secure",
        action="store_true",
        default=os.getenv("MINIO_SECURE", "false").lower() == "true",
        help="Use HTTPS for MinIO.",
    )
    parser.add_argument(
        "--include-asset-lineage",
        action="store_true",
        help="Load asset_lineage rows from Postgres and add document/meeting asset edges to the graph.",
    )
    parser.add_argument(
        "--database-url",
        default=default_database_url(),
        help="Postgres URL used when --include-asset-lineage is set.",
    )
    parser.add_argument(
        "--asset-lineage-min-composite-score",
        type=float,
        default=None,
        help="Only include asset_lineage rows at or above this composite_relationship_score.",
    )
    parser.add_argument(
        "--asset-lineage-run-id",
        default=None,
        help="Only include asset_lineage rows whose properties.run_id matches this value.",
    )
    parser.add_argument(
        "--asset-lineage-limit",
        type=int,
        default=None,
        help="Maximum number of asset_lineage rows to add.",
    )
    parser.add_argument(
        "--export-neo4j",
        action="store_true",
        help="Persist the generated graph to Neo4j in addition to HTML/JSON outputs.",
    )
    parser.add_argument(
        "--neo4j-uri",
        default=os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        help="Neo4j Bolt URI.",
    )
    parser.add_argument(
        "--neo4j-user",
        default=os.getenv("NEO4J_USER", "neo4j"),
        help="Neo4j username.",
    )
    parser.add_argument(
        "--neo4j-password",
        default=os.getenv("NEO4J_PASSWORD"),
        help="Neo4j password. Defaults to NEO4J_PASSWORD.",
    )
    parser.add_argument(
        "--neo4j-database",
        default=os.getenv("NEO4J_DATABASE", "neo4j"),
        help="Neo4j database name.",
    )
    parser.add_argument(
        "--neo4j-clear",
        action="store_true",
        help="Delete existing Entity nodes before exporting.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_gliner_model(
        args.gliner_model,
        local_files_only=not args.allow_remote_models,
    )
    configure_rebel_model(
        args.rebel_model,
        local_files_only=not args.allow_remote_rebel,
    )

    asset_lineage_edges = []
    if args.include_asset_lineage:
        asset_lineage_edges = load_asset_lineage_edges(
            args.database_url,
            min_composite_score=args.asset_lineage_min_composite_score,
            run_id=args.asset_lineage_run_id,
            limit=args.asset_lineage_limit,
        )
        logger.info("Loaded %d asset_lineage edges from Postgres.", len(asset_lineage_edges))

    if args.from_minio:
        with tempfile.TemporaryDirectory(prefix="knowledge-graph-minio-") as tmpdir:
            input_files = download_minio_files(args, Path(tmpdir))
            run(
                input_files,
                output_dir=args.output_dir,
                relation_mode=args.relations,
                asset_lineage_edges=asset_lineage_edges,
                export_neo4j=args.export_neo4j,
                neo4j_uri=args.neo4j_uri,
                neo4j_user=args.neo4j_user,
                neo4j_password=args.neo4j_password,
                neo4j_database=args.neo4j_database,
                neo4j_clear=args.neo4j_clear,
            )
    else:
        input_files = collect_local_files(args.paths, recursive=args.recursive)
        run(
            input_files,
            output_dir=args.output_dir,
            relation_mode=args.relations,
            asset_lineage_edges=asset_lineage_edges,
            export_neo4j=args.export_neo4j,
            neo4j_uri=args.neo4j_uri,
            neo4j_user=args.neo4j_user,
            neo4j_password=args.neo4j_password,
            neo4j_database=args.neo4j_database,
            neo4j_clear=args.neo4j_clear,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
