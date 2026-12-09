"""Verify nested whole-material roles alongside distinct native recipe references (#2074)."""

from copy import deepcopy

import pytest

from kg_microbe.transform_utils.mediadive import input_manifest
from kg_microbe.transform_utils.mediadive import nested_material as nested
from kg_microbe.utils.ingredient_bundle_contract import canonical_json as encode
from kg_microbe.utils.ingredient_bundle_contract import content_sha256 as sha
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


def nested_fixture():
    """Return an authentic-shaped one-position intake and distinguishable synthetic source identities."""
    spec = deepcopy(input_manifest.registered())
    locator = "mediadive.solution:100#recipe/3"
    originals = {
        locator: {"solution_id": 91, "compound_id": None, "solution": "Test stock", "amount": 1.25, "unit": "test-unit"}
    }
    rows = [
        {
            "coordinate_sha256": sha(locator.encode()),
            "source_record_sha256": sha(encode(originals[locator])),
            "native_audit_row_sha256": "d" * 64,
        }
    ]
    definition = {"id": 91, "name": "Test stock"}
    entry = {
        "role": nested.ROLE,
        "source_id": "mediadive.solution:91",
        "native_owner": "MIM:0008001",
        "owner_sha256": "1" * 64,
        "owner_name": "Test stock",
        "positions": 1,
        "coordinate_set_sha256": sha(encode(rows)),
        "definition_sha256": sha(encode(definition)),
        "companion_sha256": "2" * 64,
    }
    spec["nested_stock"] = entry
    packet = {
        "profile": "mediadive-nested-stock-intake-2074-v1",
        "selection": "complete",
        "source_id": entry["source_id"],
        "source_definition_sha256": entry["definition_sha256"],
        "source_files_sha256": {
            **spec["provider_inputs"],
            "catalogue": "a" * 64,
            "sssom": spec["release"]["archive_sha256"],
            "companion": entry["companion_sha256"],
        },
        "candidate_role": "ingredient",
        "retained_native_role": "nested_recipe_reference",
        "scientific_scope": "source_defined_whole_stock",
        "graph_positions_admitted": 0,
        "production_release_approval": False,
        "owner": {
            "mim_id": entry["native_owner"],
            "owner_sha256": entry["owner_sha256"],
            "ingredient_type": "STOCK_SOLUTION",
            "external_assertions": 0,
            "reviewed_source_revision": spec["release"]["mim_revision"],
            **{k: spec["release"][k] for k in ("registry_sha256", "lifecycle_sha256")},
        },
        "reviews": {
            role: {"outcome": "supported", "target_id": "stock-91", "review_id": role, "independence": independence}
            for role, independence in (("primary", "self_review"), ("skeptic", "independent"))
        },
        "packet_positions": 1,
        "original_cohort_positions": 1,
        "coordinates": rows,
        "coordinates_sha256": sha(encode(rows)),
    }
    body = encode(packet)
    spec["artifacts"][nested.ROLE] = {"filename": "nested.json", "sha256": sha(body)}
    return spec, {nested.ROLE: body, input_manifest.ROLE: encode(spec)}, originals


def test_original_and_derived_roles_are_independently_conserved():
    """Only the dedicated second claim supplies a permanent eligible endpoint."""
    spec, bodies, originals = nested_fixture()
    positions = nested.Positions(spec, bodies[nested.ROLE])
    [(locator, original)] = originals.items()
    original_text = encode(original).decode()
    graph = positions.edge(locator, original_text)
    native = {
        "source_assertion_id": locator,
        "source_record": original_text,
        "subject": locator.split("#")[0],
        "predicate": "biolink:has_part",
        "object": positions.source_id,
        "relation": "BFO:0000051",
        "primary_knowledge_source": "infores:mediadive",
        "knowledge_level": "observation",
        "agent_type": "manual_agent",
        "value": "1.25",
        "unit": "test-unit",
    }
    native_seen, derived_seen = set(), set()
    assert positions.observe_native(native, native_seen)
    assert positions.observe_material(graph, derived_seen)
    assert native_seen == derived_seen == positions.keys()
    assert positions.observe_material(native, set()) is False
    assert positions.observe_native(graph, set()) is False
    with pytest.raises(SourceFinalizationRequired):
        nested.reject_unselected(graph)
    with pytest.raises(SourceFinalizationRequired):
        positions.edge(locator, encode({**original, "compound_id": 91}).decode())
    for key, value in (
        ("value", "1"),
        ("object", positions.source_id),
        ("agent_type", "manual_agent"),
        ("source_assertion_id", locator),
        ("subject", "mediadive.solution:71"),
    ):
        with pytest.raises(SourceFinalizationRequired):
            positions.observe_material({**graph, key: value}, set())


def test_recipe_reference_and_stock_keep_distinct_identifiers():
    """Reject same-material mappings between the stock owner and provider recipe in either direction."""
    spec, bodies, _ = nested_fixture()
    positions = nested.Positions(spec, bodies[nested.ROLE])
    for recipe in (
        positions.source_id,
        "https://mediadive.dsmz.de/solution/91",
        "https://mediadive.dsmz.de/rest/solution/91",
    ):
        for owner in positions.aliases:
            for left, right in ((recipe, owner), (owner, recipe)):
                with pytest.raises(SourceFinalizationRequired, match="identity mapping"):
                    positions.observe_material(
                        {
                            "subject": left,
                            "object": right,
                            "predicate": "biolink:related_to",
                            "relation": "https://www.w3.org/2002/07/owl#sameAs",
                        },
                        set(),
                    )
                with pytest.raises(SourceFinalizationRequired, match="resolving alias"):
                    positions.observe_node({"id": left, "xref": f"unrelated|{right}"})
