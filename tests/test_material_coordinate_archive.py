"""Verify the physical archive enrollment of one permanent material alongside the water and iron profiles."""

import copy
from dataclasses import asdict
from pathlib import Path

import pytest

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import admitted_ingredient_selection, package_qualifications
from kg_microbe.transform_utils.mediadive import input_manifest as roster
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import material_coordinates as material
from kg_microbe.transform_utils.mediadive import reviewed_ingredient as reviewed
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri
from tests.test_iron_coordinate_archive import archive_input as iron_archive_fixture
from tests.test_iron_coordinate_archive import synthetic_products, water_source  # noqa: F401
from tests.test_material_coordinates import material_fixture

iron_archive = iron_archive_fixture


def select_registered_versions(tmp_path, monkeypatch, source):
    """Authenticate two distinct manifests in the same profile before packaging the first complete physical graph."""
    default = roster.registered()
    original = read_json(Path(source["material_coordinate_coverage"]["path"]).read_bytes())
    common = original["source_inputs"]
    release = default["release"]
    default["provider_inputs"] = {key: common[key]["sha256"] for key in default["provider_inputs"]}
    for key in ("archive", "canonical", "mapping_review", "registry", "lifecycle"):
        release[key + "_sha256"] = common[key]["sha256"]
    release["manifest_sha256"] = original["final_mapping"]["manifest_sha256"]
    default["materials"] = [{"role": material.ROLE, **asdict(material.MATERIAL)}]
    declarations = reviewed.ingredient_artifacts(material.PROFILE, "kg")
    readers = {
        water.ROLE: (water, "COVERAGE_SHA"),
        water.ADDITIONAL_ROLE: (water, "ADDITIONAL_COVERAGE_SHA"),
        iron.ROLE: (iron, "COVERAGE_SHA"),
        material.ROLE: (material, "COVERAGE_SHA"),
    }
    for role, (field, _, descriptor) in declarations.items():
        selected = source[field]
        path = Path(selected["path"])
        artifact = default["artifacts"][role]
        if role in readers:
            doc = read_json(path.read_bytes())
            for key in ("archive", "canonical", "mapping_review", "registry", "lifecycle"):
                doc["source_inputs"][key] = common[key]
            doc.setdefault("final_mapping", {}).update(
                {k: original["final_mapping"][k] for k in ("archive_sha256", "manifest_sha256")}
            )
            path.write_bytes(canonical_json(doc))
            selected.update(file_identity(path))
            module, attr = readers[role]
            monkeypatch.setattr(module, attr, selected["sha256"])
            artifact.update(
                claims_sha256=descriptor["consumer_claims_sha256"], source_archive_sha256=common["archive"]["sha256"]
            )
        artifact["sha256"] = selected["sha256"]
    supplier = tmp_path / "catalog"
    profiles = supplier / "profiles"
    profiles.mkdir(parents=True)
    versions = {}
    for i in (1, 2):
        spec = copy.deepcopy(default)
        spec["artifacts"][material.ROLE]["filename"] = f"material-version-{i}.json"
        body = canonical_json(spec)
        name = f"reviewed_ingredient_inputs_test{i}.json"
        (profiles / name).write_bytes(body)
        digest = content_sha256(body)
        versions[digest] = name
        if i == 1:
            path = tmp_path / "inputs" / "selection.json"
            path.write_bytes(body)
            source["ingredient_input_manifest"] = {"path": str(path), **file_identity(path)}
    (profiles / roster.INDEX).write_bytes(canonical_json({"schema_version": 1, "versions": versions}))
    monkeypatch.setattr(roster, "files", lambda _: supplier)
    source["reviewed_ingredient_profile"] = roster.PROFILE
    return digest


OWNER = "MIM.ingredient:0002661"
NAME = "Yeast extract"
EXTERNAL = "FOODON:03315426"


@pytest.fixture
def material_source(tmp_path, monkeypatch, iron_archive):
    """Enroll the two distinct decisions against a shared physical release and all common source inputs."""
    source, water_row, originals = iron_archive
    source["reviewed_ingredient_profile"] = material.PROFILE
    iron_path = Path(source["iron_coordinate_coverage"]["path"])
    release_path = Path(source["iron_mapping_release"]["path"])
    iron_bytes, release, native, material_rows = material_fixture(
        monkeypatch, iron_path.read_bytes(), release_path.read_bytes()
    )
    path = tmp_path / "inputs" / "material.json"
    for field, selected_path, body in (
        ("iron_coordinate_coverage", iron_path, iron_bytes),
        ("iron_mapping_release", release_path, release),
        ("material_coordinate_coverage", path, native),
    ):
        selected_path.write_bytes(body)
        source[field] = {"path": str(selected_path), **file_identity(selected_path)}
    selected = {row["coordinate"] for row in read_json(native)["coverage"] if row["disposition"] == "SUPPORTED"}
    assert len(material_rows) == 1876 and len(selected) == 27
    return source, water_row, originals, material_rows, selected


@pytest.mark.parametrize("role", ["solutions", "registry", "canonical", "mapping_review", "archive"])
def test_refuses_separately_pinned_material_product_with_different_source(tmp_path, monkeypatch, material_source, role):
    """Reject disagreement on the release, mapping basis, registry or original provider sources."""
    source, *_ = material_source
    ref = source["material_coordinate_coverage"]
    path = Path(ref["path"])
    doc = read_json(path.read_bytes())
    doc["source_inputs"][role]["sha256"] = "0" * 64
    path.write_bytes(canonical_json(doc))
    ref.update(file_identity(path))
    monkeypatch.setattr(material, "COVERAGE_SHA", ref["sha256"])
    directory = tmp_path / "stage"
    directory.mkdir()
    with pytest.raises(SourceFinalizationRequired, match="different " + role):
        package_qualifications([source], directory, "kg")
    assert list(directory.iterdir()) == []


