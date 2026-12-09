"""Exercise exact-strain disagreement while independent same-species membership remains supported (#2087)."""

import csv
import hashlib
import json

import pytest

from kg_microbe.transform_utils.microbedecoder import bacdive_join_dispositions as joins
from kg_microbe.utils.source_finalization import SourceFinalizationRequired
from tests.microbedecoder_join_fixtures import prepare
from tests.test_microbedecoder_bacdive_join_dispositions import _native_report, _rows


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _prepare_same_species(tmp_path, monkeypatch, include_snapshot, conflict):
    """Supply one wrong occurrence and one valid occurrence of the exact same SPO."""
    column = "BacDive_Cell_shape"
    rows = [
        {
            "LPSN_ID": "17238",
            "BacDive_ID": "13192",
            "GTDB_ID": "RS_GCF_000718005.1",
            "Strain": "JCM 4014; DSM 40103",
            column: "synthetic untyped label",
        },
        {"LPSN_ID": "772655", "BacDive_ID": "13192", "GTDB_ID": "", "Strain": "JCM 6095; DSM 43889", column: ""},
    ]
    cases = [{"native_row": row, "snapshot_rows": [], "phenotype_audits": []} for row in rows]
    transform, raw, gss, policy_path, _ = prepare(
        tmp_path, monkeypatch, native_cases=cases, include_bacdive_snapshot=include_snapshot
    )
    with gss.open(newline="") as stream:
        gss_rows = list(csv.DictReader(stream))
    synonym = next(r for r in gss_rows if r["record_no"] == "772655")
    synonym.update({"record_lnk": "17238", "status": "synonym"})
    with gss.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(synonym))
        writer.writeheader()
        writer.writerows(gss_rows)
    policy = json.loads(policy_path.read_bytes())
    (rule,) = policy["decisions"]
    rule.update(witness_family=joins.SAME_SPECIES_FAMILY, disposition=joins.SAME_SPECIES_DISPOSITION)
    evidence_path = policy_path.with_name(policy["evidence_file"])
    evidence = json.loads(evidence_path.read_bytes())
    evidence["cases"] = [
        {
            "ordinal": 1,
            "primary_witness": {"witness_family": joins.SAME_SPECIES_FAMILY},
            "strain_identity": {
                "assembly": rows[0]["GTDB_ID"],
                "assembly_strain": "JCM 4014",
                "synonym_lpsn_id": "772655",
                "documented_type_deposits": ["DSM 40103", "JCM 4014"],
                "reported_record": {"bacdive_id": 13192, "deposits": ["JCM 4014" if conflict else "JCM 6095"]},
                "independently_matched_record": {"bacdive_id": 13191, "deposits": ["DSM 40103", "JCM 4014"]},
            },
            "gss_row_sha256": {r["record_no"]: _digest(r) for r in gss_rows},
            "snapshot_projection": {
                "source_values_sha256": _digest([[column, rows[0][column]]]),
                "emitted_audit_row_sha256": [],
            },
        }
    ]
    evidence_path.write_text(json.dumps(evidence))
    policy["evidence_sha256"] = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    policy_path.write_text(json.dumps(policy))
    monkeypatch.setattr(joins, "EVIDENCE_SHA256", policy["evidence_sha256"])
    monkeypatch.setattr(joins, "POLICY_SHA256", hashlib.sha256(policy_path.read_bytes()).hexdigest())
    monkeypatch.setattr(joins, "DECISIONS_SHA256", _digest(policy["decisions"]))
    return transform, raw


@pytest.mark.parametrize("include_snapshot", [False, True])
def test_withhold_only_wrong_occurrence_and_preserve_same_species_membership(tmp_path, monkeypatch, include_snapshot):
    """Emission and persisted re-admission retain a second identical membership with a different source row."""
    transform, raw = _prepare_same_species(tmp_path, monkeypatch, include_snapshot, False)
    transform.run(raw)
    joins.verify_recorded_inputs(_native_report(transform), transform.output_dir / "source_finalization.json")
    emitted = _rows(transform.output_edge_file)
    (member,) = [r for r in emitted if r["subject"] == "kgmicrobe.strain:bacdive_13192"]
    assert member["object"] == "lpsn:17238" and member["source_record"].endswith("#record=2")
    assert not any(r["subject"] == "kgmicrobe.strain:bacdive_13191" for r in emitted)
    (assembly,) = [r for r in emitted if r["predicate"] == "biolink:in_taxon"]
    assert (assembly["subject"], assembly["object"]) == ("ncbi.assembly:GCF_000718005.1", "lpsn:17238")
    (audit,) = _rows(transform.output_dir / joins.AUDIT_FILE)
    assert audit["disposition"] == joins.SAME_SPECIES_DISPOSITION
    assert audit["source_record"].endswith("#record=1") and json.loads(audit["emitted_claim_json"]) is None
    assert json.loads(audit["source_cell_json"]) == "13192"
    if include_snapshot:
        node = json.loads(audit["snapshot_node_json"])
        assert "different strain of the same accepted species" in node["description"]
        (observation,) = [r for r in emitted if r["source_column"] == "BacDive_Cell_shape"]
        assert observation["subject"] == node["id"]
    else:
        assert not any(r["source_column"] == "BacDive_Cell_shape" for r in emitted)
        assert json.loads(audit["snapshot_node_json"]) is None


def test_same_species_refusal_requires_disjoint_deposits(tmp_path, monkeypatch):
    """A purported different deposit sharing a documented native accession must stop preflight."""
    transform, raw = _prepare_same_species(tmp_path, monkeypatch, False, True)
    with pytest.raises(SourceFinalizationRequired, match="same-species strain/deposit"):
        transform.run(raw)
