"""Boundaries for source-independent reviewed registry and external-release graph projection."""

import copy
import io
import json
import tarfile
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from kg_microbe.transform_utils.mim_registry import registry
from kg_microbe.transform_utils.mim_registry.graph import (
    INVENTORY_FIELD,
    MATERIAL_TYPE_FIELD,
    RegistryGraph,
    registry_owner_node,
    validate_fields,
)
from kg_microbe.transform_utils.mim_registry.mim_registry import merge_build
from kg_microbe.transform_utils.mim_registry.registry import (
    inventory_categories,
    micro_declarations,
    native_category_validator,
    reviewed_inventory_categories,
    selected_inputs,
)
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON
from scripts.mim_reviewed_release import row_sha256


def scoped_graph(categories=None):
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
    owners = {owner: {"label": "one"}, "MIM:0000002": {"label": "unmapped"}}
    for identifier, values in (categories or {}).items():
        owners[identifier]["inventory_categories"] = values
    return RegistryGraph(bundle, owners), released


@pytest.mark.parametrize("identifier", ["MIM:0000001", "MIM:0000002"])
def test_native_category_is_scoped_to_its_registered_owner(identifier):
    """A reaction input can have a mapped or unmapped owner, with independently reviewed edges."""
    category = "BIOCHEMICAL_REACTION_SUBSTRATE"
    original, _ = scoped_graph()
    graph, _ = scoped_graph({identifier: [category]})
    assert original.edges == graph.edges
    selected = identifier.replace("MIM:", "MIM.ingredient:")
    assert [n["id"] for n in graph.nodes.values() if n.get(INVENTORY_FIELD)] == [selected]
    graph.verify(graph.nodes.values(), graph.edges.values())
    for row in graph.nodes.values():
        if row.get("ingredient_profile"):
            validate_fields(row, is_node=True)
        altered = dict(row)
        if row["id"] == selected:
            assert altered.pop(INVENTORY_FIELD) == category
        else:
            altered[INVENTORY_FIELD] = category
        nodes = dict(graph.nodes)
        nodes[row["id"]] = altered
        with pytest.raises(ValueError, match="Changed registry|External target"):
            graph.verify(nodes.values(), graph.edges.values())
    for row in graph.edges.values():
        altered = dict(row, **{INVENTORY_FIELD: category})
        with pytest.raises(ValueError):
            validate_fields(altered, is_node=False)
        with pytest.raises(ValueError, match="Changed registry"):
            graph.verify(graph.nodes.values(), [altered])


@pytest.mark.parametrize(
    "values", [None, "BIOCHEMICAL_REACTION_SUBSTRATE", ["medium"], [{}], ["BIOCHEMICAL_REACTION_SUBSTRATE"] * 2]
)
def test_native_inventory_category_requires_unique_controlled_terms(values):
    """Reject scalar, conflicting and unknown native input before graph construction."""
    with pytest.raises(ValueError, match="inventory categories"):
        inventory_categories({"inventory_categories": values})
    assert inventory_categories({}) == inventory_categories({"inventory_categories": []}) == []


def test_material_class_retains_the_original_native_granularity():
    """An explicitly named class remains a class on its own permanent node."""
    graph, _ = scoped_graph()
    owner = "MIM:0000002"
    class_node = registry_owner_node(
        owner, {"label": "material family", "ingredient_type": "CHEMICAL_CLASS"}, graph.manifest
    )
    validate_fields(class_node, is_node=True)
    assert class_node[MATERIAL_TYPE_FIELD] == "CHEMICAL_CLASS"
    assert INVENTORY_FIELD not in class_node
    with pytest.raises(ValueError, match="Invalid native material"):
        validate_fields(dict(class_node, **{MATERIAL_TYPE_FIELD: "specific molecule"}), is_node=True)
    native = dict(graph.nodes)
    native[class_node["id"]] = dict(native[class_node["id"]], **{MATERIAL_TYPE_FIELD: "CHEMICAL_CLASS"})
    with pytest.raises(ValueError, match="Changed registry"):
        graph.verify(native.values(), graph.edges.values())
    edge = next(iter(graph.edges.values()))
    with pytest.raises(ValueError, match="Invalid reviewed registry"):
        validate_fields(dict(edge, **{MATERIAL_TYPE_FIELD: "CHEMICAL_CLASS"}), is_node=False)


