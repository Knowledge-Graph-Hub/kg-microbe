"""
Audit archived LPSN subspecies labels with the GSS node writer (#2096, 2026-12-09).

Inputs are a GSS CSV and producer/release node TSVs. JSON goes to stdout.
Use --record with an original GSS record number for a single-node readback.
"""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from kg_microbe.transform_utils.lpsn.lpsn import LPSN_SOURCE, LPSNTransform


class _HashingFile(io.FileIO):
    """Hash bytes as the CSV decoder consumes their original file handle."""

    def __init__(self, path):
        """Open the selected source once."""
        super().__init__(path, "rb")
        self.checksum = hashlib.sha256()

    def readinto(self, buffer):
        """Preserve the exact binary bytes, including original line endings and BOM."""
        size = super().readinto(buffer)
        self.checksum.update(memoryview(buffer)[:size])
        return size


@contextmanager
def hashed_text(path, encoding):
    """Expose decoded CSV text and the digest of its underlying source bytes."""
    with (
        _HashingFile(path) as raw,
        io.TextIOWrapper(io.BufferedReader(raw), encoding=encoding, newline="") as text,
    ):
        yield text, raw.checksum


def expected_names(gss, record, producer):
    """Read the native epithets and render each selected subspecies with the producer."""
    expected = {}
    if not producer.is_file() or producer.parent.name != LPSN_SOURCE:
        raise ValueError("Expected the existing LPSN producer node table under lpsn/")
    # Only the row formatter is called. The transform output directory already exists.
    writer = LPSNTransform(input_dir=gss.parent, output_dir=producer.parent.parent)
    with hashed_text(gss, "utf-8-sig") as (source, checksum):
        for row in csv.DictReader(source, strict=True):
            number = row["record_no"].strip()
            epithet = row["subsp_epithet"].strip()
            if not epithet or (record is not None and record != number):
                continue
            parts = [row["genus_name"].strip(), row["sp_epithet"].strip(), epithet]
            node = dict(zip(writer.node_header, writer._make_node_row(number, row), strict=True))
            if node["id"] in expected or not all(parts):
                raise ValueError(f"Duplicate or incomplete GSS subspecies {number}")
            genus, species, subspecies = parts
            marked = f"{genus} {species} subsp. {subspecies}"
            if node["name"] != marked:
                raise ValueError(f"Candidate name for {number} differs from the native marked name: {marked!r}")
            expected[node["id"]] = (" ".join(parts), node["name"], node["category"])
    if not expected:
        raise ValueError("No matching GSS subspecies")
    return expected, checksum.hexdigest()


def compare(nodes, expected):
    """Count archived spellings and check matching node categories."""
    seen = set()
    counts = Counter()
    details = {}
    with hashed_text(nodes, "utf-8") as (stream, checksum):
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
        "sha256": checksum.hexdigest(),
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
    expected, gss_sha256 = expected_names(args.gss, args.record, args.producer)
    result = {
        "gss_sha256": gss_sha256,
        "selected_subspecies": len(expected),
        "node_tables": [compare(nodes, expected) for nodes in (args.producer, args.release)],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
