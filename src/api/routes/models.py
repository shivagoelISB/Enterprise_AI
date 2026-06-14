"""Models discovery — exposes the LLMs currently pulled into Ollama."""

from fastapi import APIRouter

from src.services.llm.ollama_adapter import LLM_MODEL, list_models

router = APIRouter(prefix="/api/models", tags=["Models"])


@router.get("/")
async def get_models() -> dict:
    """Return all model ids available in the on-prem Ollama instance and the server default."""
    available = list_models()
    return {
        "models": available,
        "default": LLM_MODEL if LLM_MODEL in available else (available[0] if available else None),
    }