def native_test_archive(tmp_path, members):
    """Pack exact archive member bytes in the directory layout the registry reader opens."""
    path, commit = tmp_path / "native.tar.gz", "a" * 40
    with tarfile.open(path, "w:gz") as archive:
        for name, raw in members.items():
            member = tarfile.TarInfo(f"MediaIngredientMech-{commit}/{name}")
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    return path, commit


@pytest.mark.parametrize(
    "kind, class_schema, succeeds",
    [
        ("CHEMICAL_CLASS", False, False),
        ("CHEMICAL_CLASS", True, True),
        ("SINGLE_INGREDIENT", False, True),
    ],
)
def test_native_schema_generation_must_support_class_records(tmp_path, monkeypatch, kind, class_schema, succeeds):
    """An older archive cannot introduce a new class value through an unvalidated YAML field."""
    checker = b"def parse_registry(*args): return {}\ndef validate_records(*args): pass\n"
    updated_schema = b"schema defining CHEMICAL_CLASS"
    monkeypatch.setattr(registry, "NATIVE_VALIDATOR_SHA256", registry.sha(checker))
    monkeypatch.setattr(registry, "CLASS_SCHEMA_SHA256", registry.sha(updated_schema))
    owner = {"mim_id": "MIM:0000001", "preferred_term": "material", "mapping_status": "MAPPED", "ingredient_type": kind}
    members = {
        registry.REGISTRY: b"mint",
        registry.LIFECYCLE: b"lifecycle",
        registry.NATIVE_VALIDATOR: checker,
        registry.NATIVE_SCHEMA: updated_schema if class_schema else b"earlier schema",
        "data/ingredients/mapped/material.yaml": yaml.safe_dump(owner).encode(),
    }
    path, commit = native_test_archive(tmp_path, members)
    if succeeds:
        owners, authority = registry.registry_records(path, commit)
        assert (registry.NATIVE_SCHEMA in authority) == (kind == "CHEMICAL_CLASS")
        assert owners["MIM:0000001"].get("ingredient_type") == (kind if class_schema else None)
    else:
        with pytest.raises(ValueError, match="Unreviewed native chemical class schema"):
            registry.registry_records(path, commit)


