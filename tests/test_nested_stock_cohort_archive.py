"""Check portable two-stock qualifications against both complete native and material roles."""

from pathlib import Path

import pytest

from kg_microbe.merge_utils.artifact_manifest import file_identity, write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import package_qualifications
from kg_microbe.transform_utils.mediadive import input_manifest, nested_material, reviewed_ingredient
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256, read_json
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.test_nested_material_archive import (  # noqa: F401
    enroll,
    iron_archive,
    physical_rows,
    synthetic_products,
    water_source,
    write_rows,
)
from tests.test_nested_material_archive import material_source as material_source_fixture
from tests.test_nested_stock_cohort import stock_fixture

material_source = material_source_fixture


def enroll_second_stock(tmp_path, source, sample, sample_bodies, originals):
    """Extend the already authenticated one-stock version, preserving the earlier packet bytes."""
    selection = Path(source["ingredient_input_manifest"]["path"])
    spec = read_json(selection.read_bytes())
    first, second = sample["nested_stocks"]
    assert spec.pop("nested_stock") == first
    spec["nested_stocks"] = [first, second]
    role = second["role"]
    packet = read_json(sample_bodies[role])
    release = spec["release"]
    packet["source_files_sha256"].update(
        {key: spec["provider_inputs"][key] for key in ("solutions", "media_detailed")},
        sssom=release["archive_sha256"],
    )
    packet["owner"].update(
        reviewed_source_revision=release["mim_revision"],
        registry_sha256=release["registry_sha256"],
        lifecycle_sha256=release["lifecycle_sha256"],
    )
    member = selection.with_name("selected-second-stock.json")
    member.write_bytes(canonical_json(packet))
    identity = file_identity(member)
    spec["artifacts"][role] = {"filename": member.name, "sha256": identity["sha256"]}
    source["material_member_" + role] = {"path": str(member), **identity}
    profiles = tmp_path / "catalog" / "profiles"
    body = canonical_json(spec)
    digest = content_sha256(body)
    resource = "reviewed_ingredient_inputs_two_stocks.json"
    (profiles / resource).write_bytes(body)
    index = read_json((profiles / input_manifest.INDEX).read_bytes())
    index["versions"][digest] = resource
    (profiles / input_manifest.INDEX).write_bytes(canonical_json(index))
    selection.write_bytes(body)
    source["ingredient_input_manifest"].update(file_identity(selection))
    bodies = {input_manifest.ROLE: body}
    for stock in spec["nested_stocks"]:
        role = stock["role"]
        bodies[role] = Path(source["material_member_" + role]["path"]).read_bytes()
    return digest, nested_material.from_bodies(bodies), originals


@pytest.mark.parametrize("compressed", [False, True])
def test_archive_requires_each_stock_packet_and_both_graph_roles(tmp_path, monkeypatch, material_source, compressed):
    """Changing a packet, native reference, derived claim or one owner must invalidate the physical product."""
    source = material_source[0]
    fixture = stock_fixture()
    _, previous, _, _ = enroll(tmp_path, monkeypatch, source)
    digest, cohort, originals = enroll_second_stock(tmp_path, source, *fixture)
    staging = tmp_path / "packaged"
    staging.mkdir()
    for stock in fixture[0]["nested_stocks"]:
        partial = source.copy()
        del partial["material_member_" + stock["role"]]
        with pytest.raises(SourceFinalizationRequired, match="differs from selected profile"):
            package_qualifications([partial], staging, "kg")
    members, _, qualifications = package_qualifications([source], staging, "kg")
    review = qualifications[0]["reviewed_ingredient"]
    first, second = cohort.enrollments()
    first_packet = staging / "kg_mim_nested_stock_intake.json"
    second_packet = staging / "kg_mim_nested_stock_92_intake.json"
    for key, path, stock in (("nested_stock", first_packet, first), ("nested_stock_92", second_packet, second)):
        assert review[key] == {"file": path.name, "sha256": stock.packet_sha}
        assert file_identity(path)["sha256"] == stock.packet_sha
    first_rows = {loc: row for loc, row in originals.items() if first.record_sha(loc)}
    second_rows = {loc: row for loc, row in originals.items() if second.record_sha(loc)}
    nodes, edges = physical_rows(material_source, first, first_rows)
    second_nodes, second_edges = physical_rows(None, second, second_rows)
    nodes.append(second_nodes[-1])
    edges.extend(second_edges)
    node_file, edge_file = staging / "kg_nodes.tsv", staging / "kg_edges.tsv"
    node_fields = ["id", "name", "category", "provided_by", "xref", "synonym", "same_as"]
    edge_fields = [*edges[-1], "value", "unit", "g_l", "mmol_l"]
    members.extend([node_file, edge_file])
    proof = {
        "source_finalization": {"required": True, "diagnostic_opt_out": False},
        "source_qualifications": qualifications,
    }
    if compressed:
        output, writer, verifier = staging / "kg.tar.gz", write_graph_archive, reviewed_ingredient.verify_archive
    else:
        output, writer, verifier = staging / "kg_manifest.json", write_loose_manifest, reviewed_ingredient.verify_loose

    def package(node_rows, edge_rows):
        """Write the supplied graph tables and package their current physical contents."""
        write_rows(node_file, node_rows, node_fields)
        write_rows(edge_file, edge_rows, edge_fields)
        writer(output, members, proof)

    package(nodes, edges)
    verifier(output, "kg", input_manifest.PROFILE, digest)
    with pytest.raises(SourceFinalizationRequired, match="admitted source version"):
        verifier(output, "kg", input_manifest.PROFILE, previous)
    # All products below receive fresh manifest hashes for the changed physical graph or packet.
    cases = (
        (nodes[:-1] + [nodes[-2]], edges),
        (nodes, edges[:-2] + [edges[-1]]),
        (nodes, edges[:-1]),
        (nodes, edges[:-1] + [dict(edges[-1], object=first.owner)]),
        (nodes + [{"id": "mediadive.solution:93", "xref": second.owner}], edges),
        (
            nodes,
            edges
            + [
                {
                    "subject": "https://mediadive.dsmz.de/rest/solution/93",
                    "predicate": "owl:sameAs",
                    "object": second.owner,
                }
            ],
        ),
        (nodes, edges + [{"subject": first.owner, "predicate": "skos:exactMatch", "object": second.source_id}]),
    )
    for changed_nodes, changed_edges in cases:
        package(changed_nodes, changed_edges)
        with pytest.raises(SourceFinalizationRequired):
            verifier(output, "kg", input_manifest.PROFILE, digest)
    second_packet.write_bytes(first_packet.read_bytes())
    package(nodes, edges)
    with pytest.raises(SourceFinalizationRequired, match="physical member"):
        verifier(output, "kg", input_manifest.PROFILE, digest)
