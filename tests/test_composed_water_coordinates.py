"""Check the disjoint native cohorts and compatibility of the opt-in KG-Microbe profiles."""

from types import SimpleNamespace

import pytest

from kg_microbe import ingredient_release_acceptance as gate
from kg_microbe.transform import transform
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


def documents(monkeypatch, change=None):
    """Enroll artificial 118- and five-position claims so semantic checks have real work to do."""
    original = {"compound_id": 4, "token": "fixture"}
    original_sha = content_sha256(canonical_json(original))
    sources = {key: {"sha256": content_sha256(key.encode())} for key in water.ORIGINAL_ROLES}
    sources["owner"] = {"sha256": water.OWNER_SHA}
    sources["registry"] = {"sha256": "f" * 64}
    frozen = []
    snapshots = {role: sources[name] for name, role in water.ORIGINAL_ROLES.items()}
    for extra in (False, True):
        selected = set(range(118, 123)) if extra else set(range(118))
        if extra and change == "overlap":
            selected = {0, 119, 120, 121, 122}
        rows = []
        for i in range(3958):
            rows.append(
                {
                    "coordinate": f"mediadive.solution:1#recipe/{i + 1}",
                    "source_row_sha256": original_sha,
                    "source_context_sha256": f"{i:064x}",
                    "medium_detail_copies": 1,
                    "disposition": "SUPPORTED" if i in selected else "OPEN",
                    "scope": "SELECTED" if i in selected else "OPEN",
                    "owner_id": water.NATIVE_OWNER if i in selected else None,
                }
            )
        doc = {
            "coverage": rows,
            "source_id": water.SOURCE,
            "source_inputs": dict(sources),
            "final_mapping": {"owner_assertions": []},
        }
        if extra and change == "context":
            rows[-1]["source_context_sha256"] = "a" * 64
        if extra and change == "population":
            rows.pop()
        if extra and change == "registry":
            doc["source_inputs"]["registry"] = {"sha256": "b" * 64}
        if extra and change == "owner":
            rows[118]["owner_id"] = "MIM:0000001"
        if extra and change == "hold":
            doc["final_mapping"]["owner_assertions"].append("changed")
        claims = [
            {**r, "source_id": water.SOURCE, "graph_id": water.OWNER, "scope": "listed_source_coordinate"}
            for r in rows
            if r["disposition"] == "SUPPORTED"
        ]
        data = canonical_json(doc)
        prefix = "ADDITIONAL_" if extra else ""
        monkeypatch.setattr(water, prefix + "CLAIMS_SHA", content_sha256(canonical_json(claims)))
        monkeypatch.setattr(water, prefix + "COVERAGE_SHA", content_sha256(data))
        snapshots[water.ADDITIONAL_ROLE if extra else water.ROLE] = {"sha256": content_sha256(data)}
        frozen.append(data)
    return original, frozen, snapshots


@pytest.mark.parametrize("change", ["overlap", "context", "population", "registry", "owner", "hold"])
def test_composition_rejects_conflicting_individually_enrolled_products(monkeypatch, change):
    """Reject conflicts even if both inputs pass their own content and consumer checks."""
    _, (prior, additional), snapshots = documents(monkeypatch, change)
    with pytest.raises(SourceFinalizationRequired):
        water.positions(prior, snapshots, additional_data=additional)


def test_composition_preserves_earlier_claims_and_complete_open_remainder(monkeypatch):
    """Resolve both finite claim sets and keep the remaining provider endpoints."""
    raw, (prior, additional), snapshots = documents(monkeypatch)
    rows = water.positions(prior, snapshots, additional_data=additional)
    assert [target for _, target in rows.values()].count(water.OWNER) == 123
    assert len(rows) == 3958
    control = water.positions(prior)
    with pytest.raises(SourceFinalizationRequired, match="declaration and bytes"):
        water.positions(prior, snapshots)
    with pytest.raises(SourceFinalizationRequired, match="declaration and bytes"):
        water.positions(
            prior, {k: v for k, v in snapshots.items() if k != water.ADDITIONAL_ROLE}, additional_data=additional
        )
    writer = SimpleNamespace(_reviewed_water_positions=rows)
    for i, target in ((1, water.OWNER), (119, water.OWNER), (124, water.SOURCE)):
        assert (
            MediaDiveTransform.standardize_compound_id(
                writer,
                "4",
                "Distilled water",
                source_record=raw,
                source_assertion_id=f"mediadive.solution:1#recipe/{i}",
            )
            == target
        )
    assert control["mediadive.solution:1#recipe/119"][1] == water.SOURCE
    assert gate.SOURCE_PROFILES[gate.COMBINED_COORDINATE_PROFILE] == water.COMBINED_PROFILE
    assert gate.SOURCE_PROFILES[gate.COORDINATE_PROFILE] == water.PROFILE
    with pytest.raises(SourceFinalizationRequired):
        water.positions(additional, snapshots, additional_data=prior)
    with pytest.raises(SourceFinalizationRequired):
        water.read_recorded(water.PROFILE, snapshots, None)
    with pytest.raises(SourceFinalizationRequired):
        water.read_recorded(
            water.COMBINED_PROFILE, {k: v for k, v in snapshots.items() if k != water.ADDITIONAL_ROLE}, None
        )


@pytest.mark.parametrize(
    ("profile", "prior", "additional"),
    [
        (water.PROFILE, "first", "second"),
        (water.COMBINED_PROFILE, "first", None),
        (water.COMBINED_PROFILE, None, "second"),
        (None, None, "second"),
    ],
)
def test_ordinary_transform_refuses_missing_and_unselected_water_files(profile, prior, additional):
    """Refuse inconsistent operator choices before preflight or source activity."""
    with pytest.raises(ValueError):
        transform(
            None,
            None,
            ["mediadive"],
            reviewed_mediadive_ingredient=profile,
            reviewed_mediadive_coordinate_coverage=prior,
            reviewed_mediadive_additional_coordinate_coverage=additional,
        )
