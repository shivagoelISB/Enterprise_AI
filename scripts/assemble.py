"""
Stage 2 Assembler
Reads docs_data/*.json and renders Jinja2 templates into assembled_docs/platform_docs.md.

Usage:
    python scripts/assemble.py
    make assemble
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DATA = REPO_ROOT / "docs_data"
TEMPLATES_DIR = REPO_ROOT / "templates"
OUTPUT_DIR = REPO_ROOT / "assembled_docs"
OUTPUT_FILE = OUTPUT_DIR / "platform_docs.md"

PLACEHOLDER = "> ⚠️ Not captured in this run.\n"

# Static architectural grouping of PostgreSQL tables by module.
# Tables not listed here fall into an "Uncategorized" section automatically.
TABLE_MODULE_GROUPS = {
    "Shared — Identity & Access": [
        "users",
        "groups",
        "user_group_memberships",
    ],
    "AI E-Library": [
        "collections",
        "collection_access",
        "documents",
        "document_access",
        "document_events",
        "document_pipeline_runs",
        "document_retention",
        "retention_policies",
    ],
    "AI Search Intelligence": [],
    "Knowledge Graphs": [
        "asset_lineage",
    ],
    "Meeting Intelligence": [
        "meetings",
        "meeting_participants",
        "transcripts",
        "transcript_segments",
        "meeting_summaries",
        "action_items",
        "synthetic_speaker_profiles",
    ],
    "Chunking Evaluation": [
        "chunking_eval_document_results",
        "chunking_eval_document_summary",
        "chunking_eval_metric_comparison",
        "chunking_eval_run_summary",
        "chunking_eval_runs",
        "chunking_eval_strategy_results",
        "chunking_eval_strategy_summary",
    ],
    "E-Library Evaluation": [
        "classification_eval_language_summary",
        "classification_eval_results",
        "classification_eval_run_summary",
        "classification_eval_runs",
        "sample_docs_for_evaluation",
    ],
    "Meeting Intelligence Evaluation": [
        "sample_meetings_for_evaluation",
        "meeting_eval_breakdown_summary",
        "meeting_eval_result_metric_values",
        "meeting_eval_results",
        "meeting_eval_run_summary",
        "meeting_eval_runs",
        "synthetic_speaker_identity_eval",
    ],
    "ESG Metrics": [
        "llm_call_events",
        "llm_usage_doc_summary",
        "llm_usage_grafana_metrics",
        "llm_usage_run_summary",
        "meeting_llm_usage_daily",
        "meeting_llm_usage_summary",
    ],
    "Promptfoo Metrics": [
        "promptfoo_eval_results",
        "promptfoo_eval_run_summary",
        "promptfoo_eval_runs",
    ],
}


def _load(filename: str) -> dict | None:
    path = DOCS_DATA / filename
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _render(template_name: str, context: dict) -> str:
    try:
        from jinja2 import Environment, FileSystemLoader, StrictUndefined

        env = Environment(
            loader=FileSystemLoader(str(TEMPLATES_DIR)),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        tmpl = env.get_template(template_name)
        return tmpl.render(**context)
    except Exception as exc:
        return f"> ⚠️ Template render error ({template_name}): {exc}\n"


def assemble() -> dict[str, str]:
    """Return a report dict: collector_name → 'ok' | 'missing'."""
    OUTPUT_DIR.mkdir(exist_ok=True)
    run_ts = datetime.now(timezone.utc).isoformat()
    environment = os.environ.get("ENV", "dev")
    report: dict[str, str] = {}

    sections: list[str] = []

    # ------------------------------------------------------------------ #
    # Header                                                               #
    # ------------------------------------------------------------------ #
    sections.append(
        f"# Enterprise AI Platform — Living Documentation\n\n"
        f"**Generated:** {run_ts}  \n"
        f"**Environment:** {environment}\n\n---\n"
    )

    # ------------------------------------------------------------------ #
    # Services                                                             #
    # ------------------------------------------------------------------ #
    services_data = _load("services.json")
    if services_data and services_data.get("status") == "ok":
        report["services"] = "ok"
        sections.append(
            _render(
                "services.md.j2",
                {
                    "services": services_data["services"],
                    "environment": services_data.get("environment", environment),
                    "captured_at": services_data.get("captured_at", run_ts),
                },
            )
        )
    else:
        report["services"] = "missing"
        sections.append("## Container Services\n\n" + PLACEHOLDER)

    sections.append("\n---\n")

    # ------------------------------------------------------------------ #
    # Platform Health Snapshot                                            #
    # ------------------------------------------------------------------ #
    health_data = _load("health.json")
    if health_data and health_data.get("status") == "ok":
        report["health"] = "ok"
        sections.append(
            _render(
                "health.md.j2",
                {
                    "environment": health_data.get("environment", environment),
                    "captured_at": health_data.get("captured_at", run_ts),
                    "postgresql": health_data.get("postgresql", {"status": "unavailable"}),
                    "milvus": health_data.get("milvus", {"status": "unavailable"}),
                    "elasticsearch": health_data.get("elasticsearch", {"status": "unavailable"}),
                },
            )
        )
    else:
        report["health"] = "missing"
        sections.append(
            "## Platform Health Snapshot\n\n"
            "> ⚠️ Not captured in this run. Run `make collect-health` to add this section.\n"
        )

    sections.append("\n---\n")

    # ------------------------------------------------------------------ #
    # Database Schema (Postgres + Milvus + Elasticsearch)                #
    # ------------------------------------------------------------------ #
    sections.append("## Database Schema\n")
    schema_data = _load("schema.json")

    any_schema_ok = False

    if schema_data:
        # --- PostgreSQL ---
        pg = schema_data.get("postgres", {})
        if pg.get("status") == "ok":
            any_schema_ok = True
            tables = pg.get("tables", [])
            table_map = {t["name"]: t for t in tables}

            sections.append("### PostgreSQL — Public Schema\n")

            # Render grouped tables
            assigned = set()
            for group_name, table_names in TABLE_MODULE_GROUPS.items():
                group_tables = [table_map[n] for n in table_names if n in table_map]
                if not group_tables and not table_names:
                    continue  # skip empty placeholder groups (Search Intelligence, Meeting)
                if not group_tables:
                    continue
                assigned.update(n for n in table_names if n in table_map)
                sections.append(
                    _render(
                        "schema_module.md.j2",
                        {"module_name": group_name, "tables": group_tables},
                    )
                )

            # Uncategorized fallback
            uncategorized = [t for t in tables if t["name"] not in assigned]
            if uncategorized:
                sections.append(
                    "#### Uncategorized\n\n"
                    "> ⚠️ The following tables are not yet assigned to a module group.\n"
                    "> Update `TABLE_MODULE_GROUPS` in `assemble.py` to classify them.\n\n"
                )
                sections.append(
                    _render(
                        "schema_module.md.j2",
                        {"module_name": "Uncategorized", "tables": uncategorized},
                    )
                )
        else:
            sections.append("### PostgreSQL\n\n" + PLACEHOLDER)

        # --- Milvus ---
        # pymilvus DataType enum values → readable names
        _MILVUS_DTYPE = {
            1: "BOOL", 2: "INT8", 3: "INT16", 4: "INT32", 5: "INT64",
            10: "FLOAT", 11: "DOUBLE", 20: "STRING", 21: "VARCHAR",
            100: "BINARY_VECTOR", 101: "FLOAT_VECTOR", 102: "FLOAT16_VECTOR",
            103: "BFLOAT16_VECTOR", 104: "SPARSE_FLOAT_VECTOR",
        }
        mv = schema_data.get("milvus", {})
        if mv.get("status") == "ok":
            any_schema_ok = True
            collections = mv.get("collections", [])
            sections.append("\n### Milvus Collections\n")
            sections.append(
                "> `chunk_id` in each Milvus vector record is a foreign reference to\n"
                "> `document_chunks.chunk_id` in PostgreSQL. `doc_id` cross-references\n"
                "> `documents.doc_id`. Similarity search results are always resolved back\n"
                "> through PostgreSQL to retrieve full document metadata.\n"
            )
            if collections:
                for col in collections:
                    col_block = [f"\n#### `{col['name']}`\n"]
                    if col.get("vector_dim"):
                        col_block.append(f"**Vector dimension:** {col['vector_dim']}\n")
                    if col.get("fields"):
                        rows = ["| Field | Type | Primary | Dim |", "|-------|------|---------|-----|"]
                        for f in col["fields"]:
                            dtype_raw = f["dtype"]
                            # resolve integer enum — stored as int or numeric string
                            try:
                                dtype = _MILVUS_DTYPE.get(int(dtype_raw), str(dtype_raw))
                            except (ValueError, TypeError):
                                dtype = str(dtype_raw)
                            rows.append(
                                f"| {f['name']} | {dtype} "
                                f"| {'Yes' if f.get('is_primary') else 'No'} "
                                f"| {f.get('dim', '—')} |"
                            )
                        col_block.append("\n".join(rows))
                    sections.append("\n".join(col_block))
            else:
                sections.append("_No collections found._\n")
        else:
            sections.append("\n### Milvus Collections\n\n" + PLACEHOLDER)

        # --- Elasticsearch ---
        es = schema_data.get("elasticsearch", {})
        if es.get("status") == "ok":
            any_schema_ok = True
            indexes = es.get("indexes", [])
            sections.append("\n### Elasticsearch Indexes\n")
            sections.append(
                "> Each Elasticsearch document corresponds to one chunk. `chunk_id` and\n"
                "> `doc_id` are stored as `keyword` fields (not analyzed) specifically to\n"
                "> enable exact-match joins back to PostgreSQL without tokenization side effects.\n"
            )
            if indexes:
                for idx in indexes:
                    idx_block = [
                        f"\n#### `{idx['name']}` — {idx['doc_count']} docs, {idx['store_size']}\n"
                    ]
                    if idx.get("fields"):
                        rows = ["| Field | Type |", "|-------|------|"]
                        for f in idx["fields"]:
                            rows.append(f"| {f['name']} | {f['type']} |")
                        idx_block.append("\n".join(rows))
                    sections.append("\n".join(idx_block))
            else:
                sections.append("_No indexes found._\n")
        else:
            sections.append("\n### Elasticsearch Indexes\n\n" + PLACEHOLDER)

    if any_schema_ok:
        report["schema"] = "ok"
    else:
        report["schema"] = "missing"
        if not schema_data:
            sections.append(PLACEHOLDER)

    sections.append("\n---\n")

    # ------------------------------------------------------------------ #
    # API Endpoints                                                        #
    # ------------------------------------------------------------------ #
    api_data = _load("api_endpoints.json")
    if api_data and api_data.get("status") == "ok":
        report["api_endpoints"] = "ok"
        sections.append(
            _render(
                "api_endpoints.md.j2",
                {
                    "endpoints": api_data["endpoints"],
                    "environment": api_data.get("environment", environment),
                    "captured_at": api_data.get("captured_at", run_ts),
                },
            )
        )
    else:
        report["api_endpoints"] = "missing"
        sections.append("## API Endpoints\n\n" + PLACEHOLDER)

    sections.append("\n---\n")

    # ------------------------------------------------------------------ #
    # Models                                                               #
    # ------------------------------------------------------------------ #
    sections.append("## AI Models\n")
    models_data = _load("models.json")
    if models_data and models_data.get("status") == "ok":
        report["models"] = "ok"
        models = models_data.get("models", [])
        if models:
            rows = "\n".join(
                f"| {m['name']} | {m['family']} | {m['parameter_count'] or '—'} "
                f"| {m['size_gb']} GB | {m.get('quantization', '—')} |"
                for m in models
            )
            sections.append(
                "| Model | Family | Parameters | Size | Quantization |\n"
                "|-------|--------|------------|------|---------------|\n"
                + rows + "\n"
            )
        else:
            sections.append("_No models currently loaded in Ollama._\n")
        sections.append(
            f"\n> Captured from: **{models_data.get('environment', environment)}** "
            f"environment | {models_data.get('captured_at', run_ts)}\n"
        )
    else:
        report["models"] = "missing"
        sections.append(PLACEHOLDER)

    sections.append("\n---\n")

    # ------------------------------------------------------------------ #
    # Workflow — Document Ingestion                                        #
    # ------------------------------------------------------------------ #
    sections.append("## Workflow Results\n")
    workflow_data = _load("workflow_ingestion.json")
    if workflow_data and workflow_data.get("status") in ("passed", "partial"):
        report["workflow_ingestion"] = "ok"
        sections.append(
            _render(
                "workflow_result.md.j2",
                {
                    "module": workflow_data.get("module", "document_ingestion"),
                    "status": workflow_data.get("status", "unknown"),
                    "captured_at": workflow_data.get("captured_at", run_ts),
                    "environment": workflow_data.get("environment", environment),
                    "input": workflow_data.get("input", {"file": "—", "size_bytes": 0}),
                    "steps": workflow_data.get("steps", []),
                    "models_used": workflow_data.get("models_used", {"embedding": "", "llm": ""}),
                    "sample_output": workflow_data.get("sample_output", ""),
                    "errors": workflow_data.get("errors", []),
                },
            )
        )
    else:
        report["workflow_ingestion"] = "missing"
        sections.append("### Document Ingestion Workflow\n\n" + PLACEHOLDER)

    # ------------------------------------------------------------------ #
    # Write output                                                         #
    # ------------------------------------------------------------------ #
    OUTPUT_FILE.write_text("\n".join(sections))
    return report


def main():
    try:
        from jinja2 import Environment  # noqa: F401
    except ImportError:
        print("ERROR: jinja2 not installed — pip install jinja2", file=sys.stderr)
        sys.exit(1)

    report = assemble()

    ok = [k for k, v in report.items() if v == "ok"]
    missing = [k for k, v in report.items() if v == "missing"]

    print(f"assemble: {len(ok)} collectors present, {len(missing)} missing → {OUTPUT_FILE}")
    if ok:
        print(f"  ✓  {', '.join(ok)}")
    if missing:
        print(f"  ✗  {', '.join(missing)} (placeholder inserted)")


if __name__ == "__main__":
    main()
