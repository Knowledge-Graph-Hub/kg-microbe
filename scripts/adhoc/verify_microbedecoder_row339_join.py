"""
Recover the row 339 identity witness for KG-Microbe #2087 (2026-12-09).

Read only local frozen sources. Print original-record fingerprints, strain
identifiers and citation metadata for the occurrence-specific policy.
"""

import argparse
import csv
import io
import json
from pathlib import Path

import ijson

from kg_microbe.transform_utils.microbedecoder import bacdive_join_dispositions as joins
from scripts.adhoc.verify_microbedecoder_fr12_join import (
    BACDIVE_SHA,
    CSV_SHA,
    DigestReader,
    authenticated_bytes,
    content_hash,
    snapshot_witness,
)

GSS_SHA = "31cb2ac2d4eaf965a92a02ad28a39cfece141f703b17815b4223ac091ea603f3"
NCBI_SHA = "1ed6e13f0b99750bc302950f182922c20b3c0375071b94e4182d415ed680a4b0"
LPSN_SHA = {
    "17238": "0e7981ac007f39feb76a1bfc602e81ff9050f162de533bc2ce146a6216c7b9f1",
    "772655": "aaedf6c41f21697ac4d5aa8e8571789fb4d7d170ab3443b296686a0f00ac5fc9",
}
ACCEPTED, SYNONYM = "17238", "772655"


def policy_inputs(raw_dir, ncbi_path, audit_path):
    """Bind native membership and independent authority roles for one occurrence."""
    reader = csv.DictReader(
        io.TextIOWrapper(
            io.BytesIO(authenticated_bytes(raw_dir / "database.csv", CSV_SHA)),
            encoding="utf-8",
            errors="surrogateescape",
            newline="",
        )
    )
    candidates = [
        (i, row)
        for i, row in enumerate(reader, 1)
        if row["LPSN_ID"] == ACCEPTED
        or row["BacDive_ID"] in {"13191", "13192"}
        or row["GTDB_ID"] == "RS_GCF_000718005.1"
    ]
    if len(candidates) != 1 or candidates[0][0] != 339:
        raise ValueError("Native crosswalk occurrences changed")
    ordinal, native = candidates[0]
    authority = {
        k: json.loads(authenticated_bytes(raw_dir / "lpsn/api_cache" / (k + ".json"), digest))
        for k, digest in LPSN_SHA.items()
    }
    verified_types = {"NBRC 13344", "DSM 40103", "JCM 4014", "NRRL B-2194"}
    synonym_types = {"NBRC 14455", "DSM 43889", "JCM 6095"}
    (ncbi,) = json.loads(authenticated_bytes(ncbi_path, NCBI_SHA))["reports"]
    strain = ncbi["organism"]["infraspecific_names"]["strain"]
    if (
        native["GTDB_ID"] != "RS_" + ncbi["accession"]
        or native["BacDive_ID"] != "13192"
        or str(authority[SYNONYM]["lpsn_correct_name_id"]) != ACCEPTED
        or ncbi["organism"]["organism_name"] != authority[ACCEPTED]["full_name"]
        or not verified_types <= set(authority[ACCEPTED]["type_strain_names"])
        or not synonym_types <= set(authority[SYNONYM]["type_strain_names"])
    ):
        raise ValueError("Assembly or LPSN nomenclatural context changed")
    gss = {}
    for row in csv.DictReader(
        io.StringIO(authenticated_bytes(raw_dir / "lpsn_gss.csv", GSS_SHA).decode("utf-8-sig"), newline="")
    ):
        if row["record_no"] in LPSN_SHA:
            if row["record_no"] in gss:
                raise ValueError("Repeated reviewed GSS record")
            gss[row["record_no"]] = content_hash(row)
    if gss.keys() != LPSN_SHA.keys():
        raise ValueError("Missing reviewed GSS identity")
    records = {}
    with (raw_dir / "bacdive_strains.json").open("rb") as stream:
        observed = DigestReader(stream)
        for index, record in enumerate(ijson.items(observed, "item", use_float=True)):
            identifier = record["General"]["BacDive-ID"]
            if identifier not in {13191, 13192}:
                continue
            if identifier in records:
                raise ValueError("Repeated selected BacDive identity")
            name = record["Name and taxonomic classification"]
            if not name["full scientific name"].startswith(authority[SYNONYM]["full_name"] + " "):
                raise ValueError("Unexpected scientific name in the pinned BacDive record")
            records[identifier] = {
                "array_index": index,
                "bacdive_id": identifier,
                "strain_designation": name.get("strain designation"),
                "deposits": sorted(v.strip() for v in record["External links"]["culture collection no."].split(",")),
            }
        if observed.hasher.hexdigest() != BACDIVE_SHA:
            raise ValueError("Unexpected BacDive download")
    native_deposits = {v.strip() for v in native["Strain"].split(";")}
    if (
        not verified_types <= native_deposits & set(records[13191]["deposits"])
        or strain not in verified_types
        or not synonym_types <= set(records[13192]["deposits"])
        or not native_deposits.isdisjoint(records[13192]["deposits"])
    ):
        raise ValueError("Deposits do not uniquely distinguish the two strains")
    return {
        "decision": {
            "ordinal": ordinal,
            "raw_record_sha256": content_hash(native),
            "raw_lpsn_id": ACCEPTED,
            "accepted_lpsn_id": ACCEPTED,
            "source_cell": "13192",
            "source_token": "13192",
            "bacdive_id": "13192",
            "witness_family": joins.SAME_SPECIES_FAMILY,
            "disposition": joins.SAME_SPECIES_DISPOSITION,
        },
        "witness": {
            "ordinal": ordinal,
            "gss_row_sha256": gss,
            "primary_witness": {
                "witness_family": joins.SAME_SPECIES_FAMILY,
                "doi": authority[ACCEPTED]["publication_doi"],
                "pmid": str(authority[ACCEPTED]["publication_pmid"]),
                "reviewed_locator": "Page 10, emended species description and heterotypic synonym type.",
                "reviewed_pdf_sha256": "6bcd29c33eb1051dcccef531ccfa4b105ec68982d2663b557dcabac6981c3d52",
            },
            "strain_identity": {
                "assembly": native["GTDB_ID"],
                "assembly_strain": strain,
                "assembly_metadata_sha256": NCBI_SHA,
                "documented_type_deposits": sorted(verified_types),
                "reported_record": records[13192],
                "independently_matched_record": records[13191],
                "bacdive_download_sha256": BACDIVE_SHA,
                "lpsn_metadata_sha256": LPSN_SHA,
                "accepted_species": authority[ACCEPTED]["full_name"],
                "synonym_lpsn_id": SYNONYM,
                "synonym_species": authority[SYNONYM]["full_name"],
            },
            "snapshot_projection": snapshot_witness(ordinal, native, "lpsn:" + ACCEPTED, audit_path),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("raw-dir", "ncbi-assembly", "normalization-audit"):
        parser.add_argument("--" + flag, required=True, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(policy_inputs(args.raw_dir, args.ncbi_assembly, args.normalization_audit), indent=2, sort_keys=True)
    )
