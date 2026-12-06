"""Verify separate signed source scopes against their original provider records and all reviewed coordinates."""

import hashlib
import json
from types import SimpleNamespace

import pytest

from kg_microbe.merge_utils.full_source_supplement import selected_source_reviews
from kg_microbe.merge_utils.singleton_source_review import SINGLETONS, verify_singleton
from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.mim_registry.overlay import read_graph
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON
from tests.test_mim_registry_overlay import write_graph


@pytest.mark.parametrize("name", ["mediadive-1315", "mediadive-2364"])
@pytest.mark.parametrize("fault", [None, "provider", "occurrence", "identity", "missing", "owner_state", "declaration"])
def test_every_independent_native_provider_coordinate_is_required(tmp_path, name, fault):
    """One reviewed link can cover multiple occurrences and can lead to an externally unmapped owner."""
    scope = SINGLETONS[name]
    source, owner = scope.source, scope.owner
    media = tmp_path / "mediadive"
    write_graph(
        media / "nodes.tsv",
        [{"id": source, "category": "biolink:ChemicalEntity", "name": "Original declaration"}],
        nodes=True,
    )
    declaration = next(read_graph(media / "nodes.tsv", nodes=True))
    if fault == "declaration":
        declaration["name"] = "Another declaration"
    raw, edges, occurrences = {}, [], []
    for i, locator in enumerate(scope.locators, 1):
        solution, order = locator.removeprefix("mediadive.solution:").split("#recipe/")
        record = {"compound_id": int(source.split(":")[1]), "recipe_order": int(order), "amount": i}
        raw[solution] = {"recipe": [{} for _ in range(int(order) - 1)] + [record]}
        edges.append(
            dict(
                subject="mediadive.solution:" + solution,
                predicate="biolink:has_part",
                object=source,
                relation="BFO:0000051",
                primary_knowledge_source="infores:mediadive",
                source_assertion_id=locator,
                source_record=canonical_json(record).decode(),
            )
        )
        occurrences.append(
            {
                "position": i,
                "row": dict(
                    kind="raw_solution_recipe",
                    provider="mediadive",
                    source_id=source,
                    physical_position=order,
                    source_locator=locator,
                    source_record_json=canonical_json(record).decode(),
                ),
            }
        )
    write_graph(media / "edges.tsv", edges, nodes=False)
    provider = tmp_path / "solutions.json"
    provider.write_bytes(canonical_json(raw))
    digest = hashlib.sha256(provider.read_bytes()).hexdigest()
    identity = {"path": str(provider), "sha256": digest}
    (media / "source_finalization.json").write_text(json.dumps({"consumed_inputs": {"mediadive_solutions": identity}}))
    for occurrence in occurrences:
        occurrence["row"].update(original_input=str(provider), original_input_sha256=digest)
    if fault == "missing":
        occurrences.pop()
    elif fault == "occurrence":
        occurrences[-1]["row"]["source_locator"] = "mediadive.solution:999#recipe/1"
    elif fault == "provider":
        provider.write_text("{}")
    payload = {
        "mapping_status": "unknown" if fault == "owner_state" else scope.mapping_status,
        "source_row": {"source_id": source, "current_graph_node_rows_json": json.dumps([{"row": declaration}])},
        "occurrences": occurrences,
    }
    binding = {"object_id": owner.replace("MIM.ingredient:", "MIM:")}
    evidence = {source: {ASSERTION_JSON: json.dumps({"payload": {"binding": binding, "payload": payload}})}}
    candidate = SimpleNamespace(
        resolve_source=lambda identifier, *, occurrence_position: owner if fault != "identity" else None
    )
    args = (
        scope,
        media,
        candidate,
        {source: {"object": owner}},
        evidence,
        {owner: {"ingredient_record_kind": "registry_owner"}},
        SourceAdmission(),
    )
    if fault:
        with pytest.raises(ValueError):
            verify_singleton(*args)
    else:
        proof = verify_singleton(*args)
        assert set(proof) == set(scope.locators)
        assert all(item["owner"] == owner and item["source"] == source for item in proof.values())


def test_four_sources_require_three_distinct_review_scopes():
    """The two-case package remains independently usable; selecting both singleton reviews adds three positions."""
    for choices in (["mediadive-1977-2024"], ["mediadive-1977-2024", *SINGLETONS]):
        selected = selected_source_reviews(
            {"profile": "kg-microbe-reviewed-source-supplements/v1", "packages": dict.fromkeys(choices, {})}
        )
        assert set(selected) == set(choices)
        assert 2 + sum(len(scope.locators) for scope in selected.values() if scope) == (2 if len(choices) == 1 else 5)
