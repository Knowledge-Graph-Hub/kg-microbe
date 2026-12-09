"""Check that the source profile before nested enrollment retains only the native stock observation."""

import pytest

from kg_microbe.merge_utils.artifact_manifest import write_graph_archive, write_loose_manifest
from kg_microbe.merge_utils.source_qualifications import admitted_ingredient_selection, package_qualifications
from kg_microbe.transform_utils.mediadive import nested_material, reviewed_ingredient
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri
from tests.test_material_coordinate_archive import (  # noqa: F401
    iron_archive,
    select_registered_versions,
    synthetic_products,
    water_source,
)
from tests.test_material_coordinate_archive import material_source as material_source_fixture
from tests.test_nested_material_archive import physical_rows, write_rows
from tests.test_nested_material_identity import nested_fixture

material_source = material_source_fixture


@pytest.mark.parametrize("compressed", [False, True])
def test_unenrolled_stock_cannot_acquire_a_second_untagged_ingredient_edge(
    tmp_path, monkeypatch, material_source, compressed
):
    """The original observation survives, but an additional owner edge needs its own reviewed selection."""
    source = material_source[0]
    stock_spec, bodies, originals = nested_fixture()
    select_registered_versions(tmp_path, monkeypatch, source)
    profile, digest = admitted_ingredient_selection([source])
    stock = nested_material.Positions(stock_spec, bodies[nested_material.ROLE])
    nodes, edges = physical_rows(material_source, stock, originals)
    original = edges[-2]
    assert edges[-1]["source_assertion_id"] == original["source_assertion_id"] + nested_material.SUFFIX
    edges = edges[:-1]

    directory = tmp_path / "product"
    directory.mkdir()
    files, _, qualification = package_qualifications([source], directory, "kg")
    assert "nested_stock" not in qualification[0]["reviewed_ingredient"]
    provenance = {
        "source_finalization": {"diagnostic_opt_out": False, "required": True},
        "source_qualifications": qualification,
    }
    node_file, edge_file = directory / "kg_nodes.tsv", directory / "kg_edges.tsv"
    write_rows(node_file, nodes, ["id", "name", "category", "provided_by"])
    columns = list(original)
    members = [*files, node_file, edge_file]
    if compressed:
        write, verify, archive = write_graph_archive, reviewed_ingredient.verify_archive, directory / "kg.tar.gz"
    else:
        write, verify, archive = write_loose_manifest, reviewed_ingredient.verify_loose, directory / "kg_manifest.json"

    write_rows(edge_file, edges, columns)
    write(archive, members, provenance)
    verify(archive, "kg", profile, digest)
    write_rows(edge_file, [*edges, {**original, "object": stock.owner}], columns)
    write(archive, members, provenance)
    with pytest.raises(SourceFinalizationRequired, match="changed unenrolled nested child endpoint"):
        verify(archive, "kg", profile, digest)

    # The genuine native edge is still present. Each extra material assertion must have its own reviewed position.
    extra = {**original, "object": stock.owner}
    for changes, reason in (
        ({"source_record": ""}, "lacks its original position evidence"),
        ({"source_record": "{}"}, "has no enrolled coordinate and owner"),
        (
            {"source_record": "{}", "predicate": "https://w3id.org/biolink/vocab/has_part", "relation": ""},
            "has no enrolled",
        ),
        ({"source_record": "{}", "predicate": "BFO:0000051", "relation": ""}, "has no enrolled"),
        (
            {
                "source_record": "{}",
                "predicate": "biolink:related_to",
                "relation": "http://purl.obolibrary.org/obo/BFO_0000051",
            },
            "has no enrolled",
        ),
        ({"source_record": "{}", "source_assertion_id": "", "object": stock.native_owner}, "has no enrolled"),
        (
            {
                "source_record": "{}",
                "subject": "https://mediadive.dsmz.de/rest/solution/1",
                "object": stable_identifier_uri(stock.native_owner),
            },
            "has no enrolled",
        ),
    ):
        write_rows(edge_file, [*edges, {**extra, **changes}], columns)
        write(archive, members, provenance)
        with pytest.raises(SourceFinalizationRequired, match=reason):
            verify(archive, "kg", profile, digest)

    unrelated = {
        **extra,
        "predicate": "biolink:related_to",
        "relation": "",
        "source_assertion_id": "",
        "source_record": "",
    }
    outside_recipe = {**unrelated, "subject": "mediadive.medium:1", "predicate": "biolink:has_part"}
    write_rows(edge_file, [*edges, unrelated, outside_recipe], columns)
    write(archive, members, provenance)
    verify(archive, "kg", profile, digest)
