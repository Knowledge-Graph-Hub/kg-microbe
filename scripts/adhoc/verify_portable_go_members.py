"""Replay the frozen M1/M5 ontology edge members with their native authority for #2025, 2026-12-09."""

import argparse
import csv
import hashlib
import json
import shutil
from pathlib import Path

from kg_microbe.utils.go_authority import load_go_authority, normalize_go_bundle
from kg_microbe.utils.source_finalization import graph_rows

MARKERS = {
    "m1": "ec8802775754b48bec2d7cb702238da26c6f843d4c79cdeda9fdcd2c32ba7d0c",
    "m5": "4957bfe444f6f60523704fbef6c96faa264d502b2bedba7e3297866885656b9c",
}
EXPECTED = {
    "ec": "2752d7ef58d742f52785b9d1b8eeb37664b8f1a51ed3801438e12b5fd26d0224",
    "pato": "4954a74218eec74083f94072d62cc19f44635cdaf24fa28ee2c102061091859a",
    "upa": "10221107d1538468e4b69d64a78bca5600b43e9ad91c6c9fef40e55ac894995e",
}


def digest(path):
    """Hash the selected physical file without loading a full authority or edge table into memory."""
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def require(ok, message):
    """Refuse changes to the enrollment, original member or portable readback."""
    if not ok:
        raise ValueError(message)


def event_count(path, locator, sha):
    """Reopen every original GO-history occurrence without exporting raw graph rows."""
    count = 0
    for row in graph_rows(path, quoting=csv.QUOTE_NONE):
        for event in json.loads(row.get("go_reference_context") or "[]"):
            require(event["authority"] == locator and event["authority_sha256"] == sha, "Changed GO event authority")
            count += 1
    require(count > 0, "Empty GO history")
    return count


def main():
    """Authenticate archived inputs, run the standard normalizer on private copies, then reread emitted files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=MARKERS, required=True)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--edges", type=Path, required=True)
    parser.add_argument("--edge-pattern", default="{name}_edges.tsv")
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--members", choices=EXPECTED, nargs="+", required=True)
    args = parser.parse_args()
    receipt = args.receipt.read_bytes()
    require(hashlib.sha256(receipt).hexdigest() == MARKERS[args.host], "Different original source receipt")
    report = json.loads(receipt)
    originals = report["consumed_inputs"]
    bound = {}
    for item, restriction, route in (
        ("go.db", "go_imported_restriction_go_db", "upa_route_go_database"),
        ("go.owl", "go_imported_restriction_go_owl", "upa_route_go_release"),
    ):
        original = originals[restriction]
        require(
            original in report["inputs"]
            and originals[route] in report["inputs"]
            and originals[route]["sha256"] == original["sha256"],
            "Inconsistent original authority roles",
        )
        require(digest(args.raw / item) == original["sha256"], "Different physical authority input")
        bound[item] = original
    authority = load_go_authority(args.raw)
    require(
        authority.authority_path == str((args.raw / "go.db").resolve())
        and authority.authority_sha256 == bound["go.db"]["sha256"],
        "Native reader selected a different database",
    )
    args.output.mkdir(parents=True, exist_ok=False)
    results = {}
    for name in args.members:
        directory = args.output / name
        directory.mkdir()
        edge = directory / f"{name}_edges.tsv"
        node = directory / f"{name}_nodes.tsv"
        for source, dest in ((args.edges / args.edge_pattern.format(name=name), edge), (args.nodes / node.name, node)):
            shutil.copyfile(source, dest)
            require(
                digest(dest) == report["members"][dest.name]["sha256"]
                and dest.stat().st_size == report["members"][dest.name]["bytes"],
                "Different original graph member",
            )
        total = event_count(edge, bound["go.db"]["path"], authority.authority_sha256)
        audit = directory / "go_reference_resolution.tsv"
        normalize_go_bundle([node], [edge], authority, audit)
        require(digest(edge) == EXPECTED[name], "Complete edge bytes differ from independent projection")
        require(event_count(edge, "go.db", authority.authority_sha256) == total, "Lost graph occurrence")
        require(audit.is_file() and audit.stat().st_size > 0, "Missing native normalization audit")
        results[name] = {
            "original_sha256": report["members"][edge.name]["sha256"],
            "portable_sha256": EXPECTED[name],
            "go_history_events": total,
        }
    summary = {
        "original_host": args.host,
        "source_receipt_sha256": MARKERS[args.host],
        "actual_go_sha256": {item: identity["sha256"] for item, identity in bound.items()},
        "members": results,
    }
    result_file = args.output / "readback.json"
    result_file.write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    require(json.loads(result_file.read_bytes()) == summary, "Persisted result changed")
    print(result_file.read_text(), end="")


if __name__ == "__main__":
    main()
