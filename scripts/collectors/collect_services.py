"""
Stage 1 Collector — Docker Compose Services
Parses docker-compose.yaml at repo root without hitting any running service.
Output: docs_data/services.json
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DATA = REPO_ROOT / "docs_data"
OUTPUT = DOCS_DATA / "services.json"

COMPOSE_CANDIDATES = ["docker-compose.yaml", "docker-compose.yml"]


def _find_compose() -> Path:
    for name in COMPOSE_CANDIDATES:
        p = REPO_ROOT / name
        if p.exists():
            return p
    raise FileNotFoundError(
        f"No compose file found in {REPO_ROOT} (tried {COMPOSE_CANDIDATES})"
    )


def collect() -> dict:
    try:
        import yaml
    except ImportError:
        return {"status": "failed", "error": "PyYAML not installed — pip install pyyaml"}

    try:
        compose_path = _find_compose()
        raw = yaml.safe_load(compose_path.read_text())
    except Exception as exc:
        return {"status": "failed", "error": str(exc)}

    services_raw: dict = raw.get("services", {})
    services = []

    for name, cfg in services_raw.items():
        if not cfg:
            cfg = {}

        # image or build context
        if "image" in cfg:
            image = cfg["image"]
        elif "build" in cfg:
            build = cfg["build"]
            if isinstance(build, dict):
                image = f"(build) {build.get('context', '.')}"
            else:
                image = f"(build) {build}"
        else:
            image = "(no image)"

        # ports
        ports = []
        for p in cfg.get("ports", []):
            ports.append(str(p))

        # profiles
        profiles = cfg.get("profiles", [])

        # depends_on — can be list or dict
        dep_raw = cfg.get("depends_on", [])
        if isinstance(dep_raw, dict):
            depends_on = list(dep_raw.keys())
        else:
            depends_on = list(dep_raw)

        # env keys only — from environment dict/list and env_file (key names only)
        env_keys: list[str] = []
        env_raw = cfg.get("environment", {})
        if isinstance(env_raw, dict):
            env_keys = list(env_raw.keys())
        elif isinstance(env_raw, list):
            for item in env_raw:
                key = item.split("=")[0] if "=" in item else item
                env_keys.append(key)

        services.append(
            {
                "name": name,
                "image": image,
                "ports": ports,
                "profiles": profiles,
                "depends_on": depends_on,
                "env_keys": env_keys,
            }
        )

    return {"status": "ok", "services": services}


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
        print(f"collect_services: OK — {len(result['services'])} services → {OUTPUT}")
    else:
        print(f"collect_services: FAILED — {result['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