@pytest.mark.parametrize(
    "polymer_schema,polymer_validator", [(True, True), (True, False), (False, True), (False, False)]
)
def test_native_unmapped_source_polymer_requires_paired_evidence(
    tmp_path, monkeypatch, polymer_schema, polymer_validator
):
    """Replay an original source accession for a variable polymer against each native generation."""
    checker = b"def parse_registry(*args): return {}\ndef validate_records(*args): pass\n"
    schema, earlier = b"source-defined polymer schema", b"ontology-only class schema"
    monkeypatch.setattr(registry, "NATIVE_VALIDATOR_SHA256", registry.sha(checker))
    monkeypatch.setattr(registry, "LOCAL_POLYMER_SCHEMA_SHA256", registry.sha(schema))
    monkeypatch.setattr(registry, "CLASS_SCHEMA_SHA256", registry.sha(earlier))
    source = "rheav:Compound_14707"
    name, category = "linear maltodextrin", "BIOCHEMICAL_REACTION_SUBSTRATE"
    evidence = {
        "category": category,
        "source": "Rhea",
        "source_role": "reaction_input",
        "source_material_id": source,
        "identity_evidence_sha256": "a" * 64,
        "source_evidence_sha256": "b" * 64,
        "original_source_key": "KGMVOCABv1:" + registry.sha(b"rhea_mappings\x00endpoint\x00" + source.encode()),
        "source_name_sha256": registry.sha(name.encode()),
        "polymer_index": "n",
    }
    event = {
        "action": "RECORDED_REACTION_INPUT_CATEGORY",
        "curator": "fixture",
        "timestamp": "2026-12-08T00:00:00Z",
        "inventory_category_evidence": evidence,
    }
    record = {
        "mim_id": "MIM:0000001",
        "identifier": "UNMAPPED_0001",
        "preferred_term": name,
        "mapping_status": "UNMAPPED",
        "inventory_categories": [category],
        "ingredient_type": "CHEMICAL_CLASS",
        "curation_history": [event],
    }
    module = (
        Path(__file__).parent / "resources/ingredient_bundle/native/mim-local-polymer-validator.txt"
        if polymer_validator
        else files("kg_microbe").joinpath("profiles/mim_inventory_categories.txt")
    )
    members = {
        registry.REGISTRY: b"mint",
        registry.LIFECYCLE: b"lifecycle",
        registry.NATIVE_VALIDATOR: checker,
        registry.NATIVE_SCHEMA: schema if polymer_schema else earlier,
        registry.NATIVE_CATEGORY_VALIDATOR: module.read_bytes(),
        "data/ingredients/unmapped/material.yaml": yaml.safe_dump(record).encode(),
    }
    archive = native_test_archive(tmp_path, members)
    if polymer_schema and polymer_validator:
        owners, authority = registry.registry_records(*archive)
        owner = owners["MIM:0000001"]
        assert (owner["mapping_status"], owner["ingredient_type"], owner["inventory_categories"]) == (
            "UNMAPPED",
            "CHEMICAL_CLASS",
            [category],
        )
        assert authority[registry.NATIVE_SCHEMA] == registry.sha(schema)
        assert authority[registry.NATIVE_CATEGORY_VALIDATOR] == registry.LOCAL_POLYMER_VALIDATOR_SHA256
    else:
        message = "schema and validator together" if polymer_schema != polymer_validator else "complete"
        with pytest.raises(ValueError, match=message):
            registry.registry_records(*archive)


def test_historical_reader_rejects_a_newer_local_polymer_profile(tmp_path, monkeypatch):
    """The original archive has its own parity validator even if another valid profile is installed."""
    fixture = Path(__file__).parent / "resources/ingredient_bundle/native"
    installed = tmp_path / "profiles/mim_inventory_categories.txt"
    installed.parent.mkdir()
    installed.write_bytes((fixture / "mim-local-polymer-validator.txt").read_bytes())
    monkeypatch.setattr(registry, "files", lambda _: tmp_path)
    with pytest.raises(ValueError, match="Changed historical"):
        native_category_validator((fixture / "mim-inventory-validator.txt").read_bytes(), tmp_path)


@pytest.mark.parametrize("first_generation", [True, False])
def test_native_category_evidence_is_typed_and_binds_the_material(tmp_path, first_generation):
    """Missing evidence or a different ChEBI form cannot qualify a material as a reaction substrate."""
    category = "BIOCHEMICAL_REACTION_SUBSTRATE"
    path = (
        Path(__file__).parent / "resources/ingredient_bundle/native/mim-inventory-validator.txt"
        if first_generation
        else files("kg_microbe").joinpath("profiles/mim_inventory_categories.txt")
    )
    raw = path.read_bytes()
    with pytest.raises(ValueError, match="Unreviewed"):
        native_category_validator(raw + b"\n", tmp_path)
    validate = native_category_validator(raw, tmp_path)
    proof = {
        "category": category,
        "source": "Rhea",
        "source_role": "reaction_input",
        "source_material_id": "CHEBI:52051",
        "source_evidence_sha256": "b" * 64,
        "identity_evidence_sha256": "a" * 64,
    }
    event = {
        "action": "RECORDED_REACTION_INPUT_CATEGORY",
        "inventory_category_evidence": proof,
        "curator": "fixture",
        "timestamp": "2026-12-08T02:00:00Z",
    }
    record = {"inventory_categories": [category], "curation_history": [event], "mapping_status": "MAPPED"}
    assert reviewed_inventory_categories(record, validate) == [category]
    assert reviewed_inventory_categories({}, None) == []
    for key in ("curator", "timestamp"):
        altered = dict(event)
        del altered[key]
        with pytest.raises(ValueError):
            reviewed_inventory_categories(dict(record, curation_history=[altered]), validate)
    with pytest.raises(ValueError, match="Missing native"):
        reviewed_inventory_categories(record, None)
    for key, value in (
        ("source_role", "unspecified"),
        ("identity_evidence_sha256", "?"),
        ("source_material_id", "unrelated:1"),
        ("extra_field", "unsupported"),
    ):
        altered = dict(event, inventory_category_evidence={**proof, key: value})
        with pytest.raises(ValueError):
            reviewed_inventory_categories(dict(record, curation_history=[altered]), validate)
    with pytest.raises(ValueError, match="requires"):
        reviewed_inventory_categories(dict(record, curation_history=[]), validate)
    with pytest.raises(ValueError, match="differs"):
        reviewed_inventory_categories(
            dict(record, ontology_mapping={"ontology_id": "CHEBI:1", "mapping_quality": "EXACT_MATCH"}), validate
        )
    with pytest.raises(ValueError, match="differs"):
        reviewed_inventory_categories(dict(record, identifier="CHEBI:1"), validate)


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


