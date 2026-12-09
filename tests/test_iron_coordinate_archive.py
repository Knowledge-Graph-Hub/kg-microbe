"""Test the portable source and exact-mapping evidence against real tar and loose graph members."""

import copy
from pathlib import Path

import pytest

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import package_qualifications
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as jcm
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_composed_water_archive import source as water_source_fixture
from tests.test_composed_water_archive import synthetic_products as native_water_fixture
from tests.test_iron_coordinates import iron_fixture

water_source = water_source_fixture
synthetic_products = native_water_fixture


@pytest.fixture
def archive_input(tmp_path, monkeypatch, water_source):
    """Add the two independently enrolled iron inputs to an authenticated two-cohort water source."""
    source, water_row = water_source
    source["reviewed_ingredient_profile"] = iron.PROFILE
    coverage, release, originals = iron_fixture(monkeypatch)
    # Compose the two independently made fixtures over one provider and registry acquisition.
    iron_doc = read_json(coverage)
    shared = {role: dict(iron_doc["source_inputs"][role]) for role in water.ORIGINAL_ROLES}
    for role in ("registry", "lifecycle"):
        shared[role] = {"sha256": content_sha256(role.encode())}
    iron_doc["source_inputs"].update(shared)
    coverage = canonical_json(iron_doc)
    monkeypatch.setattr(iron, "COVERAGE_SHA", content_sha256(coverage))
    for field, pin in (
        ("water_coordinate_coverage", "COVERAGE_SHA"),
        ("additional_water_coordinate_coverage", "ADDITIONAL_COVERAGE_SHA"),
    ):
        path = Path(source[field]["path"])
        water_doc = read_json(path.read_bytes())
        water_doc["source_inputs"].update(shared)
        path.write_bytes(canonical_json(water_doc))
        source[field].update(file_identity(path))
        monkeypatch.setattr(water, pin, source[field]["sha256"])
    for field, body in (("iron_coordinate_coverage", coverage), ("iron_mapping_release", release)):
        path = tmp_path / "inputs" / field
        path.write_bytes(body)
        source[field] = {"path": str(path), **file_identity(path)}
    return source, water_row, originals


