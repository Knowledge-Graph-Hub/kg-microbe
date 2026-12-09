"""
Reconstruct the identifier-only witness for MicrobeDecoder K24, KG-Microbe #2095, 2026-12-09.

Read the pinned native, BacDive, LPSN, NCBI and normalization inputs. Report the
two neighboring typed deposits, whole-download identifier-token counts and the
selected occurrence's hashed projection. No source records are rewritten.
"""

import argparse
import csv
import io
import json
import re
from collections import Counter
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
from scripts.adhoc.verify_microbedecoder_row339_join import GSS_SHA

LPSN_SHA = {
    "37094": "492289e760041a79f69d2efdc7a54e49ce02c38eb4201472febf279fee142db9",
    "37844": "d9c83694bbbc6918894a0e8834a73ef7902688f800c8aa42d9b995002b05154e",
}
NCBI_SHA = "87dcd85607bb13e27dc7cc520fc6c888bef618b34689a1510a443803ca468615"
PAPER_SHA = "39f63f04a6e410cda740c81e6f99240f1211c0fa05712e3007d200aa0f3da68d"
TYPES = {"37094": {"2.1A", "CECT 8502", "LMG 27956", "S256"}, "37844": {"K24", "LMG 32785", "NCCB 100924"}}
ASSEMBLIES = {"37094": "RS_GCF_018494055.1", "37844": "RS_GCF_022602435.1"}


def _tokens(value):
    """Normalize complete source tokens while retaining unrelated uses of the same strain label."""
    if value is None:
        return set()
    if not isinstance(value, str):
        raise ValueError("Unexpected source deposit or designation field shape")
    return {re.sub("[^A-Z0-9]", "", v.upper()) for v in re.split("[,;|=]", value)}


def _records(path):
    """Count literal occurrences across the complete frozen array without a genus prefilter."""
    counts = Counter()
    selected = None
    with path.open("rb") as stream:
        source = DigestReader(stream)
        for index, record in enumerate(ijson.items(source, "item", use_float=True)):
            counts["all_records"] += 1
            names = record.get("Name and taxonomic classification", {})
            name = names.get("full scientific name") or ""
            rosen = name.casefold().startswith("rosenbergiella ")
            counts["genus_records"] += int(rosen)
            designation = names.get("strain designation")
            deposits = record.get("External links", {}).get("culture collection no.")
            tokens = _tokens(designation) | _tokens(deposits)
            for token in ("K24", "LMG32785", "NCCB100924"):
                counts[token] += int(token in tokens)
            counts["genus_K24"] += int(rosen and "K24" in tokens)
            if record["General"]["BacDive-ID"] == 167350:
                if selected or not rosen or designation != "2.1A" or _tokens(deposits) != {"CECT8502", "LMG27956"}:
                    raise ValueError("Reported BacDive type record differs")
                selected = {
                    "bacdive_id": 167350,
                    "array_index": index,
                    "strain_designation": designation,
                    "deposits": sorted(v.strip() for v in deposits.split(",")),
                }
        if source.hasher.hexdigest() != BACDIVE_SHA:
            raise ValueError("Unexpected BacDive snapshot")
    if not selected or counts != {
        "all_records": 99392,
        "genus_records": 9,
        "K24": 3,
        "genus_K24": 0,
        "LMG32785": 0,
        "NCCB100924": 0,
    }:
        raise ValueError(f"Incomplete deposit evidence: {counts}")
    return selected, dict(counts)


def policy_inputs(raw_dir, ncbi_path, audit_path):
    """Bind exact source records, accepted type deposits, reported donor and independently paired assembly."""
    reader = csv.DictReader(
        io.TextIOWrapper(
            io.BytesIO(authenticated_bytes(raw_dir / "database.csv", CSV_SHA)),
            encoding="utf-8",
            errors="surrogateescape",
            newline="",
        )
    )
    native = {
        n: row
        for n, row in enumerate(reader, 1)
        if row["BacDive_ID"] == "167350" or row["LPSN_ID"] in TYPES or row["GTDB_ID"] in ASSEMBLIES.values()
    }
    if list(native) != [16673, 16674]:
        raise ValueError("Native occurrence identity or multiplicity differs")
    for n, key in ((16673, "37094"), (16674, "37844")):
        row = native[n]
        source = json.loads(authenticated_bytes(raw_dir / "lpsn/api_cache" / f"{key}.json", LPSN_SHA[key]))
        if (
            (row["LPSN_ID"], row["GTDB_ID"], row["BacDive_ID"]) != (key, ASSEMBLIES[key], "167350")
            or {v.strip() for v in row["Strain"].split(";")} != TYPES[key]
            or str(source["id"]) != key
            or set(source["type_strain_names"]) != TYPES[key]
            or source["lpsn_parent_id"] != 792508
            or source["publication_doi"] != "10.1099/ijsem.0.005777"
            or source["publication_pmid"] != 36884370
        ):
            raise ValueError("Named native and LPSN types differ")
    (ncbi,) = json.loads(authenticated_bytes(ncbi_path, NCBI_SHA))["reports"]
    strain = ncbi["organism"]["infraspecific_names"]["strain"]
    if (
        "RS_" + ncbi["accession"] != ASSEMBLIES["37844"]
        or strain != "K24"
        or ncbi["paired_accession"] != "GCA_022602435.1"
    ):
        raise ValueError("NCBI strain or the paired assembly differs")
    gss_rows = [
        r
        for r in csv.DictReader(
            io.StringIO(authenticated_bytes(raw_dir / "lpsn_gss.csv", GSS_SHA).decode("utf-8-sig"), newline="")
        )
        if r["record_no"] in TYPES
    ]
    if sorted(r["record_no"] for r in gss_rows) != sorted(TYPES):
        raise ValueError("Missing or duplicated LPSN GSS identity")
    recorded, counts = _records(raw_dir / "bacdive_strains.json")
    return {
        "decision": {
            "ordinal": 16674,
            "raw_record_sha256": content_hash(native[16674]),
            "raw_lpsn_id": "37844",
            "accepted_lpsn_id": "37844",
            "source_cell": "167350",
            "source_token": "167350",
            "bacdive_id": "167350",
            "witness_family": joins.OTHER_SUBSPECIES_FAMILY,
            "disposition": "quarantine_contradicted_record_join",
        },
        "witness": {
            "ordinal": 16674,
            "gss_row_sha256": {r["record_no"]: content_hash(r) for r in gss_rows},
            "primary_witness": {
                "witness_family": joins.OTHER_SUBSPECIES_FAMILY,
                "doi": "10.1099/ijsem.0.005777",
                "pmid": "36884370",
                "reviewed_pdf_sha256": PAPER_SHA,
                "reviewed_locator": "Printed pages 15 and 16, subspecies descriptions and type deposits.",
            },
            "strain_identity": {
                "type_designations": sorted(TYPES["37844"]),
                "assembly": ASSEMBLIES["37844"],
                "assembly_strain": strain,
                "assembly_metadata_sha256": NCBI_SHA,
                "lpsn_metadata_sha256": LPSN_SHA,
                "bacdive_download_sha256": BACDIVE_SHA,
                "record_token_scan": counts,
                "reported_record": recorded,
                "verified_replacement_bacdive_id": None,
                "neighbor": {
                    "ordinal": 16673,
                    "native_record_sha256": content_hash(native[16673]),
                    "lpsn": "37094",
                    "type_designations": sorted(TYPES["37094"]),
                    "assembly": ASSEMBLIES["37094"],
                },
            },
            "snapshot_projection": snapshot_witness(16674, native[16674], "lpsn:37844", audit_path),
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
