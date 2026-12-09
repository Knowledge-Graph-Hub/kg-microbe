"""The MediaDive local owner audit preserves exact source identity and registry scope."""

import io
import json
import tarfile

import pytest

from scripts.adhoc.audit_mediadive_local_mim_owners import check_originals, digest, owner_agreement, registry_rows


def registry_fixture(active=False):
    """Create a minimal original registry row and its separately scoped provenance edge."""
    endpoint = "kgmicrobe.ingredient:example"
    row = {"subject_id": "MIM:0000001", "predicate_id": "skos:exactMatch", "object_id": endpoint}
    decision = {
        "source_position": "1",
        "row_sha256": digest(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()),
    }
    payload = json.dumps({"row": row, "decision": decision, "projection": "evidence_only"})
    pin = "1" * 64
    owner = "MIM.ingredient:0000001"
    body = (
        "subject\tpredicate\tobject\trelation\tingredient_bundle_sha256\tingredient_assertion_json\n"
        f"MIM.assertion:{pin}-1\tbiolink:related_to\t{owner}\tIAO:0000136\t{pin}\t{payload}\n"
    )
    if active:
        body += f"{owner}\tskos:exactMatch\t{endpoint}\tskos:exactMatch\t{pin}\t{payload}\n"
    node = f"id\tname\tingredient_record_kind\n{owner}\tExample\tregistry_owner\n"
    members = {
        "mim-reviewed-registry_nodes.tsv": node.encode(),
        "mim-reviewed-registry_edges.tsv": body.encode(),
    }
    members["manifest.json"] = json.dumps(
        {"members": {name: {"sha256": digest(b)} for name, b in members.items()}}
    ).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, value in members.items():
            item = tarfile.TarInfo(name)
            item.size = len(value)
            archive.addfile(item, io.BytesIO(value))
    return buffer.getvalue(), endpoint


def test_supported_local_target_only_appears_as_registry_evidence():
    """The public decision can be recovered while a local active endpoint is rejected."""
    raw, endpoint = registry_fixture()
    owners, evidence = registry_rows(raw, {endpoint})
    assert owners == {"MIM:0000001": "Example"}
    assert set(evidence) == {"1"}
    changed, _ = registry_fixture(active=True)
    with pytest.raises(ValueError, match="active registry edge"):
        registry_rows(changed, {endpoint})


def test_original_provider_occurrence_must_survive_finalization():
    """A provider row missing from the finalized inventory cannot count toward review."""
    inputs = {
        "solutions": b'{"1":{"id":1,"recipe":[{"compound_id":11}]}}',
        "ordinary_edges": b"subject\tpredicate\tobject\tsource_assertion_id\tsource_record\n",
    }
    with pytest.raises(ValueError, match="Missing original provider occurrence"):
        check_originals(
            inputs, {"mediadive.ingredient:11": {"occurrences": "1", "ordinary_candidate_endpoints": "example"}}
        )


def test_other_owner_authority_and_name_do_not_corroborate_the_exact_nominee():
    """A different permanent owner can carry a catalogue annotation or name without resolving the source."""
    evidence = owner_agreement(
        ["MIM:0000001"],
        ["MIM:0000002"],
        ["MIM:0000001", "MIM:0000002"],
        {"SUPPORTED": {"MIM:0000002"}, "WITHHOLD": {"MIM:0000001"}},
    )
    assert not evidence["exact_owner_is_sole_primary"]
    assert not evidence["exact_owner_is_sole_preferred_name"]
    assert evidence["catalogue_exact_supported_owner_overlap"] == []
    assert evidence["catalogue_exact_held_owner_overlap"] == ["MIM:0000001"]
    assert evidence["catalogue_other_supported_owners"] == ["MIM:0000002"]
