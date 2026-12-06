"""Boundaries for source-independent reviewed registry and external-release graph projection."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kg_microbe.transform_utils.mim_registry.graph import RegistryGraph, validate_fields
from kg_microbe.transform_utils.mim_registry.mim_registry import merge_build
from kg_microbe.transform_utils.mim_registry.registry import micro_declarations, selected_inputs
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON
from scripts.mim_reviewed_release import row_sha256


def scoped_graph():
    """Model two approved database claims, a protected source collision, an unfamiliar prefix and a withheld row."""
    owner = "MIM:0000001"
    released, decisions = [], []
    for index, (predicate, target, status) in enumerate(
        (
            ("skos:exactMatch", "CHEBI:1", "SUPPORTED"),
            ("skos:broadMatch", "CHEBI:2", "SUPPORTED"),
            ("skos:exactMatch", "kgmicrobe.compound:proteose", "SUPPORTED"),
            ("skos:exactMatch", "unknown:1", "SUPPORTED"),
            ("skos:exactMatch", "CHEBI:3", "WITHHOLD"),
        ),
        1,
    ):
        row = {"subject_id": owner, "predicate_id": predicate, "object_id": target, "comment": "Original | evidence"}
        row["mapping_justification"] = "semapv:ManualMappingCuration" if index == 2 else "semapv:LexicalMatching"
        released.append(row)
        decisions.append(
            {
                "source_position": str(index),
                "row_sha256": row_sha256(row),
                "disposition": status,
                **{key: row[key] for key in ("subject_id", "predicate_id", "object_id")},
            }
        )
    bundle = SimpleNamespace(
        manifest_sha256="a" * 64, supported_rows=released[:-1], withheld_rows=released[-1:], disposition_rows=decisions
    )
    return RegistryGraph(bundle, {owner: {"label": "one"}, "MIM:0000002": {"label": "unmapped"}}), released


def test_reviewed_registry_keeps_unmapped_nodes_complete_decisions_and_external_direction():
    """All rows retain their authoritative disposition while graph scope controls usable edges."""
    graph, released = scoped_graph()
    assert {"MIM.ingredient:0000001", "MIM.ingredient:0000002"} <= set(graph.nodes)
    assert {"kgmicrobe.compound:proteose", "unknown:1", "CHEBI:3"}.isdisjoint(graph.nodes)
    active = [key for key in graph.edges if key[0] == "MIM.ingredient:0000001"]
    assert active == [
        ("MIM.ingredient:0000001", "skos:exactMatch", "CHEBI:1"),
        ("MIM.ingredient:0000001", "skos:broadMatch", "CHEBI:2"),
    ]
    info = [json.loads(row[ASSERTION_JSON]) for key, row in graph.edges.items() if key[0].startswith("MIM.assertion:")]
    assert [item["row"] for item in info] == released
    assert [item["decision"]["disposition"] for item in info] == ["SUPPORTED"] * 4 + ["WITHHOLD"]
    for row in graph.nodes.values():
        if row.get("ingredient_profile"):
            validate_fields(row, is_node=True)
    for row in graph.edges.values():
        validate_fields(row, is_node=False)
        expected_agent = (
            "automated_agent"
            if row["subject"].startswith("MIM.assertion:")
            else ("manual_agent" if row["predicate"] == "skos:broadMatch" else "not_provided")
        )
        assert row["agent_type"] == expected_agent
    lexical = graph.edges[active[0]]
    with pytest.raises(ValueError, match="Unauthorized active"):
        validate_fields(dict(lexical, agent_type="manual_agent"), is_node=False)
    graph.verify(graph.nodes.values(), graph.edges.values())
    native_nodes = list(copy.deepcopy(graph.nodes).values())
    external = next(row for row in native_nodes if row["id"] == "CHEBI:1")
    external.update(name="Native term", category="biolink:ChemicalEntity", provided_by="infores:chebi")
    graph.verify(native_nodes, graph.edges.values())
    external["ingredient_record_kind"] = "registry_owner"
    with pytest.raises(ValueError, match="External target carries MIM"):
        graph.verify(native_nodes, graph.edges.values())


def test_reviewed_registry_rejects_unauthorized_identity_edge_and_changed_evidence():
    """A source-ID collision cannot become an active edge, even with its own original approved evidence."""
    graph, _ = scoped_graph()
    info = next(row for row in graph.edges.values() if row["subject"].endswith("-3"))
    local = dict(
        info,
        subject="MIM.ingredient:0000001",
        predicate="skos:exactMatch",
        object="kgmicrobe.compound:proteose",
        relation="skos:exactMatch",
    )
    with pytest.raises(ValueError, match="Unauthorized active"):
        validate_fields(local, is_node=False)
    with pytest.raises(ValueError, match="Changed registry"):
        graph.verify(graph.nodes.values(), [*graph.edges.values(), local])
    corrupted = copy.deepcopy(info)
    corrupted[ASSERTION_JSON] = corrupted[ASSERTION_JSON].replace("Original", "Edited")
    with pytest.raises(ValueError, match="scientific decision disagree"):
        validate_fields(corrupted, is_node=False)
    with pytest.raises(ValueError, match="membership differs"):
        graph.verify(list(graph.nodes.values())[1:], graph.edges.values())
    owner = graph.nodes["MIM.ingredient:0000002"]
    with pytest.raises(ValueError, match="Unreviewed aliases"):
        graph.verify([dict(owner, same_as="mediadive.ingredient:1")], graph.edges.values())
    attributed = dict(info, primary_knowledge_source="infores:other")
    with pytest.raises(ValueError, match="Changed registry"):
        graph.verify(graph.nodes.values(), [attributed])


def test_reviewed_registry_requires_immutable_selection_and_strict_source(tmp_path):
    """A private source package cannot substitute for a registry selection or finalized merge."""
    selector = tmp_path / "selection.json"
    selector.write_text('{"native_selection":{},"integration_selection":null}')
    with pytest.raises(ValueError, match="Invalid MIM registry selection"):
        selected_inputs(selector)
    config = {"configuration": {"allow_unfinalized_sources": True}, "merged_graph": {"source": {"mim_registry": {}}}}
    with pytest.raises(ValueError, match="strict finalized"):
        merge_build(config, SimpleNamespace(), [], tmp_path)


def test_released_micro_label_requires_the_exact_original_declaration_iri():
    """The three source-reviewed legacy IRIs require explicit reviewed evidence for each endpoint."""
    document = (Path(__file__).parent / "resources/ingredient_bundle/native/micro-authority.owl").read_bytes()
    iri = "http://purl.obolibrary.org/obo/MicrO.owl/MICRO_0002392"
    row = {
        "object_id": "MICRO:0002392",
        "object_label": "rabbit serum",
        "comment": f"Exact source-reviewed MICRO identity; original IRI {iri}.",
        "mapping_justification": "semapv:ManualMappingCuration",
    }
    assert micro_declarations(document, [row]) == {"MICRO:0002392": {"iri": iri, "label": "rabbit serum"}}
    with pytest.raises(ValueError, match="Missing explicitly reviewed native MICRO"):
        micro_declarations(document, [dict(row, comment="")])
    with pytest.raises(ValueError, match="changed native MICRO"):
        micro_declarations(document, [dict(row, object_label="different term")])
