"""Check both physical graph artifacts for the paired native and whole-stock assertions."""

import csv
from pathlib import Path

import pytest

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import package_qualifications
from kg_microbe.transform_utils.constants import HAS_PART, MIM_KNOWLEDGE_SOURCE
from kg_microbe.transform_utils.mediadive import input_manifest, nested_material, reviewed_ingredient
from kg_microbe.transform_utils.mediadive import iron_coordinates as iron
from kg_microbe.transform_utils.mediadive import water_coordinates as water
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_material_coordinate_archive import (  # noqa: F401
    EXTERNAL,
    NAME,
    OWNER,
    iron_archive,
    select_registered_versions,
    synthetic_products,
    water_source,
)
from tests.test_material_coordinate_archive import material_source as material_source_fixture
from tests.test_nested_material_identity import nested_fixture

material_source = material_source_fixture


def enroll(tmp_path, monkeypatch, source):
    """Enroll a synthetic nested packet over the same provider, owner registry and release as the direct materials."""
    sample, bodies, originals = nested_fixture()
    select_registered_versions(tmp_path, monkeypatch, source)
    manifest_path = Path(source["ingredient_input_manifest"]["path"])
    spec = read_json(manifest_path.read_bytes())
    prior_digest = content_sha256(manifest_path.read_bytes())
    role = nested_material.ROLE
    stock = sample["nested_stock"]
    packet = read_json(bodies[role])
    release = spec["release"]
    packet["owner"].update(
        reviewed_source_revision=release["mim_revision"],
        registry_sha256=release["registry_sha256"],
        lifecycle_sha256=release["lifecycle_sha256"],
    )
    packet["source_files_sha256"].update(
        {key: spec["provider_inputs"][key] for key in ("solutions", "media_detailed")},
        sssom=release["archive_sha256"],
    )
    packet_bytes = canonical_json(packet)
    packet_path = manifest_path.with_name("stock-intake.json")
    packet_path.write_bytes(packet_bytes)
    spec["nested_stock"] = stock
    spec["artifacts"][role] = {"filename": packet_path.name, "sha256": content_sha256(packet_bytes)}
    source["material_member_" + role] = {"path": str(packet_path), **file_identity(packet_path)}
    profiles = tmp_path / "catalog" / "profiles"
    manifest_bytes = canonical_json(spec)
    digest = content_sha256(manifest_bytes)
    resource = "reviewed_ingredient_inputs_nested.json"
    (profiles / resource).write_bytes(manifest_bytes)
    index_path = profiles / input_manifest.INDEX
    index = read_json(index_path.read_bytes())
    index["versions"][digest] = resource
    index_path.write_bytes(canonical_json(index))
    manifest_path.write_bytes(manifest_bytes)
    source["ingredient_input_manifest"].update(file_identity(manifest_path))
    positions = nested_material.Positions(spec, packet_bytes)
    return prior_digest, digest, positions, originals


def physical_rows(material_data, stock, originals):
    """Retain the complete earlier graph populations alongside the two independently grounded nested edges."""
    nodes = [
        {"id": reviewed_ingredient.OWNER, "name": reviewed_ingredient.NAME},
        {"id": water.OWNER, "name": water.NAME},
        {"id": OWNER, "name": NAME},
        {"id": stock.owner, "name": stock.name, "category": "biolink:NamedThing", "provided_by": MIM_KNOWLEDGE_SOURCE},
    ]

    def edge(locator, endpoint, raw):
        """Build a fixture edge from its native coordinate, endpoint and original row."""
        return {
            "subject": locator.split("#")[0],
            "predicate": "biolink:has_part",
            "object": endpoint,
            "source_assertion_id": locator,
            "source_record": canonical_json(raw).decode(),
        }

    edges = []
    if material_data:
        _, water_row, irons, materials, selected = material_data
        edges.extend(
            edge(f"mediadive.solution:1#recipe/{i + 1}", water.OWNER if i < 123 else water.SOURCE, water_row)
            for i in range(3958)
        )
        edges.extend(edge(key, iron.EXTERNAL, raw) for key, raw in irons.items())
        edges.extend(edge(key, OWNER if key in selected else EXTERNAL, raw) for key, raw in materials.items())
    for locator, raw in originals.items():
        native = edge(locator, stock.source_id, raw)
        native.update(
            relation=HAS_PART,
            primary_knowledge_source="infores:mediadive",
            knowledge_level="observation",
            agent_type="manual_agent",
        )
        for field, original_field in (("value", "amount"), ("unit", "unit"), ("g_l", "g_l"), ("mmol_l", "mmol_l")):
            if raw.get(original_field) is not None:
                native[field] = str(raw[original_field])
        edges.extend([native, stock.edge(locator, native["source_record"])])
    return nodes, edges


