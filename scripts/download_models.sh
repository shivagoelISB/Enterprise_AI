#!/usr/bin/env bash
# =============================================================================
# download_models.sh — Pre-download local ML models to ./models/
#
# Run once on the host before starting Docker:
#   HF_TOKEN=hf_xxx bash scripts/download_models.sh
#
# For production (large-v3 Whisper, GPU):
#   WHISPER_MODEL=large-v3 HF_TOKEN=hf_xxx bash scripts/download_models.sh
#
# What this downloads by default:
#   - faster-whisper model  (~74MB base / ~3GB large-v3)
#   - pyannote/speaker-diarization-3.1  (~1.6GB, gated — HF_TOKEN required)
#   - BAAI/bge-large-en-v1.5  (~1.3GB)
#   - NAMAA-Space/gliner_arabic-v2.1
#   - urchade/gliner_multi-v2.1
#   - microsoft/mdeberta-v3-base  (GLiNER backbone)
#   - Babelscape/rebel-large       (knowledge graph relation extraction)
#
# Selective downloads:
#   bash scripts/download_models.sh --only gliner
#   bash scripts/download_models.sh --only whisper,bge
#   bash scripts/download_models.sh --skip pyannote
#
# After download, set in .env:
#   WHISPER_MODEL=/models/faster-whisper-base   (or faster-whisper-large-v3)
#   PYANNOTE_MODEL=/models/pyannote/speaker-diarization-3.1
#   MEETING_EMBEDDING_MODEL=/models/BAAI/bge-large-en-v1.5
#   GLINER_ARABIC_MODEL=/models/NAMAA-Space/gliner_arabic-v2.1
#   GLINER_MULTI_MODEL=/models/urchade/gliner_multi-v2.1
#   REBEL_MODEL=/models/Babelscape/rebel-large
#   MODELS_DIR=./models
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
MODELS_DIR="${MODELS_DIR:-$REPO_ROOT/models}"

WHISPER_MODEL="${WHISPER_MODEL:-base}"   # base | small | medium | large-v3
HF_TOKEN="${HF_TOKEN:-}"
ONLY_TARGETS=""
SKIP_TARGETS=""

usage() {
  cat <<'EOF'
Usage: bash scripts/download_models.sh [--only target[,target...]] [--skip target[,target...]]

Targets:
  whisper    Systran/faster-whisper-${WHISPER_MODEL}
  bge        BAAI/bge-large-en-v1.5
  pyannote   pyannote diarization pipeline and sub-models
  gliner     NAMAA-Space/gliner_arabic-v2.1, urchade/gliner_multi-v2.1, and microsoft/mdeberta-v3-base
  rebel      Babelscape/rebel-large for knowledge graph relation extraction
  all        All targets (default)

Examples:
  bash scripts/download_models.sh --only gliner
  bash scripts/download_models.sh --only whisper,bge
  bash scripts/download_models.sh --only rebel
  bash scripts/download_models.sh --skip pyannote
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --only)
      ONLY_TARGETS="${2:-}"
      shift 2
      ;;
    --skip)
      SKIP_TARGETS="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

echo "==> Models directory: $MODELS_DIR"
mkdir -p "$MODELS_DIR"

has_target() {
  local target="$1"
  if [ -n "$ONLY_TARGETS" ]; then
    [[ ",$ONLY_TARGETS," == *",$target,"* || ",$ONLY_TARGETS," == *",all,"* ]] || return 1
  fi
  [[ ",$SKIP_TARGETS," == *",$target,"* ]] && return 1
  return 0
}

require_huggingface_cli() {
  if ! command -v huggingface-cli &>/dev/null; then
    echo "ERROR: huggingface-cli not found. Run: pip install huggingface_hub" >&2
    exit 1
  fi
}

model_exists() {
  local dir="$1"
  [ -d "$dir" ] && { [ -f "$dir/config.json" ] || [ -f "$dir/config.yaml" ] || [ -f "$dir/model.safetensors" ] || [ -f "$dir/pytorch_model.bin" ]; }
}

download_hf_model() {
  local repo_id="$1"
  local local_dir="$2"
  local label="$3"
  shift 3

  if model_exists "$local_dir"; then
    echo "[$label] Already downloaded — skipping ($local_dir)"
    return
  fi

  require_huggingface_cli
  echo "[$label] Downloading $repo_id ..."
  mkdir -p "$local_dir"
  huggingface-cli download "$repo_id" \
    --local-dir "$local_dir" \
    --local-dir-use-symlinks False \
    "$@"
  echo "[$label] Saved to $local_dir"
}

