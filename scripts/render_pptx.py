"""
Stage 3 — PPTX Generator
Reads docs_data/*.json and generates a professional PowerPoint presentation
using pptxgenjs (Node.js) invoked via a generated JS script.

Color palette — "Midnight Executive":
  Primary (navy):         1E2761
  Secondary (ice blue):   CADCFC
  Accent (white):         FFFFFF
  Light background:       F4F6FB

Usage:
    python scripts/render_pptx.py
    make pptx
"""

import json
import os
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DATA  = REPO_ROOT / "docs_data"
OUTPUT_DIR = REPO_ROOT / "output"
OUTPUT_DIR.mkdir(exist_ok=True)
OUTPUT_PPTX = OUTPUT_DIR / "platform_overview.pptx"
JS_TMP      = OUTPUT_DIR / "_render.js"

# ── colours ──────────────────────────────────────────────────────────────────
NAVY    = "1E2761"
ICE     = "CADCFC"
WHITE   = "FFFFFF"
LIGHT   = "F4F6FB"
DARK    = "1A1A2E"

# ── deployment spec (from prompt / hardware context) ─────────────────────────
DEPLOY_SPEC = {
    "vCPU": "12",
    "RAM": "42 GB",
    "Storage": "220 GB",
    "GPU": "NVIDIA A100 MIG 7g.40gb × 1",
    "GPU Memory": "40 GB",
    "Max Pods": "20",
}


def _load(filename: str) -> dict | None:
    p = DOCS_DATA / filename
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def _js_str(s) -> str:
    """Escape a Python string for safe embedding in a JS string literal."""
    if s is None:
        return '""'
    return json.dumps(str(s))


# ─────────────────────────────────────────────────────────────────────────────
# JS builder helpers
# ─────────────────────────────────────────────────────────────────────────────

def _slide_title_only(lines: list[str], slide_var: str, title: str) -> None:
    lines.append(f"""
  {slide_var}.addText({_js_str(title)}, {{
    x: 0.5, y: 0.3, w: 9.0, h: 0.7,
    fontSize: 28, bold: true, color: "{NAVY}",
    fontFace: "Calibri",
  }});
""")


def _dark_slide_bg(lines: list[str], slide_var: str) -> None:
    lines.append(f"""
  {slide_var}.background = {{ color: "{NAVY}" }};
""")


def _stat_box(lines: list[str], slide_var: str,
               x: float, y: float, w: float, h: float,
               label: str, value: str, bg: str = ICE) -> None:
    lines.append(f"""
  {slide_var}.addShape(pptx.ShapeType.rect, {{
    x: {x}, y: {y}, w: {w}, h: {h},
    fill: {{ color: "{bg}" }}, line: {{ color: "{NAVY}", width: 1 }},
  }});
  {slide_var}.addText({_js_str(value)}, {{
    x: {x}, y: {y + 0.05}, w: {w}, h: {h * 0.55},
    fontSize: 26, bold: true, color: "{NAVY}", align: "center",
    fontFace: "Calibri",
  }});
  {slide_var}.addText({_js_str(label)}, {{
    x: {x}, y: {y + h * 0.55}, w: {w}, h: {h * 0.4},
    fontSize: 11, color: "{DARK}", align: "center",
    fontFace: "Calibri",
  }});
""")


def _table(lines: list[str], slide_var: str,
           rows: list[list[str]],
           x: float, y: float, w: float, col_w: list[float],
           header_bg: str = NAVY, header_color: str = WHITE,
           row_bg1: str = LIGHT, row_bg2: str = WHITE) -> None:
    """Emit a pptxgenjs addTable call."""
    js_rows: list[str] = []
    for i, row in enumerate(rows):
        is_header = i == 0
        bg = header_bg if is_header else (row_bg1 if i % 2 == 1 else row_bg2)
        color = header_color if is_header else DARK
        bold = "true" if is_header else "false"
        cells = []
        for cell in row:
            cells.append(
                f'{{ text: {_js_str(cell)}, options: {{ bold: {bold}, color: "{color}", '
                f'fill: {{ color: "{bg}" }}, fontSize: 10, fontFace: "Calibri" }} }}'
            )
        js_rows.append(f"    [{', '.join(cells)}]")
    col_w_js = "[" + ", ".join(str(c) for c in col_w) + "]"
    rows_joined = (",\n").join(js_rows)
    lines.append(f"""
  {slide_var}.addTable(
    [
{rows_joined}
    ],
    {{ x: {x}, y: {y}, w: {w}, colW: {col_w_js}, rowH: 0.28,
       border: {{ color: "{ICE}", pt: 0.5 }} }}
  );
""")


