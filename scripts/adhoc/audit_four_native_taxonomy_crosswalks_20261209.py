"""
Reopen the four strain/assembly identity conflicts in EdgeMech #470, 2026-12-09.

Read the original CSV and GSS, Registry JSON for the selected row(s), and the
independently retained September occurrence and GOLD projections. Write a
single-record canary or four-record identity-only review input as JSON.
"""

import argparse
import csv
import io
import json
from pathlib import Path

from audit_two_microbedecoder_ncbi_source_rows_20261209 import FIELDS, GSS, RAW, read, sha, subset

RELEASE_ROWS = "18f84fe22878bfbdaec7e7b28b6768c2bec25f92571e10aefe6cd56c265b59d9"
GOLD_ROWS = "3bfd2ec24d7ae2b4f519251f82829c39584efb13fade179486eee33452fd1658"
ASSEMBLIES = {
    15348: ("GCF_014654535.1", "9b85f94eb36e54eb146ea969b0231ad06dcfd745c84a52064918dd7299228f63"),
    15362: ("GCF_039539845.1", "6d137c29e4f0758ff5040005aae52045a403d73e22c5c5b4a58176822f665f36"),
    20503: ("GCF_014284275.1", "3b2dec2f211a67ff1fa2b1bd5b804977ddba5d5ab1433b3954f66078df23958b"),
    20527: ("GCF_014636315.1", "6512cc00920a67749ed1c6a7390aecb3da175a796240ccf7a8e344684c58a1bd"),
}


def table(path, digest, delimiter=","):
    """Read the rows in the same snapshot that supplied the expected hash."""
    stream = io.StringIO(read(path, digest).decode("utf-8", "surrogateescape"), newline="")
    return csv.DictReader(stream, delimiter=delimiter)


def verify_case(number, row, gss, declarations, original, report_path):
    """Bind the two independent wrong source fields and the valid assembly for one native row."""
    accession, pin = ASSEMBLIES[number]
    (report,) = json.loads(read(report_path, pin))["reports"]
    organism = report["organism"]
    strain = organism["infraspecific_names"]["strain"]
    source_gss = gss[row["LPSN_ID"]]
    accepted = gss[source_gss["record_lnk"]]
    gold = declarations["gold:" + row["GOLD_Organism_ID"]]
    taxon = "NCBITaxon:" + row["NCBI_Taxonomy_ID"]
    subject = "lpsn:" + accepted["record_no"]
    if not (
        report["accession"] == accession
        and row["GTDB_ID"] in {"RS_" + accession, "GB_" + report["paired_accession"]}
        and strain in row["Strain"].split("; ")
        and not accepted["record_lnk"]
        and organism["organism_name"] == accepted["genus_name"] + " " + accepted["sp_epithet"]
        and row["NCBI_Genus"] != accepted["genus_name"]
        and organism["tax_id"] != int(row["NCBI_Taxonomy_ID"])
        and gold["xref"] == taxon
        and gold["name"].startswith(row["NCBI_Genus"] + " ")
    ):
        raise ValueError(f"Conflicting source identity evidence for record {number}")
    locator = f"sha256:{RAW}#record={number}"
    resolved = [r for r in original if r["source_record"] == locator]
    if (
        len(resolved) != 3
        or {r["subject"] for r in resolved} != {subject}
        or ({r["predicate"] for r in resolved} != {"biolink:close_match"})
    ):
        raise ValueError(f"Original graph scope changed for record {number}")
    (numeric,) = [r for r in resolved if r["target"] == taxon and not r["original_object"]]
    (gold_edge,) = [r for r in resolved if (r["original_object"] or r["target"]) == gold["id"]]
    (assembly_edge,) = [r for r in resolved if r["target"] == "ncbi.assembly:" + accession]
    if gold_edge["target"] not in {gold["id"], taxon} or len({r["occurrence_id"] for r in resolved}) != 3:
        raise ValueError("The retained GOLD mapping or occurrence identities differ")
    payload = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    gss_fields = ("record_no", "record_lnk", "genus_name", "sp_epithet", "subsp_epithet", "status")
    return {
        "native": subset(row, FIELDS),
        "raw_record_sha256": sha(payload),
        "gss_chain": [subset(record, gss_fields) for record in (source_gss, accepted)],
        "assembly": {
            "accession": accession,
            "paired": report["paired_accession"],
            "tax_id": organism["tax_id"],
            "organism_name": organism["organism_name"],
            "strain": strain,
            "report_sha256": pin,
        },
        "gold_declaration": gold,
        "numeric_original": numeric,
        "gold_original": gold_edge,
        "assembly_original": assembly_edge,
    }


def main():
    """Reconstruct the requested private canary or the exact bundled four-record mapping."""
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("csv", "gss", "gold-rows", "release-rows"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument(
        "--registry", action="append", type=Path, required=True, help="One per selected record, in order"
    )
    parser.add_argument("--phase", required=True, choices=("canary", "four"))
    args = parser.parse_args()
    numbers = [15348] if args.phase == "canary" else list(ASSEMBLIES)
    native = {i: r for i, r in enumerate(table(args.csv, RAW), 1) if i in numbers}
    gss = {r["record_no"]: r for r in table(args.gss, GSS)}
    declarations = {r["id"]: r for r in table(args.gold_rows, GOLD_ROWS, "\t")}
    original = list(table(args.release_rows, RELEASE_ROWS))
    cases = {
        str(n): verify_case(n, native[n], gss, declarations, original, path)
        for n, path in zip(numbers, args.registry, strict=True)
    }
    print(
        json.dumps(
            {
                "native_csv_sha256": RAW,
                "lpsn_gss_sha256": GSS,
                "released_rows_sha256": RELEASE_ROWS,
                "gold_rows_sha256": GOLD_ROWS,
                "cases": cases,
            },
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
