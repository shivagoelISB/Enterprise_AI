#!/usr/bin/env bash
# ============================================================
# Enterprise AI Platform — Local Dev Environment Setup
#
# Usage:
#   bash scripts/setup.sh
#   make setup
#
# What this does:
#   1. Checks Docker is installed and running
#   2. Installs Homebrew (macOS only, if missing)
#   3. Installs Python 3.11 (if missing)
#   4. Creates .venv with Python 3.11
#   5. Installs all Python dependencies (including setuptools)
#   6. Copies .env.example → .env (if .env is missing)
# ============================================================

set -euo pipefail

PYTHON_VERSION="3.11"
VENV_DIR=".venv"

# ---- Colours ------------------------------------------------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

info()    { echo -e "${CYAN}[setup]${NC} $*"; }
success() { echo -e "${GREEN}[setup]${NC} $*"; }
warn()    { echo -e "${YELLOW}[setup]${NC} $*"; }
error()   { echo -e "${RED}[setup] ERROR:${NC} $*" >&2; exit 1; }

# ---- 1. OS detection ----------------------------------------
OS="$(uname -s)"
info "Detected OS: $OS"

# ---- 2. Check Docker -------------------------------------------
if ! command -v docker &>/dev/null; then
  error "Docker is not installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop and re-run setup."
fi
if ! docker info &>/dev/null; then
  error "Docker is installed but not running. Start Docker Desktop and re-run setup."
fi
success "Docker is running: $(docker --version)"

# ---- 3. Install Homebrew (macOS only) -----------------------
if [[ "$OS" == "Darwin" ]]; then
  if ! command -v brew &>/dev/null; then
    info "Homebrew not found — installing..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

    # Add brew to PATH for Apple Silicon and Intel Macs
    if [[ -f "/opt/homebrew/bin/brew" ]]; then
      eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [[ -f "/usr/local/bin/brew" ]]; then
      eval "$(/usr/local/bin/brew shellenv)"
    fi
    success "Homebrew installed."
  else
    success "Homebrew already installed: $(brew --version | head -1)"
  fi
fi

# ---- 3. Install Tesseract + Arabic language pack (macOS) ----
if [[ "$OS" == "Darwin" ]]; then
  if ! command -v tesseract &>/dev/null; then
    info "Installing Tesseract OCR..."
    brew install tesseract tesseract-lang
    success "Tesseract installed with all language packs (includes Arabic)."
  else
    # tesseract-lang includes ara; check if already present
    if ! tesseract --list-langs 2>/dev/null | grep -q "^ara$"; then
      info "Installing Tesseract language packs (includes Arabic)..."
      brew install tesseract-lang
      success "Tesseract language packs installed."
    else
      success "Tesseract Arabic language pack already installed."
    fi
  fi
elif [[ "$OS" == "Linux" ]]; then
  if command -v apt-get &>/dev/null && ! dpkg -l tesseract-ocr-ara &>/dev/null; then
    info "Installing Tesseract Arabic language pack..."
    sudo apt-get install -y tesseract-ocr tesseract-ocr-ara
    success "Tesseract Arabic language pack installed."
  fi
fi

# ---- 4. Install Python 3.11 ---------------------------------
PYTHON_BIN=""

# Check common locations
for candidate in \
    "python${PYTHON_VERSION}" \
    "/opt/homebrew/bin/python${PYTHON_VERSION}" \
    "/usr/local/bin/python${PYTHON_VERSION}"; do
  if command -v "$candidate" &>/dev/null 2>&1; then
    PYTHON_BIN="$(command -v "$candidate")"
    break
  fi
done

