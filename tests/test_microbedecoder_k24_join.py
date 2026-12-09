"""Exercise the no-replacement disposition at the native producer and readback (#2095)."""

import csv
import hashlib
import json

import pytest

from kg_microbe.transform_utils.microbedecoder import bacdive_join_dispositions as joins
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from scripts.adhoc.verify_microbedecoder_fr12_join import content_hash
from scripts.adhoc.verify_microbedecoder_k24_join import _tokens
from tests.microbedecoder_join_fixtures import prepare
from tests.test_microbedecoder_bacdive_join_dispositions import _native_report, _rows


def test_complete_deposit_tokens_only():
    """Allow differences in space and hyphen without mistaking a longer deposit for a match."""
    assert _tokens("K-24, LMG 32785; NCCB 100924 | K240 = k24") == {"K24", "LMG32785", "NCCB100924", "K240"}
    with pytest.raises(ValueError, match="field shape"):
        _tokens({"unexpected": "K24"})


@pytest.mark.parametrize("defect", [None, "replacement", "shared_collection"])
def test_quarantine_single_record_without_substituting_strain(tmp_path, monkeypatch, defect):
    """The captured source token survives in the audit while both real assembly links and the neighbor are emitted."""
    rows = [
        {"LPSN_ID": "37094", "BacDive_ID": "167350", "GTDB_ID": "RS_GCF_018494055.1", "Strain": "2.1A; LMG 27956"},
        {"LPSN_ID": "37844", "BacDive_ID": "167350", "GTDB_ID": "RS_GCF_022602435.1", "Strain": "K24; LMG 32785"},
    ]
    cases = [{"native_row": row, "snapshot_rows": [], "phenotype_audits": []} for row in rows]
    transform, raw, gss, policy_path, _ = prepare(tmp_path, monkeypatch, selected=(2,), native_cases=cases)
    policy = json.loads(policy_path.read_bytes())
    (rule,) = policy["decisions"]
    rule["witness_family"] = joins.OTHER_SUBSPECIES_FAMILY
    evidence_path = policy_path.with_name(policy["evidence_file"])
    evidence = json.loads(evidence_path.read_bytes())
    with gss.open(newline="") as stream:
        gss_hashes = {r["record_no"]: content_hash(r) for r in csv.DictReader(stream)}
    evidence["cases"] = [
        {
            "ordinal": 2,
            "primary_witness": {"witness_family": joins.OTHER_SUBSPECIES_FAMILY},
            "strain_identity": {
                "assembly": rows[1]["GTDB_ID"],
                "assembly_strain": "K24",
                "type_designations": ["K24", "LMG 32785"],
                "verified_replacement_bacdive_id": 167350 if defect == "replacement" else None,
                "neighbor": {"lpsn": "37094", "type_designations": rows[0]["Strain"].split("; ")},
                "reported_record": {
                    "bacdive_id": 167350,
                    "strain_designation": "2.1A",
                    "deposits": ["LMG 32785" if defect == "shared_collection" else "LMG 27956"],
                },
            },
            "gss_row_sha256": gss_hashes,
            "snapshot_projection": {"source_values_sha256": content_hash([]), "emitted_audit_row_sha256": []},
        }
    ]
    evidence_path.write_text(json.dumps(evidence))
    policy["evidence_sha256"] = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    policy_path.write_text(json.dumps(policy))
    monkeypatch.setattr(joins, "EVIDENCE_SHA256", policy["evidence_sha256"])
    monkeypatch.setattr(joins, "POLICY_SHA256", hashlib.sha256(policy_path.read_bytes()).hexdigest())
    monkeypatch.setattr(joins, "DECISIONS_SHA256", content_hash(policy["decisions"]))
    if defect:
        with pytest.raises(SourceFinalizationRequired, match="distinct subspecies"):
            transform.run(raw)
        return
    transform.run(raw)
    joins.verify_recorded_inputs(_native_report(transform), transform.output_dir / "source_finalization.json")
    edges = _rows(transform.output_edge_file)
    assert [(e["subject"], e["object"]) for e in edges if e["subject"].startswith("kgmicrobe.strain:")] == [
        ("kgmicrobe.strain:bacdive_167350", "lpsn:37094")
    ]
    assert {(e["subject"], e["object"]) for e in edges if e["predicate"] == "biolink:in_taxon"} == {
        ("ncbi.assembly:GCF_022602435.1", "lpsn:37844"),
        ("ncbi.assembly:GCF_018494055.1", "lpsn:37094"),
    }
    (audit,) = _rows(transform.output_dir / joins.AUDIT_FILE)
    assert audit["source_record"].endswith("#record=2")
    assert json.loads(audit["source_cell_json"]) == "167350" and json.loads(audit["emitted_claim_json"]) is None
