"""Exercise source-typed MetaTraits chemical relations through the ordinary writers (#2184)."""

import json

import pytest

from kg_microbe.transform_utils.metatraits.metatraits import _chemical_interaction_properties
from tests.test_metatraits_edge_quality import MODES, TYPES, _run_summaries, _summary
from tests.test_metatraits_indeterminate import _transform

METPO = "https://w3id.org/metpo/"
PARENT = METPO + "2000001"
HYDROLYSIS = {"2000013": "hydrolyzes", "2000039": "does not hydrolyze"}


def _graph():
    """Keep the relevant object types, parent, range and shared keyword from the retained OBO graph."""
    nodes = [{"id": PARENT, "lbl": "organism interacts with chemical", "type": "PROPERTY", "propertyType": "OBJECT"}]
    edges = []
    for number, label in HYDROLYSIS.items():
        nodes.append(
            {
                "id": METPO + number,
                "lbl": label,
                "type": "PROPERTY",
                "propertyType": "OBJECT",
                "meta": {"synonyms": [{"val": "hydrolysis"}]},
            }
        )
        edges.append({"sub": METPO + number, "pred": "subPropertyOf", "obj": PARENT})
    return {
        "nodes": nodes,
        "edges": edges,
        "domainRangeAxioms": [{"predicateId": PARENT, "rangeClassIds": [METPO + "1000526"]}],
    }


@pytest.mark.parametrize("transform_type", TYPES)
@pytest.mark.parametrize("mode", MODES)
def test_typed_hydrolysis_relations(tmp_path, monkeypatch, transform_type, mode):
    """Resolve both source signs from the ordinary JSON loader and serialize their exact native relations."""
    transform, _ = _transform(tmp_path, monkeypatch, transform_type)
    (tmp_path / "metpo.json").write_text(json.dumps({"graphs": [_graph()]}))
    transform._load_metpo_lookups()
    name = "hydrolysis: d-glucose"
    rows = _run_summaries(
        transform, mode, tmp_path, [_summary(name), _summary(name, "false: (100%)", {"false": 100.0})]
    )
    assert sorted((r["predicate"], r["relation"], r["object"], r["has_percentage"]) for r in rows) == [
        ("METPO:2000013", "METPO:2000013", "CHEBI:17234", "80.0"),
        ("METPO:2000039", "METPO:2000039", "CHEBI:17234", "0.0"),
    ]
    assert all(row["primary_knowledge_source"] == transform.knowledge_source for row in rows)


@pytest.mark.parametrize(
    "category,expected",
    [
        ("biolink:ChemicalEntity", "METPO:2000039"),
        ("biolink:OntologyClass|biolink:ChemicalEntity", "METPO:2000039"),
        ("biolink:ChemicalEntity|biolink:MacromolecularComplex", "METPO:2000039"),
        ("biolink:ChemicalEntity|biolink:EnvironmentalFeature", "METPO:2000039"),
        ("biolink:ChemicalEntity|biolink:Food", "METPO:2000039"),
        ("biolink:ChemicalEntity|biolink:MolecularActivity", "RO:0002215"),
        ("biolink:ChemicalEntity|biolink:NewCategory", "RO:0002215"),
        ("biolink:BiologicalProcess", "RO:0002215"),
        ("biolink:GrowthMedium", "RO:0002215"),
        ("biolink:MacromolecularComplex", "RO:0002215"),
        ("", "RO:0002215"),
        (None, "RO:0002215"),
        (["biolink:ChemicalEntity"], "RO:0002215"),
    ],
)
def test_object_profile_limits(tmp_path, monkeypatch, category, expected):
    """Require an explicit chemical class and recognized companion classes on the resolved target."""
    transform, _ = _transform(tmp_path, monkeypatch, TYPES[0])
    transform.chemical_interaction_properties = _chemical_interaction_properties(_graph())
    assert transform._get_relation_for_predicate("METPO:2000039", category) == expected
    assert transform._get_relation_for_predicate("METPO:2000302", category) == "RO:0002215"
    assert transform._get_relation_for_predicate("biolink:capable_of", category) == "RO:0002215"


def test_native_property_membership_and_non_capable_fallback(tmp_path, monkeypatch):
    """Use graph membership for native IDs, preserving an existing non-capable-of mapping."""
    graph = _graph()
    for number in ["2000002", "2000605", "2000045"]:
        graph["nodes"].append({"id": METPO + number, "type": "PROPERTY", "propertyType": "OBJECT"})
        graph["edges"].append({"sub": METPO + number, "pred": "subPropertyOf", "obj": PARENT})
    transform, _ = _transform(tmp_path, monkeypatch, TYPES[0])
    transform.chemical_interaction_properties = _chemical_interaction_properties(graph)
    assert transform._get_relation_for_predicate("METPO:2000002", "biolink:ChemicalEntity") == "RO:0002434"
    for predicate in ("METPO:2000605", "METPO:2000045"):
        assert transform._get_relation_for_predicate(predicate, "biolink:ChemicalEntity") == predicate


def test_only_explicit_object_subproperties_of_the_chemical_range():
    """Changing the parent, range, relation or OWL node type removes the corresponding qualification."""
    graph = _graph()
    graph["edges"][0]["obj"] = METPO + "other"
    assert _chemical_interaction_properties(graph) == {"METPO:2000039"}
    graph["nodes"][-1]["propertyType"] = "DATA"
    assert not _chemical_interaction_properties(graph)
    graph = _graph()
    graph["edges"][0]["pred"] = "is_a"
    assert _chemical_interaction_properties(graph) == {"METPO:2000039"}
    graph["domainRangeAxioms"][0]["rangeClassIds"].append(METPO + "other")
    assert not _chemical_interaction_properties(graph)
    assert not _chemical_interaction_properties({"nodes": _graph()["nodes"]})


def test_unusable_range_metadata_keeps_original_predicate_lookup(tmp_path, monkeypatch):
    """Node names and synonyms remain usable when optional graph evidence cannot be decoded."""
    graph = _graph()
    graph["domainRangeAxioms"][0]["rangeClassIds"] = None
    transform, _ = _transform(tmp_path, monkeypatch, TYPES[0])
    (tmp_path / "metpo.json").write_text(json.dumps({"graphs": [graph]}))
    transform._load_metpo_lookups()
    assert transform.metpo_pattern_to_predicate["hydrolysis"] == {
        "positive": "METPO:2000013",
        "negative": "METPO:2000039",
    }
    assert transform._get_relation_for_predicate("METPO:2000039", "biolink:ChemicalEntity") == "RO:0002215"