def write_rows(path, rows, columns):
    """Write ordinary KG TSV rows with all evidence fields explicitly projected."""
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=columns, delimiter="\t", quotechar=None, quoting=csv.QUOTE_NONE, lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize("compressed", [False, True])
def test_nested_archive_keeps_paired_evidence_and_earlier_version(tmp_path, monkeypatch, material_source, compressed):
    """A self-consistent loose or tar manifest must still bind both physical roles to the complete selected stock."""
    source = material_source[0]
    prior, digest, stock, originals = enroll(tmp_path, monkeypatch, source)
    directory = tmp_path / "stage"
    directory.mkdir()
    members, identities, qualification = package_qualifications([source], directory, "kg")
    descriptor = qualification[0]["reviewed_ingredient"]["nested_stock"]
    packet = directory / "kg_mim_nested_stock_intake.json"
    assert descriptor == {"file": packet.name, "sha256": stock.packet_sha}
    assert identities[packet.name] == file_identity(packet)
    provenance = {
        "source_finalization": {"diagnostic_opt_out": False, "required": True},
        "source_qualifications": qualification,
    }
    nodes, edges = physical_rows(material_source, stock, originals)
    node_file, edge_file = directory / "kg_nodes.tsv", directory / "kg_edges.tsv"
    node_columns = ["id", "name", "category", "provided_by", "xref", "synonym", "same_as"]
    edge_columns = list(edges[-1]) + ["value", "unit", "g_l", "mmol_l"]
    assert edges[-2]["value"] and edges[-2]["unit"]
    members.extend([node_file, edge_file])
    if compressed:
        artifact = directory / "kg.tar.gz"
        write, verify = write_graph_archive, reviewed_ingredient.verify_archive
    else:
        artifact = directory / "kg_manifest.json"
        write, verify = write_loose_manifest, reviewed_ingredient.verify_loose
    write_rows(node_file, nodes, node_columns)
    write_rows(edge_file, edges, edge_columns)
    write(artifact, members, provenance)
    verify(artifact, "kg", input_manifest.PROFILE, digest)
    with pytest.raises(SourceFinalizationRequired, match="admitted source version"):
        verify(artifact, "kg", input_manifest.PROFILE, prior)
    cases = [
        (nodes[:-1], edges, "missing or duplicate nested stock owner"),
        (nodes, edges[:-2] + [edges[-1]], "native nested stock references"),
        (nodes, edges[:-1], "nested stock assertions"),
        (nodes, edges + [edges[-1]], "duplicate or changed nested material assertion"),
        (nodes, edges[:-2] + [{**edges[-2], "object": stock.owner}, edges[-1]], "changed native stock reference"),
        (nodes, edges[:-2] + [{**edges[-2], "value": ""}, edges[-1]], "changed native stock reference"),
        (nodes, edges[:-2] + [{**edges[-2], "unit": "changed"}, edges[-1]], "changed native stock reference"),
        (
            nodes,
            edges + [{"subject": stock.source_id, "predicate": "owl:sameAs", "object": stock.owner}],
            "identity mapping",
        ),
        (nodes + [{"id": stock.source_id, "xref": stock.owner}], edges, "resolving alias"),
        (nodes, edges[:-1] + [{**edges[-1], "value": "1"}], "changed nested material assertion"),
    ]
    for changed_nodes, changed_edges, reason in cases:
        write_rows(node_file, changed_nodes, node_columns)
        write_rows(edge_file, changed_edges, edge_columns)
        write(artifact, members, provenance)
        with pytest.raises(SourceFinalizationRequired, match=reason):
            verify(artifact, "kg", input_manifest.PROFILE, digest)
    write_rows(node_file, nodes, node_columns)
    write_rows(edge_file, edges, [*edge_columns, "object"])
    write(artifact, members, provenance)
    with pytest.raises(SourceFinalizationRequired, match="duplicate graph header"):
        verify(artifact, "kg", input_manifest.PROFILE, digest)
    write_rows(edge_file, edges, edge_columns)
    packet.write_bytes(b"{}")
    write(artifact, members, provenance)
    with pytest.raises(SourceFinalizationRequired, match="physical member"):
        verify(artifact, "kg", input_manifest.PROFILE, digest)


def test_source_directory_requires_paired_nested_role(tmp_path):
    """A source completion must retain a provider edge alongside every separate qualified ingredient role."""
    spec, bodies, originals = nested_fixture()
    stock = nested_material.Positions(spec, bodies[nested_material.ROLE])
    nodes, edges = physical_rows(None, stock, originals)
    nodes_file, edges_file = tmp_path / "nodes.tsv", tmp_path / "edges.tsv"
    write_rows(nodes_file, nodes, ["id", "name", "category", "provided_by"])
    columns = [*edges[-1], "value", "unit", "g_l", "mmol_l"]
    write_rows(edges_file, edges[-2:], columns)
    reviewed_ingredient.verify_directory(tmp_path, {}, nested_positions=stock)
    with pytest.raises(SourceFinalizationRequired, match="unenrolled nested material"):
        reviewed_ingredient.verify_directory(tmp_path, {})
    write_rows(edges_file, edges[-1:], columns)
    with pytest.raises(SourceFinalizationRequired, match="native nested stock references"):
        reviewed_ingredient.verify_directory(tmp_path, {}, nested_positions=stock)
