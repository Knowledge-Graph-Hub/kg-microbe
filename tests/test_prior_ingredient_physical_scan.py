"""Check that the hashed physical hold census cannot discard a protected TSV field, issue #2041."""

import pytest

from kg_microbe.merge_utils.artifact_manifest import write_graph_archive
from kg_microbe.utils.ingredient_bundle_contract import content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from kg_microbe.utils.stable_ingredient_kgx import stable_identifier_uri
from scripts.adhoc.check_prior_ingredient_holds import inspect


@pytest.mark.parametrize("fault", [None, "duplicate-xref", "duplicate-relation", "missing-same-as", "missing-relation"])
def test_scan_preserves_each_checked_physical_field(tmp_path, fault):
    """Regenerate legitimate member and archive hashes after each physical header substitution."""
    uri = stable_identifier_uri("MIM:0002625")
    nodes, edges = tmp_path / "kg_nodes.tsv", tmp_path / "kg_edges.tsv"
    node_header = ["id", "xref", "synonym", "same_as"]
    node_row = ["MICRO:0000460", uri, "", ""]
    edge_header = ["subject", "predicate", "object", "relation"]
    edge_row = [uri, "biolink:related_to", "MICRO:0000460", "owl:sameAs"]
    if fault == "duplicate-xref":
        node_header.append("xref")
        node_row.append("")
    elif fault == "duplicate-relation":
        edge_header.append("relation")
        edge_row.append("")
    elif fault == "missing-same-as":
        node_header.pop()
        node_row.pop()
    elif fault == "missing-relation":
        edge_header.pop()
        edge_row.pop()
    for path, header, values in ((nodes, node_header, node_row), (edges, edge_header, edge_row)):
        path.write_text("\t".join(header) + "\n" + "\t".join(values) + "\n")
    archive = tmp_path / "physical.tar.gz"
    write_graph_archive(archive, [nodes, edges])
    sha = content_sha256(archive.read_bytes())
    if fault:
        reason = "duplicate physical graph header" if fault.startswith("duplicate") else "physical graph columns"
        with pytest.raises(SourceFinalizationRequired, match=reason):
            inspect(archive, sha)
    else:
        result = inspect(archive, sha)
        for member in (nodes.name, edges.name):
            assert result["checked_graph"][member]["held_pair_hits"] == {"jcm_403": 1, "water": 0}
