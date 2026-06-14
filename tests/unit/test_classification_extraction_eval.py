from __future__ import annotations

from scripts.run_classification_evaluation import evaluate_extraction_tasks
from src.services.elibrary import entity_extractor


def test_missing_default_model_path_falls_back_to_repo_id():
    assert (
        entity_extractor._resolve_model_name("/missing/gliner/model", "namespace/model")
        == "namespace/model"
    )


def test_container_model_path_resolves_to_repo_models_dir():
    resolved = entity_extractor._resolve_model_name(
        "/models/NAMAA-Space/gliner_arabic-v2.1",
        "NAMAA-Space/gliner_arabic-v2.1",
    )

    assert resolved.endswith("models/NAMAA-Space/gliner_arabic-v2.1")


def test_entity_eval_skips_metrics_when_ner_model_unavailable(monkeypatch):
    monkeypatch.setattr(entity_extractor, "_GLINER_MAX_CHARS", 2000)
    monkeypatch.setattr(entity_extractor, "_select_model_name", lambda _text: "missing-model")
    monkeypatch.setattr(entity_extractor, "extract_entities", lambda _text: [])
    monkeypatch.setattr(entity_extractor, "_ner_unavailable", {"missing-model"})

    result = evaluate_extraction_tasks(
        "Audit Committee reviewed the report.",
        {"gold_entities": ["Audit Committee"], "gold_keywords": []},
        keyword_k=10,
        run_ner=True,
        run_keywords=False,
    )

    assert result["entities_pred"] == []
    assert result["entity_precision"] is None
    assert result["entity_recall"] is None
    assert result["entity_f1"] is None


def test_entity_eval_scores_when_ner_model_is_available(monkeypatch):
    monkeypatch.setattr(entity_extractor, "_GLINER_MAX_CHARS", 2000)
    monkeypatch.setattr(entity_extractor, "_select_model_name", lambda _text: "available-model")
    monkeypatch.setattr(entity_extractor, "extract_entities", lambda _text: ["Audit Committee"])
    monkeypatch.setattr(entity_extractor, "_ner_unavailable", set())

    result = evaluate_extraction_tasks(
        "Audit Committee reviewed the report.",
        {"gold_entities": ["Audit Committee"], "gold_keywords": []},
        keyword_k=10,
        run_ner=True,
        run_keywords=False,
    )

    assert result["entity_precision"] == 1.0
    assert result["entity_recall"] == 1.0
    assert result["entity_f1"] == 1.0
