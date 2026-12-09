"""Exercise the ordinary JCM 403 occurrence and archive boundaries."""

import copy

import pytest

from kg_microbe.transform_utils.mediadive import reviewed_ingredient as reviewed
from kg_microbe.utils.ingredient_bundle_contract import canonical_json, content_sha256
from kg_microbe.utils.source_finalization import SourceFinalizationRequired


def test_only_enrolled_inputs_and_original_ledger_are_admitted():
    """Exercise real source ledger bytes and every required release/source binding."""
    ledger = reviewed.FILES[reviewed.LEDGER_ROLE].read_bytes()
    assert len(reviewed.positions(ledger)) == 11
    with pytest.raises(SourceFinalizationRequired):
        reviewed.positions(ledger + b"\n")
    snapshots = {
        role: {"sha256": digest, "path": str(reviewed.FILES.get(role, role))} for role, digest in reviewed.PINS.items()
    }
    reviewed.check_inputs(snapshots)
    for role in snapshots:
        changed = copy.deepcopy(snapshots)
        changed[role]["sha256"] = "0" * 64
        with pytest.raises(SourceFinalizationRequired):
            reviewed.check_inputs(changed)


def test_actual_graph_members_and_original_record_are_required():
    """Reject a placeholder match, wrong position, extra occurrence, lost evidence or active withheld equivalence."""
    locator = "mediadive.solution:1#recipe/1"
    raw = {"compound_id": 1855, "compound": "source pointer"}
    ledger = {locator: content_sha256(canonical_json(raw))}
    node = {"id": reviewed.OWNER, "name": reviewed.NAME}
    edge = {
        "subject": "mediadive.solution:1",
        "predicate": "biolink:has_part",
        "object": reviewed.OWNER,
        "source_assertion_id": locator,
        "source_record": canonical_json(raw).decode(),
    }
    reviewed.verify_members([node], [edge], ledger)
    for nodes, edges in [
        ([node], [{**edge, "object": reviewed.SOURCE}]),
        ([node], [{**edge, "source_record": '{"compound_id":1855}'}]),
        ([node], [{**edge, "predicate": "biolink:related_to"}]),
        ([node], [{**edge, "source_assertion_id": locator + "2"}]),
        ([node], [edge, edge]),
        ([node], []),
        ([{**node, "synonym": "source pointer"}], [edge]),
        ([node, {"id": reviewed.SOURCE, "name": "source pointer"}], [edge]),
        ([node], [edge, {"subject": "MICRO:0000460", "object": reviewed.OWNER, "predicate": "skos:closeMatch"}]),
    ]:
        with pytest.raises(SourceFinalizationRequired):
            reviewed.verify_members(nodes, edges, ledger)
