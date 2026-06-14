"""Shared relationship labels and weights for asset lineage and KG edges."""

from __future__ import annotations

import re
from typing import Any

RELATIONSHIP_TYPES = {
    "discussed",
    "reviewed",
    "approved",
    "rejected",
    "requested_creation",
    "created_from",
    "follow_up_for",
    "references",
    "summarizes",
    "supersedes",
    "derived_from",
    "evidence_for",
    "related_to",
    "co_occurs_with",
}

RELATIONSHIP_TYPE_WEIGHTS = {
    "created_from": 0.98,
    "requested_creation": 0.95,
    "approved": 0.93,
    "rejected": 0.90,
    "evidence_for": 0.88,
    "summarizes": 0.86,
    "supersedes": 0.84,
    "reviewed": 0.82,
    "discussed": 0.78,
    "references": 0.72,
    "derived_from": 0.70,
    "follow_up_for": 0.68,
    "related_to": 0.55,
    "co_occurs_with": 0.40,
}


def normalize_relationship_type(value: Any) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return normalized if normalized in RELATIONSHIP_TYPES else "related_to"


def relationship_type_weight(relationship_type: str) -> float:
    return RELATIONSHIP_TYPE_WEIGHTS.get(normalize_relationship_type(relationship_type), 0.50)


def relationship_label(value: str) -> str:
    return normalize_relationship_type(value).replace("_", " ")


def infer_asset_relationship_from_text(text: str, *, fallback: str = "discussed") -> str:
    """Infer an asset-lineage relationship from meeting/document evidence text."""
    folded = text.casefold()
    if re.search(r"\b(reject|rejected|declined|blocked|not approved)\b", folded):
        return "rejected"
    if re.search(r"\b(approve|approved|accepted|signed off|sign-off|signoff)\b", folded):
        return "approved"
    if re.search(r"\b(create|draft|prepare|produce|generate|write|new brief|new document)\b", folded):
        return "requested_creation"
    if re.search(r"\b(review|reviewed|audit|audited|evaluate|evaluated|checked)\b", folded):
        return "reviewed"
    if re.search(r"\b(follow[- ]?up|next action|action item|open item)\b", folded):
        return "follow_up_for"
    if re.search(r"\b(reference|referenced|cited|attach|attached|include)\b", folded):
        return "references"
    if re.search(r"\b(summary|summarize|summarises|summarizes|condense|readout)\b", folded):
        return "summarizes"
    if re.search(r"\b(derive|derived|based on|created from|source material)\b", folded):
        return "derived_from"
    if re.search(r"\b(evidence|proof|supporting material|substantiates)\b", folded):
        return "evidence_for"
    if re.search(r"\b(discuss|discussed|talked about|covered)\b", folded):
        return "discussed"
    return fallback


def infer_entity_relationship(
    subject: dict[str, Any],
    object_: dict[str, Any],
    sentence: str,
) -> str:
    """Choose a more specific KG relation for entity co-occurrence fallback edges."""
    text = sentence.casefold()
    left_label = str(subject.get("label") or "").casefold()
    right_label = str(object_.get("label") or "").casefold()

    if re.search(r"\b(approve|approved|sign-off|signoff|accepted)\b", text):
        return "approves"
    if re.search(r"\b(review|reviewed|audit|audited|checked|evaluated)\b", text):
        return "reviews"
    if re.search(r"\b(reference|referenced|cited|attach|attached)\b", text):
        return "references"
    if re.search(r"\b(own|owns|owned by|owner|assigned to|responsible)\b", text):
        return "owns"
    if re.search(r"\b(link|links|linked|maps|mapping|ties)\b", text):
        return "linked to"
    if re.search(r"\b(support|supports|enables|drives)\b", text):
        return "supports"
    if re.search(r"\b(track|tracked|records|recorded)\b", text):
        return "tracks"
    if re.search(r"\b(host|hosts|hosted at|located at)\b", text) or "location" in {left_label, right_label}:
        return "located at"
    if "regulation" in {left_label, right_label} or "law" in {left_label, right_label}:
        return "governed by"
    if re.search(r"\b(evidence|proof|substantiates|verif(?:y|ied|ies))\b", text):
        return "evidence for"
    if left_label == "person" and right_label in {"organization", "product", "technology"}:
        return "works on"
    if "technology" in {left_label, right_label} or "product" in {left_label, right_label}:
        return "uses"
    if "event" in {left_label, right_label} or "date" in {left_label, right_label}:
        return "scheduled for"
    return "co-occurs with"
