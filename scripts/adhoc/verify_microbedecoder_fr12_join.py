"""
Verify the two FR strain designations, native crosswalk and frozen sources.

2026-12-09, KG-Microbe. Read the pinned MicrobeDecoder and BacDive downloads
and a saved Europe PMC primary-paper record. Emit identifier-only evidence,
including stable row hashes. This helper does not emit biological observations.
"""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

import ijson

from kg_microbe.transform_utils.microbedecoder import bacdive_join_dispositions as joins
from kg_microbe.transform_utils.microbedecoder.utils import BACDIVE_SNAPSHOT_COLUMNS

CSV_SHA = "0c6ff730a108720a5d6972400f2bccf2eca8621713b62736abdf5df0fb188c95"
BACDIVE_SHA = "57344e55e5683d168b735b6f186fd239d5637820d0c1559a210945bca883cea2"
EPMC_SHA = "57776f64f131b52da6e6dbeb828139cd6ad0d0f01e5c50e01955cc8eeba94fcd"
AUDIT_SHA = "a8ac1d47fe2d9454a6b01e3726704292f40e6d8f7448714f723f0687b89d8ae4"
GSS_ROWS = {
    "8392": "ccdd211bde6dc4c0c1ed323a9a18799e8fa35125a872e8ae2cf7db2cebd93b4e",
    "8810": "1facb79c87e7c2d3c7aae37d2283691a3d6d06fa05dfcfaeac2b409c83e119c8",
}
EXPECTED = {
    1084: ("8392", "RS_GCF_027923525.1", "FR-12", "DSM 11985", 408),
    1085: ("8810", "RS_GCF_900107035.1", "FR-11", "DSM 12489", 411),
}


def content_hash(value):
    """Match the source guard's canonical full-row digest."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def authenticated_bytes(path, expected):
    """Return exactly the bytes matched against an independently accepted digest."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unrecognized source {path.name}")
    return data


class DigestReader:
    """Hash the bytes consumed by the streaming BacDive reader."""

    def __init__(self, stream):
        """Wrap a binary stream at its initial position."""
        self.stream = stream
        self.hasher = hashlib.sha256()

    def read(self, size=-1):
        """Pass through and hash exactly the bytes consumed by the JSON parser."""
        block = self.stream.read(size)
        self.hasher.update(block)
        return block


