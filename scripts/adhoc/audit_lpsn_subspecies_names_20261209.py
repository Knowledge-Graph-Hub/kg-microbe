"""Audit archived LPSN subspecies labels with the GSS node writer (#2096, 2026-12-09).

Inputs are a GSS CSV and producer/release node TSVs. JSON goes to stdout.
Use --record with an original GSS record number for a single-node readback.
"""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from kg_microbe.transform_utils.lpsn.lpsn import LPSN_SOURCE, LPSNTransform


def digest(path):
    """Hash an input in bounded reads."""
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def expected_names(gss, record, producer):
    """Read the native epithets and render each selected subspecies with the producer."""
    expected = {}
    if not producer.is_file() or producer.parent.name != LPSN_SOURCE:
        raise ValueError("Expected the existing LPSN producer node table under lpsn/")
    # Only the row formatter is called. The transform output directory already exists.
    writer = LPSNTransform(input_dir=gss.parent, output_dir=producer.parent.parent)
    with gss.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source, strict=True):
            number = row["record_no"].strip()
            epithet = row["subsp_epithet"].strip()
            if not epithet or (record is not None and record != number):
                continue
            parts = [row["genus_name"].strip(), row["sp_epithet"].strip(), epithet]
            node = dict(zip(writer.node_header, writer._make_node_row(number, row), strict=True))
            if node["id"] in expected or not all(parts):
                raise ValueError(f"Duplicate or incomplete GSS subspecies {number}")
            expected[node["id"]] = (" ".join(parts), node["name"], node["category"])
    if not expected:
        raise ValueError("No matching GSS subspecies")
    return expected


def compare(nodes, expected):
    """Count archived spellings and check matching node categories."""
    seen = set()
    counts = Counter()
    details = {}
    with nodes.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            curie = row["id"]
            if curie not in expected:
                continue
            if curie in seen:
                raise ValueError(f"Duplicate {curie} in {nodes}")
            seen.add(curie)
            unmarked, candidate, category = expected[curie]
            if row["name"] == candidate:
                counts["matches_candidate"] += 1
            elif row["name"] == unmarked:
                counts["unmarked_source_name"] += 1
            else:
                counts["different_name"] += 1
            if row["category"] != category:
                counts["different_category"] += 1
            if len(expected) == 1:
                details = {"id": curie, "archived": row["name"], "candidate": candidate, "category": row["category"]}
    return {
        "file": nodes.name,
        "sha256": digest(nodes),
        "matched_ids": len(seen),
        "missing_ids": len(expected) - len(seen),
        "counts": dict(counts),
        **details,
    }


def main():
    """Write the snapshot comparison."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gss", type=Path)
    parser.add_argument("producer", type=Path, help="archived lpsn/nodes.tsv")
    parser.add_argument("release", type=Path, help="archived merged node table")
    parser.add_argument("--record", help="numeric GSS record number")
    args = parser.parse_args()
    csv.field_size_limit(sys.maxsize)
    expected = expected_names(args.gss, args.record, args.producer)
    result = {
        "gss_sha256": digest(args.gss),
        "selected_subspecies": len(expected),
        "node_tables": [compare(nodes, expected) for nodes in (args.producer, args.release)],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
