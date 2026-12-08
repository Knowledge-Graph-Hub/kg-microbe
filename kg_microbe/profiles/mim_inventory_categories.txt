"""Check the source-specific evidence for declared material inventory categories."""

import re
from datetime import datetime

REACTION_CATEGORY = "BIOCHEMICAL_REACTION_SUBSTRATE"
REACTION_ACTION = "RECORDED_REACTION_INPUT_CATEGORY"
EVIDENCE_FIELD = "inventory_category_evidence"


def validate_inventory_categories(record: dict) -> None:
    """Require a typed source event for each selected reaction-input category."""
    categories = record.get("inventory_categories", [])
    if not isinstance(categories, list) or any(c != REACTION_CATEGORY for c in categories):
        raise ValueError("inventory_categories must contain recognized categories")
    if len(set(categories)) != len(categories):
        raise ValueError("inventory_categories must not repeat a category")
    history = record.get("curation_history", [])
    if not isinstance(history, list):
        if categories:
            raise ValueError("inventory_categories requires curation history")
        return
    recorded = False
    for event in history:
        if not isinstance(event, dict):
            continue
        if event.get("action") != REACTION_ACTION:
            if EVIDENCE_FIELD in event:
                raise ValueError(f"{EVIDENCE_FIELD} requires action {REACTION_ACTION}")
            continue
        curator = event.get("curator")
        if not isinstance(curator, str) or not curator.strip():
            raise ValueError(f"{REACTION_ACTION} requires a named curator")
        timestamp = event.get("timestamp")
        if not isinstance(timestamp, str) or not re.fullmatch(
            r"20[0-9]{2}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?",
            timestamp,
        ):
            raise ValueError(f"{REACTION_ACTION} requires an ISO date-time in timestamp")
        try:
            datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", timestamp))
        except ValueError as exc:
            raise ValueError(f"{REACTION_ACTION} has an invalid timestamp") from exc
        evidence = event.get(EVIDENCE_FIELD)
        if not isinstance(evidence, dict) or set(evidence) != {
            "category",
            "source",
            "source_role",
            "source_material_id",
            "source_evidence_sha256",
            "identity_evidence_sha256",
        }:
            raise ValueError(f"{REACTION_ACTION} requires a complete {EVIDENCE_FIELD}")
        if (
            evidence["category"] != REACTION_CATEGORY
            or evidence["source"] != "Rhea"
            or evidence["source_role"] != "reaction_input"
        ):
            raise ValueError("Reaction-input evidence must declare its category, source and role")
        source_id = evidence["source_material_id"]
        if not isinstance(source_id, str) or not re.fullmatch(r"CHEBI:[1-9][0-9]*", source_id):
            raise ValueError("Reaction-input evidence requires a source ChEBI material ID")
        for field in ("source_evidence_sha256", "identity_evidence_sha256"):
            digest = evidence[field]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"Reaction-input evidence requires a lowercase SHA-256 in {field}")
        if record.get("mapping_status") == "MAPPED" and REACTION_CATEGORY in categories:
            mapping = record.get("ontology_mapping")
            if isinstance(mapping, dict) and mapping.get("mapping_quality") == "EXACT_MATCH":
                exact_id = mapping.get("ontology_id")
            elif not mapping:
                exact_id = record.get("identifier")
            else:
                exact_id = None
            if (
                isinstance(exact_id, str)
                and exact_id.startswith("CHEBI:")
                and exact_id != source_id
            ):
                raise ValueError(
                    "Reaction-input material differs from the owner's exact ChEBI identity"
                )
        recorded = True
    if REACTION_CATEGORY in categories and not recorded:
        raise ValueError(f"{REACTION_CATEGORY} requires a {REACTION_ACTION} evidence event")
