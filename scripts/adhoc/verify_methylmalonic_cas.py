"""
Read the MIM #1772 annotation from the frozen December draft and material nodes, 2026-12-11.

Inputs are the ordinary #2188 mapping output, the original ChEBI node table, and the
previous registry-only KGX archive. Optionally serialize one material through the
native diagnostic merge. Prints a JSON receipt and never selects a production pin.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import yaml

from kg_microbe.utils import chemical_mapping_utils as runtime

ROOT = Path(__file__).resolve().parents[2]
SUBJECT, TARGET, CAS = "MIM:0003369", "CHEBI:30860", "cas:516-05-2"
CANDIDATE_SHA = "da54d6dbc483f42594567f9d52e7a705ed8a87ca824e763bb03222709c24e8e7"
CHEBI_SHA = "02024ca0a29cafaac16b43a06a786edd0368a8a646b75ab1002b6239c1219f60"
ARCHIVE_SHA = "2cf017137f80327d5ad9240b2018aab8363e7068eed5d0c38c201cb4edb60c26"
NODE_MEMBER = "mim-reviewed-registry_nodes.tsv"
NODE_SHA = "3db87d992e2ff8e54862111cd0c8ba52401f622e4b5b2284d94eff9a69b551b9"


def require(condition, message):
    """Stop on a missing original or failed material identity check."""
    if not condition:
        raise ValueError(message)


def checked_bytes(path, expected):
    """Return the exact immutable bytes whose digest was verified."""
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, f"Different original input: {path.name}")
    return raw


def checked_tsv_lines(path, expected):
    """Hash the original TSV bytes while decoding those same bytes for the material selector."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            yield line.decode("utf-8")
    require(digest.hexdigest() == expected, f"Different original input: {path.name}")


def material(stream):
    """Read exactly one full original target row without splitting quoted KGX fields."""
    rows = [row for row in csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE) if row["id"] == TARGET]
    require(len(rows) == 1 and rows[0]["name"].lower() == "methylmalonic acid", "Unexpected original material node")
    return rows[0]


def diagnostic(directory, ontology, registry, enrichment):
    """Serialize the real material rows and native lookup contribution through KGX's diagnostic path."""
    from kg_microbe.merge_utils.merge_kg import load_and_merge

    directory.mkdir(parents=True, exist_ok=False)
    sources = {}
    for key, row in (("chebi", ontology), ("registry", registry), ("runtime", {"id": TARGET, **enrichment})):
        path = directory / (key + "_nodes.tsv")
        with path.open("x", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=row, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE)
            writer.writeheader()
            writer.writerow(row)
        sources[key] = {"input": {"format": "tsv", "filename": [str(path)]}}
    config = directory / "merge.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "configuration": {"output_directory": str(directory / "merged"), "allow_unfinalized_sources": True},
                "merged_graph": {
                    "name": "Methylmalonic acid material readback",
                    "source": sources,
                    "destination": {"tsv": {"format": "tsv", "filename": "material", "compression": "tar.gz"}},
                },
            }
        ),
        encoding="utf-8",
    )
    # Spawned KGX workers inherit file descriptors and do not see the parent's Python redirect_stdout.
    stdout_fd = sys.__stdout__.fileno()
    sys.__stdout__.flush()
    original = os.dup(stdout_fd)
    try:
        os.dup2(sys.stderr.fileno(), stdout_fd)
        load_and_merge(str(config), processes=1)
    finally:
        sys.__stdout__.flush()
        os.dup2(original, stdout_fd)
        os.close(original)
    with tarfile.open(directory / "merged/material.tar.gz") as archive:
        member = archive.extractfile("material_nodes.tsv").read()
        manifest = json.load(archive.extractfile("manifest.json"))
    row = material(io.StringIO(member.decode("utf-8")))
    pin = hashlib.sha256(member).hexdigest()
    require(
        manifest["members"]["material_nodes.tsv"] == {"rows": 1, "bytes": len(member), "sha256": pin}
        and manifest["members"]["material_edges.tsv"]["rows"] == 0,
        "Archive member or counts differ",
    )
    require(
        manifest["provenance"]["source_finalization"] == {"diagnostic_opt_out": True, "required": False},
        "Unexpected material diagnostic scope",
    )
    require({CAS, SUBJECT} <= set(row["xref"].split("|")), "Serialized material lost a reviewed annotation")
    require(CAS not in row.get("same_as", "").split("|"), "CAS became an equivalence")
    return {
        "node_member_sha256": pin,
        "node_count": 1,
        "edge_count": 0,
        "target": TARGET,
        "retained_xrefs": [CAS, SUBJECT],
        "cas_in_same_as": False,
        "source_finalization": manifest["provenance"]["source_finalization"],
    }