# ─────────────────────────────────────────────────────────────────────────────
# Slide builders
# ─────────────────────────────────────────────────────────────────────────────

def _slide_1_title(lines: list[str], captured_at: str) -> None:
    lines.append("""
  // ── Slide 1: Title ───────────────────────────────────────────────
  let s1 = pptx.addSlide();
""")
    _dark_slide_bg(lines, "s1")
    lines.append(f"""
  s1.addShape(pptx.ShapeType.rect, {{
    x: 0, y: 2.8, w: 10, h: 0.06, fill: {{ color: "{ICE}" }},
  }});
  s1.addText("Enterprise AI Platform", {{
    x: 0.5, y: 1.2, w: 9.0, h: 1.0,
    fontSize: 42, bold: true, color: "{WHITE}", fontFace: "Calibri",
    align: "center",
  }});
  s1.addText("Architecture & Capabilities Overview", {{
    x: 0.5, y: 2.3, w: 9.0, h: 0.5,
    fontSize: 20, color: "{ICE}", fontFace: "Calibri", align: "center",
  }});
  s1.addText({_js_str(captured_at[:10])}, {{
    x: 0.5, y: 6.8, w: 9.0, h: 0.4,
    fontSize: 13, color: "{ICE}", fontFace: "Calibri", align: "center",
  }});
""")