patch_gliner_backbone_config() {
  local config="$1"
  local label="$2"
  local local_backbone="/models/microsoft/mdeberta-v3-base"

  if [ ! -f "$config" ]; then
    echo "[$label] config.json not found; skipping backbone patch ($config)"
    return
  fi

  echo "[$label] Patching config.json to use local mDeBERTa backbone ..."
  "${PYTHON:-python3}" - "$config" "$local_backbone" <<'PY'
import json
import sys
from pathlib import Path

config_path = Path(sys.argv[1])
local_backbone = sys.argv[2]
data = json.loads(config_path.read_text(encoding="utf-8"))

def patch(value):
    if isinstance(value, dict):
        return {key: patch(item) for key, item in value.items()}
    if isinstance(value, list):
        return [patch(item) for item in value]
    if value == "microsoft/mdeberta-v3-base":
        return local_backbone
    return value

patched = patch(data)
config_path.write_text(json.dumps(patched, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  echo "[$label] config.json patched."
}

# =============================================================================
# 1. faster-whisper (downloaded via huggingface-cli — no Python ML deps needed)
# =============================================================================
WHISPER_DIR="$MODELS_DIR/faster-whisper-${WHISPER_MODEL}"
if has_target "whisper"; then
  download_hf_model "Systran/faster-whisper-${WHISPER_MODEL}" "$WHISPER_DIR" "faster-whisper"
fi

# =============================================================================
# 2. BAAI/bge-large-en-v1.5 (embedding model)
# =============================================================================
BGE_DIR="$MODELS_DIR/BAAI/bge-large-en-v1.5"
if has_target "bge"; then
  download_hf_model "BAAI/bge-large-en-v1.5" "$BGE_DIR" "bge-large"
fi

# =============================================================================
# 3. pyannote/speaker-diarization-3.1 (gated — requires HF_TOKEN)
# =============================================================================
PYANNOTE_DIR="$MODELS_DIR/pyannote/speaker-diarization-3.1"
if has_target "pyannote"; then
if model_exists "$PYANNOTE_DIR"; then
  echo "[pyannote] Already downloaded — skipping ($PYANNOTE_DIR)"
else
  if [ -z "$HF_TOKEN" ]; then
    echo ""
    echo "WARNING: HF_TOKEN is not set. Skipping pyannote download."
    echo "  pyannote/speaker-diarization-3.1 is a gated model."
    echo "  To download it:"
    echo "    1. Accept terms at https://huggingface.co/pyannote/speaker-diarization-3.1"
    echo "    2. Re-run: HF_TOKEN=hf_xxx bash scripts/download_models.sh"
    echo ""
  else
    echo "[pyannote] Downloading pyannote/speaker-diarization-3.1 ..."
    require_huggingface_cli

    # Download pipeline + sub-models
    PYANNOTE_SEG_DIR="$MODELS_DIR/pyannote/segmentation-3.0"
    WESPEAKER_DIR="$MODELS_DIR/pyannote/wespeaker-voxceleb-resnet34-LM"

    mkdir -p "$PYANNOTE_DIR" "$PYANNOTE_SEG_DIR" "$WESPEAKER_DIR"

    huggingface-cli download pyannote/speaker-diarization-3.1 \
      --local-dir "$PYANNOTE_DIR" \
      --local-dir-use-symlinks False \
      --token "$HF_TOKEN"

    huggingface-cli download pyannote/segmentation-3.0 \
      --local-dir "$PYANNOTE_SEG_DIR" \
      --local-dir-use-symlinks False \
      --token "$HF_TOKEN"

    huggingface-cli download pyannote/wespeaker-voxceleb-resnet34-LM \
      --local-dir "$WESPEAKER_DIR" \
      --local-dir-use-symlinks False \
      --token "$HF_TOKEN"

    # Patch config.yaml to reference local sub-model paths
    CONFIG="$PYANNOTE_DIR/config.yaml"
    if [ -f "$CONFIG" ]; then
      echo "[pyannote] Patching config.yaml to use local sub-model paths ..."
      sed -i \
        -e "s|pyannote/segmentation-3.0|/models/pyannote/segmentation-3.0|g" \
        -e "s|pyannote/wespeaker-voxceleb-resnet34-LM|/models/pyannote/wespeaker-voxceleb-resnet34-LM|g" \
        "$CONFIG"
      echo "[pyannote] config.yaml patched."
    fi

    echo "[pyannote] Saved to $PYANNOTE_DIR"
  fi
fi
fi

# =============================================================================
# 4. GLiNER NER models for E-Library enrichment
# =============================================================================
if has_target "gliner"; then
  GLINER_ARABIC_DIR="$MODELS_DIR/NAMAA-Space/gliner_arabic-v2.1"
  GLINER_MULTI_DIR="$MODELS_DIR/urchade/gliner_multi-v2.1"
  GLINER_BACKBONE_DIR="$MODELS_DIR/microsoft/mdeberta-v3-base"

  download_hf_model "microsoft/mdeberta-v3-base" "$GLINER_BACKBONE_DIR" "gliner-backbone-mdeberta"
  download_hf_model "NAMAA-Space/gliner_arabic-v2.1" "$GLINER_ARABIC_DIR" "gliner-arabic"
  download_hf_model "urchade/gliner_multi-v2.1" "$GLINER_MULTI_DIR" "gliner-multi"

  patch_gliner_backbone_config "$GLINER_ARABIC_DIR/config.json" "gliner-arabic"
  patch_gliner_backbone_config "$GLINER_MULTI_DIR/config.json" "gliner-multi"
fi

# =============================================================================
# 5. REBEL relation extraction model for knowledge graph builder
# =============================================================================
if has_target "rebel"; then
  REBEL_DIR="$MODELS_DIR/Babelscape/rebel-large"
  download_hf_model "Babelscape/rebel-large" "$REBEL_DIR" "rebel-large"
fi

# =============================================================================
echo ""
echo "==> Download complete. Directory contents:"
ls "$MODELS_DIR"
echo ""
echo "==> Next steps:"
echo "    1. Ensure your .env contains:"
echo "         WHISPER_MODEL=/models/faster-whisper-${WHISPER_MODEL}"
echo "         PYANNOTE_MODEL=/models/pyannote/speaker-diarization-3.1"
echo "         MEETING_EMBEDDING_MODEL=/models/BAAI/bge-large-en-v1.5"
echo "         GLINER_ARABIC_MODEL=/models/NAMAA-Space/gliner_arabic-v2.1"
echo "         GLINER_MULTI_MODEL=/models/urchade/gliner_multi-v2.1"
echo "         REBEL_MODEL=/models/Babelscape/rebel-large"
echo "         PYANNOTE_HF_TOKEN="
echo "         MODELS_DIR=./models"
echo "    2. Start the stack: make dev-up"
echo "    3. Pull the LLM into Ollama:"
echo "         docker exec enterprise_ai_ollama ollama pull qwen2.5:3b"
