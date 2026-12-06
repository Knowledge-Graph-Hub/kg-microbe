"""Check selected original-position KGM identity review policy independently of the scientific producer."""

from copy import deepcopy

import pytest

from kg_microbe.original_ingredient_subset import CAPABILITIES, INVENTORY, REVIEWED, _selected


def example():
    """Prepare signed metadata and a selected original coordinate without any provider content."""
    source, target, primary, skeptic = REVIEWED[5368]
    science = {
        "capability": "reviewed-original-source-subset-v1",
        "source": {"nodes_sha256": INVENTORY[0], "occurrences_sha256": INVENTORY[1]},
    }
    manifest = {
        "semantic_status": "REVIEWED_SUBSET_CANDIDATE_ONLY",
        "production_authorized": False,
        "required_capabilities": sorted(CAPABILITIES),
        "coverage": {
            "source_entities": 5514,
            "source_occurrences": 215825,
            "reviewed_positions": [5368],
            "reviewed_entities": 1,
            "reviewed_occurrences": 1,
        },
        "inputs": {"p": primary, "s": skeptic},
    }
    occurrence = {"row": {"assembly_original_table": "kg", "provider": "mediadive", "kind": "raw_solution_recipe"}}
    case = {
        "payload": {"source_position": 5368, "source_id": source, "occurrences": [occurrence]},
        "payload_sha256": target,
        "primary": {"reference": {"path": "p"}},
        "skeptic": {"reference": {"path": "s"}},
    }
    return science, manifest, [case]


def test_explicit_signed_scope():
    """Require the exact original source, native target, individually reviewed report pair and conservation."""
    science, manifest, decisions = example()
    _selected(science, manifest, decisions)
    for key, value in (
        ("production_authorized", True),
        ("semantic_status", "REVIEWED_CANDIDATE_ONLY"),
        ("required_capabilities", sorted(CAPABILITIES)[:-1]),
    ):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, key: value}, decisions)
    for key, value in (("source_entities", 1), ("reviewed_occurrences", 2), ("reviewed_positions", [1])):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, "coverage": {**manifest["coverage"], key: value}}, decisions)
    altered = deepcopy(decisions)
    altered[0]["payload"]["source_id"] = "culturemech.medium:1"
    with pytest.raises(ValueError):
        _selected(science, manifest, altered)
    altered = deepcopy(decisions)
    altered[0]["payload"]["occurrences"][0]["row"]["provider"] = "culturemech"
    with pytest.raises(ValueError):
        _selected(science, manifest, altered)
    for key in ("p", "s"):
        with pytest.raises(ValueError):
            _selected(science, {**manifest, "inputs": {**manifest["inputs"], key: "0" * 64}}, decisions)
