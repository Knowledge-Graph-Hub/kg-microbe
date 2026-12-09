"""Verify the separation of current and historical MIM review authority."""

import csv
import hashlib
import io
import json

import pytest

from scripts import mim_reviewed_release as bundle
from scripts import mim_successor_release as successor
from scripts import refresh_reviewed_mim as refresh


def test_pinned_successor_is_opt_in():
    """The ordinary CLI can select the paired receipt and still accepts the existing release."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    pin = refresh.load_release_pin(root, refresh.SUCCESSOR_PIN_FILE)
    assert pin["export_recipe"]["id"] == successor.RECIPE
    assert refresh.load_release_pin(root)["export_recipe"]["id"] != successor.RECIPE
    assert pin["manifest_sha256"] == "9948440dff7f71e883689d5521186b0cf021de36b53755fff745effbeb00c86a"


@pytest.mark.parametrize("change", [False, True])
def test_verifier_bound_before_ordinary_release_validation(tmp_path, monkeypatch, change):
    """Record the verifier read by the first stage and reject drift before downstream construction."""
    from pathlib import Path

    from scripts import mim_conservative_refresh

    root = Path(__file__).resolve().parents[1]
    verifier = tmp_path / "verifier.py"
    verifier.write_bytes(b"initial verifier")
    monkeypatch.setattr(successor, "__file__", str(verifier))

    def validate(*args, **kwargs):
        """Change the verifier after its first read when exercising the failure path."""
        if change:
            verifier.write_bytes(b"changed after initial verification")
        return {}

    monkeypatch.setattr(refresh, "validate_immutable_export", validate)
    monkeypatch.setattr(mim_conservative_refresh, "build_conservative_candidate", lambda **kwargs: kwargs)
    options = dict(
        repo_root=root,
        data_root=tmp_path,
        release_directory=tmp_path,
        output_directory=tmp_path / "output",
        source_archive=tmp_path / "source.tar.gz",
        pin_file=refresh.SUCCESSOR_PIN_FILE,
    )
    if change:
        with pytest.raises(ValueError, match="Successor verifier changed"):
            refresh.build_candidate(**options)
    else:
        result = refresh.build_candidate(**options)
        assert result["provenance_inputs"][verifier] == hashlib.sha256(b"initial verifier").hexdigest()


def _table(rows, fields):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


@pytest.mark.parametrize(
    "fault",
    (
        "",
        "owner",
        "companion",
        "evidence",
        "same_triple",
        "historical_position",
        "count",
        "selection",
        "current_policy",
    ),
)
def test_verified_inputs_and_withdrawn_identity_across_positions(fault):
    """An old withdrawal follows its triple even if a producer reorders or edits the current payload."""

    def encode(value):
        """Serialize each archived fixture document consistently."""
        return json.dumps(value, sort_keys=True).encode()

    def sha(value):
        """Digest the exact archived fixture bytes."""
        return hashlib.sha256(value).hexdigest()

    source_name = refresh.SOURCE_SSSOM
    evidence_name, claims_name, owner = "reports/evidence.json", "reports/claims.json", "data/ingredients/mapped/a.yaml"
    row = {"subject_id": "MIM:0000001", "predicate_id": "skos:exactMatch", "object_id": "CHEBI:1"}
    canonical = {**row, "comment": "Reviewed name on the first line.\n# Original identifier on the second line."}
    source = b"# predicate_semantics: skos\n" + _table([canonical], canonical)
    decision = {
        "source_position": 1,
        "row_sha256": bundle.row_sha256(canonical),
        "owner_record": owner,
        "review_reason": "Full fixture reviewed.",
        "review_evidence": evidence_name,
        "evidence_key": "1",
        "disposition": "SUPPORTED",
    }
    current = {**decision, **row, "source_position": "1", "owner_record_sha256": sha(b"owner")}
    historical = {
        **current,
        "object_id": "CHEBI:1" if fault == "same_triple" else "CHEBI:2",
        "source_position": "2",
        "disposition": "WITHHOLD",
    }
    policy = {"previous_policy_sha256": successor.DECEMBER_SEMANTICS, "current_policy_sha256": sha(b"policy")}
    mapping = {
        "source_sssom": source_name,
        "owner_resolution": "registered-permanent-withholds/v1",
        "source_sha256": sha(source),
        "inputs": {
            "MAPPING_SEMANTICS.md": sha(b"policy"),
            successor.POLICY: sha(encode(policy)),
            evidence_name: sha(b"proof"),
        },
        "record_inputs": {owner: sha(b"owner")},
        "decisions": [decision],
    }
    companion = {
        "base_review": successor.MAPPING,
        "base_review_sha256": sha(encode(mapping)),
        "inputs": {evidence_name: sha(b"proof")},
        "record_inputs": mapping["record_inputs"],
        "claims_file": claims_name,
        "claims_sha256": sha(b"claims"),
    }
    selector = {
        "kind": successor.KIND,
        "source_sha256": sha(source),
        "mapping_review_sha256": sha(encode(mapping)),
        "companion_review_sha256": sha(encode(companion)),
        "policy_review_sha256": sha(encode(policy)),
    }
    selection = {
        **selector,
        "selection_sha256": sha(encode(selector)),
        "mapping_review": successor.MAPPING,
        "companion_review": successor.COMPANION,
        "policy_review": successor.POLICY,
        **policy,
        "december_supported": 0,
        "new": 1,
        "kept": 0,
        "withdrawn_from_supported": 0,
    }
    manifest = {
        "successor_selection": selection,
        "source_sssom": source_name,
        "source_sha256": sha(source),
        "review_sha256": sha(encode(mapping)),
        "withdrawals": {"positions": [2], "manifest_sha256": successor.DECEMBER_WITHDRAWALS},
    }
    documents = {
        successor.SELECTION: encode(selector),
        successor.MAPPING: encode(mapping),
        successor.COMPANION: encode(companion),
        successor.POLICY: encode(policy),
        successor.HISTORY: _table([historical], bundle.DISPOSITION_FIELDS),
        source_name: source,
    }
    archive = {name: sha(data) for name, data in documents.items()}
    archive.update(
        {
            owner: sha(b"owner"),
            evidence_name: sha(b"proof"),
            "MAPPING_SEMANTICS.md": sha(b"policy"),
            claims_name: sha(b"claims"),
        }
    )
    if fault == "owner":
        current["owner_record_sha256"] = "0" * 64
    elif fault == "companion":
        documents[successor.COMPANION] = encode({**companion, "base_review": refresh.STABLE_REVIEW})
    elif fault == "evidence":
        archive[evidence_name] = "0" * 64
    elif fault == "historical_position":
        current["source_position"] = "2"
    elif fault == "count":
        selection["new"] = 0
    elif fault == "selection":
        documents[successor.SELECTION] = encode({**selector, "kind": "other"})
    elif fault == "current_policy":
        manifest["withdrawals"]["manifest_sha256"] = sha(encode(policy))
    if fault:
        with pytest.raises(ValueError, match="Invalid MIM successor"):
            successor.archived_selection(manifest)
            successor.verify_selection(manifest, documents, archive, [current])
    else:
        assert successor.archived_selection(manifest)[successor.HISTORY] == successor.DECEMBER_DISPOSITIONS
        assert successor.verify_selection(manifest, documents, archive, [current]) == (historical,)
