"""
Replay reviewed identity dispositions through the crosswalk emitter (KG-Microbe #2077 and #2087, 2026-12-09).

Run with the source checkout on PYTHONPATH for both parent and candidate. Reads
the actual database, GSS, reviewed policy and GTDB nodes. Prints only identity
edges, refusals and source digests for the selected row and optional controls.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from kg_microbe.merge_utils.source_admission import SourceAdmission
from kg_microbe.transform_utils.constants import NCBI_ASSEMBLY_PREFIX
from kg_microbe.transform_utils.microbedecoder import bacdive_join_dispositions as joins
from kg_microbe.transform_utils.microbedecoder import faprotax_dispositions
from kg_microbe.transform_utils.microbedecoder.microbedecoder import MicrobeDecoderTransform
from kg_microbe.transform_utils.microbedecoder.phenotype_curation import PhenotypeCuration
from kg_microbe.utils.external_identifiers import load_assembly_aliases


class Writer:
    """Adapt a callback to the producer TSV writer interface."""

    def __init__(self, accept):
        """Route emitted rows to a caller-owned collector."""
        self.accept = accept

    def writerow(self, row):
        """Observe one real emitter row."""
        self.accept(row)


def _check_selected_audits(transform, row, subject, expected, authority_path):
    """Compare actual selected-record normalization hashes, omitting source literals from the receipt."""
    with (
        transform.consume_input("process_authority", authority_path) as authority,
        transform.consume_input("phenotype_mappings", transform.phenotype_mappings) as mappings,
        transform.consume_input(faprotax_dispositions.ROLE, faprotax_dispositions.DEFAULT_DISPOSITIONS) as policy,
    ):
        transform._phenotype_curation = PhenotypeCuration(mappings, authority)
        authority.seek(0)
        transform._faprotax_curation = faprotax_dispositions.FaprotaxDispositions(policy, authority)
    observed = []

    def capture(item):
        encoded = json.dumps(item, sort_keys=True, separators=(",", ":")).encode()
        observed.append(hashlib.sha256(encoded).hexdigest())

    discard = Writer(lambda item: None)
    transform._observation_report_writer = discard
    transform._phenotype_report_writer = Writer(capture)
    transform._emit_bacdive_snapshot_edges(subject, row, discard, discard)
    independent = "FAPROTAX_Type_of_metabolism"
    transform._emit_metabolism_edges(subject, {independent: row[independent]}, discard, discard)
    if sorted(observed) != sorted(expected):
        raise ValueError(
            f"Independent output counts or full-row hashes differ ({len(observed)} observed, {len(expected)} expected)"
        )
    return len(observed)


def _independent_species_memberships(path, case):
    """Bind the actual frozen BacDive producer rows supporting both same-species memberships."""
    digest = hashlib.sha256()
    selected = []
    expected = {b"kgmicrobe.strain:bacdive_13191", b"kgmicrobe.strain:bacdive_13192"}
    taxon = b"lpsn:17238"
    if case == "k24":
        expected = {b"kgmicrobe.strain:bacdive_167350"}
        taxon = b"lpsn:792508"
    prefixes = tuple(subject + b"\t" for subject in expected)
    with path.open("rb") as stream:
        header = stream.readline()
        digest.update(header)
        if header.split(b"\t")[:5] != [b"subject", b"predicate", b"object", b"relation", b"primary_knowledge_source"]:
            raise ValueError("Unexpected BacDive producer edge schema")
        for ordinal, line in enumerate(stream, 1):
            digest.update(line)
            if not line.startswith(prefixes):
                continue
            fields = line.split(b"\t", 5)[:5]
            if fields[1:] == [b"biolink:subclass_of", taxon, b"rdfs:subClassOf", b"infores:bacdive"]:
                selected.append(
                    {
                        "subject": fields[0].decode(),
                        "object": taxon.decode(),
                        "source": "infores:bacdive",
                        "producer_ordinal": ordinal,
                        "full_row_sha256": hashlib.sha256(line).hexdigest(),
                    }
                )
    if digest.hexdigest() != "94ad93a5f610338a9eaf6df4cfd5114779e54d9b9a82197fd9b029c94f3e0591" or (
        len(selected) != len(expected) or {item["subject"].encode() for item in selected} != expected
    ):
        raise ValueError("Independent BacDive producer or membership evidence changed")
    return {"source_sha256": digest.hexdigest(), "assertions": selected}


def replay(raw_dir, assembly_nodes, include_neighbor, audit_authority=None, case="fr12", bacdive_edges=None):
    """Bind real source inputs, then execute only the selected native crosswalk projections."""
    transform = MicrobeDecoderTransform(input_dir=raw_dir)
    admission = SourceAdmission()
    assembly_identity = admission.capture(assembly_nodes)
    transform._assembly_declared, transform._assembly_aliases = load_assembly_aliases(assembly_nodes)
    transform.begin_consumed_inputs()
    raw_path = raw_dir / "database.csv"
    if case in ("row339", "k24") and bacdive_edges is None:
        raise ValueError("The independent BacDive producer edge file is required")
    if case == "k24":
        positions = [339, 1084, 1085, 16673, 16674] if include_neighbor else [16674]
    elif case == "row339":
        positions = [339, 1084, 1085] if include_neighbor else [339]
    else:
        positions = [1084, 1085] if include_neighbor else [1084]
    target_ordinal = {"fr12": 1084, "row339": 339, "k24": 16674}[case]
    records = []
    refusals = []
    normalization_counts = {}
    dispositions = {}

    def capture_claim(row):
        claim = dict(zip(transform.edge_header, row, strict=True))
        if claim["subject"].startswith(("kgmicrobe.strain:bacdive_", NCBI_ASSEMBLY_PREFIX)):
            records.append(
                {field: claim[field] for field in ("subject", "predicate", "object", "relation", "source_record")}
            )

    def capture_refusal(row):
        claim = json.loads(row["original_claim_json"])
        dispositions[row["source_record"]] = row["disposition"]
        refusals.append(
            {field: claim[field] for field in ("subject", "predicate", "object", "relation", "source_record")}
        )

    with transform.consume_input(joins.ROLE_RAW, raw_path) as source:
        source.reconfigure(errors="surrogateescape")
        guard = joins.prepare(transform, source, raw_path, transform.bacdive_join_policy)
        transform._bacdive_join_guard = guard
        transform._bacdive_join_writer = Writer(capture_refusal)
        for ordinal, row in enumerate(csv.DictReader(source), 1):
            if ordinal > positions[-1]:
                break
            if ordinal not in positions:
                continue
            transform._source_record = f"sha256:{guard.policy['source_sha256']}#record={ordinal}"
            accepted = guard.accepted.get(row["LPSN_ID"], row["LPSN_ID"])
            transform._emit_crosswalk_edges("lpsn:" + accepted, row, Writer(lambda node: None), Writer(capture_claim))
            if audit_authority and (ordinal == target_ordinal or transform._source_record in guard.selected):
                selected = guard.selected[transform._source_record]
                normalization_counts[str(ordinal)] = _check_selected_audits(
                    transform, row, "lpsn:" + accepted, selected["phenotype_audit_hashes"], audit_authority
                )
    admission.verify()
    report = {
        "source_csv_sha256": guard.policy["source_sha256"],
        "gss_sha256": guard.bindings[joins.ROLE_GSS]["sha256"],
        "policy_sha256": joins.POLICY_SHA256,
        "rows": positions,
        "emitted": records,
        "refused": refusals,
        "complete_native_retained_link_count": len(guard.retained_links),
        "selected_source_refusals": len(guard.selected),
        "gtdb_nodes_sha256": assembly_identity["sha256"],
    }
    if audit_authority:
        report["verified_normalization_audit_counts"] = normalization_counts
    if case in ("row339", "k24"):
        report["preserved_independent_bacdive_memberships"] = _independent_species_memberships(bacdive_edges, case)
        report["refusal_dispositions"] = dispositions
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--gtdb-nodes", required=True, type=Path)
    parser.add_argument("--case", choices=["fr12", "row339", "k24"], default="fr12")
    parser.add_argument("--bacdive-edges", type=Path)
    parser.add_argument("--include-neighbor", "--include-controls", action="store_true")
    parser.add_argument(
        "--verify-selected-audits",
        type=Path,
        metavar="METPO_NODES_TSV",
        help="Reproduce and check the candidate's exact selected normalization row hashes.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            replay(
                args.raw_dir,
                args.gtdb_nodes,
                args.include_neighbor,
                args.verify_selected_audits,
                args.case,
                args.bacdive_edges,
            ),
            indent=2,
            sort_keys=True,
        )
    )
