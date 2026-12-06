"""Authenticate the original occurrences in the separately reviewed MediaDive singleton packages."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from kg_microbe.transform_utils.mim_registry.overlay import read_graph
from kg_microbe.transform_utils.mim_registry.registry import require
from kg_microbe.utils.ingredient_bundle_contract import canonical_json
from kg_microbe.utils.stable_ingredient_kgx import ASSERTION_JSON, stable_graph_id


@dataclass(frozen=True)
class Singleton:
    """Identify one independently signed native source review and its actual original provider assertions."""

    package: str
    native: str
    source: str
    owner: str
    mapping_status: str
    locators: tuple[str, ...]


SINGLETONS = {
    "mediadive-1315": Singleton(
        "08d40211ab71394e12d25b12b9d93db3035b8f1d865140675f16b2bc068030ec",
        "ed0d44c79557ba3e898cb05193f8e6efbcb1a1e5145177cf48f733c9c63c3084",
        "mediadive.ingredient:1315",
        "MIM.ingredient:0002290",
        "MAPPED",
        ("mediadive.solution:3033#recipe/6",),
    ),
    "mediadive-2364": Singleton(
        "a9343479e8c207bea9dd790523c5731247f54f6afc8b367c815f1c854b4c95e9",
        "6ade8373cc5101112b32a6641b5de70b89cf209e01b3f8a8a9ec9a096b4f9b88",
        "mediadive.ingredient:2364",
        "MIM.ingredient:0002870",
        "UNMAPPED",
        ("mediadive.solution:6086#recipe/1", "mediadive.solution:6233#recipe/1"),
    ),
}


def verify_singleton(scope, media, candidate, claims, evidence, registry_nodes, admission):
    """Join the review to the admitted provider generation, whole current declaration and every current occurrence."""
    decision = json.loads(evidence[scope.source][ASSERTION_JSON])["payload"]
    payload = decision["payload"]
    require(
        claims[scope.source]["object"] == stable_graph_id(decision["binding"]["object_id"]) == scope.owner
        and registry_nodes.get(scope.owner, {}).get("ingredient_record_kind") == "registry_owner"
        and payload["mapping_status"] == scope.mapping_status
        and payload["source_row"]["source_id"] == scope.source,
        "Unexpected singleton identity or owner declaration",
    )
    native_nodes = json.loads(payload["source_row"]["current_graph_node_rows_json"])
    current = [(n, r) for n, r in enumerate(read_graph(media / "nodes.tsv", nodes=True), 1) if r["id"] == scope.source]
    require(
        len(current) == len(native_nodes) == 1 and current[0][1] == native_nodes[0]["row"],
        "Singleton declaration differs",
    )
    selected = {}
    for position, row in enumerate(read_graph(media / "edges.tsv", nodes=False), 1):
        if (
            row["object"] == scope.source
            and row["predicate"] == "biolink:has_part"
            and row["subject"].startswith("mediadive.solution:")
        ):
            locator = row["source_assertion_id"]
            require(locator not in selected, "Duplicate singleton provider observation")
            selected[locator] = (position, row)
    require(
        set(selected) == set(scope.locators) and len(payload["occurrences"]) == len(selected),
        "Singleton ordinary occurrence scope differs",
    )
    source = admission.read_json(media / "source_finalization.json")["consumed_inputs"]["mediadive_solutions"]
    provider_file = Path(source["path"])
    require(admission.capture(provider_file)["sha256"] == source["sha256"], "Singleton provider generation differs")
    raw = admission.read_json(provider_file)
    proofs = {}
    for item in payload["occurrences"]:
        occurrence = item["row"]
        locator = occurrence["source_locator"]
        require(locator in selected and locator not in proofs, "Singleton native locator differs")
        position, edge = selected[locator]
        solution, order = locator.removeprefix("mediadive.solution:").split("#recipe/")
        provider = raw[solution]["recipe"][int(order) - 1]
        require(
            occurrence["kind"] == "raw_solution_recipe"
            and occurrence["provider"] == "mediadive"
            and occurrence["source_id"] == scope.source
            and occurrence["physical_position"] == order
            and occurrence["original_input_sha256"] == source["sha256"]
            and provider["recipe_order"] == int(order)
            and edge["subject"] == "mediadive.solution:" + solution
            and "mediadive.ingredient:" + str(provider["compound_id"]) == scope.source
            and json.loads(edge["source_record"]) == provider == json.loads(occurrence["source_record_json"])
            and candidate.resolve_source(scope.source, occurrence_position=item["position"]) == scope.owner,
            "Native singleton occurrence and current provider statement differ",
        )
        proofs[locator] = {
            "source": scope.source,
            "owner": scope.owner,
            "native_position": item["position"],
            "ordinary_node_row": current[0][0],
            "ordinary_edge_row": position,
            "ordinary_edge_payload_sha256": hashlib.sha256(canonical_json(edge)).hexdigest(),
            "ordinary_declaration_sha256": hashlib.sha256(canonical_json(current[0][1])).hexdigest(),
            "provider_pointer": f"/{solution}/recipe/{int(order) - 1}",
            "provider_sha256": source["sha256"],
            "source_record_sha256": hashlib.sha256(canonical_json(provider)).hexdigest(),
        }
    return proofs
