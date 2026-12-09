"""
Reopen two exact historical taxonomy joins for KG-Microbe #2109 (2026-12-09).

Read pinned native CSV, GSS, GOLD, September producer and release files, the selected-scope
bitmap, and the two accession-specific NCBI report files. Print only identity projections.
Use the EdgeMech environment for its maintained kg-microbe-curation occurrence ID function.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import zlib
from pathlib import Path

from kg_microbe_curation.identity import occurrence_id

RAW = "0c6ff730a108720a5d6972400f2bccf2eca8621713b62736abdf5df0fb188c95"
PRODUCER = "5476c0d905ad454e90ff86ec40c175a04d7bbe0c8b1475a23a20cab0b52615f9"
RELEASE = "e6a846112ff8c769a8daa8a3c509c3390bd7b5e341c7998ce9188ebece9d4c9a"
MANIFEST = "f585e55a616d3771f382c91c78713cb8d74812c7ba177576090ccd5f9e6654b2"
GSS = "31cb2ac2d4eaf965a92a02ad28a39cfece141f703b17815b4223ac091ea603f3"
GOLD = "c13c21bdd04619c75ce16e63b05e51577b0cefec5b61765d383313f654ab3fae"
SCOPE = "cf35f1bbcae2014d2afd786863fb436cc5800207ad34dcd00be65069456fd6e8"
ASSEMBLIES = {
    19969: "07b036eedce448d366eec4c1d3ee4721eb058212b0046e6f571e20ac824702e2",
    19976: "1b776189935256724ce5890440cc8686a5473fe13caefe61b9410c7a645a0754",
}
FIELDS = (
    "LPSN_ID",
    "LPSN_Genus",
    "LPSN_Species",
    "NCBI_Taxonomy_ID",
    "NCBI_Genus",
    "NCBI_Species",
    "GTDB_ID",
    "GOLD_Organism_ID",
    "BacDive_ID",
    "Strain",
)


def sha(data):
    """Return the SHA-256 digest of the supplied bytes."""
    return hashlib.sha256(data).hexdigest()


def read(path, expected):
    """Authenticate exactly the bytes used by the caller."""
    data = path.read_bytes()
    if sha(data) != expected:
        raise ValueError(f"Unexpected input: {path.name}")
    return data


def subset(row, keys):
    """Preserve exact named fields."""
    return {k: row[k] for k in keys}


def source_rows(root, requested):
    """Collect native pointers and the relevant GSS and original GOLD declarations."""
    raw = read(root / "raw/database.csv", RAW)
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf8", errors="surrogateescape", newline="") as src:
        rows = {}
        for ordinal, item in enumerate(csv.DictReader(src), 1):
            if ordinal in requested:
                canonical = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
                rows[ordinal] = {"native": subset(item, FIELDS), "raw_record_sha256": sha(canonical)}
    gss = list(csv.DictReader(io.StringIO(read(root / "raw/lpsn_gss.csv", GSS).decode())))
    gold_rows = {}
    needles = {("gold:" + v["native"]["GOLD_Organism_ID"]).encode(): k for k, v in rows.items()}
    ghash = hashlib.sha256()
    with (root / "raw/gold/GOLD_nodes.tsv").open("rb") as src:
        header = src.readline()
        ghash.update(header)
        fields = header.decode().rstrip("\r\n").split("\t")
        for line in src:
            ghash.update(line)
            oid = line.split(b"\t", 1)[0]
            if oid in needles:
                gold_rows[needles[oid]] = dict(zip(fields, line.decode().rstrip("\r\n").split("\t"), strict=True))
    if ghash.hexdigest() != GOLD or gold_rows.keys() != requested:
        raise ValueError("Wrong GOLD input or incomplete selected declarations")
    for ordinal, case in rows.items():
        native = case["native"]
        chain = [r for r in gss if r["record_no"] in {native["LPSN_ID"], "70447"}]
        chain.sort(key=lambda r: r["record_no"] == "70447")
        if len(chain) != 2 or chain[0]["record_lnk"] != chain[1]["record_no"] or chain[1]["record_lnk"]:
            raise ValueError("Unexpected GSS chain")
        case["gss_chain"] = [
            subset(r, ("record_no", "record_lnk", "genus_name", "sp_epithet", "subsp_epithet", "status")) for r in chain
        ]
        case["gold_declaration"] = subset(gold_rows[ordinal], ("id", "provided_by", "name", "xref"))
    return rows


def graph_rows(path, pin, rows):
    """Read the complete named member and preserve only the four scoped joins."""
    needle = re.compile(rb"#record=(" + b"|".join(str(n).encode() for n in rows) + rb")(?![0-9])")
    digest = hashlib.sha256()
    found = []
    with path.open("rb") as src:
        header = src.readline()
        digest.update(header)
        fields = header.decode().rstrip("\r\n").split("\t")
        for ordinal, line in enumerate(src, 1):
            digest.update(line)
            match = needle.search(line)
            if not match:
                continue
            raw_n = int(match.group(1))
            record = dict(zip(fields, line.decode().rstrip("\r\n").split("\t"), strict=True))
            if (
                record["source_record"] != f"sha256:{RAW}#record={raw_n}"
                or record["primary_knowledge_source"] != "infores:microbedecoder"
            ):
                continue
            if not record["object"].startswith(("NCBITaxon:", "gold:")):
                continue
            kept = subset(
                record,
                (
                    "subject",
                    "predicate",
                    "object",
                    "relation",
                    "original_object",
                    "primary_knowledge_source",
                    "source_record",
                ),
            )
            found.append({"ordinal": ordinal, "row_sha256": sha(line), **kept})
    if digest.hexdigest() != pin or len(found) != 2 * len(rows):
        raise ValueError("Wrong graph or unexpected number of selected assertions")
    return found


def generate(root, scope, assemblies, phase):
    """Produce a one-case pilot or the two-case authoritative replay."""
    ids = {19969} if phase == "canary" else set(ASSEMBLIES)
    cases = source_rows(root, ids)
    for n in ids:
        case = cases[n]
        raw = case["native"]
        (report,) = json.loads(read(assemblies[n], ASSEMBLIES[n]))["reports"]
        organism = report["organism"]
        strain = organism["infraspecific_names"]["strain"]
        if report["accession"] != raw["GTDB_ID"][3:] or strain not in raw["Strain"].split("; "):
            raise ValueError("Named assembly/strain differs")
        if (
            organism["tax_id"] == int(raw["NCBI_Taxonomy_ID"])
            or case["gold_declaration"]["xref"] != "NCBITaxon:" + raw["NCBI_Taxonomy_ID"]
        ):
            raise ValueError("Unexpected identity relationship")
        case["assembly"] = {
            "accession": report["accession"],
            "paired": report["paired_accession"],
            "strain": strain,
            "tax_id": organism["tax_id"],
            "organism_name": organism["organism_name"],
            "report_sha256": ASSEMBLIES[n],
        }
    original = graph_rows(root / "merged/20260929/merged-kg_edges.tsv", RELEASE, cases)
    read(root / "merged/20260929/manifest.json", MANIFEST)
    sm = json.loads(read(scope / "selected-scope-manifest.json", SCOPE))
    shard = sm["partitions"][388]
    bitmap = zlib.decompress(read(scope / shard["file"], shard["sha256"]))
    if (
        sha(bitmap) != shard["bitmap_sha256"]
        or sm["release_manifest_sha256"] != MANIFEST
        or sm["edge_member_sha256"] != RELEASE
    ):
        raise ValueError("Scope does not bind the original release")
    for row in original:
        n = row["ordinal"]
        offset = n - shard["first"]
        if not shard["first"] <= n <= shard["last"] or not bitmap[offset // 8] & (1 << (offset % 8)):
            raise ValueError("Expected an eligible original occurrence")
        row["eligible"] = True
        row["occurrence_id"] = occurrence_id(
            manifest_sha256=MANIFEST,
            member="merged-kg_edges.tsv",
            member_sha256=RELEASE,
            row_number=n,
            row_sha256=row["row_sha256"],
        )
    return {
        "phase": phase,
        "native_csv_sha256": RAW,
        "lpsn_gss_sha256": GSS,
        "gold_nodes_sha256": GOLD,
        "scope_sha256": SCOPE,
        "release_manifest_sha256": MANIFEST,
        "release_member_sha256": RELEASE,
        "producer_member_sha256": PRODUCER,
        "cases": cases,
        "release": original,
        "producer": graph_rows(root / "transformed/microbedecoder/edges.tsv", PRODUCER, cases),
    }


def main():
    """Run the restricted source replay."""
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "scope", "jw200-report", "sr4-report"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--phase", choices=("canary", "both"), required=True)
    a = p.parse_args()
    print(
        json.dumps(
            generate(a.data, a.scope, {19969: a.jw200_report, 19976: a.sr4_report}, a.phase), indent=2, sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
