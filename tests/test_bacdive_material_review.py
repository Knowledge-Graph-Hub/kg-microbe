"""The BacDive material-only reader must retain source spelling, row identity and decision scope."""

import pytest

from kg_microbe import bacdive_material_review as review
from kg_microbe.merge_utils.source_admission import SourceAdmission


def example(tmp_path):
    """Construct a single source-key, native owner and matching released row."""
    name, key, target, owner = "Salicin", "bacdive.material-label:Salicin", "CHEBI:17814", "MIM:0002232"
    chemical = {"name": name, "chebi_id": ["17814"], "chebi_name": name, "pubchem_name": [], "pubchem_cid": []}
    typed = [{"role": "native_tested_utilization_substrate", "label": name, "target_id": target}]
    decision = {
        "source_id": key,
        "mim_id": owner,
        "chebi_id": target,
        "outcome": "propose_original_bacdive_material_link",
        "scope": "source_typed_substrate",
        "original_catalogue_position": 0,
        "source_material_rows_sha256": review.object_hash(typed),
        "original_catalogue_identity_sha256": review.object_hash(chemical),
    }
    raw = f"mim_id: {owner}\nidentifier: {target}\n".encode()
    (tmp_path / "owner.yaml").write_bytes(raw)
    proposal = {
        "source_key_sha256": review.digest(key.encode()),
        "current_source_action": "proposal_for_source_review",
        "original_proposal_sha256": review.object_hash(decision),
        "mim_id": owner,
        "provider_target": target,
        "december_exact_position": "5",
        "december_owner_sha256": review.digest(raw),
    }
    row = {
        "subject_id": owner,
        "source_position": "5",
        "row_sha256": "row-digest",
        "owner_record_sha256": review.digest(raw),
        "owner_record": "owner.yaml",
    }
    return decision, proposal, typed, [chemical], [row], {(owner, target): "row-digest"}, SourceAdmission(), tmp_path


def test_native_target_preserved_without_source_admission(tmp_path):
    """A checked external mapping remains a proposed source correspondence."""
    args = example(tmp_path)
    fact = review.material_fact(*args)
    assert fact["native_chemical_id"] == "CHEBI:17814"
    assert fact["source_action"] == "proposal_for_source_review"
    assert fact["proposed_mim_owner"] == "MIM:0002232"


@pytest.mark.parametrize("change", ["case", "position", "competing_owner", "source_scope", "owner_bytes"])
def test_unrelated_material_evidence_refused(tmp_path, change):
    """Separate spellings, competing owners and changes to decision scope cannot substitute for the original."""
    args = example(tmp_path)
    decision, proposal, typed, _, exact, *_ = args
    if change == "case":
        typed[0]["label"] = "salicin"
    elif change == "position":
        proposal["december_exact_position"] = "6"
    elif change == "competing_owner":
        exact.append(dict(exact[0], subject_id="MIM:0000001"))
    elif change == "source_scope":
        decision["scope"] = "medium_ingredient"
    else:
        (tmp_path / "owner.yaml").write_text("mim_id: MIM:0000001\n")
    with pytest.raises(ValueError):
        review.material_fact(*args)
