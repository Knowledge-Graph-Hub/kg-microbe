"""Exercise the ordinary JCM 403 occurrence and archive boundaries."""

import copy

import pytest

from kg_microbe.merge_utils.artifact_manifest import write_graph_archive, write_loose_manifest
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


def test_merge_requires_selected_participating_source():
    """Reject old sources, a diagnostic merge, a dependency-only source and an unknown selection."""
    selected = {"source": "mediadive", "participation": "graph_input", "reviewed_ingredient_profile": reviewed.PROFILE}
    reviewed.require_selection(reviewed.PROFILE, [selected])
    for values in (
        [],
        [{**selected, "participation": "admitted_dependency"}],
        [{**selected, "reviewed_ingredient_profile": None}],
    ):
        with pytest.raises(SourceFinalizationRequired):
            reviewed.require_selection(reviewed.PROFILE, values)
    with pytest.raises(SourceFinalizationRequired):
        reviewed.require_selection("other", [selected])


@pytest.mark.parametrize("compressed", [False, True])
def test_verify_actual_packaged_endpoint(tmp_path, monkeypatch, compressed):
    """Check both package writers and reject a manifest-consistent graph with the wrong endpoint."""
    raw = {"compound_id": 1855, "compound": "source pointer"}
    locator = "mediadive.solution:1#recipe/1"
    ledger = tmp_path / "kg_reviewed_mediadive_ingredients.tsv"
    ledger.write_text(
        "source_assertion_id\tcomplete_source_row_sha256\n"
        + locator
        + "\t"
        + content_sha256(canonical_json(raw))
        + "\n"
    )
    monkeypatch.setitem(reviewed.PINS, reviewed.LEDGER_ROLE, content_sha256(ledger.read_bytes()))
    nodes, edges = tmp_path / "kg_nodes.tsv", tmp_path / "kg_edges.tsv"
    nodes.write_text("id\tname\n" + reviewed.OWNER + "\t" + reviewed.NAME + "\n")
    review = {"profile": reviewed.PROFILE, "ledger": ledger.name, "input_sha256": reviewed.PINS}
    provenance = {
        "source_finalization": {"required": True, "diagnostic_opt_out": False},
        "source_qualifications": [
            {"source": "mediadive", "participation": "graph_input", "reviewed_ingredient": review}
        ],
    }
    output = tmp_path / ("kg.tar.gz" if compressed else "kg_manifest.json")
    write = write_graph_archive if compressed else write_loose_manifest
    verify = reviewed.verify_archive if compressed else reviewed.verify_loose
    for owner in (reviewed.OWNER, reviewed.SOURCE):
        edges.write_text(
            "subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n"
            + "\t".join(("mediadive.solution:1", "biolink:has_part", owner, locator, canonical_json(raw).decode()))
            + "\n"
        )
        write(output, [nodes, edges, ledger], provenance)
        if owner == reviewed.OWNER:
            verify(output, "kg")
        else:
            with pytest.raises(SourceFinalizationRequired):
                verify(output, "kg")