def main():
    """Check ordinary runtime and real KGX bytes. A one-material merge remains a diagnostic."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--chebi-nodes", type=Path, required=True)
    p.add_argument("--registry-archive", type=Path, required=True)
    p.add_argument("--diagnostic-directory", type=Path)
    args = p.parse_args()
    candidate = checked_bytes(args.candidate, CANDIDATE_SHA)
    require(
        Path(runtime.__file__).resolve() == ROOT / "kg_microbe/utils/chemical_mapping_utils.py",
        "Use this KG-Microbe checkout via python -m",
    )
    with gzip.open(io.BytesIO(candidate), "rt", encoding="utf-8", newline="") as source:
        rows = csv.DictReader((line for line in source if not line.startswith("#")), delimiter="\t")
        owners = [
            (r["subject_id"], r["predicate_id"])
            for r in rows
            if r["object_id"] == TARGET and r["subject_id"].startswith("MIM:")
        ]
    require(owners == [(SUBJECT, "skos:exactMatch")], "Unexpected MIM ownership of the target")
    ontology = material(checked_tsv_lines(args.chebi_nodes, CHEBI_SHA))
    require(CAS in ontology["xref"].split("|"), "Original ChEBI node lacks its CAS")
    with tarfile.open(fileobj=io.BytesIO(checked_bytes(args.registry_archive, ARCHIVE_SHA))) as archive:
        raw = archive.extractfile(NODE_MEMBER).read()
    require(hashlib.sha256(raw).hexdigest() == NODE_SHA, "Original registry-only node member differs")
    registry = material(io.StringIO(raw.decode("utf-8")))
    with tempfile.TemporaryDirectory(prefix="mim-1772-material-") as scratch:
        snapshot = Path(scratch) / "candidate.sssom.tsv.gz"
        snapshot.write_bytes(candidate)
        snapshot.chmod(0o400)
        with redirect_stdout(sys.stderr):
            runtime.load_unified_mappings(snapshot, expected_sha256=CANDIDATE_SHA)
    enrichment = runtime.get_node_enrichment(TARGET)
    require(
        runtime.find_chebi_by_xref(SUBJECT)
        == runtime.find_chebi_by_name("methylmalonic acid")
        == runtime.find_chebi_by_xref(CAS)
        == TARGET,
        "Native lookup disagrees",
    )
    require(
        set(enrichment["xref"].split("|")) == {CAS, SUBJECT} and CAS not in runtime.get_xrefs(TARGET),
        "Native identity or annotation route changed",
    )
    require(
        runtime.find_chebi_by_xref("cas:65589-70-0") == "NCIT:C76253"
        and "cas:5794-13-8" not in runtime.get_xrefs("NCIT:C87433"),
        "Historical controls changed",
    )
    result = {
        "candidate_sha256": CANDIDATE_SHA,
        "chebi_node_table_sha256": CHEBI_SHA,
        "target": TARGET,
        "mim_subject": SUBJECT,
        "cas": CAS,
        "lookup_by_name_subject_and_cas": TARGET,
        "enrichment_xrefs": sorted(enrichment["xref"].split("|")),
        "cas_in_identity_xrefs": False,
        "acriflavine_cas_target": "NCIT:C76253",
        "withdrawn_asparagine_cas_in_identity_xrefs": False,
        "original_registry_archive_sha256": ARCHIVE_SHA,
        "original_registry_node_member_sha256": NODE_SHA,
        "original_registry_only_node_has_cas": CAS in registry.get("xref", "").split("|"),
    }
    if args.diagnostic_directory:
        with redirect_stdout(sys.stderr):
            result["diagnostic_material_archive"] = diagnostic(
                args.diagnostic_directory.resolve(), ontology, registry, enrichment
            )
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