if [[ -z "$PYTHON_BIN" ]]; then
  info "Python ${PYTHON_VERSION} not found — installing..."

  if [[ "$OS" == "Darwin" ]]; then
    brew install "python@${PYTHON_VERSION}"
    # Re-check after install
    for candidate in \
        "python${PYTHON_VERSION}" \
        "/opt/homebrew/bin/python${PYTHON_VERSION}" \
        "/usr/local/bin/python${PYTHON_VERSION}"; do
      if command -v "$candidate" &>/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$candidate")"
        break
      fi
    done
  elif [[ "$OS" == "Linux" ]]; then
    if command -v apt-get &>/dev/null; then
      sudo apt-get update -qq
      sudo apt-get install -y "python${PYTHON_VERSION}" "python${PYTHON_VERSION}-venv" "python${PYTHON_VERSION}-dev"
      PYTHON_BIN="$(command -v "python${PYTHON_VERSION}")"
    elif command -v dnf &>/dev/null; then
      sudo dnf install -y "python${PYTHON_VERSION}"
      PYTHON_BIN="$(command -v "python${PYTHON_VERSION}")"
    else
      error "Unsupported Linux package manager. Install Python ${PYTHON_VERSION} manually."
    fi
  else
    error "Unsupported OS: $OS. Install Python ${PYTHON_VERSION} manually."
  fi
fi

[[ -z "$PYTHON_BIN" ]] && error "Could not locate Python ${PYTHON_VERSION} after install."
success "Using Python: $PYTHON_BIN ($(${PYTHON_BIN} --version))"

# ---- 4. Create virtual environment --------------------------
# Recreate if it exists but was built with the wrong Python version
if [[ -d "$VENV_DIR" ]]; then
  VENV_ACTUAL="$("${VENV_DIR}/bin/python" --version 2>&1 | awk '{print $2}')"
  if [[ "$VENV_ACTUAL" == ${PYTHON_VERSION}* ]]; then
    success "Virtual environment '${VENV_DIR}' already exists with Python ${VENV_ACTUAL} — skipping creation."
  else
    warn "Virtual environment exists but uses Python ${VENV_ACTUAL} (need ${PYTHON_VERSION}) — recreating..."
    rm -rf "$VENV_DIR"
    "$PYTHON_BIN" -m venv "$VENV_DIR"
    success "Virtual environment recreated with Python ${PYTHON_VERSION}."
  fi
else
  info "Creating virtual environment at ${VENV_DIR}..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
  success "Virtual environment created."
fi

VENV_PYTHON="${VENV_DIR}/bin/python"
VENV_PIP="${VENV_DIR}/bin/pip"

# ---- 5. Install dependencies --------------------------------
info "Upgrading pip..."
"$VENV_PIP" install --quiet --upgrade pip

info "Installing setuptools (required by several libraries)..."
"$VENV_PIP" install --quiet "setuptools>=69"

info "Installing dependencies from requirements.txt..."
"$VENV_PIP" install -r requirements.txt
success "Dependencies installed."

# ---- 6. Install Node.js + frontend dependencies -------------
if ! command -v node &>/dev/null; then
  info "Node.js not found — installing..."
  if [[ "$OS" == "Darwin" ]]; then
    brew install node
  elif [[ "$OS" == "Linux" ]]; then
    if command -v apt-get &>/dev/null; then
      curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
      sudo apt-get install -y nodejs
    else
      warn "Unsupported Linux package manager — install Node.js 20 manually then re-run setup."
    fi
  fi
  success "Node.js installed: $(node --version)"
else
  success "Node.js already installed: $(node --version)"
fi

if [[ -d "frontend" ]]; then
  info "Installing frontend Node dependencies..."
  (cd frontend && npm install --silent)
  success "Frontend dependencies installed."
fi

# ---- 7. Copy .env if missing --------------------------------
if [[ ! -f ".env" ]]; then
  if [[ -f ".env.example" ]]; then
    cp .env.example .env
    warn ".env created from .env.example — review and update credentials before starting services."
  else
    warn ".env.example not found — create a .env file manually before running services."
  fi
else
  success ".env already exists."
fi

# ---- Done ---------------------------------------------------
echo ""
success "Setup complete! Next steps:"
echo ""
echo "  1. Activate the virtual environment:"
echo "       source ${VENV_DIR}/bin/activate"
echo ""
echo "  2. Start the dev stack:"
echo "       make dev-up"
echo ""
echo "  3. Upload documents to MinIO:"
echo "       make upload-data"
echo ""
echo "  4. Run the document ingestion pipeline (extract → embed → index):"
echo "       make run-pipeline"
echo ""
echo "  5. Start the React frontend (in a separate terminal):"
echo "       make frontend          # http://localhost:3002"
echo ""
echo "  6. (Optional) Start monitoring stack (Kibana, Grafana, Attu):"
echo "       make dev-up PROFILES=monitoring"
echo ""