@pytest.mark.parametrize("role", ["solutions", "compounds", "media_detailed", "registry", "lifecycle"])
def test_refuses_independently_enrolled_products_from_different_shared_inputs(
    tmp_path, monkeypatch, archive_input, role
):
    """Even independently authenticated acquisitions must agree on the provider and permanent-ID files."""
    source, _, _ = archive_input
    ref = source["iron_coordinate_coverage"]
    path = Path(ref["path"])
    body = read_json(path.read_bytes())
    body["source_inputs"][role]["sha256"] = "0" * 64
    path.write_bytes(canonical_json(body))
    ref.update(file_identity(path))
    monkeypatch.setattr(iron, "COVERAGE_SHA", ref["sha256"])
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(SourceFinalizationRequired, match="different " + role):
        package_qualifications([source], out, "kg")
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("fault", ["missing-coverage", "missing-release", "swapped", "downgraded"])
def test_rejects_incomplete_or_downgraded_iron_snapshot_before_writing(tmp_path, archive_input, fault):
    """Never emit partial qualification files for an incomplete or differently enrolled source."""
    source, _, _ = archive_input
    if fault == "missing-coverage":
        del source["iron_coordinate_coverage"]
    elif fault == "missing-release":
        del source["iron_mapping_release"]
    elif fault == "swapped":
        source["iron_mapping_release"] = source["iron_coordinate_coverage"]
    else:
        source["reviewed_ingredient_profile"] = water.COMBINED_PROFILE
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(SourceFinalizationRequired):
        package_qualifications([source], out, "kg")
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("compressed", [True, False])
def test_ordinary_archive_requires_separate_source_decision_and_exact_mapping(tmp_path, archive_input, compressed):
    """Exercise all 409 physical iron occurrences and the prior native water and stock checks."""
    source, water_row, originals = archive_input
    out = tmp_path / "out"
    out.mkdir()
    members, identities, qualifications = package_qualifications([source], out, "kg")
    descriptor = qualifications[0]["reviewed_ingredient"]
    coverage = descriptor["iron_coordinates"]["file"]
    release = descriptor["iron_mapping_release"]["file"]
    assert descriptor["iron_coordinates"] == {
        "file": "kg_mim_iron_coordinate_coverage.json",
        "sha256": iron.COVERAGE_SHA,
        "consumer_claims_sha256": iron.CLAIMS_SHA,
    }
    assert descriptor["iron_mapping_release"] == {
        "file": "kg_mim_iron_mapping_release.tar.gz",
        "sha256": iron.RELEASE_SHA,
        "supported_mapping_row_sha256": iron.ROW_SHA,
    }
    assert identities[coverage] == file_identity(out / coverage)
    assert identities[release] == file_identity(out / release)
    nodes, edges = out / "kg_nodes.tsv", out / "kg_edges.tsv"
    nodes.write_text(
        f"id\tname\n{jcm.OWNER}\t{jcm.NAME}\n{water.OWNER}\t{water.NAME}\n{iron.EXTERNAL}\tsynthetic iron\n"
    )
    lines = ["subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n"]

    def graph_row(locator, endpoint, original):
        """Build one physical source coordinate with its literal synthetic original."""
        parent = locator.split("#")[0]
        return f"{parent}\tbiolink:has_part\t{endpoint}\t{locator}\t" + canonical_json(original).decode() + "\n"

    lines.extend(
        graph_row(f"mediadive.solution:1#recipe/{i + 1}", water.OWNER if i < 123 else water.SOURCE, water_row)
        for i in range(3958)
    )
    lines.extend(graph_row(locator, iron.EXTERNAL, original) for locator, original in sorted(originals.items()))
    edges.write_text("".join(lines))
    files = [*members, nodes, edges]
    provenance = {
        "source_finalization": {"required": True, "diagnostic_opt_out": False},
        "source_qualifications": qualifications,
    }
    dest = out / ("graph.tar.gz" if compressed else "kg_manifest.json")
    write, verify = (
        (write_graph_archive, jcm.verify_archive) if compressed else (write_loose_manifest, jcm.verify_loose)
    )
    write(dest, files, provenance)
    verify(dest, "kg", iron.PROFILE)
    with pytest.raises(SourceFinalizationRequired):
        verify(dest, "kg", water.COMBINED_PROFILE)

    for fault in (
        "wrong-source-pin",
        "wrong-exact-row",
        "downgrade",
        "changed-mapping",
        "changed-coverage",
        "absent-final-graph-position",
        "open-position-redirected-to-mim",
        "open-position-redirected-to-other-chemical",
    ):
        documents = copy.deepcopy(provenance)
        selected = documents["source_qualifications"][0]["reviewed_ingredient"]
        if fault == "wrong-source-pin":
            selected["iron_coordinates"]["consumer_claims_sha256"] = "0" * 64
        elif fault == "wrong-exact-row":
            selected["iron_mapping_release"]["supported_mapping_row_sha256"] = "0" * 64
        elif fault == "downgrade":
            selected["profile"] = water.COMBINED_PROFILE
            del selected["iron_coordinates"], selected["iron_mapping_release"]
        elif fault in {"changed-coverage", "changed-mapping"}:
            path = out / (release if fault == "changed-mapping" else coverage)
            earlier = path.read_bytes()
            path.write_bytes(earlier + b"changed")
        elif fault == "absent-final-graph-position":
            edges.write_text("".join(lines[:-1]))
        else:
            final_locator = max(originals)
            alternate = iron.OWNER if fault == "open-position-redirected-to-mim" else "CHEBI:26710"
            changed = graph_row(final_locator, alternate, originals[final_locator])
            edges.write_text("".join([*lines[:-1], changed]))
        write(dest, files, documents)
        reason = "iron endpoint differs" if fault.startswith("open-position-") else None
        with pytest.raises(SourceFinalizationRequired, match=reason):
            verify(dest, "kg")
        if fault in {"changed-coverage", "changed-mapping"}:
            path.write_bytes(earlier)
        elif fault == "absent-final-graph-position" or fault.startswith("open-position-"):
            edges.write_text("".join(lines))
