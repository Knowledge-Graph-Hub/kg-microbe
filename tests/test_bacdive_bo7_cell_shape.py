"""Case-scoped BacDive morphology, without assigning a paper-only shape to BacDive (#2141)."""

import copy
import csv
import io

import pytest

from kg_microbe.transform_utils.bacdive.bacdive import BacDiveTransform
from kg_microbe.transform_utils.transform import Transform
from kg_microbe.utils.mapping_file_utils import MetpoTreeNode


@pytest.fixture
def record():
    """Minimal synthetic representation of the corrected source and its own reference."""
    return {
        "General": {"BacDive-ID": 132413},
        "Name and taxonomic classification": {
            "species": "Acetobacter musti",
            "strain designation": "Bo7",
            "type strain": "yes",
        },
        "External links": {"culture collection no.": "DSM 23824, CECT 7722"},
        "Reference": [{"@id": 43764, "doi/url": "10.1099/ijsem.0.000818"}],
        "Morphology": {"cell morphology": {"@ref": 43764, "cell shape": "coccus-shaped", "retained": 1}},
    }


def native_shape_output(record, key, tmp_path):
    """Run the normal shape route with a minimal compatible ontology."""
    transform = BacDiveTransform.__new__(BacDiveTransform)
    Transform.__init__(transform, "bacdive", tmp_path, tmp_path)
    transform.knowledge_source = "infores:bacdive"
    group = MetpoTreeNode("METPO:1000666", "cell shape", bacdive_json_paths=["Morphology.cell morphology.cell shape"])
    term = MetpoTreeNode("METPO:1000668", "coccus shaped")
    group.add_child(term)
    transform.bacdive_metpo_tree = {n.iri: n for n in (group, term)}
    transform.bacdive_metpo_mappings = {"cell shape.coccus-shaped": {"curie": term.iri, "label": term.label}}
    nodes, edges = io.StringIO(), io.StringIO()
    transform._process_phenotype_by_metpo_parent(
        record, group.iri, "kgmicrobe.strain:bacdive_" + key, key, csv.writer(nodes), csv.writer(edges)
    )
    return list(csv.reader(io.StringIO(edges.getvalue())))


def test_only_contradicted_observation_is_withheld(record, tmp_path):
    """A separately sourced identical shape still emits one ordinary assertion."""
    original = copy.deepcopy(record)
    assert native_shape_output(record, "132413", tmp_path) == []
    assert record == original
    matched = record["Morphology"]["cell morphology"]
    other = {"@ref": 70001, "cell shape": "coccus-shaped"}
    record["Morphology"]["cell morphology"] = [matched, other]
    rows = native_shape_output(record, "132413", tmp_path)
    assert [r[2] for r in rows] == ["METPO:1000668"]
    filtered = BacDiveTransform._bo7_shape_projection(record)
    first, second = filtered["Morphology"]["cell morphology"]
    assert first == {"@ref": 43764, "retained": 1}
    assert second == other
    assert matched["cell shape"] == "coccus-shaped"


@pytest.mark.parametrize(
    "changed",
    [
        "record",
        "designation",
        "species",
        "deposits",
        "raw value",
        "other owner",
        "additional owner",
        "different DOI",
        "duplicate reference",
    ],
)
def test_unreviewed_sources_and_terms_stay_unchanged(record, changed):
    """Changed identity, reference or observation cannot inherit the finite decision."""
    source = record["Morphology"]["cell morphology"]
    if changed == "record":
        record["General"]["BacDive-ID"] = 132414
    elif changed == "designation":
        record["Name and taxonomic classification"]["strain designation"] = "Bo8"
    elif changed == "species":
        record["Name and taxonomic classification"]["species"] = "Other species"
    elif changed == "deposits":
        record["External links"]["culture collection no."] = "DSM 238240, CECT 77220"
    elif changed == "raw value":
        source["cell shape"] = "coccobacillus shaped"
    elif changed == "other owner":
        source["@ref"] = 111
    elif changed == "additional owner":
        source["@ref"] = [43764, 111]
    elif changed == "different DOI":
        record["Reference"][0]["doi/url"] = "10.1000/example"
    else:
        record["Reference"].append(record["Reference"][0].copy())
    assert BacDiveTransform._bo7_shape_projection(record) == record


def test_single_normalized_reference_on_both_sides(record, tmp_path):
    """An unambiguous normalized key identifies the same source on both sides."""
    record["Reference"][0]["@id"] = " 043764 "
    record["Morphology"]["cell morphology"]["@ref"] = ["0043764"]
    assert native_shape_output(record, "132413", tmp_path) == []


@pytest.mark.parametrize("duplicate_doi", ["10.1000/other", "10.1099/ijsem.0.000818", None])
def test_normalized_duplicate_owner_keeps_observation(record, tmp_path, duplicate_doi):
    """A second reference with the same normalized identity prevents the finite disposition."""
    record["Reference"].append({"@id": " 043764 ", "doi/url": duplicate_doi})
    rows = native_shape_output(record, "132413", tmp_path)
    assert [row[2] for row in rows] == ["METPO:1000668"]
