"""Check the BacDive 140893 correction through the producer's node and edge writers."""

import json
from pathlib import Path

import pytest

from kg_microbe.transform_utils.bacdive import bacdive
from tests.test_bacdive_taxonomy_evidence import produce

FIXTURE = Path(__file__).parent / "resources/bacdive_140893_strain_label.json"


def test_reviewed_label_preserves_raw_identity_and_parent(tmp_path, monkeypatch):
    """Reopen rows made from actual raw identity fields, including the original misspelling."""
    record = json.loads(FIXTURE.read_bytes())
    transform, edges, nodes, _ = produce(tmp_path, monkeypatch, [record], gss=False)
    subject = "kgmicrobe.strain:bacdive_140893"
    [node] = [row for row in nodes if row["id"] == subject]
    assert node["name"] == "bacdive_140893 as 5GH18-14 of NCBITaxon:1743261"
    assert node["category"] == "biolink:OrganismTaxon"
    assert any(
        edge["subject"] == subject
        and edge["predicate"] == "biolink:subclass_of"
        and edge["object"] == "NCBITaxon:1743261"
        for edge in edges
    )
    assert json.loads((transform.input_base_dir / "bacdive_strains.json").read_text()) == [record]
    assert record["Name and taxonomic classification"]["strain designation"] == "5GH218-14"
    assert bacdive.DESIGNATION_ROLE in transform.consumed_input_snapshots


def test_corrected_native_record_has_byte_identical_graph(tmp_path, monkeypatch):
    """Reopen the full node and edge TSVs for the erroneous and corrected native designations."""
    record = json.loads(FIXTURE.read_bytes())
    graphs = []
    for designation in ("5GH218-14", "5GH18-14"):
        case_dir = tmp_path / designation
        case_dir.mkdir()
        record["Name and taxonomic classification"]["strain designation"] = designation
        with monkeypatch.context() as context:
            transform, edges, nodes, _ = produce(case_dir, context, [record], gss=False)
        assert len(nodes) == 4 and len(edges) == 5
        graphs.append((transform.output_node_file.read_bytes(), transform.output_edge_file.read_bytes()))
    assert graphs[0] == graphs[1]


@pytest.mark.parametrize(
    ("section", "field", "value", "expected"),
    [
        ("General", "BacDive-ID", 880001, "5GH218-14"),
        ("General", "NCBI tax id", {"NCBI tax id": 10, "Matching level": "species"}, "5GH218-14"),
        ("External links", "culture collection no.", "KACC 16954", "5GH218-14"),
        ("External links", "culture collection no.", "JCM 30862, KACC 16954", "5GH18-14"),
        ("Name and taxonomic classification", "strain designation", "later spelling", "later spelling"),
        ("Name and taxonomic classification", "strain designation", "5GH18-14", "5GH18-14"),
    ],
)
def test_designation_depends_on_the_reviewed_identity(tmp_path, monkeypatch, section, field, value, expected):
    """An unrelated identifier, different taxon, changed spelling or missing deposit retains its own label."""
    record = json.loads(FIXTURE.read_bytes())
    record[section][field] = value
    _, _, nodes, _ = produce(tmp_path, monkeypatch, [record], gss=False)
    key = f"bacdive_{record['General']['BacDive-ID']}"
    [node] = [row for row in nodes if row["id"] == f"kgmicrobe.strain:{key}"]
    assert node["name"] == f"{key} as {expected} of NCBITaxon:{record['General']['NCBI tax id']['NCBI tax id']}"
