"""Exercise independently registered material scopes across two physical input manifest versions."""

from dataclasses import asdict, replace
from importlib.resources import files

import pytest

from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive import reviewed_ingredient
from kg_microbe.transform_utils.mediadive.mediadive import MediaDiveTransform
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_iron_coordinates import iron_fixture
from tests.test_material_coordinates import material_fixture


def enrolled_fixture(tmp_path, monkeypatch, conflict=False):
    """Package two synthetic held assertions in separate native archives for the same mapping edition."""
    first_version = files("kg_microbe").joinpath("profiles", roster.RESOURCE).read_bytes()
    spec = roster.registered()
    package = tmp_path / "profiles"
    package.mkdir()
    (package / roster.RESOURCE).write_bytes(first_version)
    iron_coverage, iron_archive, _ = iron_fixture(monkeypatch)
    original_enrollment = material.MATERIAL
    source_entries, bodies, originals = [], {}, []
    del spec["artifacts"][material.ROLE]
    for ordinal in (1, 2):
        enrollment = replace(
            original_enrollment,
            native_owner=f"MIM:0008{ordinal:03d}",
            compound_id=900 + ordinal,
            owner_sha=content_sha256(str(ordinal).encode()),
            total=2,
            selected=1,
            name=f"Fixture material {ordinal}",
            baseline_endpoint=f"fixture:material_{ordinal}",
            held={**original_enrollment.held, "object": f"fixture:material_{ordinal}", "position": 3000 + ordinal},
        )
        monkeypatch.setattr(material, "MATERIAL", enrollment)
        _, archive, raw, rows = material_fixture(monkeypatch, iron_coverage, iron_archive)
        native = read_json(raw)
        role = f"{roster.MATERIAL_ROLE}_{ordinal}"
        archive_role = roster.SHARED_RELEASE if ordinal == 1 else f"{roster.MATERIAL_RELEASE}second"
        coverage_rows = native["coverage"]
        for item in coverage_rows:
            old = item["coordinate"]
            new = old if ordinal == 1 or conflict else old.replace("11000", "12000")
            item["coordinate"] = new
            originals.append((ordinal, new, rows[old], item["scope"]))
        claim = {
            **coverage_rows[0],
            "source_id": enrollment.source_id,
            "graph_id": enrollment.graph_owner,
            "scope": "listed_source_coordinate",
        }
        data = canonical_json(native)
        source_entries.append({"role": role, "release_role": archive_role, **asdict(material.MATERIAL)})
        spec["artifacts"][role] = {
            "filename": f"material{ordinal}.json",
            "sha256": content_sha256(data),
            "source_archive_sha256": content_sha256(archive),
            "claims_sha256": content_sha256(canonical_json([claim])),
        }
        spec["artifacts"][archive_role] = {"filename": f"reviewed{ordinal}.tar.gz", "sha256": content_sha256(archive)}
        bodies[role], bodies[archive_role] = data, archive
    spec["materials"] = source_entries
    source = read_json(bodies[source_entries[0]["role"]])
    native_inputs = source["source_inputs"]
    spec["provider_inputs"] = {key: native_inputs[key]["sha256"] for key in spec["provider_inputs"]}
    spec["release"].update(
        {
            key + "_sha256": native_inputs[key]["sha256"]
            for key in ("archive", "registry", "canonical", "mapping_review", "lifecycle")
        }
    )
    spec["release"]["manifest_sha256"] = source["final_mapping"]["manifest_sha256"]
    for role, artifact in spec["artifacts"].items():
        if role not in bodies:
            data = canonical_json({"source_inputs": native_inputs, "final_mapping": source["final_mapping"]})
            artifact["sha256"] = content_sha256(data)
            artifact["source_archive_sha256"] = spec["release"]["archive_sha256"]
            bodies[role] = data
    data = canonical_json(spec)
    version = "reviewed_ingredient_inputs_fixture.json"
    (package / version).write_bytes(data)
    index = {content_sha256(first_version): roster.RESOURCE, content_sha256(data): version}
    (package / roster.INDEX).write_bytes(canonical_json({"schema_version": 1, "versions": index}))
    monkeypatch.setattr(roster, "files", lambda _: tmp_path)
    selection = tmp_path / "selected"
    selection.mkdir()
    path = selection / "selection.json"
    path.write_bytes(data)
    for role, body in bodies.items():
        (selection / spec["artifacts"][role]["filename"]).write_bytes(body)
    bodies[roster.ROLE] = data
    return spec, path, bodies, originals


def test_two_versions_and_two_independent_materials(tmp_path, monkeypatch):
    """Read two genuine-shaped archived holds and route each original source by its own selected coordinate."""
    spec, path, bodies, originals = enrolled_fixture(tmp_path, monkeypatch)
    before = roster.registered()
    assert len(before["materials"]) == 1
    assert len(roster.registered(content_sha256(path.read_bytes()))["materials"]) == 2
    assert set(roster.artifact_paths(path)) == set(spec["artifacts"])
    producer = MediaDiveTransform.__new__(MediaDiveTransform)
    producer.output_dir = tmp_path
    producer.reviewed_ingredient_profile = roster.PROFILE
    producer.reviewed_ingredient_manifest_path = path
    producer._consumed_input_snapshots = {
        "mediadive_" + key: {"sha256": value} for key, value in spec["provider_inputs"].items()
    }
    positions = material.load(producer)
    roster.load(producer)
    producer._reviewed_material_positions = positions
    archived = reviewed_ingredient.material_evidence(bodies)
    for ordinal, key, raw, scope in originals:
        entry = spec["materials"][ordinal - 1]
        member = archived.for_source("mediadive.ingredient:" + str(entry["compound_id"]))
        expected = member.enrollment.graph_owner if scope == "SELECTED" else member.enrollment.baseline_endpoint
        assert member.target(key, raw) == expected
        assert (
            producer.standardize_compound_id(
                str(raw["compound_id"]), raw["compound"], source_record=raw, source_assertion_id=key
            )
            == expected
        )
    assert len(positions.enrollments()) == 2 and len(positions.keys()) == 4
    declarations = reviewed_ingredient.ingredient_artifacts(roster.PROFILE, "kg", content_sha256(path.read_bytes()))
    assert set(declarations) == set(bodies) and len({item[2]["file"] for item in declarations.values()}) == len(bodies)
    assert roster.registered() == before


def test_conflicting_coordinates_from_distinct_materials(tmp_path, monkeypatch):
    """Reject a locator shared between two independently authenticated owners, including OPEN positions."""
    _, _, bodies, _ = enrolled_fixture(tmp_path, monkeypatch, conflict=True)
    with pytest.raises(SourceFinalizationRequired, match="overlapping enrolled"):
        reviewed_ingredient.material_evidence(bodies)
