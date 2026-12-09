"""
Verify the native ChEBI-only archive for the mixture declaration in #2053, 2026-12-09.

Read the M1 ontology stage and its strict CLI output. Emit a small aggregate receipt only.
"""

import argparse
import csv
import hashlib
import io
import json
import tarfile
from collections import Counter
from pathlib import Path

from kg_microbe.merge_utils.artifact_manifest import stream_identity
from kg_microbe.merge_utils.source_admission import SourceAdmission

CONFIG = "926c238e577931db06f6674ec96bdf0d85d185a7bcc5028ed6f5bde293d5d1d2"
OPERATOR = "4a632db9ca812303a6d30cb0442d3405603092ba"
SOURCE = {
    "source_finalization.json": "ec8802775754b48bec2d7cb702238da26c6f843d4c79cdeda9fdcd2c32ba7d0c",
    "source_fingerprint.json": "20c61b090788d773369c18cc89eaf29f8de0a9ecd69fe8087c2166658585f1ad",
}
NODES = "merged-kg_nodes.tsv"
EDGES = "merged-kg_edges.tsv"
RESOLUTION = "merged-kg_reference_resolution.tsv"


def sha(raw):
    """Hash the same immutable buffer consumed by the caller."""
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    """Stop before recording a mismatched input or declaration."""
    if not condition:
        raise ValueError(message)


def reference_resolution(raw, measured):
    """Require the exact successful native reference-resolution check on the measured graph members."""
    expected = {
        "check": "canonical_representation_and_endpoint_closure_no_semantic_rewrites",
        "status": "pass",
        "nodes": str(measured[NODES]["rows"]),
        "edges": str(measured[EDGES]["rows"]),
        "audited_native_nameless_nodes": "0",
    }
    rows = csv.DictReader(io.StringIO(raw.decode(), newline=""), delimiter="\t")
    require(rows.fieldnames == list(expected) and list(rows) == [expected], "Native reference resolution differs")
    return expected


def readback(source, result):
    """Compare the complete physical archive against its three members and original ChEBI tables."""
    guard = SourceAdmission()
    markers = {}
    for name, expected in SOURCE.items():
        raw = guard.capture(source / name, retain=True)
        require(sha(raw) == expected, "Different native ontology source marker: " + name)
        markers[name] = json.loads(raw)
    config = guard.capture(result / "merge.yaml", retain=True)
    log = guard.capture(result / "native-merge.log", retain=True)
    require(sha(config) == CONFIG, "Different merge configuration")
    selected = [line.split(b"Processing source ", 1)[1] for line in log.splitlines() if b"Processing source " in line]
    require(selected == [b"'chebi'"], "Expected only the native ChEBI source")
    archive = guard.capture(result / "data/merged/merged-kg.tar.gz", retain=True)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        physical = tar.getmembers()
        names = [item.name for item in physical]
        require(len(names) == 4 and set(names) == {"manifest.json", NODES, EDGES, RESOLUTION}, "Archive roster differs")
        require(all(item.isfile() for item in physical), "Unexpected nonregular archive member")
        files = {item.name: tar.extractfile(item).read() for item in physical}
    manifest_raw = files.pop("manifest.json")
    manifest = json.loads(manifest_raw)
    measured = {name: stream_identity(io.BytesIO(raw)) for name, raw in files.items()}
    require(manifest["manifest_version"] == 1 and measured == manifest["members"], "Archive members differ")
    provenance = manifest["provenance"]
    schema = markers["source_fingerprint.json"]["schema"]
    require(
        provenance["source_finalization"] == {"required": True, "diagnostic_opt_out": False}, "Expected strict merge"
    )
    require(
        provenance["commit"] == OPERATOR[:9] and provenance["repository_schema"] == schema, "Producer or schema differs"
    )
    require(provenance["merge_config"] == {"name": "merge.yaml", "sha256": CONFIG}, "Archived configuration differs")
    originals = markers["source_finalization.json"]["members"]
    for name, member in (("chebi_nodes.tsv", NODES), ("chebi_edges.tsv", EDGES)):
        original = guard.capture(source / name, retain=True)
        require({"sha256": sha(original), "bytes": len(original)} == originals[name], "Original member differs")
        if member == NODES:
            require(original == files[member], "Archived nodes differ from the original source")
        else:
            old, new = original.split(b"\n"), files[member].split(b"\n")
            require(old[0] == new[0] and Counter(old[1:]) == Counter(new[1:]), "Archived edge population differs")
    rows = csv.DictReader(io.StringIO(files[NODES].decode(), newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    mixture = [(r["id"], r["name"], r["category"]) for r in rows if r["id"] == "CHEBI:60004"]
    require(mixture == [("CHEBI:60004", "mixture", "biolink:ChemicalEntity")], "Mixture declaration differs")
    validation = reference_resolution(files[RESOLUTION], measured)
    guard.verify()
    return {
        "selected_sources": ["chebi"],
        "operator": OPERATOR,
        "schema": schema,
        "merge_config_sha256": CONFIG,
        "native_log_sha256": sha(log),
        "source_marker_sha256": SOURCE,
        "original_members": {key: originals[key] for key in ("chebi_nodes.tsv", "chebi_edges.tsv")},
        "archive_sha256": sha(archive),
        "manifest_sha256": sha(manifest_raw),
        "members": measured,
        "source_finalization": provenance["source_finalization"],
        "reference_resolution": validation,
        "mixture": {"id": mixture[0][0], "name": mixture[0][1], "category": mixture[0][2]},
        "original_node_bytes_reproduced": True,
        "original_edge_row_multiset_reproduced": True,
    }


def main():
    """Emit a fresh, non-overwriting result after the complete ingredient-authority readback."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Original M1 ontology transform directory")
    parser.add_argument("--result", type=Path, required=True, help="Selected ChEBI-only native merge directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = readback(args.source, args.result)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    require(json.loads(args.output.read_bytes()) == result, "Saved aggregate differs")


if __name__ == "__main__":
    main()
