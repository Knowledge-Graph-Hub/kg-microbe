"""Exercise permanent-material credit and the native held assertion in the original-ingredient census."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256


def test_material_owner_credit_is_limited_to_scientifically_reviewed_coordinates():
    """A source may retain open external endpoints alongside its reviewed permanent owner."""
    enrollment = material.MATERIAL
    original = {"a": {"compound_id": 16}, "b": {"compound_id": 16}, "c": {"compound_id": 17}}
    actual = {"a": enrollment.graph_owner, "b": enrollment.baseline_endpoint, "c": enrollment.graph_owner}
    exact = {(enrollment.graph_owner, enrollment.baseline_endpoint)}
    positions = material.Positions(
        enrollment, {key: (content_sha256(canonical_json(original[key])), key == "a") for key in ("a", "b")}
    )
    summary, rows = gate.summarize(original, actual, {}, exact, material_positions=positions)
    assert summary["occurrences_by_identity_evidence"] == {
        "reviewed_permanent_mim": 1,
        "reviewed_exact_same_material": 0,
        "missing_current_source_identity_review": 2,
    }
    assert summary["source_ids_fully_accepted"] == 0
    assert {row["endpoint"] for row in rows if row["identity_evidence"] == "reviewed_permanent_mim"} == {
        enrollment.graph_owner
    }
    prior, _ = gate.summarize(original, actual, {}, exact)
    assert prior["occurrences_by_identity_evidence"]["missing_current_source_identity_review"] == 3
    for key, alternate in (("a", enrollment.baseline_endpoint), ("b", enrollment.graph_owner)):
        with pytest.raises(material.SourceFinalizationRequired, match="different endpoint"):
            gate.summarize(original, {**actual, key: alternate}, {}, exact, material_positions=positions)


@pytest.mark.parametrize(
    "fault", [None, "manifest", "release", "owner", "missing_owner", "admitted_external", "row_label", "position"]
)
def test_material_census_requires_its_own_selected_registry_and_withheld_row(monkeypatch, fault):
    """Check the independent registry before validating all three native mapping tables."""
    enrollment = material.MATERIAL
    assert gate.SOURCE_PROFILES[gate.MATERIAL_COORDINATE_PROFILE] == material.PROFILE
    manifest = gate.iron.MANIFEST_SHA
    row = {
        "subject_id": enrollment.native_owner,
        "predicate_id": enrollment.held["predicate"],
        "object_id": enrollment.held["object"],
        "object_label": "synthetic reviewed material",
    }
    held = {**enrollment.held, "sha256": content_sha256(canonical_json(row))}
    monkeypatch.setattr(material, "MATERIAL", replace(enrollment, held=held))
    decision = {
        **row,
        "row_sha256": held["sha256"],
        "disposition": held["disposition"],
        "source_position": str(held["position"] + (1 if fault == "position" else 0)),
        "owner_record_sha256": enrollment.owner_sha,
    }
    reviewed = SimpleNamespace(
        manifest_sha256="0" * 64 if fault == "manifest" else manifest,
        supported_rows=[],
        withheld_rows=[{**row, "object_label": "substituted"} if fault == "row_label" else row],
        disposition_rows=[decision],
    )
    receipt = {"release_sha256": "0" * 64 if fault == "release" else manifest}
    owners = {enrollment.native_owner: {"sha256": "1" * 64 if fault == "owner" else enrollment.owner_sha}}
    if fault == "missing_owner":
        owners.clear()
    exact = {(enrollment.graph_owner, enrollment.held["object"])} if fault == "admitted_external" else set()
    if fault in {"row_label", "position"}:
        with pytest.raises(material.SourceFinalizationRequired, match="changed complete withheld row or disposition"):
            gate.verify_material_registry(reviewed, owners, receipt, exact)
    elif fault:
        with pytest.raises(ValueError, match="material registry, owner or formal external hold"):
            gate.verify_material_registry(reviewed, owners, receipt, exact)
    else:
        gate.verify_material_registry(reviewed, owners, receipt, exact)