def _slide_2_overview(lines: list[str]) -> None:
    lines.append("""
  // ── Slide 2: Platform Overview ────────────────────────────────────
  let s2 = pptx.addSlide();
""")
    lines.append(f'  s2.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s2", "Platform Overview")
    modules = [
        ("AI Search Intelligence",
         "Semantic + keyword hybrid search over enterprise documents using Milvus and Elasticsearch."),
        ("AI E-Library",
         "Multimodal document management with PDF/DOCX/XLSX ingestion, OCR, and RBAC-controlled access."),
        ("Meeting Intelligence",
         "Audio transcription, multilingual processing (Arabic + English), and action item extraction."),
    ]
    for i, (title, desc) in enumerate(modules):
        y = 1.2 + i * 1.6
        lines.append(f"""
  s2.addShape(pptx.ShapeType.rect, {{
    x: 0.5, y: {y}, w: 0.35, h: 1.2,
    fill: {{ color: "{NAVY}" }},
  }});
  s2.addText("{i + 1}", {{
    x: 0.5, y: {y + 0.3}, w: 0.35, h: 0.6,
    fontSize: 22, bold: true, color: "{WHITE}", align: "center", fontFace: "Calibri",
  }});
  s2.addText({_js_str(title)}, {{
    x: 1.0, y: {y + 0.05}, w: 8.5, h: 0.4,
    fontSize: 16, bold: true, color: "{NAVY}", fontFace: "Calibri",
  }});
  s2.addText({_js_str(desc)}, {{
    x: 1.0, y: {y + 0.5}, w: 8.5, h: 0.65,
    fontSize: 12, color: "{DARK}", fontFace: "Calibri",
  }});
""")


def _slide_3_services(lines: list[str], services_data: dict | None) -> None:
    lines.append("""
  // ── Slide 3: Infrastructure & Services ───────────────────────────
  let s3 = pptx.addSlide();
""")
    lines.append(f'  s3.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s3", "Infrastructure & Services")

    groups = {
        "Core":          ["api", "worker", "frontend"],
        "Data Layer":    ["postgres", "redis", "milvus", "elasticsearch", "minio", "etcd"],
        "AI Layer":      ["ollama"],
        "Observability": ["prometheus", "grafana", "otel-collector", "tempo",
                          "kibana", "filebeat", "pgadmin", "attu"],
    }

    if services_data and services_data.get("status") == "ok":
        svc_map = {s["name"]: s for s in services_data["services"]}
    else:
        svc_map = {}

    rows: list[list[str]] = [["Group", "Service", "Image / Build", "Ports"]]
    for group, names in groups.items():
        for name in names:
            svc = svc_map.get(name, {})
            image = svc.get("image", "—")
            if len(image) > 35:
                image = image[:33] + "…"
            ports = ", ".join(svc.get("ports", [])) or "—"
            rows.append([group if name == names[0] else "", name, image, ports])

    _table(lines, "s3", rows, x=0.5, y=1.1, w=9.0, col_w=[1.4, 1.5, 4.1, 2.0])


def _slide_4_schema(lines: list[str], schema_data: dict | None) -> None:
    lines.append("""
  // ── Slide 4: Database Schema ──────────────────────────────────────
  let s4 = pptx.addSlide();
""")
    lines.append(f'  s4.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s4", "Database Schema — Key Tables")

    priority = [
        "users", "groups", "documents", "collections",
        "document_chunks", "document_pipeline_runs", "document_events", "user_effective_doc_ids",
    ]

    # schema_data now has postgres/milvus/elasticsearch sub-keys
    pg_data = (schema_data or {}).get("postgres", schema_data or {})
    if pg_data.get("status") == "ok":
        tbl_map = {t["name"]: t for t in pg_data.get("tables", [])}
        selected = [tbl_map[n] for n in priority if n in tbl_map]
        if not selected:
            selected = list(tbl_map.values())[:8]
    else:
        selected = []
        tbl_map = {}

    cols_per_row = 2
    box_w, box_h = 4.3, 2.4
    gap_x, gap_y = 0.3, 0.25
    start_x, start_y = 0.35, 1.1

    for idx, tbl in enumerate(selected[:8]):
        col = idx % cols_per_row
        row = idx // cols_per_row
        x = start_x + col * (box_w + gap_x)
        y = start_y + row * (box_h + gap_y)

        lines.append(f"""
  s4.addShape(pptx.ShapeType.rect, {{
    x: {x}, y: {y}, w: {box_w}, h: 0.32,
    fill: {{ color: "{NAVY}" }},
  }});
  s4.addText({_js_str(tbl["name"])}, {{
    x: {x + 0.08}, y: {y + 0.04}, w: {box_w - 0.16}, h: 0.26,
    fontSize: 12, bold: true, color: "{WHITE}", fontFace: "Calibri",
  }});
  s4.addShape(pptx.ShapeType.rect, {{
    x: {x}, y: {y + 0.32}, w: {box_w}, h: {box_h - 0.32},
    fill: {{ color: "{WHITE}" }}, line: {{ color: "{ICE}", width: 1 }},
  }});
""")
        # bullet: col count + key fields
        pk_text = "PK: " + ", ".join(tbl.get("primary_keys", [])[:2]) if tbl.get("primary_keys") else ""
        col_names = [c["name"] for c in tbl.get("columns", [])[:5]]
        bullets = [f"• {c}" for c in col_names]
        if pk_text:
            bullets.insert(0, pk_text)
        bullet_str = "\n".join(bullets[:6])
        bullet_js = _js_str(bullet_str)
        lines.append(f"""
  s4.addText({bullet_js}, {{
    x: {x + 0.1}, y: {y + 0.38}, w: {box_w - 0.2}, h: {box_h - 0.45},
    fontSize: 9, color: "{DARK}", fontFace: "Calibri",
    valign: "top", breakLine: true,
  }});
""")

    if not selected:
        lines.append(f"""
  s4.addText("Schema data not captured in this run.\\nRun: make collect-schema", {{
    x: 0.5, y: 2.5, w: 9.0, h: 1.0,
    fontSize: 14, color: "{DARK}", align: "center", fontFace: "Calibri",
  }});
""")


def _slide_5_api(lines: list[str], api_data: dict | None) -> None:
    lines.append("""
  // ── Slide 5: API Surface ──────────────────────────────────────────
  let s5 = pptx.addSlide();
""")
    lines.append(f'  s5.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s5", "API Surface")

    if api_data and api_data.get("status") == "ok":
        endpoints = api_data.get("endpoints", [])
        from collections import Counter
        tag_counts: Counter = Counter()
        for ep in endpoints:
            for tag in (ep.get("tags") or ["Untagged"]):
                tag_counts[tag] += 1
        tag_list = sorted(tag_counts.items(), key=lambda x: -x[1])
        total = len(endpoints)
    else:
        tag_list = []
        total = 0

    # total stat
    _stat_box(lines, "s5", x=3.5, y=1.0, w=3.0, h=1.1,
              label="Total Endpoints", value=str(total))

    # per-tag boxes
    cols = 4
    bw, bh = 2.1, 1.0
    gx = 0.2
    start_x = 0.4
    start_y = 2.4
    for i, (tag, count) in enumerate(tag_list[:8]):
        col = i % cols
        row = i // cols
        x = start_x + col * (bw + gx)
        y = start_y + row * (bh + 0.2)
        _stat_box(lines, "s5", x=x, y=y, w=bw, h=bh,
                  label=tag, value=str(count), bg=ICE)

    if not tag_list:
        lines.append(f"""
  s5.addText("API data not captured in this run.\\nRun: make collect-api", {{
    x: 0.5, y: 3.0, w: 9.0, h: 1.0,
    fontSize: 14, color: "{DARK}", align: "center", fontFace: "Calibri",
  }});
""")


def _slide_6_workflow(lines: list[str], workflow_data: dict | None) -> None:
    lines.append("""
  // ── Slide 6: Document Ingestion Workflow ──────────────────────────
  let s6 = pptx.addSlide();
""")
    lines.append(f'  s6.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s6", "Document Ingestion Workflow")

    if workflow_data and workflow_data.get("status") in ("passed", "partial"):
        steps = workflow_data.get("steps", [])
    else:
        steps = [
            {"name": "Upload",  "duration_ms": None, "records_out": None},
            {"name": "Extract", "duration_ms": None, "records_out": None},
            {"name": "Chunk",   "duration_ms": None, "records_out": None},
            {"name": "Embed",   "duration_ms": None, "records_out": None},
            {"name": "Index",   "duration_ms": None, "records_out": None},
        ]

    n = len(steps)
    bw = min(1.6, 8.5 / max(n, 1) - 0.15)
    total_w = n * bw + (n - 1) * 0.2
    start_x = (10 - total_w) / 2
    y = 2.2

    for i, step in enumerate(steps):
        x = start_x + i * (bw + 0.2)
        name = step.get("name", f"Step {i+1}")
        timing = f"{step['duration_ms']}ms" if step.get("duration_ms") is not None else "—"
        records = str(step["records_out"]) if step.get("records_out") is not None else "—"
        label = f"{name}\n{timing}\n{records} records"

        lines.append(f"""
  s6.addShape(pptx.ShapeType.rect, {{
    x: {round(x, 3)}, y: {y}, w: {round(bw, 3)}, h: 1.4,
    fill: {{ color: "{ICE}" }}, line: {{ color: "{NAVY}", width: 1.5 }},
  }});
  s6.addText({_js_str(label)}, {{
    x: {round(x, 3)}, y: {y}, w: {round(bw, 3)}, h: 1.4,
    fontSize: 11, bold: false, color: "{DARK}", align: "center",
    valign: "middle", fontFace: "Calibri", breakLine: true,
  }});
""")
        # arrow between boxes
        if i < n - 1:
            ax = round(x + bw + 0.01, 3)
            lines.append(f"""
  s6.addShape(pptx.ShapeType.rightArrow, {{
    x: {ax}, y: {y + 0.5}, w: 0.18, h: 0.4,
    fill: {{ color: "{NAVY}" }},
  }});
""")

    # status badge
    status = (workflow_data or {}).get("status", "not captured")
    lines.append(f"""
  s6.addText("Status: {status.upper()}", {{
    x: 0.5, y: 4.0, w: 9.0, h: 0.4,
    fontSize: 13, bold: true, color: "{NAVY}", align: "center", fontFace: "Calibri",
  }});
""")


def _slide_7_arabic(lines: list[str]) -> None:
    lines.append("""
  // ── Slide 7: Arabic Language Processing ──────────────────────────
  let s7 = pptx.addSlide();
""")
    lines.append(f'  s7.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s7", "Arabic Language Processing")
    # accent banner
    lines.append(f"""
  s7.addShape(pptx.ShapeType.rect, {{
    x: 0.5, y: 1.1, w: 0.18, h: 5.0,
    fill: {{ color: "{NAVY}" }},
  }});
""")
    bullets = [
        ("Multilingual Embeddings",
         "paraphrase-multilingual-MiniLM-L12-v2 — 384-dim vectors supporting 50+ languages including Arabic."),
        ("Tesseract OCR with Arabic Pack",
         "tesseract-ocr-ara installed in production image; extracts Arabic text from scanned PDFs."),
        ("RTL Text Handling",
         "Frontend auto-detects RTL layout when >30% of characters are Arabic Unicode code points."),
        ("Hybrid Search",
         "BM25 (Elasticsearch) + semantic search (Milvus) combined for Arabic and English queries."),
        ("Language Detection",
         "Per-chunk language tagging ensures correct tokenisation and ranking for mixed-language documents."),
    ]
    for i, (title, desc) in enumerate(bullets):
        y = 1.2 + i * 0.95
        lines.append(f"""
  s7.addText({_js_str(title)}, {{
    x: 0.85, y: {y}, w: 8.7, h: 0.32,
    fontSize: 14, bold: true, color: "{NAVY}", fontFace: "Calibri",
  }});
  s7.addText({_js_str(desc)}, {{
    x: 0.85, y: {y + 0.33}, w: 8.7, h: 0.55,
    fontSize: 11, color: "{DARK}", fontFace: "Calibri",
  }});
""")


def _slide_8_models(lines: list[str], models_data: dict | None) -> None:
    lines.append("""
  // ── Slide 8: AI Models ────────────────────────────────────────────
  let s8 = pptx.addSlide();
""")
    lines.append(f'  s8.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s8", "AI Models")

    if models_data and models_data.get("status") == "ok" and models_data.get("models"):
        models = models_data["models"]
        rows = [["Model", "Family", "Parameters", "Size (GB)", "Quantization"]]
        for m in models:
            rows.append([
                m.get("name", "—"),
                m.get("family", "—"),
                m.get("parameter_count", "—"),
                str(m.get("size_gb", "—")),
                m.get("quantization", "—"),
            ])
        _table(lines, "s8", rows, x=0.5, y=1.1, w=9.0, col_w=[2.8, 1.4, 1.5, 1.5, 1.8])
    else:
        # architecture description when Ollama is not running
        lines.append(f"""
  s8.addText("Local-First LLM Architecture", {{
    x: 0.5, y: 1.2, w: 9.0, h: 0.5,
    fontSize: 18, bold: true, color: "{NAVY}", fontFace: "Calibri",
  }});
""")
        arch_points = [
            "Ollama inference server — runs quantized LLMs locally (no internet required)",
            "Default model: qwen2.5:3b — fast, multilingual, low VRAM footprint",
            "NVIDIA A100 MIG 7g.40gb — 40 GB GPU memory available for larger models",
            "OpenAI-compatible API — swap to production cloud models with a single env var change",
            "Embedding model: paraphrase-multilingual-MiniLM-L12-v2 (384-dim, CPU/GPU)",
        ]
        for i, pt in enumerate(arch_points):
            lines.append(f"""
  s8.addText("• " + {_js_str(pt)}, {{
    x: 0.8, y: {1.9 + i * 0.75}, w: 8.5, h: 0.6,
    fontSize: 13, color: "{DARK}", fontFace: "Calibri",
  }});
""")


def _slide_9_deployment(lines: list[str]) -> None:
    lines.append("""
  // ── Slide 9: Deployment Specification ────────────────────────────
  let s9 = pptx.addSlide();
""")
    lines.append(f'  s9.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s9", "Deployment Specification")

    stats = list(DEPLOY_SPEC.items())
    cols = 3
    bw, bh = 2.7, 1.4
    gap = 0.25
    start_x = (10 - cols * bw - (cols - 1) * gap) / 2
    for i, (label, value) in enumerate(stats):
        col = i % cols
        row = i // cols
        x = start_x + col * (bw + gap)
        y = 1.2 + row * (bh + gap)
        _stat_box(lines, "s9", x=x, y=y, w=bw, h=bh, label=label, value=value)


def _slide_10_roadmap(lines: list[str]) -> None:
    lines.append("""
  // ── Slide 10: Roadmap / Next Steps ───────────────────────────────
  let s10 = pptx.addSlide();
""")
    lines.append(f'  s10.background = {{ color: "{LIGHT}" }};\n')
    _slide_title_only(lines, "s10", "Roadmap & Next Steps")

    columns = [
        ("Implemented", NAVY, WHITE, [
            "Hybrid RAG pipeline",
            "RBAC access control",
            "Multimodal ingestion (PDF, DOCX, XLSX)",
            "Arabic + English OCR",
            "Streaming API (SSE)",
            "Observability stack",
        ]),
        ("In Progress", "2E4A8C", WHITE, [
            "[Edit this column]",
            "",
            "",
        ]),
        ("Planned", ICE, DARK, [
            "[Edit this column]",
            "",
            "",
        ]),
    ]

    col_w = 2.8
    gap = 0.2
    start_x = (10 - len(columns) * col_w - (len(columns) - 1) * gap) / 2

    for i, (title, bg, fg, items) in enumerate(columns):
        x = start_x + i * (col_w + gap)
        lines.append(f"""
  s10.addShape(pptx.ShapeType.rect, {{
    x: {x}, y: 1.05, w: {col_w}, h: 0.38,
    fill: {{ color: "{bg}" }},
  }});
  s10.addText({_js_str(title)}, {{
    x: {x}, y: 1.05, w: {col_w}, h: 0.38,
    fontSize: 14, bold: true, color: "{fg}", align: "center", fontFace: "Calibri",
  }});
  s10.addShape(pptx.ShapeType.rect, {{
    x: {x}, y: 1.43, w: {col_w}, h: 5.2,
    fill: {{ color: "{LIGHT}" }}, line: {{ color: "{ICE}", width: 1 }},
  }});
""")
        for j, item in enumerate(items):
            if item:
                lines.append(f"""
  s10.addText("• " + {_js_str(item)}, {{
    x: {x + 0.1}, y: {1.5 + j * 0.55}, w: {col_w - 0.2}, h: 0.5,
    fontSize: 11, color: "{DARK}", fontFace: "Calibri",
  }});
""")


# ─────────────────────────────────────────────────────────────────────────────
# Main JS generator
# ─────────────────────────────────────────────────────────────────────────────

def build_js(output_path: str) -> str:
    services_data  = _load("services.json")
    schema_data    = _load("schema.json")
    api_data       = _load("api_endpoints.json")
    models_data    = _load("models.json")
    workflow_data  = _load("workflow_ingestion.json")

    captured_at = (
        (services_data or {}).get("captured_at")
        or (schema_data  or {}).get("captured_at")
        or datetime.now(timezone.utc).isoformat()
    )

    lines: list[str] = []
    require_path = _pptxgenjs_require()
    lines.append(textwrap.dedent(f"""\
        "use strict";
        const PptxGenJS = require({json.dumps(require_path)});
        const pptx = new PptxGenJS();

        pptx.layout = "LAYOUT_WIDE";   // 10" × 7.5"
        pptx.title  = "Enterprise AI Platform";
        pptx.subject = "Architecture & Capabilities Overview";
    """))

    _slide_1_title(lines, captured_at)
    _slide_2_overview(lines)
    _slide_3_services(lines, services_data)
    _slide_4_schema(lines, schema_data)
    _slide_5_api(lines, api_data)
    _slide_6_workflow(lines, workflow_data)
    _slide_7_arabic(lines)
    _slide_8_models(lines, models_data)
    _slide_9_deployment(lines)
    _slide_10_roadmap(lines)

    lines.append(f"""
pptx.writeFile({{ fileName: {_js_str(output_path)} }})
  .then(() => console.log("PPTX written to: {output_path}"))
  .catch(err => {{ console.error("PPTX error:", err); process.exit(1); }});
""")
    return "\n".join(lines)


def _pptxgenjs_require() -> str:
    """Return the require path for pptxgenjs — local node_modules preferred, then global."""
    local = REPO_ROOT / "node_modules" / "pptxgenjs"
    if local.exists():
        return str(local).replace("\\", "/")
    return "pptxgenjs"  # fall back to globally installed


def check_pptxgenjs() -> bool:
    require_path = _pptxgenjs_require()
    try:
        result = subprocess.run(
            ["node", "-e", f"require({json.dumps(require_path)})"],
            capture_output=True, text=True,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False


def main():
    if not check_pptxgenjs():
        print("ERROR: pptxgenjs not found. Install with:", file=sys.stderr)
        print("  npm install -g pptxgenjs", file=sys.stderr)
        sys.exit(1)

    js_code = build_js(str(OUTPUT_PPTX))
    JS_TMP.write_text(js_code)

    print(f"render_pptx: running pptxgenjs...")
    result = subprocess.run(
        ["node", str(JS_TMP)],
        capture_output=True, text=True,
        cwd=str(REPO_ROOT),
    )

    if result.returncode != 0:
        print(f"render_pptx: FAILED", file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        sys.exit(1)

    print(result.stdout.strip())
    print(f"render_pptx: OK → {OUTPUT_PPTX}")
    JS_TMP.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
