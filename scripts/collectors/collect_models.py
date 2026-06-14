"""
Stage 1 Collector — Ollama Models
Fetches available models from the local Ollama instance.
Output: docs_data/models.json
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DOCS_DATA = Path(__file__).resolve().parents[2] / "docs_data"
OUTPUT = DOCS_DATA / "models.json"

BYTES_PER_GB = 1_073_741_824


def _parse_family(name: str) -> str:
    """Best-effort model family from name e.g. 'llama3.2:3b' → 'llama'."""
    base = name.split(":")[0].lower()
    for family in ("llama", "mistral", "qwen", "gemma", "phi", "deepseek", "falcon", "vicuna"):
        if family in base:
            return family
    return base.split(".")[0]


def _parse_param_count(details: dict) -> str:
    """Extract parameter count string from Ollama model details."""
    # Ollama >=0.1.14 returns parameter_size in details
    param_size = details.get("parameter_size", "")
    if param_size:
        return param_size
    # Fallback: parse from name tag e.g. "3b", "7b", "70b"
    return ""


def collect() -> dict:
    try:
        import requests
    except ImportError:
        return {"status": "failed", "error": "requests not installed — pip install requests"}

    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    url = f"{base_url}/api/tags"

    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return {"status": "failed", "error": f"Could not fetch {url}: {exc}"}

    models = []
    for model in data.get("models", []):
        name = model.get("name", "")
        size_bytes = model.get("size", 0)
        details = model.get("details", {})

        models.append(
            {
                "name": name,
                "size_gb": round(size_bytes / BYTES_PER_GB, 2),
                "parameter_count": _parse_param_count(details),
                "family": _parse_family(name),
                "format": details.get("format", ""),
                "quantization": details.get("quantization_level", ""),
            }
        )

    return {"status": "ok", "models": models}


def main():
    DOCS_DATA.mkdir(exist_ok=True)
    result = collect()
    output = {
        "environment": os.environ.get("ENV", "dev"),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        **result,
    }
    OUTPUT.write_text(json.dumps(output, indent=2, default=str))
    if result["status"] == "ok":
        print(f"collect_models: OK — {len(result['models'])} models → {OUTPUT}")
    else:
        print(f"collect_models: FAILED — {result['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