def test_paired_graph_preserves_unmapped_material_and_excludes_registered_rejection():
    """A registered rejection cannot become a material node in the selected pair."""
    reviewed = SimpleNamespace(manifest_sha256="a" * 64, supported_rows=[], withheld_rows=[], disposition_rows=[])
    owners = {
        "MIM:0000001": {"label": "first", "mapping_status": "UNMAPPED", "ingredient_node": True},
        "MIM:0000002": {"label": "second", "mapping_status": "REJECTED", "ingredient_node": False},
    }
    assert set(RegistryGraph(reviewed, owners).nodes) == {"MIM.ingredient:0000001"}
    legacy = {mid: {k: v for k, v in item.items() if k != "ingredient_node"} for mid, item in owners.items()}
    assert len(RegistryGraph(reviewed, legacy).nodes) == 2


@pytest.mark.parametrize("fault", ["", "owner", "status", "decision", "missing", "supported", "older_recipe"])
def test_successor_retains_the_unmapped_p3556_owner_and_its_original_withdrawal(fault):
    """Accept the reviewed moved owner while rejecting any changed owner or positive projection."""
    hold = registry.mim_conservative_refresh._downstream_hold_policy()
    owner = {
        "path": "data/ingredients/unmapped/L-alpha-Phosphatidylcholine.yaml",
        "sha256": "4a0a3a11a53a36eca399af556aefaaae8ffdd271db0cd3222e8e465500ac6d41",
        "mapping_status": "UNMAPPED",
    }
    decision = {
        "subject_id": "MIM:0001438",
        "source_position": "1614",
        "predicate_id": "skos:exactMatch",
        "object_id": "CHEBI:86658",
        "disposition": "WITHHOLD",
        "owner_record": owner["path"],
        "owner_record_sha256": owner["sha256"],
        "row_sha256": "6ad59107f36e31bab8cc5a439b29f86824c1b909c898b287fd8c8ef86acaf1ac",
    }
    reviewed = SimpleNamespace(supported_rows=[], disposition_rows=[decision])
    recipe = registry.mim_successor_release.RECIPE
    if fault == "owner":
        owner["sha256"] = "b" * 64
    elif fault == "status":
        owner["mapping_status"] = "MAPPED"
    elif fault == "decision":
        decision["object_id"] = "CHEBI:1"
    elif fault == "missing":
        reviewed.disposition_rows.clear()
    elif fault == "supported":
        reviewed.supported_rows.append({"subject_id": "MIM:0001438"})
    elif fault == "older_recipe":
        recipe = registry.refresh_reviewed_mim.STABLE_RECIPE
    if fault:
        with pytest.raises(ValueError, match="held MIM owner"):
            registry.verify_held_owner(owner, reviewed, hold, recipe)
    else:
        registry.verify_held_owner(owner, reviewed, hold, recipe)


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
