"""
Stage 1 Collector — API Endpoints
Fetches /openapi.json from the running FastAPI service and extracts endpoint metadata.
Output: docs_data/api_endpoints.json
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DOCS_DATA = Path(__file__).resolve().parents[2] / "docs_data"
OUTPUT = DOCS_DATA / "api_endpoints.json"


def collect() -> dict:
    try:
        import requests
    except ImportError:
        return {"status": "failed", "error": "requests not installed — pip install requests"}

    base_url = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
    url = f"{base_url}/openapi.json"

    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        spec = resp.json()
    except Exception as exc:
        return {"status": "failed", "error": f"Could not fetch {url}: {exc}"}

    endpoints = []
    paths: dict = spec.get("paths", {})

    for path, path_item in paths.items():
        for method, operation in path_item.items():
            if method.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                continue
            if not isinstance(operation, dict):
                continue

            # request body schema ref
            request_schema = None
            req_body = operation.get("requestBody", {})
            content = req_body.get("content", {})
            for media_type, media_obj in content.items():
                schema = media_obj.get("schema", {})
                ref = schema.get("$ref", "")
                if ref:
                    request_schema = ref.split("/")[-1]
                break

            # 200 response schema ref
            response_schema = None
            responses = operation.get("responses", {})
            ok_resp = responses.get("200", responses.get("201", {}))
            resp_content = ok_resp.get("content", {})
            for media_type, media_obj in resp_content.items():
                schema = media_obj.get("schema", {})
                ref = schema.get("$ref", "")
                if ref:
                    response_schema = ref.split("/")[-1]
                break

            endpoints.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "operation_id": operation.get("operationId"),
                    "summary": operation.get("summary"),
                    "tags": operation.get("tags", []),
                    "request_schema": request_schema,
                    "response_schema": response_schema,
                }
            )

    return {"status": "ok", "endpoints": endpoints}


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
        print(f"collect_api: OK — {len(result['endpoints'])} endpoints → {OUTPUT}")
    else:
        print(f"collect_api: FAILED — {result['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