def snapshot_witness(ordinal, native_row, subject, audit_path):
    """Bind the original raw projection and distinguish dependent from independent audit subjects."""
    source_record = f"sha256:{CSV_SHA}#record={ordinal}"
    original = joins._snapshot_projection((), source_record, subject, native_row)
    pairs = sorted([r["source_column"], r["value"]] for r in original)
    node = joins._snapshot_node(source_record, original)
    projections = []
    previous = csv.field_size_limit(max(csv.field_size_limit(), audit_path.stat().st_size))
    try:
        audit = authenticated_bytes(audit_path, AUDIT_SHA)
        for row in csv.DictReader(io.StringIO(audit.decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["source_record"] != source_record:
                continue
            if row["subject"] != subject:
                raise ValueError("Unexpected original audit subject")
            if row["source_column"] in BACDIVE_SNAPSHOT_COLUMNS:
                row["subject"] = node["id"]
            elif row["source_column"] != "FAPROTAX_Type_of_metabolism":
                raise ValueError("Unexpected normalization source")
            projections.append(content_hash(row))
    finally:
        csv.field_size_limit(previous)
    return {
        "source_values_sha256": content_hash(pairs),
        "normalization_audit_sha256": AUDIT_SHA,
        "emitted_audit_row_sha256": sorted(projections),
    }


def main(csv_path, bacdive, paper, gss_path, audit_path):
    """Read original sources and yield the identity summary or its reviewed policy witness."""
    native = {}
    selected = {}
    reader = csv.DictReader(
        io.TextIOWrapper(
            io.BytesIO(authenticated_bytes(csv_path, CSV_SHA)), encoding="utf-8", errors="surrogateescape", newline=""
        )
    )
    for n, row in enumerate(reader, 1):
        if n not in EXPECTED:
            continue
        lpsn, assembly, strain, deposit, _ = EXPECTED[n]
        names = {v.strip() for v in row["Strain"].split(";")}
        if not (
            {strain, deposit} <= names
            and (row["LPSN_ID"], row["GTDB_ID"], row["BacDive_ID"]) == (lpsn, assembly, "411")
        ):
            raise ValueError(f"Native identity changed at row {n}")
        native[n] = {
            "source_record": n,
            "native_record_sha256": content_hash(row),
            "lpsn": lpsn,
            "assembly": assembly,
            "reported_bacdive": row["BacDive_ID"],
            "strain": strain,
            "deposit": deposit,
        }
        selected[n] = row
    if native.keys() != EXPECTED.keys():
        raise ValueError("Missing expected MicrobeDecoder rows")
    records = {}
    with bacdive.open("rb") as stream:
        source = DigestReader(stream)
        for index, record in enumerate(ijson.items(source, "item", use_float=True)):
            identifier = record["General"]["BacDive-ID"]
            if identifier not in (408, 411):
                continue
            if identifier in records:
                raise ValueError("Ambiguous BacDive record")
            names = record["Name and taxonomic classification"]["strain designation"]
            deposits = record["External links"]["culture collection no."]
            records[identifier] = {
                "array_index": index,
                "bacdive_id": identifier,
                "strain_designation": names,
                "collection_numbers": deposits,
            }
        if source.hasher.hexdigest() != BACDIVE_SHA:
            raise ValueError("Unexpected BacDive snapshot")
    (result,) = json.loads(authenticated_bytes(paper, EPMC_SHA))["resultList"]["result"]
    if result["id"] != "37787393" or result["doi"] != "10.1099/ijsem.0.006067":
        raise ValueError("Unexpected primary paper")
    for n, (_, _, strain, deposit, identifier) in EXPECTED.items():
        evidence = records[identifier]
        if strain not in {v.strip() for v in evidence["strain_designation"].split(",")} or deposit not in {
            v.strip() for v in evidence["collection_numbers"].split(",")
        }:
            raise ValueError(f"Missing independent BacDive deposit for source row {n}")
    identity = {
        "source_csv_sha256": CSV_SHA,
        "bacdive_download_sha256": BACDIVE_SHA,
        "article_metadata_sha256": EPMC_SHA,
        "doi": result["doi"],
        "pmid": result["id"],
        "native": list(native.values()),
        "records": list(records.values()),
    }
    if gss_path is None and audit_path is None:
        return identity
    if gss_path is None or audit_path is None:
        raise ValueError("Both the LPSN GSS and finalized normalization audit are required")
    gss = {}
    with gss_path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["record_no"] in ("8392", "8810"):
                if row["record_no"] in gss:
                    raise ValueError("Duplicate LPSN record")
                gss[row["record_no"]] = content_hash(row)
    if gss != GSS_ROWS:
        raise ValueError("Missing or changed reviewed LPSN records")
    return {
        "decision": {
            "ordinal": 1084,
            "raw_record_sha256": native[1084]["native_record_sha256"],
            "raw_lpsn_id": "8392",
            "accepted_lpsn_id": "8392",
            "source_cell": "411",
            "source_token": "411",
            "bacdive_id": "411",
            "witness_family": "distinct_type_strains",
            "disposition": "quarantine_contradicted_record_join",
        },
        "witness": {
            "ordinal": 1084,
            "strain_identity": identity,
            "gss_row_sha256": gss,
            "primary_witness": {"witness_family": "distinct_type_strains", "doi": result["doi"], "pmid": result["id"]},
            "snapshot_projection": snapshot_witness(1084, selected[1084], "lpsn:8392", audit_path),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("csv", "bacdive", "paper"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--gss", type=Path)
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()
    print(json.dumps(main(args.csv, args.bacdive, args.paper, args.gss, args.audit), indent=2, sort_keys=True))