@pytest.mark.parametrize("compressed", [True, False])
@pytest.mark.parametrize("select_manifest", [False, True])
def test_full_material_profile_portable_verification(
    tmp_path, monkeypatch, material_source, compressed, select_manifest
):
    """Read physical graph bytes, a shared release, three prior selections, and the separate material source."""
    source, water_row, iron_rows, material_rows, selected = material_source
    if select_manifest:
        other_digest = select_registered_versions(tmp_path, monkeypatch, source)
    directory = tmp_path / "stage"
    directory.mkdir()
    files, identities, qualification = package_qualifications([source], directory, "kg")
    descriptor = qualification[0]["reviewed_ingredient"]
    native_name = "kg_mim_material_coordinate_coverage.json"
    assert descriptor["material_coordinates"] == {
        "file": native_name,
        "sha256": material.COVERAGE_SHA,
        "consumer_claims_sha256": material.CLAIMS_SHA,
    }
    assert identities[native_name] == file_identity(directory / native_name)
    assert sum(file.suffix == ".gz" for file in files) == 1
    nodes, edges = directory / "kg_nodes.tsv", directory / "kg_edges.tsv"
    base_nodes = f"id\tname\n{reviewed.OWNER}\t{reviewed.NAME}\n{water.OWNER}\t{water.NAME}\n{OWNER}\t{NAME}\n"
    nodes.write_text(base_nodes)
    lines = ["subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n"]

    def edge(key, endpoint, row):
        """Format a literal graph row matching the selected source coordinate."""
        return f"{key.split('#')[0]}\tbiolink:has_part\t{endpoint}\t{key}\t{canonical_json(row).decode()}\n"

    for i in range(3958):
        lines.append(edge(f"mediadive.solution:1#recipe/{i + 1}", water.OWNER if i < 123 else water.SOURCE, water_row))
    lines.extend(edge(key, iron.EXTERNAL, original) for key, original in sorted(iron_rows.items()))
    for key in sorted(selected):
        lines.append(edge(key, OWNER, material_rows[key]))
    open_keys = sorted(material_rows.keys() - selected)
    for key in open_keys:
        lines.append(edge(key, EXTERNAL, material_rows[key]))
    edges.write_text("".join(lines))
    package_files = [*files, nodes, edges]
    provenance = {
        "source_finalization": {"diagnostic_opt_out": False, "required": True},
        "source_qualifications": qualification,
    }
    if compressed:
        artifact = directory / "graph.tar.gz"
        write, verify = write_graph_archive, reviewed.verify_archive
    else:
        artifact = directory / "kg_manifest.json"
        write, verify = write_loose_manifest, reviewed.verify_loose
    write(artifact, package_files, provenance)
    profile, digest = admitted_ingredient_selection([source])
    verify(artifact, "kg", profile, digest)
    if select_manifest:
        other = {**source, "ingredient_input_manifest": {"sha256": other_digest}}
        with pytest.raises(SourceFinalizationRequired, match="differs from the admitted source version"):
            verify(artifact, "kg", *admitted_ingredient_selection([other]))
        return
    with pytest.raises(SourceFinalizationRequired):
        verify(artifact, "kg", iron.PROFILE)

    for fault in (
        "downgrade",
        "missing-material",
        "replaced-material",
        "claim",
        "missing-node",
        "duplicate-node",
        "missing-coordinate",
        "open-promoted",
        "permanent-uri-alias",
        "permanent-uri-edge",
        "reversed-equivalence-iris",
    ):
        documents = copy.deepcopy(provenance)
        scope = documents["source_qualifications"][0]["reviewed_ingredient"]
        enrolled = list(package_files)
        raw = (directory / native_name).read_bytes()
        if fault == "downgrade":
            scope["profile"] = iron.PROFILE
            del scope["material_coordinates"]
        elif fault == "missing-material":
            enrolled.remove(directory / native_name)
        elif fault == "replaced-material":
            (directory / native_name).write_bytes(b"{}")
        elif fault == "claim":
            scope["material_coordinates"]["consumer_claims_sha256"] = "0" * 64
        elif fault == "missing-node":
            nodes.write_text(base_nodes.removesuffix(f"{OWNER}\t{NAME}\n"))
        elif fault == "duplicate-node":
            nodes.write_text(base_nodes + f"{OWNER}\t{NAME}\n")
        elif fault == "missing-coordinate":
            edges.write_text("".join(lines[:-1]))
        elif fault == "open-promoted":
            edges.write_text("".join([*lines[:-1], edge(open_keys[-1], OWNER, material_rows[open_keys[-1]])]))
        elif fault == "permanent-uri-alias":
            uri = stable_identifier_uri(material.MATERIAL.native_owner)
            nodes.write_text(base_nodes.replace("id\tname\n", "id\tname\tsame_as\n") + f"{EXTERNAL}\tExternal\t{uri}\n")
        else:
            uri = stable_identifier_uri(material.MATERIAL.native_owner)
            left, right = (
                (uri, EXTERNAL)
                if fault == "permanent-uri-edge"
                else (
                    "http://purl.obolibrary.org/obo/FOODON_03315426",
                    uri,
                )
            )
            edges.write_text("".join(lines) + f"{left}\tskos:exactMatch\t{right}\t\t\n")
        write(artifact, enrolled, documents)
        with pytest.raises(SourceFinalizationRequired):
            verify(artifact, "kg")
        nodes.write_text(base_nodes)
        edges.write_text("".join(lines))
        (directory / native_name).write_bytes(raw)
